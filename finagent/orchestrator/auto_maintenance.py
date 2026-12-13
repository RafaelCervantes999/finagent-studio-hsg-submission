"""P7 AI Automatic maintenance: the agents analyse, implement, test and release a low-risk change end to end.

Selecting AI Automatic and clicking Create & analyse is the user's authorization for one request. The run then goes
through exactly the gates of the manual workflow, in the same order and with the same checks, and approves each one
under that authorization (recorded as actor "ai_automatic" in the request's history and in the activity log):

    analyse   the Change Coordinator proposes a plan (one model call)
    identify  assess(): low risk only if no requirement or design change is needed, the plan is not a bug fix and
              not high complexity, the category is not risky, and every module to change is a UI-layer module of
              the approved design (financial calculations, storage and domain rules live in the other layers).
              Anything else stops here, before any change, for the user's review (Manual mode).
    update    the Developer revises exactly those modules (P4 module flow, one model call per module); each revision
              must keep every definition, signature and message (unrequested_changes) and stay small, else it is
              sent back once with that note; then the code proposal is assembled and approved (a new baseline)
    test      the approved tests run in the sandbox against the new code (P5) and must all pass; the same tests are
              re-submitted and approved
    validate  P6 prepares the package, smoke-tests it in the sandbox and approves it: the new release
    complete  the request is verified (every phase, a current passing run, no drift errors, the new release) and closed

Nothing is faked: every transition is the manifest's own (start_draft, submit_for_review, approve), every baseline is
a git commit, and a failing step stops the run with the error kept on the request. The release in use is only
replaced by the validate step, so a failure before it leaves the previous release running in P6. Retry resumes at
the failed step (no new request, no repeated approvals); Restore previous version is the existing cancel + restore.

The run executes in a background thread so the page stays responsive and a refresh or navigation never starts it
twice: a lock file (.run-maintenance_auto.lock.tmp), the in-process registry and the record's status "running" all
guard it. Only the run writes a running request (maintenance.sync skips it).
"""
from __future__ import annotations

import ast
import difflib
import io
import threading
import tokenize
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator import maintenance as m
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.changes import ChangeRecord
from finagent.orchestrator.orchestrator import Orchestrator, OrchestratorError
from finagent.orchestrator.run_lock import RunLocked, active_run, run_lock

ACTOR = "ai_automatic"
LOCK = "maintenance_auto"
STEPS: tuple[tuple[str, str], ...] = (
    ("analyse", "Analysing requested change"),
    ("identify", "Identifying affected components"),
    ("update", "Updating application"),
    ("test", "Running tests"),
    ("validate", "Validating release"),
    ("complete", "Completing maintenance"),
)
STEP_LABELS = dict(STEPS)
StepStatus = Literal["waiting", "running", "completed", "failed", "attention", "skipped"]
RunStatus = Literal["running", "completed", "failed", "needs_review", "needs_input", "interrupted"]
RISKY_CATEGORIES = {"security": "a security change", "dependency_update": "a dependency update",
                    "deployment_configuration": "a deployment configuration change",
                    "feature_removal": "removing a feature"}
SAFE_LAYERS = ("ui",)                 # presentation only; domain, service and repository hold the financial logic
MAX_MODULES = 3
MAX_CHANGED_LINES = 60                # a low-risk revision changes a few lines, never most of a module
AUTHORIZATION = "approved under the user's AI Automatic authorization of request {id}"
DEVELOPER_NOTE = ("AI Automatic (low-risk change): change only the lines this request needs. Every other line, "
                  "string, colour, logo, button, layout, calculation and storage call stays exactly as it is in the "
                  "previous implementation.")

_threads: dict[str, threading.Thread] = {}
_registry_lock = threading.Lock()


