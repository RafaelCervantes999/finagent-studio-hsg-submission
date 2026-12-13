"""P5 -> P1: a failing test the Tester diagnosed as a requirements defect goes back to the Requirements Analyst.

request_requirement_correction()  the developer sends one failure, diagnosed with route requirements_analyst, back
                         to P1 for one requirement. No model call. It is recorded as a change request (changes.jsonl,
                         origin "requirement", tasks in dependency order) and the requirements start a new DRAFT
                         version; the approved requirements are kept in requirement_history/. Environment or setup
                         diagnoses are refused: they are not requirement defects and are never routed to P1.
regenerate_requirement() the explicit, paid step: the Analyst corrects only that requirement. The result schema
                         refuses a reply that changes, adds or removes any other requirement (the runner then asks
                         the model to correct it). The corrected document is staged.
request_requirement_changes_again()  another feedback round (a new history copy). No model call.
submit_requirement_correction()      requirements DRAFT -> IN_REVIEW: the existing P1 review card decides. Approve
                         applies only requirements.json/.md and marks the approved downstream artifacts STALE (the
                         manifest's rule); Reject with a comment starts another round of the same correction.
cancel_requirement_correction()      withdraws it: the staged correction is kept in requirement_history/, the
                         requirements return to the approved version, the change request is marked rejected.
downstream_steps()       after approval: design, code and tests in dependency order, what traces the corrected
                         requirement, and the next step for the first one not approved again.
update_design()          P2 through the existing Designer run, with a brief of the change (before/after, what traces
                         it, keep everything else); the existing P2 review approves. design_scope() lists proposed
                         changes to elements that do not trace the requirement, so the review can question them.
affected_modules() / revise_modules()  P4 through the existing module workflow: the approved modules whose class
                         traces the requirement or changed in the design update are sent back together
                         (ModuleGenerator.send_back_for_change); Regenerate, Accept, Submit and Approve as usual.
                         New classes of an updated design are generated with Generate next module.
keep_unchanged()         the developer's explicit, acknowledged decision that a STALE design or code is still right
                         for the corrected requirement: STALE -> IN_REVIEW -> APPROVED with nothing changed
                         (baselined) and recorded as reused, not updated. Tests are never kept: they stay STALE
                         until they are re-run against the approved code (results of older inputs are outdated,
                         test_run.run_freshness) and re-submitted in P5.
sync_requirement_changes()  marks the change request done once every downstream artifact is approved again.
"""
from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, ValidationError, model_validator

from finagent.agents.definitions import build_system_prompt
from finagent.agents.results import ChangePlan, ChangeTask
from finagent.agents.runner import AgentRunner, AgentSpec
from finagent.artifacts.code_compare import _checked
from finagent.artifacts.manifest import ArtifactState, downstream_of
from finagent.artifacts.messages import REF_RE
from finagent.artifacts.requirements import Requirement, RequirementsDocument
from finagent.artifacts.workspace import Workspace, WorkspaceError, atomic_write_text, file_sha256
from finagent.llm.gateway import MAX_TOKENS_CEILING
from finagent.orchestrator.activity import ActivityEvent, ActivityLog
from finagent.orchestrator.changes import ChangeLog, ChangeRecord
from finagent.orchestrator.context import ContextBuilder, ContextError
from finagent.orchestrator.module_generation import MAX_FEEDBACK_CHARS
from finagent.orchestrator.orchestrator import Orchestrator, OrchestratorError
from finagent.orchestrator.run_lock import RunLocked, run_lock
from finagent.orchestrator.test_run import TestRun, failure_line, load_run, run_freshness
from finagent.artifacts.design import DesignModel
from finagent.artifacts.design_compare import compare_designs

REQUIREMENT_CORRECTION_REQUESTED = "requirement_correction_requested"
REQUIREMENT_CORRECTION_STAGED = "requirement_correction_staged"
REQUIREMENT_CORRECTION_FAILED = "requirement_correction_failed"
REQUIREMENT_CORRECTION_SUBMITTED = "requirement_correction_submitted"
REQUIREMENT_CORRECTION_CANCELLED = "requirement_correction_cancelled"
KEPT_UNCHANGED = "kept_unchanged"
DESIGN_UPDATE_REQUESTED = "design_update_requested"
MODULES_SENT_BACK = "modules_sent_back_for_requirement_change"
ROUND = "round"
HISTORY_DIR = "requirement_history"
REQUIREMENTS_FILES = ("requirements.json", "requirements.md")
MAX_STEPS = 3
DOWNSTREAM = ("design", "code", "tests")
PHASE_CODES = {"requirements": "P1", "design": "P2", "code": "P4", "tests": "P5"}
ROUTE_ACTIONS = {
    "developer": "a code defect: send it to the Developer (Fix the code in P4)",
    "rewrite_test": "a wrong test: send the test to the Tester",
    "environment": ("an environment or setup problem: fix the runner environment (see the pytest output) and run "
                    "the tests again; it is not a requirements defect and is never sent to P1"),
}

RULES = [
    "Correct exactly one requirement: the one named under 'Requirement to correct'. Reply with the complete "
    "requirements document; every other requirement, the project and the open questions stay exactly as they are.",
    "Keep the requirement's ID. State it as one sentence 'The system shall ...' with a priority, and give it at "
    "least one Given/When/Then criterion. Exact values in worked examples come from the approved requirements or "
    "the developer's feedback; never compute dates or money amounts yourself.",
    "Address the failing test, the Tester's diagnosis and the developer's feedback; record any assumption.",
    "You have no tools: never reply with action 'tool'. Reply with 'final', or 'ask_user' if the correction "
    "needs a decision only the developer can make.",
]