class AutomaticError(m.MaintenanceError):
    """An AI Automatic step that cannot complete; the run stops with this message."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- the risk gate ----------

class Assessment(BaseModel):
    eligible: bool
    reasons: list[str] = Field(default_factory=list)       # why the change needs the user's review (empty: low risk)
    modules: list[str] = Field(default_factory=list)       # the module files the Developer changes
    layers: dict[str, str] = Field(default_factory=dict)   # module -> design layer
    not_required: list[str] = Field(default_factory=list)  # phases the change does not need


def assess(workspace: Workspace, record: ChangeRecord) -> Assessment:
    """Is this analysed request low risk enough to run without phase reviews? Deterministic (no model call): the
    plan's phases, its origin and complexity, the request's category and the design layer of every module to
    change."""
    from finagent.orchestrator.module_generation import ModuleGenerator

    plan = record.plan
    if plan is None:
        return Assessment(eligible=False, reasons=["there is no analysed proposal yet"])
    reasons: list[str] = []
    agents = [t.agent for t in plan.tasks]
    if "requirements_analyst" in agents:
        reasons.append("it changes the requirements (new or changed behaviour), which you review in Requirements")
    if "designer" in agents:
        reasons.append("it changes the design (classes or diagrams), which you review in Design & Refinement")
    if plan.origin == "bug":
        reasons.append("it is a bug fix, which starts with a reproducing test that you review")
    if "developer" not in agents:
        reasons.append("no code change was planned, so there is nothing to implement automatically")
    if plan.complexity == "high":
        reasons.append("the Change Coordinator rates it high complexity"
                       + (f" ({'; '.join(plan.risks[:2])})" if plan.risks else ""))
    if record.category in RISKY_CATEGORIES:
        reasons.append(f"it is {RISKY_CATEGORIES[record.category]}")
    module_plan = ModuleGenerator(workspace, runner=None).plan()
    by_key = {}
    for task in module_plan.tasks:
        for key in (task.path, task.class_id, task.class_name):
            by_key[key] = task
    candidates = list(m.affected_code(workspace, record))
    for task in plan.tasks:
        if task.agent == "developer":
            candidates += [ref for ref in task.refs if ref in by_key]
    candidates += [ref for ref in plan.affected if ref in by_key]
    modules = list(dict.fromkeys(by_key[c].path for c in candidates))
    layers = {path: by_key[path].layer for path in modules}
    if "developer" in agents and not modules:
        reasons.append("the module to change could not be identified from the plan")
    risky = [f"{path} ({by_key[path].class_name}, {layer} layer)" for path, layer in layers.items()
             if layer not in SAFE_LAYERS]
    if risky:
        reasons.append("it changes application logic outside the user interface, where financial calculations, "
                       "stored data and business rules live: " + ", ".join(risky))
    if len(modules) > MAX_MODULES:
        reasons.append(f"it changes {len(modules)} modules (a low-risk change touches at most {MAX_MODULES})")
    not_required = [name for name, agent in (("requirements", "requirements_analyst"), ("design", "designer"))
                    if agent not in agents]
    return Assessment(eligible=not reasons, reasons=reasons, modules=modules, layers=layers,
                      not_required=not_required)


# ---------- what a revision changed ----------

class ModuleChange(BaseModel):
    path: str
    changed_lines: int
    total_lines: int
    literal_only: bool                                     # only string/number values changed: no logic changed
    replacements: list[tuple[str, str, int]] = Field(default_factory=list)   # (before, after, times), literal-only


def _short_pair(before: str, after: str) -> tuple[str, str]:
    """The differing middle of two literals (a colour inside a CSS string: '#10B981' -> '#4169E1')."""
    start = 0
    while start < min(len(before), len(after)) and before[start] == after[start]:
        start += 1
    end = 0
    while end < min(len(before), len(after)) - start and before[-1 - end] == after[-1 - end]:
        end += 1
    a, b = before[start:len(before) - end], after[start:len(after) - end]
    if not a.strip() or not b.strip() or len(a) > 80 or len(b) > 80:
        return before[:80], after[:80]
    while start and (before[start - 1].isalnum() or before[start - 1] == "#"):   # whole tokens: '#10B981', not '10B9'
        start -= 1
    while end and (before[len(before) - end].isalnum()):
        end -= 1
    return before[start:len(before) - end], after[start:len(after) - end]


def _tokens(source: str) -> list[tuple[int, str]]:
    skip = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING}
    return [(t.type, t.string) for t in tokenize.generate_tokens(io.StringIO(source).readline) if t.type not in skip]


def describe_change(path: str, before: str, after: str) -> ModuleChange:
    lines = [line for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
             if line[:1] in "+-" and not line.startswith(("+++", "---"))]
    replacements: dict[tuple[str, str], int] = {}
    literal_only = False
    try:
        old, new = _tokens(before), _tokens(after)
        literal_only = len(old) == len(new) and all(
            a == b or (a[0] == b[0] and a[0] in (tokenize.STRING, tokenize.NUMBER)) for a, b in zip(old, new))
        if literal_only:
            for a, b in zip(old, new):
                if a != b:
                    pair = _short_pair(a[1], b[1])
                    replacements[pair] = replacements.get(pair, 0) + 1
    except (tokenize.TokenError, SyntaxError, IndentationError):
        literal_only = False
    added = sum(1 for line in lines if line.startswith("+"))
    # A replaced line counts once (a recoloured line is one changed line, not one removal plus one addition)
    return ModuleChange(path=path, changed_lines=max(added, len(lines) - added), total_lines=before.count("\n") + 1,
                        literal_only=literal_only, replacements=[(a, b, n) for (a, b), n in replacements.items()])


def revision_problem(path: str, before: str, after: str) -> str | None:
    """Why an automatic revision cannot be accepted, or None: it removed or changed definitions, signatures or
    messages the request did not ask for, or it rewrote far more than a low-risk change needs."""
    from finagent.orchestrator.module_generation import _definitions, unrequested_changes

    try:
        ast.parse(after)
    except SyntaxError as exc:
        return f"{path} is not valid Python: line {exc.lineno}: {exc.msg}"
    change = describe_change(path, before, after)
    if change.literal_only:
        # only values changed (a colour, a label): the changed strings ARE the request, so the "reworded message"
        # note does not apply; a changed default value would still show as a changed signature
        if _definitions(ast.parse(before)) != _definitions(ast.parse(after)):
            return "The revision changed a function signature (a default value) the request did not ask for."
    else:
        note = unrequested_changes(before, after)
        if note:
            return note
    if change.changed_lines > max(MAX_CHANGED_LINES, change.total_lines * 15 // 100):
        return (f"The revision rewrote {change.changed_lines} lines of {change.total_lines} in {path}; a low-risk "
                "change only edits the lines it needs.")
    return None


# ---------- state on the request ----------

def _fresh_state() -> dict[str, Any]:
    return {"status": "running", "steps": [{"id": key, "label": label, "status": "waiting", "message": ""}
                                           for key, label in STEPS],
            "started_at": _now(), "finished_at": None, "error": None, "failed_step": None, "attempts": 1,
            "summary": {}, "reasons": []}


def state_of(record: ChangeRecord) -> dict[str, Any] | None:
    return record.automation


def step_status(state: dict[str, Any], step: str) -> str:
    return next((s["status"] for s in state.get("steps", []) if s["id"] == step), "waiting")


def _write(workspace: Workspace, request_id: str, history: tuple[str, str] | None = None,
           replace: dict[str, Any] | None = None, **changes) -> ChangeRecord:
    """Save the run's state on the latest record (a history line only for a decision or a step outcome); `replace`
    starts from a new state instead of the record's."""
    record = m.get(workspace, request_id)
    state = dict(replace if replace is not None else (record.automation or _fresh_state()))
    steps = changes.pop("steps", None)
    if steps:
        current = {s["id"]: dict(s) for s in state.get("steps", [])}
        for key, values in steps.items():
            current.setdefault(key, {"id": key, "label": STEP_LABELS[key], "status": "waiting", "message": ""})
            current[key].update(values)
        state["steps"] = [current[key] for key, _ in STEPS]
    state.update(changes)
    if history is None:
        return m._log(workspace).save(record.model_copy(update={"automation": state}))
    action, note = history
    return m._save(workspace, record, action, actor=ACTOR, note=note, automation=state)