class RequirementCorrectionError(OrchestratorError):
    """A requirement correction that cannot be requested, run, submitted or cancelled now."""


class RequirementCorrection(BaseModel):
    """The requirement correction in progress (requirements DRAFT, or IN_REVIEW once submitted)."""

    requirement_id: str
    run_id: str
    nodeid: str
    change_id: str
    version: int                                   # the requirements version that carries the correction
    origin_version: int                            # the approved version it started from
    round: int
    state: Literal["needs_regeneration", "in_review", "submitted"]
    feedback: str
    previous: str                                  # requirement_history copy of the version this round revises
    original: str                                  # the approved version (first round)
    error: str | None = None
    previous_requirement: str | None = None        # JSON of the requirement before this round
    current_requirement: str | None = None         # JSON of the staged correction, once regenerated


class CorrectionRecord(BaseModel):
    """One requirement correction and where it stands (for the fix history and the downstream guide)."""

    change_id: str
    requirement_id: str
    run_id: str
    nodeid: str
    version: int
    requested_at: str
    previous: str = ""                             # requirement_history copy of the approved requirements before
    approved_at: str | None = None
    cancelled: bool = False


class DownstreamStep(BaseModel):
    """One downstream artifact after an approved requirement correction."""

    artifact: str
    phase: str
    state: str
    version: int | None = None
    affected: list[str] = []                       # what traces the corrected requirement
    step: Literal["done", "choose", "rerun", "in_progress", "waiting"]
    note: str
    kept: bool = False                             # approved again unchanged by the developer's decision


class RevisionOutcome(BaseModel):
    status: Literal["staged", "needs_input", "failed"]
    requirement_id: str
    run_id: str | None = None
    total_tokens: int = 0
    questions: list[str] = []
    error: str | None = None


# ---------- the corrected document ----------

def _dump(requirement: Requirement) -> dict:
    return requirement.model_dump(mode="json", exclude_none=True)


def preservation_problem(approved: RequirementsDocument, revised: RequirementsDocument, target: str) -> str | None:
    """Why `revised` is not `approved` with only `target` corrected (None when it is)."""
    if revised.ids() != approved.ids():
        added = sorted(set(revised.ids()) - set(approved.ids()))
        removed = sorted(set(approved.ids()) - set(revised.ids()))
        parts = ([f"added {', '.join(added)}"] if added else []) + ([f"removed {', '.join(removed)}"] if removed else [])
        return f"keep exactly the same requirements in the same order ({'; '.join(parts) or 'order changed'})"
    before = {r.id: _dump(r) for r in approved.requirements}
    changed = sorted(r.id for r in revised.requirements if r.id != target and _dump(r) != before[r.id])
    if changed:
        return f"only {target} may change; also changed: {', '.join(changed)}"
    if (revised.project, revised.open_questions) != (approved.project, approved.open_questions):
        return "the project and the open questions must stay unchanged"
    if next(_dump(r) for r in revised.requirements if r.id == target) == before[target]:
        return f"{target} is unchanged; correct it as the failure and the feedback describe"
    return None


def correction_schema(approved: RequirementsDocument, target: str) -> type[RequirementsDocument]:
    class CorrectedRequirements(RequirementsDocument):
        @model_validator(mode="after")
        def only_the_target_changes(self) -> "CorrectedRequirements":
            problem = preservation_problem(approved, self, target)
            if problem:
                raise ValueError(problem)
            return self

    CorrectedRequirements.__name__ = "CorrectedRequirements"
    return CorrectedRequirements


def correction_spec(approved: RequirementsDocument, target: str) -> AgentSpec:
    schema = correction_schema(approved, target)
    prompt = build_system_prompt("Requirements Analyst", "correct one requirement that a failing test showed to be "
                                 "wrong or incomplete, keeping every other requirement unchanged.", (), RULES, schema)
    return AgentSpec(name="requirements_analyst", system_prompt=prompt, tools=(), result_schema=schema,
                     max_steps=MAX_STEPS, max_tokens=MAX_TOKENS_CEILING, reasoning_effort="high")


# ---------- state from the log ----------

def _events(workspace: Workspace) -> list[ActivityEvent]:
    return [e for e in ActivityLog(workspace.events_path).read()
            if e.event == "decision" and e.artifact == "requirements" and e.action in (
                REQUIREMENT_CORRECTION_REQUESTED, REQUIREMENT_CORRECTION_STAGED, REQUIREMENT_CORRECTION_FAILED,
                REQUIREMENT_CORRECTION_SUBMITTED, REQUIREMENT_CORRECTION_CANCELLED,
                "submit_for_review", "reject", "approve")]


def _read(workspace: Workspace, base, relpath: str) -> str | None:
    path, reason = _checked(workspace, base, relpath)
    return path.read_text(encoding="utf-8") if not reason and path.is_file() else None


def _requirement_json(text: str | None, requirement_id: str) -> str | None:
    if text is None:
        return None
    try:
        document = RequirementsDocument.model_validate_json(text)
    except ValidationError:
        return None
    item = next((r for r in document.requirements if r.id == requirement_id), None)
    return json.dumps(_dump(item), indent=2, ensure_ascii=False) if item else None