def _step(workspace: Workspace, request_id: str, key: str, status: StepStatus, message: str,
          record_history: bool = True) -> ChangeRecord:
    history = (f"automatic_{key}_{status}", f"{STEP_LABELS[key]}: {message}") if record_history and status in (
        "completed", "failed", "attention") else None
    return _write(workspace, request_id, history, steps={key: {"status": status, "message": message, "at": _now()}})


def _authorize(workspace: Workspace, activity_log: ActivityLog, request_id: str, artifact: str, checks: str) -> None:
    """The audit line before an automatic approval: who authorized it and which checks passed."""
    manifest = workspace.load_manifest()
    version = manifest.artifacts[artifact].version if artifact in manifest.artifacts else None
    activity_log.record(event="decision", agent=ACTOR, action="automatic_approval", artifact=artifact,
                        version=version, refs=[request_id], status="authorized",
                        why=AUTHORIZATION.format(id=request_id), observation=checks[:600])


# ---------- the steps ----------

class _Context:
    def __init__(self, workspace: Workspace, orchestrator: Orchestrator, request_id: str) -> None:
        self.workspace = workspace
        self.orchestrator = orchestrator
        self.request_id = request_id
        self.log = orchestrator.activity_log

    @property
    def record(self) -> ChangeRecord:
        return m.get(self.workspace, self.request_id)