def active_requirement_correction(workspace: Workspace) -> RequirementCorrection | None:
    """The correction in progress (requirements DRAFT) or submitted to the P1 review card (IN_REVIEW).

    It ends when it is approved or cancelled. A P1 rejection of the submitted correction starts another round
    of the same correction, with the review comment as feedback.
    """
    state_now = workspace.load_manifest().state_of("requirements")
    first = latest = None
    state, error, comment = "needs_regeneration", None, None
    for event in _events(workspace):
        if event.action == REQUIREMENT_CORRECTION_REQUESTED:
            if event.status != ROUND or first is None:
                first = event
            latest, state, error = event, "needs_regeneration", None
        elif first is None:
            continue
        elif event.action == REQUIREMENT_CORRECTION_STAGED:
            state, error = "in_review", None
        elif event.action == REQUIREMENT_CORRECTION_FAILED:
            error = event.error
        elif event.action == REQUIREMENT_CORRECTION_SUBMITTED:
            state = "submitted"
        elif event.action == "reject" and state == "submitted":
            state, comment = "needs_regeneration", event.observation      # the P1 review card asked for changes
        else:                                                          # approve, cancel, a whole P1 run
            first = latest = None
    if first is None:
        return None
    if (state == "submitted") != (state_now == ArtifactState.IN_REVIEW) or state_now not in (
            ArtifactState.DRAFT, ArtifactState.IN_REVIEW):
        return None
    requirement_id, run_id, nodeid, change_id, previous = latest.refs[:5]
    feedback = latest.message or ""
    if comment:
        feedback = f"Review comment from P1: {comment}\n\n{feedback}"[:MAX_FEEDBACK_CHARS]
    match = re.search(r"\.r(\d+)$", previous)
    origin = re.fullmatch(r"from_APPROVED:v(\d+)", first.status or "")
    staged = _read(workspace, workspace.staging_dir, "requirements.json")
    return RequirementCorrection(
        requirement_id=requirement_id, run_id=run_id, nodeid=nodeid, change_id=change_id,
        version=latest.version or 0, origin_version=int(origin.group(1)) if origin else (latest.version or 1) - 1,
        round=int(match.group(1)) if match else 1, state=state, feedback=feedback, previous=previous,
        original=first.refs[4], error=error,
        previous_requirement=_requirement_json(_read(workspace, workspace.root, previous), requirement_id),
        current_requirement=_requirement_json(staged, requirement_id) if state != "needs_regeneration" else None)


def run_phase_block(workspace: Workspace) -> str | None:
    """Why a whole P1 run must not run now: it would replace the requirement correction."""
    correction = active_requirement_correction(workspace)
    if correction is None:
        return None
    return (f"the correction of {correction.requirement_id} (from {correction.nodeid}) is open; submit and approve "
            "it, or cancel it, before running the whole Requirements Analyst again")


def requirement_corrections(workspace: Workspace) -> list[CorrectionRecord]:
    """Every requirement correction, oldest first: when it was requested, approved or cancelled."""
    records: list[CorrectionRecord] = []
    current: CorrectionRecord | None = None
    for event in _events(workspace):
        if event.action == REQUIREMENT_CORRECTION_REQUESTED and event.status != ROUND and len(event.refs) >= 5:
            current = CorrectionRecord(change_id=event.refs[3], requirement_id=event.refs[0], run_id=event.refs[1],
                                       nodeid=event.refs[2], version=event.version or 0,
                                       requested_at=event.timestamp, previous=event.refs[4])
            records.append(current)
        elif current is None:
            continue
        elif event.action == REQUIREMENT_CORRECTION_CANCELLED:
            current.cancelled, current = True, None
        elif event.action == "approve":
            current.approved_at, current = event.timestamp, None
        elif event.action == "submit_for_review" and event.agent == "orchestrator":
            current = None                                             # replaced by a whole P1 run
    return records


# ---------- actions ----------

def _locked(function):
    def wrapper(workspace: Workspace, *args, **kwargs):
        try:
            with run_lock(workspace.root, "requirements"):
                return function(workspace, *args, **kwargs)
        except RunLocked as exc:
            raise RequirementCorrectionError(str(exc)) from exc
    wrapper.__doc__ = function.__doc__
    wrapper.__name__ = function.__name__
    return wrapper


def candidate_requirements(workspace: Workspace, run: TestRun, nodeid: str) -> list[str]:
    """Requirements the failing test verifies or the diagnosis names, that exist in the approved requirements."""
    document = workspace.load_requirements()
    known = document.ids() if document else []
    case, diagnosis = run.case(nodeid), run.diagnoses.get(nodeid)
    named = (case.requirements if case else []) + [r for r in (diagnosis.refs if diagnosis else [])]
    return [r for r in dict.fromkeys(named) if r in known]


def correction_feedback(workspace: Workspace, run: TestRun, nodeid: str, requirement: Requirement,
                        note: str = "") -> str:
    case, diagnosis = run.case(nodeid), run.diagnoses[nodeid]
    parts = [f"Developer note: {note.strip()}"] if note.strip() else []
    parts.append(f"Requirement to correct: {requirement.id} {requirement.title}: {requirement.statement}")
    parts.append(f"Failing test {nodeid} in {run.id} (requirements: {', '.join(case.requirements) or 'none'}): "
                 f"{failure_line(case)}")
    parts.append(f"Tester diagnosis (requirements defect): {diagnosis.diagnosis}"
                 + (f" Proposed fix: {diagnosis.proposed_fix}" if diagnosis.proposed_fix else ""))
    if case.message:
        parts.append(f"Failure details:\n{case.message[-1500:]}")
    return "\n".join(parts)[:MAX_FEEDBACK_CHARS]


def _keep_history(workspace: Workspace, text: str) -> str:
    number = 1
    while True:
        relpath = f"{HISTORY_DIR}/requirements.json.r{number}"
        target, reason = _checked(workspace, workspace.root, relpath)
        if reason:
            raise RequirementCorrectionError(f"refused to keep the previous version: {reason}")
        if not target.exists():                                  # an earlier round is never overwritten
            atomic_write_text(target, text)
            return relpath
        number += 1


def impact(workspace: Workspace, requirement_id: str) -> dict[str, list[str]]:
    """What traces `requirement_id` downstream: design elements, modules and tests (approved artifacts)."""
    from finagent.orchestrator.agent_tools import _all_tagged   # imports test modules that import this package

    model = workspace.load_design()
    design, modules = [], []
    if model is not None:
        design += [u.id for u in model.use_cases if requirement_id in u.traces]
        for design_class in model.classes:
            methods = [f"{design_class.name}.{m.name}" for m in design_class.methods if requirement_id in m.traces]
            if requirement_id in design_class.traces or methods:
                design += [design_class.id] + methods
                modules.append(design_class.module_path)
        design += [b.id for b in model.behavior if requirement_id in b.traces]
    tagged, _, _ = _all_tagged(workspace)
    tests = [nodeid for nodeid, reqs in tagged.items() if requirement_id in reqs]
    return {"design": design, "code": modules, "tests": tests}


def _plan(workspace: Workspace, requirement_id: str, run_id: str, nodeid: str, summary: str) -> ChangePlan:
    affected = impact(workspace, requirement_id)
    manifest = workspace.load_manifest()
    tasks = [ChangeTask(agent="requirements_analyst", refs=[requirement_id],
                        instruction=f"Correct {requirement_id} after the failing test {nodeid} ({run_id}).")]
    for artifact, agent in (("design", "designer"), ("code", "developer"), ("tests", "tester")):
        if manifest.state_of(artifact) is not None:
            refs = [r for r in dict.fromkeys(r.split("::")[0] for r in affected[artifact]) if REF_RE.match(r)]
            tasks.append(ChangeTask(agent=agent, refs=refs[:20], instruction=(
                f"After {requirement_id} is approved, keep or update the {artifact} for the corrected requirement.")))
    refs = [requirement_id] + [r for group in affected.values() for r in dict.fromkeys(x.split("::")[0] for x in group)]
    return ChangePlan(origin="requirement", summary=summary[:500], tasks=tasks,
                      affected=[r for r in dict.fromkeys(refs) if REF_RE.match(r)][:40],
                      risks=[f"The approved {', '.join(a for a in DOWNSTREAM if manifest.state_of(a) is not None)} "
                             "become STALE when the corrected requirement is approved."]
                      if any(manifest.state_of(a) is not None for a in DOWNSTREAM) else [])


@_locked
def request_requirement_correction(workspace: Workspace, run_id: str, nodeid: str, requirement_id: str,
                                   note: str = "", activity_log: ActivityLog | None = None) -> RequirementCorrection:
    """Send one failure diagnosed as a requirements defect back to the Requirements Analyst. No model call."""
    from finagent.orchestrator.test_fixes import open_fix            # test_fixes reads these records lazily
    from finagent.orchestrator.test_revision import active_test_revision

    activity_log = activity_log or ActivityLog(workspace.events_path)
    if active_requirement_correction(workspace) is not None:
        raise RequirementCorrectionError("a requirement correction is already open; approve or cancel it first")
    run = load_run(workspace, run_id)
    if run is None:
        raise RequirementCorrectionError(f"test run {run_id} does not exist")
    case = run.case(nodeid)
    if case is None or case.outcome not in ("failed", "error"):
        raise RequirementCorrectionError(f"{nodeid} did not fail in {run_id}")
    outdated = run_freshness(workspace, run)
    if outdated:
        raise RequirementCorrectionError(f"{run_id} is outdated ({outdated}); run the tests again first")
    diagnosis = run.diagnoses.get(nodeid)
    if diagnosis is None:
        raise RequirementCorrectionError("diagnose the failure with the Tester first: only a failure diagnosed as "
                                         "a requirements defect goes back to P1")
    if diagnosis.route != "requirements_analyst":
        raise RequirementCorrectionError(f"the Tester diagnosed {ROUTE_ACTIONS[diagnosis.route]}")
    manifest = workspace.load_manifest()
    state = manifest.state_of("requirements")
    if state != ArtifactState.APPROVED:
        raise RequirementCorrectionError(f"the requirements are being changed in P1 already ({state.value}); "
                                         "finish that first")
    if active_test_revision(workspace) is not None:
        raise RequirementCorrectionError("a test revision is open; approve or cancel it first")
    if open_fix(workspace) is not None:
        raise RequirementCorrectionError("a module is being fixed in P4; approve or cancel that fix first")
    document = workspace.load_requirements()
    requirement = next((r for r in document.requirements if r.id == requirement_id), None) if document else None
    if requirement is None:
        raise RequirementCorrectionError(f"unknown requirement {requirement_id}")

    approved_text = workspace.requirements_path.read_text(encoding="utf-8")
    origin_version = manifest.artifacts["requirements"].version
    feedback = correction_feedback(workspace, run, nodeid, requirement, note)
    plan = _plan(workspace, requirement_id, run_id, nodeid,
                 f"Correct {requirement_id} ({requirement.title}): {diagnosis.diagnosis}")
    change = ChangeLog(workspace.changes_path).save(ChangeRecord(
        request=f"P5 failure {nodeid} in {run_id}: {diagnosis.diagnosis}"[:1000], status="approved", plan=plan,
        note=f"Requirement correction of {requirement_id}, requested from P5 by the developer"))
    previous = _keep_history(workspace, approved_text)
    if workspace.design_path.is_file():                  # the design the change starts from (P4 compares with it)
        atomic_write_text(workspace.root / _design_snapshot(change.id), workspace.design_path.read_text("utf-8"))
    record = manifest.start_draft("requirements")
    workspace.save_manifest(manifest)
    activity_log.record(event="decision", agent="developer", action=REQUIREMENT_CORRECTION_REQUESTED,
                        artifact="requirements", version=record.version,
                        refs=[requirement_id, run_id, nodeid, change.id, previous],
                        status=f"from_APPROVED:v{origin_version}", why=diagnosis.diagnosis[:300], message=feedback)
    return active_requirement_correction(workspace)