def _analyse(ctx: _Context) -> str | None:
    record = ctx.record
    if record.status in ("draft", "needs_input", "failed"):
        _step(ctx.workspace, ctx.request_id, "analyse", "running", "The Change Coordinator is analysing the request",
              record_history=False)
        record = m.analyze(ctx.workspace, ctx.orchestrator, ctx.request_id)
        if record.status == "needs_input":
            return "needs_input"
        if record.status != "impact_review":
            raise AutomaticError(f"the analysis did not finish: {record.history[-1].note or 'no proposal'}")
    if record.plan is None:
        raise AutomaticError("the request has no analysed proposal")
    _step(ctx.workspace, ctx.request_id, "analyse", "completed", record.plan.summary[:300])
    return None


def _identify(ctx: _Context) -> str | None:
    record = ctx.record
    if record.status == "impact_review" and m.impact_outdated(ctx.workspace, record):
        record = m.refresh_impact(ctx.workspace, ctx.request_id)        # same plan, current approved state
    assessment = assess(ctx.workspace, record)
    _write(ctx.workspace, ctx.request_id, assessment=assessment.model_dump())
    if record.status in m.ACTIVE:
        _step(ctx.workspace, ctx.request_id, "identify", "completed", _identified(assessment), record_history=False)
        return None
    if not assessment.eligible:
        _write(ctx.workspace, ctx.request_id, reasons=assessment.reasons)
        _step(ctx.workspace, ctx.request_id, "identify", "attention",
              "Needs your review: " + "; ".join(assessment.reasons))
        return "needs_review"
    if record.status == "impact_review":
        m.approve_proposal(ctx.workspace, ctx.request_id, AUTHORIZATION.format(id=ctx.request_id)
                           + " (low risk: " + _identified(assessment) + ")", ctx.log, actor=ACTOR)
    m.start_implementation(ctx.workspace, ctx.request_id, ctx.log, actor=ACTOR)
    _step(ctx.workspace, ctx.request_id, "identify", "completed", _identified(assessment))
    return None


def _identified(assessment: Assessment) -> str:
    modules = ", ".join(f"{p} ({assessment.layers.get(p, '?')} layer)" for p in assessment.modules)
    skipped = " and ".join(assessment.not_required)
    return f"{modules}" + (f"; {skipped} not required" if skipped else "")


def _approved_source(workspace: Workspace, path: str) -> str:
    return (workspace.root / path).read_text(encoding="utf-8")      # the approved file stays until P4 approves