@_locked
def request_requirement_changes_again(workspace: Workspace, feedback: str,
                                      activity_log: ActivityLog | None = None) -> RequirementCorrection:
    """Another feedback round on the corrected requirement. No model call."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    correction = active_requirement_correction(workspace)
    if correction is None or correction.state != "in_review":
        raise RequirementCorrectionError("there is no corrected requirement waiting for your review")
    text = (feedback or "").strip()
    if not text:
        raise RequirementCorrectionError("describe the changes you want before sending the requirement back")
    if len(text) > MAX_FEEDBACK_CHARS:
        raise RequirementCorrectionError(f"feedback is limited to {MAX_FEEDBACK_CHARS} characters")
    previous = _keep_history(workspace, _read(workspace, workspace.staging_dir, "requirements.json") or "")
    activity_log.record(event="decision", agent="developer", action=REQUIREMENT_CORRECTION_REQUESTED,
                        artifact="requirements", version=correction.version,
                        refs=[correction.requirement_id, correction.run_id, correction.nodeid, correction.change_id,
                              previous], status=ROUND,
                        message=f"Developer feedback on the corrected requirement: {text}\n\n{correction.feedback}"[
                            :MAX_FEEDBACK_CHARS])
    return active_requirement_correction(workspace)


@_locked
def regenerate_requirement(workspace: Workspace, runner: AgentRunner,
                           activity_log: ActivityLog | None = None) -> RevisionOutcome:
    """The Requirements Analyst corrects only the requirement under correction (one model call)."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    correction = active_requirement_correction(workspace)
    if correction is None or correction.state != "needs_regeneration":
        raise RequirementCorrectionError("there is no requirement waiting to be corrected")
    approved = workspace.load_requirements()
    current = _read(workspace, workspace.staging_dir, "requirements.json")
    base_text = current or approved.model_dump_json(indent=2)
    pack = ContextBuilder(workspace).for_analyst()
    context = (pack.render()
               + f"\n\n## Requirement to correct\n{correction.requirement_id}"
               + f"\n\n## Current version of the requirements under correction\n{base_text}"
               + f"\n\n## Failure, diagnosis and developer feedback\n{correction.feedback}")
    request = (f"Correct only {correction.requirement_id}. Reply with action 'final'; result is the complete "
               "requirements document with every other requirement unchanged.")
    result = runner.run(correction_spec(approved, correction.requirement_id), request, context=context)
    base = {"requirement_id": correction.requirement_id, "run_id": result.run_id,
            "total_tokens": result.usage.total_tokens}
    if result.status == "ask_user":
        return RevisionOutcome(status="needs_input", questions=result.questions, **base)
    error = result.error if result.status == "failed" else None
    if error is None:
        try:
            document = correction_schema(approved, correction.requirement_id).model_validate(result.result)
            document = RequirementsDocument.model_validate(document.model_dump()).model_copy(
                update={"version": correction.version})
            staged = [workspace.stage("requirements.json", document.model_dump_json(indent=2) + "\n"),
                      workspace.stage("requirements.md", document.to_markdown())]
        except (ValidationError, WorkspaceError) as exc:
            error = f"invalid correction: {exc}"
    if error is not None:
        activity_log.record(event="decision", agent="requirements_analyst", action=REQUIREMENT_CORRECTION_FAILED,
                            artifact="requirements", run_id=result.run_id, refs=[correction.requirement_id],
                            error=error[:300])
        return RevisionOutcome(status="failed", error=error, **base)
    activity_log.record(event="decision", agent="requirements_analyst", action=REQUIREMENT_CORRECTION_STAGED,
                        artifact="requirements", version=correction.version, run_id=result.run_id,
                        refs=[correction.requirement_id] + staged,
                        observation=file_sha256(workspace.staging_dir / "requirements.json"))
    return RevisionOutcome(status="staged", **base)


@_locked
def submit_requirement_correction(workspace: Workspace, activity_log: ActivityLog | None = None) -> int:
    """Requirements DRAFT -> IN_REVIEW with the corrected requirement; the P1 review card decides."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    correction = active_requirement_correction(workspace)
    if correction is None or correction.state != "in_review":
        raise RequirementCorrectionError("there is no corrected requirement to submit")
    manifest = workspace.load_manifest()
    record = manifest.submit_for_review("requirements")
    workspace.save_manifest(manifest)
    activity_log.record(event="decision", agent="developer", action=REQUIREMENT_CORRECTION_SUBMITTED,
                        artifact="requirements", version=record.version,
                        refs=[correction.requirement_id, correction.change_id])
    return record.version


@_locked
def cancel_requirement_correction(workspace: Workspace, activity_log: ActivityLog | None = None) -> int:
    """Withdraw the correction: the approved requirements apply again; the corrected version stays in history."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    correction = active_requirement_correction(workspace)
    if correction is None:
        raise RequirementCorrectionError("there is no requirement correction to cancel")
    manifest = workspace.load_manifest()
    if manifest.state_of("requirements") == ArtifactState.IN_REVIEW:
        manifest.reject("requirements")
    staged = _read(workspace, workspace.staging_dir, "requirements.json")
    kept = _keep_history(workspace, staged) if staged is not None else None
    workspace.discard_staged([p for p in REQUIREMENTS_FILES if p in workspace.staged_files()])
    restored = manifest.withdraw_draft("requirements", ArtifactState.APPROVED, correction.origin_version)
    workspace.save_manifest(manifest)
    activity_log.record(event="decision", agent="developer", action=REQUIREMENT_CORRECTION_CANCELLED,
                        artifact="requirements", version=correction.version,
                        refs=[correction.requirement_id, correction.change_id] + ([kept] if kept else []),
                        status=restored.state.value,
                        observation=f"requirements v{restored.version} ({restored.state.value}) apply again")
    sync_requirement_changes(workspace)
    return restored.version


# ---------- downstream ----------

def pending_downstream(workspace: Workspace) -> CorrectionRecord | None:
    """The latest approved correction whose change request is not done yet."""
    changes = {c.id: c for c in ChangeLog(workspace.changes_path).all()}
    for record in reversed(requirement_corrections(workspace)):
        change = changes.get(record.change_id)
        if record.approved_at and change is not None and change.status == "approved":
            return record
    return None


def downstream_steps(workspace: Workspace, record: CorrectionRecord) -> list[DownstreamStep]:
    """Design, code and tests after the corrected requirement: done, the next step, or waiting."""
    manifest = workspace.load_manifest()
    affected = impact(workspace, record.requirement_id)
    steps, ready = [], True
    for artifact in DOWNSTREAM:
        state = manifest.state_of(artifact)
        if state is None:
            continue
        version = manifest.artifacts[artifact].version
        phase, names = PHASE_CODES[artifact], affected[artifact]
        traced = (f"{len(names)} element(s) trace {record.requirement_id}" if names
                  else f"nothing traces {record.requirement_id}")
        kept = _kept(workspace, record, artifact, version)
        if state == ArtifactState.APPROVED and kept:
            step, note = "done", (f"v{version} reused unchanged by your decision (not regenerated); the tests decide "
                                  "whether it satisfies the corrected requirement")
        elif state == ArtifactState.APPROVED:
            step, note = "done", f"updated and approved as v{version}"
        elif state == ArtifactState.STALE and ready and artifact == "tests":
            step, note = "rerun", (f"run the tests in {phase} against the current code, then re-submit them, or send "
                                   f"failing tests of {record.requirement_id} to the Tester ({traced})")
        elif state == ArtifactState.STALE and ready:
            step, note = "choose", (f"keep {artifact} v{version} if it is still right for the corrected requirement, "
                                    f"or update it in {phase} ({traced})")
        elif state == ArtifactState.STALE:
            step, note = "waiting", "waits for the artifacts before it"
        else:
            step, note = "in_progress", f"is being updated in {phase} ({state.value})"
        if step != "done":
            ready = False
        steps.append(DownstreamStep(artifact=artifact, phase=phase, state=state.value, version=version,
                                    affected=names, step=step, note=note, kept=kept and step == "done"))
    return steps


def _kept(workspace: Workspace, record: CorrectionRecord, artifact: str, version: int) -> bool:
    return any(e.action == KEPT_UNCHANGED and e.artifact == artifact and e.version == version
               and record.change_id in (e.refs or []) for e in ActivityLog(workspace.events_path).read())


def _design_snapshot(change_id: str) -> str:
    return f"{HISTORY_DIR}/design-{change_id}.json"


def requirement_change_brief(workspace: Workspace, record: CorrectionRecord) -> str:
    """What changed in the requirement, and what traces it: the brief for the Designer and the Developer."""
    before = _requirement_json(_read(workspace, workspace.root, record.previous), record.requirement_id) or "(unknown)"
    after = _requirement_json(_read(workspace, workspace.root, "requirements.json"), record.requirement_id) or "(removed)"
    traced = impact(workspace, record.requirement_id)
    return (f"Requirement {record.requirement_id} was corrected (change request {record.change_id}, after the "
            f"failing test {record.nodeid} in {record.run_id}).\n"
            f"Before:\n{before}\nAfter (approved):\n{after}\n"
            f"Design elements tracing it: {', '.join(traced['design']) or 'none'}.\n"
            f"Update only what the corrected requirement needs and keep every other element exactly as it is.")


def update_design(workspace: Workspace, orchestrator: Orchestrator, activity_log: ActivityLog | None = None):
    """Run the existing Designer phase with the change brief (a model call); the P2 review card decides."""
    activity_log = activity_log or orchestrator.activity_log
    record = pending_downstream(workspace)
    step = _step(workspace, record, "design")
    if step.step != "choose":
        raise RequirementCorrectionError(f"the design cannot be updated now: it {step.note}")
    brief = requirement_change_brief(workspace, record)
    activity_log.record(event="decision", agent="developer", action=DESIGN_UPDATE_REQUESTED, artifact="design",
                        refs=[record.requirement_id, record.change_id], message=brief[:4000])
    return orchestrator.run_phase("design", f"Update the design for the corrected requirement {record.requirement_id}; "
                                  "keep every element it does not need to change.", comment=brief)