def _update(ctx: _Context) -> None:
    from finagent.orchestrator.code_assembly import check_assembly, submit_code_proposal
    from finagent.orchestrator.module_generation import ModuleGenerator

    workspace, record = ctx.workspace, ctx.record
    if m.changed_since_start(workspace, record).get("code"):
        _step(workspace, ctx.request_id, "update", "completed", _update_message(ctx), record_history=False)
        return
    assessment = Assessment.model_validate((record.automation or {}).get("assessment") or {"eligible": False})
    manifest = workspace.load_manifest()
    generator = ModuleGenerator(workspace, ctx.orchestrator.runner, ctx.log)
    before = {path: _approved_source(workspace, path) for path in assessment.modules}
    if manifest.state_of("code") == ArtifactState.APPROVED:
        _step(workspace, ctx.request_id, "update", "running", "Sending " + ", ".join(assessment.modules)
              + " to the Developer", record_history=False)
        m.start_code_revision(workspace, ctx.orchestrator, record, paths=assessment.modules, note=DEVELOPER_NOTE)
    corrected: set[str] = set()
    for _ in range(4 * max(1, len(assessment.modules)) + 2):
        if workspace.load_manifest().state_of("code") == ArtifactState.IN_REVIEW:
            break
        plan = generator.plan()
        waiting = generator.pending_paths()
        if waiting:
            path = waiting[0]
            staged = (workspace.staging_dir / path).read_text(encoding="utf-8")
            problem = revision_problem(path, before.get(path) or _approved_source(workspace, path), staged)
            if problem and path not in corrected:      # one correction round, from the approved source again
                corrected.add(path)
                _step(workspace, ctx.request_id, "update", "running", f"Asking the Developer to correct {path}: "
                      f"{problem[:200]}", record_history=False)
                workspace.stage(path, before.get(path) or _approved_source(workspace, path))
                generator.request_changes(path, m._fit(m.brief(workspace, record, "code"),
                                                       f"\n{DEVELOPER_NOTE}\nThe previous revision was refused: "
                                                       f"{problem}"))
                continue
            if problem:
                raise AutomaticError(f"the Developer's revision of {path} was not accepted: {problem} Nothing was "
                                     "approved; the previous release is unchanged")
            _authorize(workspace, ctx.log, ctx.request_id, "code",
                       f"module {path} accepted: definitions, signatures and messages kept")
            generator.accept_module(path)
            continue
        sent_back = generator.needs_changes_paths(plan)
        if sent_back:
            _step(workspace, ctx.request_id, "update", "running", f"The Developer is revising {sent_back[0]}",
                  record_history=False)
            outcome = generator.regenerate_module(sent_back[0])
        else:
            outcome = generator.generate_next()
        if outcome.status == "needs_input":
            raise AutomaticError("the Developer has questions: " + "; ".join(outcome.questions or []))
        if outcome.status == "failed":
            raise AutomaticError(f"the Developer run did not finish: {outcome.error}")
        if outcome.status == "complete":
            check = check_assembly(workspace)
            if not check.ready:
                raise AutomaticError("the revised code cannot be assembled: " + "; ".join(
                    check.problems + [f"{p}: {why}" for p, why in check.unresolved.items()]))
            submit_code_proposal(workspace, ctx.log)
            break
        if outcome.status == "staged" and outcome.staged not in assessment.modules:
            raise AutomaticError(f"the Developer staged {outcome.staged}, which the change does not cover")
    else:
        raise AutomaticError("the code revision did not complete")
    if workspace.load_manifest().state_of("code") != ArtifactState.IN_REVIEW:
        raise AutomaticError("the code proposal was not submitted")
    changes = {path: describe_change(path, before[path], (workspace.staging_dir / path).read_text(encoding="utf-8"))
               for path in assessment.modules if (workspace.staging_dir / path).is_file()}
    _write(ctx.workspace, ctx.request_id, changes=[c.model_dump() for c in changes.values()])
    _authorize(workspace, ctx.log, ctx.request_id, "code", "; ".join(
        f"{c.path}: {c.changed_lines} line(s) changed" + (", values only" if c.literal_only else "")
        for c in changes.values()))
    outcome = ctx.orchestrator.approve("code")
    _step(workspace, ctx.request_id, "update", "completed",
          f"Code v{outcome.version} approved (baseline-{outcome.baseline}); " + _update_message(ctx))


def _update_message(ctx: _Context) -> str:
    changes = [ModuleChange.model_validate(c) for c in (ctx.record.automation or {}).get("changes") or []]
    if not changes:
        return "code updated"
    parts = []
    for change in changes:
        values = ", ".join(f"{a} → {b}" + (f" ×{n}" if n > 1 else "") for a, b, n in change.replacements[:4])
        parts.append(f"{change.path}: {change.changed_lines} line(s)" + (f" ({values})" if values else ""))
    return "; ".join(parts)