def design_scope(workspace: Workspace, record: CorrectionRecord) -> list[str]:
    """Proposed design changes (staged in P2) to elements that do not trace the corrected requirement."""
    staged = _read(workspace, workspace.staging_dir, "design/model.json")
    if staged is None:
        return []
    try:
        proposed = DesignModel.model_validate_json(staged)
    except ValidationError:
        return []
    comparison = compare_designs(workspace.load_design(), proposed)
    traced = set(impact(workspace, record.requirement_id)["design"])
    elements = {e.id: e for group in (proposed.use_cases, proposed.classes, proposed.behavior) for e in group}
    unrelated = []
    for change in comparison.changes:
        if change.kind == "unchanged":
            continue
        element = elements.get(change.key)
        traces = getattr(element, "traces", []) if element is not None else []
        if change.key not in traced and record.requirement_id not in traces:
            unrelated.append(f"{change.label} ({change.kind})")
    return unrelated


def design_approval_block(workspace: Workspace) -> tuple[str, list[str]] | None:
    """(requirement, unrelated changes) while the design proposed for a requirement correction also changes elements
    that do not trace it; approving it then needs an explicit confirmation."""
    record = pending_downstream(workspace)
    if record is None or workspace.load_manifest().state_of("design") != ArtifactState.IN_REVIEW:
        return None
    unrelated = design_scope(workspace, record)
    return (record.requirement_id, unrelated) if unrelated else None


def affected_modules(workspace: Workspace, record: CorrectionRecord) -> dict[str, str]:
    """Approved modules to revise for the change -> why.

    Direct: the class traces the requirement, or the design update changed it. Indirect (one level): the module
    imports a directly affected module or one whose class the design update removed, or its class depends on such
    a class in the design (relations, attribute and parameter types). New classes are not listed (Generate next
    module creates them); modules whose class was removed are retired, not revised."""
    from finagent.artifacts.code_compare import _checked
    from finagent.orchestrator.module_generation import ModuleGenerator, imported_modules, obsolete_modules
    from finagent.orchestrator.module_plan import dependencies

    model = workspace.load_design()
    if model is None:
        return {}
    generator = ModuleGenerator(workspace, runner=None)
    plan = generator.plan()
    approved = generator.approved_paths(plan)
    reasons: dict[str, str] = {}
    for design_class in model.classes:
        if design_class.module_path in approved and (record.requirement_id in design_class.traces or any(
                record.requirement_id in m.traces for m in design_class.methods)):
            reasons[design_class.module_path] = f"{design_class.id} traces {record.requirement_id}"
    snapshot = _read(workspace, workspace.root, _design_snapshot(record.change_id))
    if snapshot is not None:
        before = DesignModel.model_validate_json(snapshot)
        known = {c.id: c.module_path for c in model.classes}
        for change in compare_designs(before, model).changes:
            path = known.get(change.key)
            if change.group == "class" and change.kind == "modified" and path in approved:
                reasons.setdefault(path, f"{change.key} changed in the design update")

    removed = set(obsolete_modules(workspace, plan))
    sources = set(reasons) | removed
    module_of = {c.id: c.module_path for c in model.classes}
    depends = dependencies(model)
    indirect: dict[str, str] = {}
    for design_class in model.classes:
        path = design_class.module_path
        if path not in approved or path in reasons:
            continue
        uses = {module_of[cid]: f"depends on {cid} in the design" for cid in depends.get(design_class.id, ())
                if module_of.get(cid) in sources}
        source, refused = _checked(workspace, workspace.root, path)
        if refused is None:
            for used in sorted(imported_modules(source.read_text(encoding="utf-8")) & sources):
                uses[used] = f"imports {used}"
        if uses:
            why = "; ".join(f"{how}{', whose class was removed' if used in removed else ''}"
                            for used, how in sorted(uses.items()))
            indirect[path] = f"indirect: {why}"
    return dict(sorted({**reasons, **indirect}.items()))


def obsolete_code(workspace: Workspace) -> list[str]:
    """Approved modules whose class the approved design no longer has (retired with the code revision)."""
    from finagent.orchestrator.module_generation import ModuleGenerator, obsolete_modules

    if workspace.load_design() is None:
        return []
    return obsolete_modules(workspace, ModuleGenerator(workspace, runner=None).plan())