def _test(ctx: _Context) -> None:
    from finagent.orchestrator.test_run import latest_run, resubmit_stale_tests, run_freshness, run_tests

    workspace = ctx.workspace
    steps = {s.artifact: s.step for s in m.progress(workspace, ctx.record)}
    if steps.get("tests") in ("done", "unchanged") and ctx.record.automation.get("tests_run"):
        _step(workspace, ctx.request_id, "test", "completed", ctx.record.automation.get("tests_message", ""),
              record_history=False)
        return
    if m.changed_requirements(workspace, ctx.record)["added"] or m.changed_requirements(workspace, ctx.record)["modified"]:
        raise AutomaticError("the requirements changed, so new tests need your review")
    _step(workspace, ctx.request_id, "test", "running", "Running the approved tests in the sandbox",
          record_history=False)
    run = run_tests(workspace, ctx.log)
    isolation = "sandboxed" if run.isolation == "os-sandbox" else (run.isolation or "isolated")
    message = f"{run.id}: {run.summary()} ({isolation}, against code v{run.code_version})"
    _write(workspace, ctx.request_id, tests_run=run.id, tests_message=message)
    if run.status != "passed":
        failures = "; ".join(f"{c.nodeid}: {(c.message or '').splitlines()[0][:160] if c.message else c.outcome}"
                             for c in run.failures[:3])
        raise AutomaticError(f"the tests did not pass ({run.summary()}){': ' + failures if failures else ''}. The "
                             "previous release stays in use; open Testing for the details")
    manifest = workspace.load_manifest()
    if manifest.state_of("tests") == ArtifactState.STALE:
        resubmit_stale_tests(workspace, ctx.log)
    latest = latest_run(workspace)
    if latest is None or run_freshness(workspace, latest):
        raise AutomaticError("the test run is not current for the code in review")
    if workspace.load_manifest().state_of("tests") == ArtifactState.IN_REVIEW:
        _authorize(workspace, ctx.log, ctx.request_id, "tests", message)
        ctx.orchestrator.approve("tests")
    _step(workspace, ctx.request_id, "test", "completed", message)


def _validate(ctx: _Context) -> None:
    from finagent.orchestrator.deployment import approval_block, latest_smoke, prepare_deployment, smoke_test

    workspace = ctx.workspace
    if m._release_of(workspace, ctx.record) is not None:
        _step(workspace, ctx.request_id, "validate", "completed", _release_message(ctx), record_history=False)
        return
    if "deployment" not in workspace.load_manifest().artifacts:
        _step(workspace, ctx.request_id, "validate", "skipped", "this application has no deployment")
        return
    state = workspace.load_manifest().state_of("deployment")
    if state != ArtifactState.IN_REVIEW:
        _step(workspace, ctx.request_id, "validate", "running", "Preparing the release package",
              record_history=False)
        outcome = prepare_deployment(workspace, ctx.log)
        if outcome.status != "in_review":
            raise AutomaticError(f"the release package could not be prepared: {outcome.error}")
    smoke = latest_smoke(workspace)
    if approval_block(workspace) is not None:
        _step(workspace, ctx.request_id, "validate", "running", "Smoke-testing the release in the sandbox",
              record_history=False)
        smoke = smoke_test(workspace, ctx.log)
        if smoke.status != "passed":
            failed = "; ".join(f"{c.name}: {c.detail}" for c in smoke.checks if not c.ok)[:400]
            raise AutomaticError(f"the release smoke test failed ({smoke.id}{': ' + failed if failed else ''}). "
                                 "The previous release stays in use")
    block = approval_block(workspace)
    if block:
        raise AutomaticError(f"the release cannot be approved: {block}")
    checks = f"smoke test {smoke.id} passed ({len(smoke.checks)} checks, {smoke.isolation})" if smoke else "checked"
    _write(workspace, ctx.request_id, smoke_run=smoke.id if smoke else None, smoke_message=checks)
    _authorize(workspace, ctx.log, ctx.request_id, "deployment", checks)
    ctx.orchestrator.approve("deployment")
    _step(workspace, ctx.request_id, "validate", "completed", _release_message(ctx))


def _release_message(ctx: _Context) -> str:
    release = m._release_of(ctx.workspace, ctx.record)
    smoke = (ctx.record.automation or {}).get("smoke_message") or ""
    if release is None:
        return smoke
    return f"release v{release['deployment_version']} approved (baseline-{release['baseline']})" + (
        f"; {smoke}" if smoke else "")


def _complete(ctx: _Context) -> None:
    workspace = ctx.workspace
    m.sync(workspace, ctx.log, include_running=True)
    record = ctx.record
    if record.status != "closed":
        result = m.verify(workspace, record)
        if not result.ok:
            raise AutomaticError("verification failed: " + "; ".join(f"{name}: {detail}" for name, ok, detail
                                                                     in result.checks if not ok))
        m.close(workspace, ctx.request_id, note="verified by AI Automatic: " + "; ".join(
            f"{name} ({detail})" for name, _, detail in result.checks), activity_log=ctx.log)
    _write(workspace, ctx.request_id, summary=summary(workspace, ctx.record))
    _step(workspace, ctx.request_id, "complete", "completed", "Request verified and closed")


STEP_FUNCTIONS: dict[str, Callable[[_Context], str | None]] = {
    "analyse": _analyse, "identify": _identify, "update": _update, "test": _test, "validate": _validate,
    "complete": _complete}


def summary(workspace: Workspace, record: ChangeRecord) -> dict[str, Any]:
    """What the success card shows, from the records (never from the run's own claims)."""
    state = record.automation or {}
    manifest = workspace.load_manifest()
    start = record.start.versions if record.start else {}
    versions = {a: (start.get(a), manifest.artifacts[a].approved_version) for a in m.ARTIFACTS
                if a in manifest.artifacts}
    llm = _llm_calls(workspace, state.get("started_at") or "")
    return {"plan": record.plan.summary if record.plan else record.title,
            "changes": state.get("changes") or [], "tests": state.get("tests_message"),
            "release": record.release, "smoke": state.get("smoke_message"), "baseline": manifest.baseline,
            "versions": {a: list(v) for a, v in versions.items()},
            "not_required": (state.get("assessment") or {}).get("not_required", []), "llm_calls": llm}


def _llm_calls(workspace: Workspace, since: str) -> dict[str, int]:
    import json

    counts: dict[str, int] = {}
    path = workspace.events_path
    if not path.is_file():
        return counts
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("event") == "llm_call" and (event.get("timestamp") or "") >= since and event.get("status") == "ok":
            counts[event.get("agent") or "?"] = counts.get(event.get("agent") or "?", 0) + 1
    return counts


# ---------- running ----------

def run(workspace: Workspace, orchestrator: Orchestrator, request_id: str) -> ChangeRecord:
    """Run (or resume) the AI Automatic steps of one request, synchronously, under the automatic lock."""
    try:
        with run_lock(workspace.root, LOCK):
            return _run(_Context(workspace, orchestrator, request_id))
    except RunLocked as exc:
        raise AutomaticError("AI Automatic is already running in this workspace") from exc


def _run(ctx: _Context) -> ChangeRecord:
    record = ctx.record
    if record.status in m.TERMINAL and record.status != "closed":
        raise AutomaticError(f"request {ctx.request_id} is {m.STATUS_LABELS[record.status]}")
    for key, _ in STEPS:
        state = ctx.record.automation or {}
        if step_status(state, key) in ("completed", "skipped"):
            continue
        try:
            outcome = STEP_FUNCTIONS[key](ctx)
        except Exception as exc:                             # every failure stops the run with its message
            message = str(exc) if isinstance(exc, (m.MaintenanceError, OrchestratorError)) else (
                f"{type(exc).__name__}: {exc}")
            _step(ctx.workspace, ctx.request_id, key, "failed", message[:900])
            return _write(ctx.workspace, ctx.request_id, status="failed", failed_step=key, error=message[:900],
                          finished_at=_now())
        if outcome == "needs_input":
            questions = ctx.record.note or ""
            _step(ctx.workspace, ctx.request_id, key, "attention", f"The Change Coordinator needs more detail: "
                  f"{questions}"[:900])
            return _write(ctx.workspace, ctx.request_id, status="needs_input", failed_step=key, finished_at=_now())
        if outcome == "needs_review":
            return _write(ctx.workspace, ctx.request_id, status="needs_review", failed_step=key, finished_at=_now())
    return _write(ctx.workspace, ctx.request_id, ("automatic_completed", "AI Automatic maintenance completed"),
                  status="completed", failed_step=None, error=None, finished_at=_now())


def _key(workspace: Workspace) -> str:
    return str(Path(workspace.root).resolve())


def is_running(workspace: Workspace) -> bool:
    """A run in this process (its thread) or in another one (a live lock)."""
    with _registry_lock:
        thread = _threads.get(_key(workspace))
        if thread is not None and thread.is_alive():
            return True
    return active_run(workspace.root, LOCK) is not None