def revise_modules(workspace: Workspace, runner: AgentRunner | None, paths: list[str], note: str = "",
                   activity_log: ActivityLog | None = None, retire: list[str] | None = None) -> list[str]:
    """Send the chosen approved modules back to the Developer for the change, and retire the modules whose class the
    design update removed (removed at the code approval). No model call."""
    from finagent.orchestrator.module_generation import ModuleGenerator, ModuleGenerationError

    activity_log = activity_log or ActivityLog(workspace.events_path)
    record = pending_downstream(workspace)
    step = _step(workspace, record, "code")
    if step.step != "choose":
        raise RequirementCorrectionError(f"the code cannot be revised now: it {step.note}")
    retire = list(retire or [])
    obsolete = obsolete_code(workspace)
    unknown = [p for p in retire if p not in obsolete]
    if unknown:
        raise RequirementCorrectionError(f"{', '.join(unknown)} is not an obsolete module")
    if not paths and not retire:
        raise RequirementCorrectionError("choose at least one module to revise")
    reasons = affected_modules(workspace, record)
    brief = requirement_change_brief(workspace, record)
    extra = f"\nDeveloper note: {note.strip()}" if note.strip() else ""
    removed = f"\nRemoved from the design (do not import them): {', '.join(obsolete)}." if obsolete else ""
    feedback = {path: (f"{brief}\nWhy this module: {reasons.get(path, 'chosen by the developer')}.{removed}{extra}\n"
                       "Change this module so it satisfies the corrected requirement and the approved design; keep "
                       "its public interface unless the design changed it.") for path in paths}
    refs = [record.requirement_id, record.change_id]
    generator = ModuleGenerator(workspace, runner, activity_log)
    try:
        if paths:
            generator.send_back_for_change(feedback, refs=refs)
        if retire:
            generator.retire_obsolete(retire, refs=refs)
    except ModuleGenerationError as exc:
        raise RequirementCorrectionError(str(exc)) from exc
    activity_log.record(event="decision", agent="developer", action=MODULES_SENT_BACK, artifact="code",
                        refs=[*refs, *paths], observation=f"retiring: {', '.join(retire)}" if retire else None)
    return paths


def _step(workspace: Workspace, record: CorrectionRecord | None, artifact: str) -> DownstreamStep:
    if record is None:
        raise RequirementCorrectionError("there is no approved requirement correction waiting for downstream updates")
    step = next((s for s in downstream_steps(workspace, record) if s.artifact == artifact), None)
    if step is None:
        raise RequirementCorrectionError(f"there is no {artifact} to update")
    return step


def keep_unchanged(workspace: Workspace, orchestrator: Orchestrator, artifact: str, acknowledged: bool = False,
                   activity_log: ActivityLog | None = None):
    """The developer keeps a STALE design or code as it is for the corrected requirement: approved again.

    Only with an explicit acknowledgement that it was checked against the corrected requirement; it is recorded
    as reused, not updated, and the tests still have to run before anything is verified."""
    activity_log = activity_log or orchestrator.activity_log
    if not acknowledged:
        raise RequirementCorrectionError(f"confirm that you checked the {artifact} against the corrected requirement "
                                         "before keeping it unchanged")
    if artifact not in ("design", "code"):
        raise RequirementCorrectionError("only the design or the code can be kept as they are; tests are "
                                         "re-submitted after a current run in P5")
    record = pending_downstream(workspace)
    if record is None:
        raise RequirementCorrectionError("there is no approved requirement correction waiting for downstream updates")
    step = next((s for s in downstream_steps(workspace, record) if s.artifact == artifact), None)
    if step is None or step.step != "choose":
        raise RequirementCorrectionError(f"the {artifact} cannot be kept now"
                                         + (f": it {step.note}" if step is not None else ""))
    if orchestrator.staged_for(artifact):
        raise RequirementCorrectionError(f"the {artifact} has a staged proposal; review it in its phase instead")
    if artifact == "code":
        from finagent.orchestrator.module_generation import ModuleGenerator

        generator = ModuleGenerator(workspace, runner=None)
        plan = generator.plan()
        missing = [p for p in plan.paths if p not in generator.approved_paths(plan)]
        if missing:
            raise RequirementCorrectionError(f"the updated design has modules that are not code yet ({', '.join(missing)}); "
                                             "generate them in P4")
        obsolete = obsolete_code(workspace)
        if obsolete:
            raise RequirementCorrectionError(f"the updated design no longer has a class for {', '.join(obsolete)}; "
                                             "retire it with the code revision instead of reusing the code")
    manifest = workspace.load_manifest()
    version = manifest.submit_for_review(artifact).version              # STALE -> IN_REVIEW on the new inputs
    workspace.save_manifest(manifest)
    activity_log.record(event="decision", agent="developer", action=KEPT_UNCHANGED, artifact=artifact,
                        version=version, refs=[record.requirement_id, record.change_id],
                        status="after_requirement_correction",
                        why=f"The developer confirmed {artifact} v{version} still satisfies the corrected "
                            f"{record.requirement_id}",
                        observation=f"{artifact} v{version} reused unchanged for {record.requirement_id}")
    outcome = orchestrator.approve(artifact)
    sync_requirement_changes(workspace)
    return outcome


def sync_requirement_changes(workspace: Workspace) -> None:
    """Bring the change requests of requirement corrections up to date (cancelled -> rejected, finished -> done)."""
    log = ChangeLog(workspace.changes_path)
    changes = {c.id: c for c in log.all()}
    manifest = workspace.load_manifest()
    for record in requirement_corrections(workspace):
        change = changes.get(record.change_id)
        if change is None or change.status != "approved":
            continue
        if record.cancelled:
            log.save(change.model_copy(update={"status": "rejected", "note": "cancelled by the developer"}))
            continue
        if not record.approved_at:
            continue
        downstream = [a for a in downstream_of("requirements") if a in DOWNSTREAM and manifest.state_of(a) is not None]
        finished = 1 + sum(1 for a in downstream if manifest.state_of(a) == ArtifactState.APPROVED)
        total = len(change.plan.tasks) if change.plan else finished
        if all(manifest.state_of(a) == ArtifactState.APPROVED for a in downstream):
            log.save(change.model_copy(update={"status": "done", "next_task": total}))
        elif finished != change.next_task:
            log.save(change.model_copy(update={"next_task": min(finished, total)}))