def start(workspace: Workspace, request_id: str, orchestrator_factory: Callable[[Workspace], Orchestrator],
          retry: bool = False, background: bool = True) -> ChangeRecord:
    """Start (or, with retry, resume) the AI Automatic run of one request. Refused while a run is going on, so a
    second click, a rerun or a refresh never starts a second one."""
    with _registry_lock:
        thread = _threads.get(_key(workspace))
        if (thread is not None and thread.is_alive()) or active_run(workspace.root, LOCK) is not None:
            raise AutomaticError("AI Automatic is already running in this workspace; wait for it to finish")
        record = m.get(workspace, request_id)
        if record.mode != "automatic":
            raise AutomaticError(f"request {request_id} is in Manual mode")
        state = record.automation
        if state and state.get("status") == "completed":
            raise AutomaticError(f"request {request_id} was already completed")
        if record.status in m.TERMINAL:
            raise AutomaticError(f"request {request_id} is {m.STATUS_LABELS[record.status]}")
        other = m.active_request(workspace)
        if other is not None and other.id != request_id:
            raise AutomaticError(f"request {other.id} is being implemented; finish or cancel it first")
        if state is None or not retry:
            fresh = _fresh_state()
            if state:                                        # a new authorization keeps the earlier attempt count
                fresh["attempts"] = int(state.get("attempts", 1)) + 1
            record = _write(workspace, request_id, ("automatic_authorized", "the user started AI Automatic "
                                                    "maintenance (authorization for this request)"), replace=fresh)
        else:                                                # resume at the failed step
            failed = state.get("failed_step")
            steps = {failed: {"status": "waiting", "message": "retrying"}} if failed else {}
            record = _write(workspace, request_id, ("automatic_retry", f"retry from "
                                                    f"{STEP_LABELS.get(failed, 'the start')}"),
                            status="running", error=None, finished_at=None, steps=steps,
                            attempts=int(state.get("attempts", 1)) + 1)

        def work() -> None:
            try:
                run(workspace, orchestrator_factory(workspace), request_id)
            except Exception as exc:                         # the lock was taken, or the factory failed
                try:
                    latest = m.get(workspace, request_id)
                    if m.automation_running(latest):
                        _write(workspace, request_id, ("automatic_failed", str(exc)[:300]), status="failed",
                               error=str(exc)[:900], finished_at=_now())
                except Exception:
                    pass

        if background:
            thread = threading.Thread(target=work, name=f"ai-automatic-{request_id}", daemon=True)
            _threads[_key(workspace)] = thread
            thread.start()
            return record
    work()                                                   # foreground (tests, scripts): the same run
    return m.get(workspace, request_id)


def recover(workspace: Workspace) -> list[str]:
    """A request left "running" by a run that no longer exists (Studio restarted): interrupted, with Retry."""
    if is_running(workspace):
        return []
    recovered = []
    for record in m.requests(workspace):
        if m.automation_running(record):
            state = record.automation or {}
            steps = {s["id"]: {"status": "failed", "message": "interrupted: the run stopped (Studio restarted); "
                                                             "Retry resumes here"}
                     for s in state.get("steps", []) if s["status"] == "running"}
            failed = next(iter(steps), None)
            _write(workspace, record.id, ("automatic_interrupted", "the run stopped before it finished"),
                   status="interrupted", steps=steps, failed_step=failed, finished_at=_now(),
                   error="The run stopped before it finished (Studio was restarted). Nothing was half-approved: "
                         "every approval is a complete baseline. Retry resumes at the interrupted step.")
            recovered.append(record.id)
    return recovered


def discard(workspace: Workspace, orchestrator: Orchestrator, request_id: str) -> str:
    """After a failed run: cancel the request and bring back its start version through the existing restore (a new
    baseline; every version the run made stays in the history)."""
    record = m.get(workspace, request_id)
    if m.automation_running(record) or is_running(workspace):
        raise AutomaticError("AI Automatic is still running; wait for it to finish")
    if record.status not in m.TERMINAL:
        record = m.cancel(workspace, request_id, "AI Automatic run failed; the user discarded its changes",
                          orchestrator.activity_log)
    changed = m.restorable(workspace, record)
    if not changed:
        return "The request is cancelled; nothing had changed, so the approved version is the previous one."
    number = m.restore(workspace, orchestrator, request_id, confirmed=True)
    return (f"The request is cancelled and the previous version is back as baseline-{number} "
            f"({', '.join(changed)}); every version the run made stays in the history.")
