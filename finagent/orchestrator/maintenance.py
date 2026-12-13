"""P7 Maintenance: maintenance requests from the first sentence to the closed release (blueprint sections 08 and 09).

A maintenance request is a ChangeRecord (kind="maintenance") in the append-only changes.jsonl, so the original
request, every revision, every earlier proposal and every decision stay on record. Its lifecycle:

    draft -> analyzing -> impact_review -> approved -> implementing -> testing -> ready_for_deployment -> deployed
          -> closed          (or rejected, cancelled, failed, superseded; needs_input while the Coordinator asks)

Analysis is the only model call made here (the Change Coordinator, with impact_query, drift_scan, git_diff and
read_artifact). It writes nothing but the request: approved artifacts never change by analysing.

Approving the proposal approves the plan only. Implementation reuses the existing phase workflows (P1 Run phase,
P2 Run phase, P4 module revision and generation, P5 tests, P6 prepare / smoke test), and every phase keeps its own
review and approval gate. The request's progress is derived from the manifest: a phase is done when its approved
version moved past the version the request started from. Close needs verification (a current, passing test run,
and a new release when the app has a deployment).

State integrity: one request is implemented at a time; a proposal analysed on an older approved state cannot be
approved (its fingerprint no longer matches) and has to be analysed again; an interrupted analysis returns to draft;
cancelling keeps every approved version, and "restore" brings back the files of the start baseline as new approved
versions (a new baseline: history is never rewritten).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from finagent.agents.definitions import agent_spec
from finagent.agents.results import ChangePlan, ChangeTask
from finagent.artifacts.baseline import BaselineError, BaselineStore
from finagent.artifacts.compare import compare_requirements
from finagent.artifacts.design import DesignModel
from finagent.artifacts.design_compare import compare_designs
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.messages import REF_RE
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, atomic_write_text, file_sha256
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.changes import ChangeLog, ChangeRecord, HistoryEntry, StartPoint
from finagent.orchestrator.orchestrator import Orchestrator, OrchestratorError
from finagent.orchestrator.run_lock import RunLocked, lock_path, run_lock, _is_stale
from finagent.orchestrator.trace_graph import (EXCEPTIONS_FILE, DriftException, ImpactReport, compare_releases,
                                               drift_scan, impact_query, load_drift_exceptions, suggest_refs)

ARTIFACTS = ("requirements", "design", "code", "tests", "deployment")
PHASE_CODES = {"requirements": "P1", "design": "P2", "code": "P4", "tests": "P5", "deployment": "P6"}
AGENT_ARTIFACT = {"requirements_analyst": "requirements", "designer": "design", "developer": "code",
                  "tester": "tests"}
OPEN = ("draft", "analyzing", "needs_input", "impact_review", "approved", "implementing", "testing",
        "ready_for_deployment", "deployed")
ACTIVE = ("implementing", "testing", "ready_for_deployment", "deployed")   # changing the approved artifacts
TERMINAL = ("closed", "rejected", "cancelled", "superseded")
STATUS_LABELS = {"draft": "Draft", "analyzing": "Analyzing", "needs_input": "Needs input",
                 "impact_review": "Impact review", "approved": "Approved", "implementing": "Implementing",
                 "testing": "Testing", "ready_for_deployment": "Ready for deployment", "deployed": "Deployed",
                 "closed": "Closed", "rejected": "Rejected", "cancelled": "Cancelled", "failed": "Failed",
                 "superseded": "Superseded", "planned": "Planned", "done": "Done"}
CATEGORY_LABELS = {"new_feature": "New feature", "modification": "Modification", "bug_fix": "Bug fix",
                   "requirement_change": "Requirement change", "design_correction": "Design correction",
                   "refactoring": "Refactoring", "performance": "Performance", "security": "Security",
                   "dependency_update": "Dependency update", "test_maintenance": "Test maintenance",
                   "deployment_configuration": "Deployment configuration", "feature_removal": "Feature removal",
                   "technical_debt": "Technical debt"}
# First match wins: specific categories before the general ones
CATEGORY_RULES: list[tuple[str, re.Pattern]] = [
    ("security", re.compile(r"\b(security|vulnerab\w*|xss|injection|csrf|secret|password|encrypt\w*|auth\w*)\b", re.I)),
    ("dependency_update", re.compile(r"\b(dependenc\w*|upgrade|library|package|pin|version of)\b", re.I)),
    ("performance", re.compile(r"\b(performance|faster|slow\w*|speed|latency|optimi[sz]e)\b", re.I)),
    ("deployment_configuration", re.compile(r"\b(deploy\w*|hosting|run\.sh|environment variables?|server port|"
                                            r"\.env|launch (?:script|settings))\b", re.I)),
    ("test_maintenance", re.compile(r"\b(flaky|test suite|tests? (?:are|is) (?:outdated|broken)|update the tests)\b", re.I)),
    ("feature_removal", re.compile(r"\b(remove|delete|drop|retire)\b.*\b(feature|function\w*|option|screen|page)\b", re.I)),
    ("bug_fix", re.compile(r"\b(bug|fix|broken|crash\w*|error|wrong|incorrect|fails?|failing|issue)\b", re.I)),
    ("refactoring", re.compile(r"\b(refactor\w*|clean ?up|restructure|rename)\b", re.I)),
    ("technical_debt", re.compile(r"\b(technical debt|tech debt|workaround|hack|todo)\b", re.I)),
    ("design_correction", re.compile(r"\b(design|diagram|class model|architecture)\b", re.I)),
    ("requirement_change", re.compile(r"\b(requirement|acceptance criteri\w*|business rule)\b", re.I)),
    ("new_feature", re.compile(r"\b(add|new|introduce|support|allow|enable|feature|ability)\b", re.I)),
    ("modification", re.compile(r"\b(change|modify|update|adjust|switch|replace|currency)\b", re.I)),
]
MAX_REQUEST_CHARS = 4000
MODE_LABELS = {"automatic": "AI Automatic", "manual": "Manual (step by step)"}
COORDINATOR_RULES = (
    "Use impact_query on the elements the request names (and on the suggested references) before planning.",
    "Keep every unaffected requirement, class and test exactly as it is; plan targeted changes only.",
    "New elements (a new requirement or class) are allowed; name them in 'affected' with a fresh ID.",
    "Plan the minimum phases: a presentation-only change (colours, fonts, spacing, labels, chart styling) changes no "
    "requirement and no design element, so plan one developer task that names the module file(s) holding that "
    "styling (src/... paths, also in 'affected') and one tester task that re-runs the existing tests; add requirements "
    "or design tasks only when the behaviour or the structure changes.",
)
AUTOMATIC_RULE = ("This request runs in AI Automatic mode: the agents implement, test and release it without phase "
                  "reviews when it is low risk. Name exactly the module file(s) to change; set complexity to 'high' "
                  "and say why in 'risks' if it touches financial calculations, stored data, security or the "
                  "architecture.")


class MaintenanceError(OrchestratorError):
    """A maintenance action that is not possible in the request's current state."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(workspace: Workspace) -> ChangeLog:
    return ChangeLog(workspace.changes_path)


def classify(text: str) -> str:
    for category, pattern in CATEGORY_RULES:
        if pattern.search(text or ""):
            return category
    return "modification"


def _title(text: str) -> str:
    first = re.split(r"(?<=[.!?])\s|\n", text.strip(), maxsplit=1)[0]
    return first[:90] + ("…" if len(first) > 90 else "")


def requests(workspace: Workspace, include_changes: bool = False) -> list[ChangeRecord]:
    """Maintenance requests, newest first (with include_changes: every change request in changes.jsonl)."""
    found = [c for c in _log(workspace).all() if include_changes or c.kind == "maintenance"]
    return sorted(found, key=lambda c: c.created_at or c.timestamp, reverse=True)


def prompt_label(workspace: Workspace, record: ChangeRecord) -> str:
    """How prompts name a request: its position among the workspace's maintenance requests ("#2"), never the random
    record ID, so the same request on a copy of the workspace sends the same prompt and a recorded answer replays
    (FINAGENT_LLM_MODE=replay). The ID stays in the records, the activity log and the interface."""
    ids = [c.id for c in _log(workspace).all() if c.kind == "maintenance"]
    return f"#{ids.index(record.id) + 1}" if record.id in ids else "#new"


def get(workspace: Workspace, request_id: str) -> ChangeRecord:
    try:
        record = _log(workspace).get(request_id)
    except KeyError as exc:
        raise MaintenanceError(f"unknown maintenance request {request_id}") from exc
    return record


def pending(workspace: Workspace) -> list[ChangeRecord]:
    return [r for r in requests(workspace) if r.status in OPEN]


def active_request(workspace: Workspace) -> ChangeRecord | None:
    """The one request changing the approved artifacts now (implementing -> deployed)."""
    return next((r for r in requests(workspace) if r.status in ACTIVE), None)


def _save(workspace: Workspace, record: ChangeRecord, action: str, status: str | None = None, note: str | None = None,
          actor: str = "developer", refs: list[str] | None = None, **update) -> ChangeRecord:
    """Save a new state of the request with one more history entry (the history is only ever appended to)."""
    entry = HistoryEntry(at=_now(), actor=actor, action=action, status=status or record.status, note=note,
                         refs=list(refs or []))
    if "record_note" in update:                       # the record's own note field (the latest questions)
        update["note"] = update.pop("record_note")
    changed = record.model_copy(update={**update, **({"status": status} if status else {}),
                                        "history": [*record.history, entry]})
    return _log(workspace).save(changed)


def _activity(workspace: Workspace, action: str, record: ChangeRecord, agent: str = "developer",
              note: str | None = None, activity_log: ActivityLog | None = None) -> None:
    (activity_log or ActivityLog(workspace.events_path)).record(
        event="decision", agent=agent, action=action, refs=[record.id], status=record.status,
        observation=(note or record.title or record.request)[:300])


# ---------- the approved state a request starts from ----------

def start_point(workspace: Workspace) -> StartPoint:
    manifest = workspace.load_manifest()
    current = next((r for r in _releases(workspace) if r.current), None)
    return StartPoint(baseline=manifest.baseline,
                      versions={a: r.approved_version for a, r in manifest.artifacts.items()},
                      inputs={a: dict(r.based_on) for a, r in manifest.artifacts.items()},
                      release=current.version if current else None)


def _releases(workspace: Workspace):
    from finagent.orchestrator.deployment import releases   # imports the orchestrator

    try:
        return releases(workspace)
    except (BaselineError, OSError):
        return []


def state_fingerprint(workspace: Workspace) -> str:
    """The approved state: artifact versions and states plus every approved file's hash."""
    manifest = workspace.load_manifest()
    parts = [f"{a}:{r.state.value}:{r.version}:{r.approved_version}" for a, r in sorted(manifest.artifacts.items())]
    parts += [f"{p}:{r.sha256}" for p, r in sorted(manifest.files.items())]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


# ---------- create, analyse, decide ----------

def create_request(workspace: Workspace, text: str, title: str | None = None, category: str | None = None,
                   priority: str = "medium", actor: str = "developer",
                   activity_log: ActivityLog | None = None, mode: str | None = None) -> ChangeRecord:
    text = (text or "").strip()
    if not text:
        raise MaintenanceError("describe the change first")
    if len(text) > MAX_REQUEST_CHARS:
        raise MaintenanceError(f"the request is longer than {MAX_REQUEST_CHARS} characters; shorten it")
    if workspace.load_manifest().state_of("requirements") is None:
        raise MaintenanceError("there is no application to maintain yet: start with P1 Requirements")
    now = _now()
    record = ChangeRecord(request=text, status="draft", kind="maintenance", title=title or _title(text),
                          category=category or classify(text), priority=priority, workspace=workspace.info.project,
                          created_at=now, start=start_point(workspace), mode=mode,
                          history=[HistoryEntry(at=now, actor=actor, action="created", status="draft",
                                                note=f"execution mode: {MODE_LABELS[mode]}" if mode else None)])
    record = _log(workspace).save(record)
    _activity(workspace, "maintenance_request_created", record, actor, activity_log=activity_log)
    return record


def recover_interrupted(workspace: Workspace) -> list[str]:
    """Requests left in 'analyzing' by an analysis that no longer runs (closed tab, crash): back to draft."""
    path = lock_path(workspace.root, "maintenance")
    if path.exists() and not _is_stale(path, __import__("time").time()):
        return []
    recovered = []
    for record in requests(workspace):
        if record.status == "analyzing":
            _save(workspace, record, "analysis_interrupted", "draft", actor="system",
                  note="The analysis did not finish (interrupted); nothing was changed. Run it again.")
            recovered.append(record.id)
    return recovered


def _seed_refs(workspace: Workspace, record: ChangeRecord) -> list[str]:
    text = " ".join([record.request, *record.revisions])
    return [ref for ref, _ in suggest_refs(workspace, text, limit=8)]


def coordinator_context(workspace: Workspace, orchestrator: Orchestrator, record: ChangeRecord) -> str:
    """The Coordinator's context: request, revisions, artifact index, suggested references and their impact."""
    text = record.request
    if record.revisions:
        text += "\n\nClarifications and review feedback (newest last):\n" + "\n".join(f"- {r}" for r in record.revisions)
    if record.plans or record.plan:
        previous = record.plan or record.plans[-1]
        text += f"\n\nThe previous proposal (revise it, do not repeat it unchanged): {previous.summary}"
    pack = orchestrator.context.for_coordinator(change_request=text).render()
    seeds = _seed_refs(workspace, record)
    lines = [f"Category: {CATEGORY_LABELS.get(record.category or '', record.category)}; priority: {record.priority}",
             f"Request: {prompt_label(workspace, record)}"]
    if seeds:
        report = impact_query(workspace, seeds)
        lines.append("Suggested references (word overlap with the request): " + ", ".join(seeds))
        lines.append("Impact of the suggested references: " + report.summary()[:3000])
    drift = drift_scan(workspace)
    if drift.findings:
        lines.append(f"Design/code drift now: {drift.counts()} (call drift_scan for details)")
    store = BaselineStore(workspace)
    try:
        lines.append(f"Baselines: {len(store.history())}; current baseline-{workspace.load_manifest().baseline}")
    except BaselineError:
        pass
    rules = COORDINATOR_RULES + ((AUTOMATIC_RULE,) if record.mode == "automatic" else ())
    return pack + "\n\n## Maintenance\n" + "\n".join(lines) + "\n\n## Rules\n" + "\n".join(
        f"- {rule}" for rule in rules)


def analyze(workspace: Workspace, orchestrator: Orchestrator, request_id: str) -> ChangeRecord:
    """Ask the Change Coordinator for a structured proposal (one agent run, read-only tools)."""
    record = get(workspace, request_id)
    if record.status not in ("draft", "needs_input", "failed"):
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}; only a draft is analysed")
    try:
        with run_lock(workspace.root, "maintenance"):
            record = _save(workspace, record, "analysis_started", "analyzing", actor="orchestrator")
            try:
                context = coordinator_context(workspace, orchestrator, record)
                run = orchestrator.runner.run(agent_spec("change_coordinator"),
                                              "Analyse this maintenance request and propose a change plan.",
                                              context=context)
            except Exception as exc:                    # interrupted call: back to draft, nothing changed
                _save(workspace, record, "analysis_failed", "draft", actor="system",
                      note=f"The analysis was interrupted: {str(exc)[:300]}. Nothing was changed; run it again.")
                raise MaintenanceError(f"the analysis was interrupted: {exc}") from exc
    except RunLocked as exc:
        raise MaintenanceError("another analysis is running in this workspace; wait for it") from exc
    if run.status == "ask_user":
        questions = "; ".join(run.questions)
        return _save(workspace, record, "questions", "needs_input", actor="change_coordinator", note=questions,
                     refs=[run.run_id], record_note=questions)
    if run.status == "failed" or run.result is None:
        return _save(workspace, record, "analysis_failed", "draft", actor="change_coordinator",
                     note=f"The analysis failed: {(run.error or 'no result')[:300]}. Nothing was changed.",
                     refs=[run.run_id])
    plan = ChangePlan.model_validate(run.result)
    return _record_plan(workspace, record, plan, run.run_id, orchestrator.activity_log)


def _record_plan(workspace: Workspace, record: ChangeRecord, plan: ChangePlan, run_id: str | None,
                 activity_log: ActivityLog | None = None) -> ChangeRecord:
    impact = _impact(workspace, record, plan)
    impact["fingerprint"] = state_fingerprint(workspace)
    impact["baseline"] = workspace.load_manifest().baseline
    impact["artifacts"] = sorted({AGENT_ARTIFACT[t.agent] for t in plan.tasks})
    plans = [*record.plans, record.plan] if record.plan is not None else list(record.plans)
    record = _save(workspace, record, "analyzed", "impact_review", actor="change_coordinator", note=plan.summary,
                   refs=[run_id] if run_id else [], plan=plan, plans=plans, impact=impact, record_note=None)
    _activity(workspace, "maintenance_analyzed", record, "change_coordinator", plan.summary, activity_log)
    return record


ARTIFACT_NAMES = ("requirements", "design", "code", "tests", "deployment")


def _impact(workspace: Workspace, record: ChangeRecord, plan: ChangePlan) -> dict:
    """The impact of what the plan changes: its 'affected' list (task refs are often context, so they are used only
    when the plan names nothing), else the references suggested by the request's words."""
    refs = [r for r in plan.affected if r not in ARTIFACT_NAMES]
    if not refs:
        refs = [r for t in plan.tasks for r in t.refs if r not in ARTIFACT_NAMES]
    report = impact_query(workspace, list(dict.fromkeys(refs)) or _seed_refs(workspace, record))
    return report.model_dump()


def refresh_impact(workspace: Workspace, request_id: str) -> ChangeRecord:
    """Compute the impact of the current proposal again on the current approved state (no model call)."""
    record = get(workspace, request_id)
    if record.status != "impact_review" or record.plan is None:
        raise MaintenanceError("only a proposal in impact review has an impact to refresh")
    impact = _impact(workspace, record, record.plan)
    impact["fingerprint"] = state_fingerprint(workspace)
    impact["baseline"] = workspace.load_manifest().baseline
    impact["artifacts"] = sorted({AGENT_ARTIFACT[t.agent] for t in record.plan.tasks})
    counts = ImpactReport.model_validate({k: impact[k] for k in ("refs", "items")}).counts()
    return _save(workspace, record, "impact_refreshed", actor="orchestrator", impact=impact,
                 note=", ".join(f"{k} {v}" for k, v in counts.items()))


def impact_of(record: ChangeRecord) -> ImpactReport | None:
    if not record.impact:
        return None
    return ImpactReport.model_validate({k: v for k, v in record.impact.items() if k in ("refs", "items")})


def impact_outdated(workspace: Workspace, record: ChangeRecord) -> bool:
    """The approved state changed since the analysis (another request, a restore or a manual edit)."""
    return bool(record.impact) and record.impact.get("fingerprint") != state_fingerprint(workspace)


def clarify(workspace: Workspace, request_id: str, text: str) -> ChangeRecord:
    """Add a clarification (an answer to the Coordinator's questions); the original request stays as it was."""
    record = get(workspace, request_id)
    if record.status not in ("draft", "needs_input", "impact_review", "failed"):
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}; it cannot be clarified now")
    text = (text or "").strip()
    if not text:
        raise MaintenanceError("write the clarification first")
    return _save(workspace, record, "clarified", "draft", note=text, revisions=[*record.revisions, text])


def set_details(workspace: Workspace, request_id: str, category: str | None = None,
                priority: str | None = None) -> ChangeRecord:
    """Correct the category or priority (recorded in the history; the request text never changes)."""
    record = get(workspace, request_id)
    if record.status in TERMINAL or record.status in ACTIVE:
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}; its details are fixed")
    if category is not None and category not in CATEGORY_LABELS:
        raise MaintenanceError(f"unknown category {category}")
    if priority is not None and priority not in ("low", "medium", "high", "critical"):
        raise MaintenanceError(f"unknown priority {priority}")
    changes = [f"{name}: {getattr(record, name)} -> {value}" for name, value in (("category", category),
                                                                              ("priority", priority))
               if value is not None and value != getattr(record, name)]
    if not changes:
        return record
    return _save(workspace, record, "details_changed", note="; ".join(changes),
                 **({"category": category} if category else {}), **({"priority": priority} if priority else {}))


def approve_proposal(workspace: Workspace, request_id: str, note: str = "",
                     activity_log: ActivityLog | None = None, actor: str = "developer") -> ChangeRecord:
    """Approve the plan (not the phases: every phase is still reviewed and approved on its own)."""
    record = get(workspace, request_id)
    if record.status != "impact_review" or record.plan is None:
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}; only a proposal in impact "
                               "review can be approved")
    if impact_outdated(workspace, record):
        raise MaintenanceError("the application changed since this analysis (another change, a restore or a manual "
                               "edit); request a revised analysis before approving")
    record = _save(workspace, record, "proposal_approved", "approved", note=note or None, actor=actor)
    _activity(workspace, "maintenance_proposal_approved", record, actor, note=note or None, activity_log=activity_log)
    return record


def reject_proposal(workspace: Workspace, request_id: str, feedback: str,
                    activity_log: ActivityLog | None = None) -> ChangeRecord:
    record = get(workspace, request_id)
    if record.status not in ("impact_review", "needs_input", "draft"):
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}; it cannot be rejected now")
    if not (feedback or "").strip():
        raise MaintenanceError("say why the proposal is rejected")
    record = _save(workspace, record, "proposal_rejected", "rejected", note=feedback.strip())
    _activity(workspace, "maintenance_proposal_rejected", record, note=feedback, activity_log=activity_log)
    return record


def request_revision(workspace: Workspace, request_id: str, feedback: str) -> ChangeRecord:
    """Feedback on the proposal: kept with the request, which goes back to draft for a revised analysis."""
    record = get(workspace, request_id)
    if record.status != "impact_review":
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}; only a proposal in impact "
                               "review can be revised")
    if not (feedback or "").strip():
        raise MaintenanceError("say what the revised analysis should change")
    return _save(workspace, record, "revision_requested", "draft", note=feedback.strip(),
                 revisions=[*record.revisions, f"Review feedback: {feedback.strip()}"])


def reopen(workspace: Workspace, request_id: str, note: str = "") -> ChangeRecord:
    record = get(workspace, request_id)
    if record.status not in ("rejected", "cancelled", "failed"):
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}; only a rejected, cancelled "
                               "or failed request can be reopened")
    return _save(workspace, record, "reopened", "draft", note=note or None, start=start_point(workspace))


def supersede(workspace: Workspace, old_id: str, new_id: str) -> ChangeRecord:
    """The old request is replaced by a newer one (both stay on record)."""
    old, new = get(workspace, old_id), get(workspace, new_id)
    if old.status in ACTIVE or old.status in TERMINAL:
        raise MaintenanceError(f"request {old_id} is {STATUS_LABELS[old.status]}; it cannot be superseded")
    if old_id == new_id:
        raise MaintenanceError("a request cannot supersede itself")
    _save(workspace, new, "supersedes", note=f"replaces {old_id}", supersedes=old_id)
    return _save(workspace, old, "superseded", "superseded", note=f"replaced by {new_id}", superseded_by=new_id)


def cancel(workspace: Workspace, request_id: str, reason: str, activity_log: ActivityLog | None = None) -> ChangeRecord:
    """Stop the request. Approved versions stay as they are (restore() brings the start baseline back)."""
    record = get(workspace, request_id)
    if record.status in TERMINAL:
        raise MaintenanceError(f"request {request_id} is already {STATUS_LABELS[record.status]}")
    if not (reason or "").strip():
        raise MaintenanceError("say why the request is cancelled")
    open_phases = [a for a in in_progress(workspace)] if record.status in ACTIVE else []
    note = reason.strip() + (f" (still open in their phases: {', '.join(open_phases)})" if open_phases else "")
    manifest = workspace.load_manifest()
    left = [f"{a} v{manifest.artifacts[a].version}" for a in ARTIFACTS if record.status in ACTIVE
            and a in manifest.artifacts and manifest.state_of(a) in (ArtifactState.DRAFT, ArtifactState.IN_REVIEW)]
    record = _save(workspace, record, "cancelled", "cancelled", note=note, refs=left)
    _activity(workspace, "maintenance_cancelled", record, note=note, activity_log=activity_log)
    return record


def in_progress(workspace: Workspace) -> list[str]:
    """Phases with open work that a request must not start over. A FAILED deployment is not listed: it can only be
    run again, which may need the very change the request brings (for example a missing entry point), and every
    request ends with a new P6 deployment, where progress() offers that run (step "failed")."""
    manifest = workspace.load_manifest()
    return [f"{PHASE_CODES[a]} {a}" for a in ARTIFACTS
            if manifest.state_of(a) in (ArtifactState.DRAFT, ArtifactState.IN_REVIEW)
            or (manifest.state_of(a) == ArtifactState.FAILED and a != "deployment")]


# ---------- implementation: progress derived from the manifest ----------

class PhaseStep(BaseModel):
    artifact: str
    phase: str
    state: str
    version: int
    start_version: int | None = None
    planned: bool = False
    step: Literal["done", "unchanged", "run", "choose", "in_progress", "waiting", "failed", "verify"]
    note: str
    action: str | None = None          # what continue_request() does next for this phase


def changed_since_start(workspace: Workspace, record: ChangeRecord) -> dict[str, bool]:
    """Approved again since the start: a new version, or the same version re-approved on newer inputs (tests
    re-submitted after a run against the new code keep their version)."""
    manifest = workspace.load_manifest()
    start = record.start.versions if record.start else {}
    inputs = record.start.inputs if record.start else {}
    return {a: (manifest.artifacts[a].approved_version or 0) > (start.get(a) or 0)
            or (manifest.state_of(a) == ArtifactState.APPROVED and a in inputs
                and dict(manifest.artifacts[a].based_on) != inputs[a])
            for a in ARTIFACTS if a in manifest.artifacts}


def planned_artifacts(record: ChangeRecord) -> set[str]:
    planned = {AGENT_ARTIFACT[t.agent] for t in (record.plan.tasks if record.plan else [])}
    if planned & {"code", "tests"} or record.category == "deployment_configuration":
        planned.add("deployment")
    return planned


def progress(workspace: Workspace, record: ChangeRecord) -> list[PhaseStep]:
    """Every phase in dependency order: done, unchanged, the next step, in progress in its phase, or waiting."""
    manifest = workspace.load_manifest()
    changed = changed_since_start(workspace, record)
    planned = planned_artifacts(record)
    start = record.start.versions if record.start else {}
    steps: list[PhaseStep] = []
    ready = True
    if reproduce_first(workspace, record):            # a bug: the Tester's reproducing test comes before any fix
        for artifact in ARTIFACTS:
            if artifact not in manifest.artifacts:
                continue
            item = manifest.artifacts[artifact]
            base = dict(artifact=artifact, phase=PHASE_CODES[artifact], state=item.state.value, version=item.version,
                        start_version=start.get(artifact), planned=artifact in planned)
            if artifact == "tests" and item.state == ArtifactState.APPROVED:
                steps.append(PhaseStep(**base, step="run", action="run_tests", note=(
                    "first: the Tester writes a test that reproduces the bug (it must fail on the current code); "
                    "approve it in P5, then the fix follows")))
            elif artifact == "tests":
                problem = reproduction_problem(workspace)
                steps.append(PhaseStep(**base, step="in_progress", action=_continue_action(workspace, artifact,
                                                                                            item.state),
                                       note=_in_progress_note(workspace, artifact, item.state)
                                       + " (the reproducing test)" + (f"; WARNING: {problem}" if problem else "")))
            else:
                steps.append(PhaseStep(**base, step="waiting" if artifact in planned else "unchanged",
                                       note="waits for the reproducing test" if artifact in planned
                                       else "not affected; kept as it is"))
        return steps
    for artifact in ARTIFACTS:
        if artifact not in manifest.artifacts:
            continue
        item = manifest.artifacts[artifact]
        state = item.state
        base = dict(artifact=artifact, phase=PHASE_CODES[artifact], state=state.value, version=item.version,
                    start_version=start.get(artifact), planned=artifact in planned)
        if state == ArtifactState.APPROVED and changed.get(artifact):
            step = PhaseStep(**base, step="done", note=f"updated and approved as v{item.approved_version}")
        elif state == ArtifactState.APPROVED and artifact not in planned:
            step = PhaseStep(**base, step="unchanged", note="not affected; kept as it is")
        elif state in (ArtifactState.DRAFT, ArtifactState.IN_REVIEW):
            step = PhaseStep(**base, step="in_progress",
                             note=_in_progress_note(workspace, artifact, state), action=_continue_action(
                                 workspace, artifact, state))
        elif state == ArtifactState.FAILED:
            step = PhaseStep(**base, step="failed", note=f"the last run failed: {item.failure_reason or 'see the log'}"
                             f"; run it again in {PHASE_CODES[artifact]}", action=f"run_{artifact}")
        elif not ready:
            step = PhaseStep(**base, step="waiting", note="waits for the phases before it")
        elif state == ArtifactState.APPROVED:                              # planned, not started
            step = PhaseStep(**base, step="run", note=_run_note(artifact), action=f"run_{artifact}")
        elif artifact in planned or artifact in ("tests", "deployment"):  # STALE, part of the change
            step = PhaseStep(**base, step="run", note=_run_note(artifact, stale=True), action=f"run_{artifact}")
        else:                                                              # STALE, not planned
            step = PhaseStep(**base, step="choose", note=(
                f"its inputs changed; keep v{item.version} unchanged if it is still right (explicit confirmation), "
                f"or update it in {PHASE_CODES[artifact]}"), action=f"run_{artifact}")
        if step.action == "run_deployment":
            step = _gate_deployment(workspace, step)
        if step.step not in ("done", "unchanged"):
            ready = False
        steps.append(step)
    return steps


def _gate_deployment(workspace: Workspace, step: PhaseStep) -> PhaseStep:
    """P6 prepares a release only after a passing run of the approved tests: until then the step asks for that run
    (Continue puts a Run tests now request in P5) instead of offering a preparation that is refused."""
    from finagent.orchestrator.deployment import tested_code_block   # deployment imports this module's neighbours
    from finagent.orchestrator.test_run import latest_run, run_freshness
    block = tested_code_block(workspace)
    if block is None:
        return step
    run = latest_run(workspace)
    if (run is not None and run.source == "approved" and run.status != "passed" and not run_freshness(workspace, run)
            and not workspace.load_manifest().blocking_inputs("deployment")):
        return step.model_copy(update={"step": "in_progress", "action": None, "note": (
            f"the approved tests fail ({run.id}: {run.summary()}): in P5 open each failure, ask the Tester to "
            "diagnose it and send it to the Developer (code fix) or back to the Tester; P6 prepares the release once "
            "the approved tests pass")})                              # running them again would not change this
    return step.model_copy(update={"action": "request_test_run", "note": (
        f"first run the approved tests in P5 (Run tests now): P6 prepares the release only after a passing run of "
        f"the approved tests ({block})")})


def reproduce_first(workspace: Workspace, record: ChangeRecord) -> bool:
    """A bug whose plan starts with the Tester, before its reproducing test was approved (blueprint origin D)."""
    plan = record.plan
    if plan is None or plan.origin != "bug" or not plan.tasks or plan.tasks[0].agent != "tester":
        return False
    return not changed_since_start(workspace, record).get("tests", False)


def reproduction_problem(workspace: Workspace) -> str | None:
    """Why the reproducing tests in review do not do their job, or None: a bug request starts with a test that must
    FAIL on the current code. December 2026 browser run (amounts shown as 1,575.52 instead of 1'575.52): the Tester
    tested Money.format, which was already right, the proposal passed 54 of 54, it was approved like any other test
    and P7 marked P5 done as if the bug had been reproduced. Some bugs cannot be shown by a test, so this is a
    warning the developer confirms, not a refusal."""
    from finagent.orchestrator.test_run import latest_run, run_freshness   # test_run imports the orchestrator
    record = active_request(workspace)
    if record is None or not reproduce_first(workspace, record):
        return None
    if workspace.load_manifest().state_of("tests") != ArtifactState.IN_REVIEW:
        return None
    run = latest_run(workspace)
    if run is None or run.source != "proposal" or run_freshness(workspace, run) or run.failures or not run.cases:
        return None
    if _reproduced_earlier(workspace, record, run):
        return None
    return (f"the reproducing tests of change request {record.id} pass on the current code ({run.id}: "
            f"{run.summary()}), so they do not show the bug: reject them with a comment on where the bug is, or "
            "confirm that no test can show it")


def _reproduced_earlier(workspace: Workspace, record: ChangeRecord, run) -> bool:
    """An earlier run of this request failed in the reproducing test files on older code: the fix loop fixed the
    code before the tests were approved (S3 Treasury run, 2026-12-07: run-011 failed, run-014 passed)."""
    from finagent.orchestrator.test_run import list_runs, load_run   # test_run imports the orchestrator
    files = set(run.staged or [])
    since = record.created_at or record.timestamp
    for run_id in list_runs(workspace):
        earlier = load_run(workspace, run_id)
        if earlier is None or earlier.id == run.id or (since and earlier.started_at < since):
            continue
        if earlier.code_version is None or run.code_version is None or earlier.code_version >= run.code_version:
            continue
        if any(case.nodeid.split("::")[0] in files for case in earlier.failures):
            return True
    return False


def left_open(workspace: Workspace, artifact: str | None) -> str | None:
    """Which cancelled (or failed) request the proposal waiting in this phase came from, as the start of a sentence,
    or None. cancel() leaves the request's open proposals in their phases (restore() discards them). December 2026
    browser run: after cancelling a bug request that was not a bug, the header said "Review and approve tests v6",
    the reproducing tests of that very request, and nothing on the page said where they came from."""
    if artifact is None or active_request(workspace) is not None:
        return None
    manifest = workspace.load_manifest()
    if manifest.state_of(artifact) not in (ArtifactState.DRAFT, ArtifactState.IN_REVIEW):
        return None
    started = [r for r in requests(workspace) if r.start is not None and r.history]
    if not started:
        return None
    record = max(started, key=lambda r: r.history[-1].at)            # the request that ended last
    if record.status not in ("cancelled", "failed"):
        return None
    version = manifest.artifacts[artifact].version
    # exactly the proposals that were open when the request ended (recorded by cancel()): a proposal made later,
    # from the phase page, is not the request's (December 2026: a P3 refinement after a cancelled request was
    # announced as that request's design v4)
    ended = next((h for h in reversed(record.history) if h.status == record.status), None)
    if ended is None or f"{artifact} v{version}" not in ended.refs:
        return None
    return f"{artifact} v{version} was proposed for change request {record.id}, which is {record.status}"


def _run_note(artifact: str, stale: bool = False) -> str:
    return {
        "requirements": "next: the Requirements Analyst updates the requirements for this request (P1 review)",
        "design": "next: the Designer updates the affected classes and diagrams (P2/P3 review)",
        "code": "next: send the affected modules to the Developer and generate the new ones (P4 review)",
        "tests": ("next: the Tester writes tests for the new and changed requirements; then run all tests (P5)"),
        "deployment": "next: prepare the new release, smoke test it in the sandbox and approve it (P6)",
    }[artifact] + (" — it is STALE after the earlier phases changed" if stale else "")


def _test_revision_step(workspace: Workspace, artifact: str, state: ArtifactState) -> str | None:
    """The next step of a single-test revision open in P5 (tests DRAFT), or None. A whole Tester run is refused
    while it is open (test_revision.run_phase_block), so P7 names the revision's own step instead of Continue."""
    if artifact != "tests" or state != ArtifactState.DRAFT:
        return None
    from finagent.orchestrator.test_revision import revision_step
    return revision_step(workspace)


def _in_progress_note(workspace: Workspace, artifact: str, state: ArtifactState) -> str:
    revision = _test_revision_step(workspace, artifact, state)
    if revision:
        return f"a test revision is open in P5: {revision}"
    if artifact == "code" and state == ArtifactState.DRAFT:
        return "modules are being revised and generated in P4; accept each one, then submit the code for review"
    if state == ArtifactState.IN_REVIEW:
        extra = " (run the tests first)" if artifact == "tests" else (
            " (smoke test it first)" if artifact == "deployment" else "")
        return f"waiting for your review in {PHASE_CODES[artifact]}{extra}"
    if artifact in ("requirements", "design", "tests"):   # rejected, or the agent asked questions
        return (f"a draft is open in {PHASE_CODES[artifact]}: Continue here, or Run phase there, runs its agent again "
                "with this request and your review comment or answers")
    return f"a draft is open in {PHASE_CODES[artifact]}"


def _continue_action(workspace: Workspace, artifact: str, state: ArtifactState) -> str | None:
    if _test_revision_step(workspace, artifact, state):
        return None                                  # worked on in P5 (Regenerate test / Submit revised test)
    if artifact == "code" and state == ArtifactState.DRAFT:
        return "continue_code"
    if artifact in ("requirements", "design", "tests") and state == ArtifactState.DRAFT:
        return f"run_{artifact}"                     # rejected in review: run again with the reviewer's comment
    if artifact == "tests" and state == ArtifactState.IN_REVIEW:
        return "request_test_run"
    if artifact == "deployment" and state == ArtifactState.IN_REVIEW:
        return "smoke_test"
    return None


def current_step(steps: list[PhaseStep]) -> PhaseStep | None:
    """The step to work on: the first that can act (not done, unchanged or waiting), else the first open one."""
    open_steps = [s for s in steps if s.step not in ("done", "unchanged")]
    return next((s for s in open_steps if s.step != "waiting"), open_steps[0] if open_steps else None)


def derived_status(workspace: Workspace, record: ChangeRecord) -> str:
    steps = progress(workspace, record)
    current = current_step(steps)
    if current is None:
        has_deployment = any(s.artifact == "deployment" for s in steps)
        deployed = any(s.artifact == "deployment" and s.step == "done" for s in steps)
        return "deployed" if deployed or not has_deployment else "ready_for_deployment"
    return {"requirements": "implementing", "design": "implementing", "code": "implementing",
            "tests": "testing", "deployment": "ready_for_deployment"}[current.artifact]


def automation_running(record: ChangeRecord) -> bool:
    """An AI Automatic run owns this request now (auto_maintenance.py): only that run writes it."""
    return bool(record.automation) and record.automation.get("status") == "running"


def set_mode(workspace: Workspace, request_id: str, mode: str, note: str = "") -> ChangeRecord:
    """Switch a request between AI Automatic and Manual (recorded in its history; nothing else changes)."""
    record = get(workspace, request_id)
    if mode not in MODE_LABELS:
        raise MaintenanceError(f"unknown execution mode {mode}")
    if automation_running(record):
        raise MaintenanceError("AI Automatic is working on this request; wait for it to finish")
    if record.status in TERMINAL:
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}")
    if record.mode == mode:
        return record
    return _save(workspace, record, "mode_changed", note=f"execution mode: {MODE_LABELS[mode]}"
                 + (f" ({note})" if note else ""), mode=mode)


def sync(workspace: Workspace, activity_log: ActivityLog | None = None,
         include_running: bool = False) -> list[ChangeRecord]:
    """Bring the status, progress and release of active requests up to date with the manifest. A request an AI
    Automatic run is working on is left to that run (include_running: the run's own call): two writers of one
    record would let a page refresh overwrite the run's latest progress."""
    recover_interrupted(workspace)
    updated = []
    for record in requests(workspace):
        if record.status not in ACTIVE or (automation_running(record) and not include_running):
            continue
        status = derived_status(workspace, record)
        steps = {s.artifact: s.step for s in progress(workspace, record)}
        update: dict = {}
        if steps != record.progress:
            update["progress"] = steps
        approvals = _new_approvals(workspace, record)
        release = _release_of(workspace, record)
        if release and release != record.release:
            update["release"] = release
        tests = _test_summary(workspace)
        if tests and tests not in record.test_results:
            update["test_results"] = [*record.test_results, tests]
        if status != record.status or approvals:      # a history line: a status change or a phase approval
            refs = [f"baseline-{workspace.load_manifest().baseline}"] if approvals else []
            record = _save(workspace, record, "phase_approved" if status == record.status else "status_derived",
                           status, actor="orchestrator", note="; ".join(approvals) or None, refs=refs, **update)
            updated.append(record)
        elif update:                                   # progress only: a new state line, no history line
            record = _log(workspace).save(record.model_copy(update=update))
            updated.append(record)
    return updated


def _new_approvals(workspace: Workspace, record: ChangeRecord) -> list[str]:
    """Phase approvals since the last history entry that mentions them (one line each, recorded once)."""
    manifest = workspace.load_manifest()
    seen = {n for h in record.history for n in (h.note or "").split("; ")}
    start = record.start.versions if record.start else {}
    lines = []
    for artifact in ARTIFACTS:
        item = manifest.artifacts.get(artifact)
        if item and item.approved_version and changed_since_start(workspace, record).get(artifact):
            line = f"{PHASE_CODES[artifact]} {artifact} v{item.approved_version} approved"
            if line not in seen:
                lines.append(line)
    return lines


def _release_of(workspace: Workspace, record: ChangeRecord) -> dict | None:
    start = record.start.release if record.start else None
    current = next((r for r in _releases(workspace) if r.current), None)
    if current is None or (start is not None and current.version <= start):
        return None
    return {"deployment_version": current.version, "baseline": current.baseline, "commit": current.commit[:12]}


def _test_summary(workspace: Workspace) -> str | None:
    from finagent.orchestrator.test_run import latest_run

    run = latest_run(workspace)
    if run is None:
        return None
    return f"{run.id}: {run.status} ({run.summary()})" if hasattr(run, "summary") else f"{run.id}: {run.status}"


def start_implementation(workspace: Workspace, request_id: str, activity_log: ActivityLog | None = None,
                         actor: str = "developer") -> ChangeRecord:
    record = get(workspace, request_id)
    if record.status != "approved":
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}; approve its proposal first")
    other = active_request(workspace)
    if other is not None:
        raise MaintenanceError(f"request {other.id} ({other.title}) is being implemented; finish, close or cancel it "
                               "first (one change at a time keeps every phase consistent)")
    busy = in_progress(workspace)
    if busy:
        raise MaintenanceError(f"finish or reject the open work first: {', '.join(busy)}")
    edits = [f.path for f in drift_scan(workspace).findings if f.kind in ("manual_edit", "missing_file")]
    if edits:
        raise MaintenanceError(f"files changed outside FinAgent since their approval: {', '.join(edits)}. Resolve the "
                               "drift first (restore them, accept them through P4, or record an exception)")
    if impact_outdated(workspace, record):
        raise MaintenanceError("the application changed since this analysis; request a revised analysis")
    record = _save(workspace, record, "implementation_started", "implementing", start=start_point(workspace),
                   progress={}, actor=actor)
    _activity(workspace, "maintenance_started", record, actor, activity_log=activity_log)
    return record


def brief(workspace: Workspace, record: ChangeRecord, artifact: str) -> str:
    """What the phase's agent is told: the request, the approved plan, its task and the scope rules."""
    plan = record.plan
    task = next((t for t in (plan.tasks if plan else []) if AGENT_ARTIFACT[t.agent] == artifact), None)
    lines = [f"Maintenance request {prompt_label(workspace, record)} ({CATEGORY_LABELS.get(record.category or '', '')}): {record.request}"]
    lines += [f"Clarification: {r}" for r in record.revisions]
    if plan is not None:
        lines.append(f"Approved change plan: {plan.summary}")
        if plan.solution:
            lines.append(f"Solution: {plan.solution}")
        if plan.exclusions:
            lines.append("Out of scope: " + "; ".join(plan.exclusions))
    if task is not None:
        lines.append(f"Your task: {task.instruction}" + (f" (elements: {', '.join(task.refs)})" if task.refs else ""))
    report = impact_of(record)
    if report is not None:
        definite = report.ids("definite") + report.ids("unknown")
        if definite:
            lines.append("Elements this change touches: " + ", ".join(definite[:40]))
    lines.append("Keep every other requirement, element, module and test exactly as it is (same IDs, same "
                 "wording, same behaviour); existing data and features must keep working.")
    return "\n".join(lines)


def _fit(text: str, tail: str = "") -> str:
    """Module feedback within the Developer's limit (MAX_FEEDBACK_CHARS): a long brief (a large request, many
    touched elements) is shortened, never the module's own reason. Before, such a request could not reach P4: every
    Continue failed with "feedback is limited to 4000 characters" (S1 recording, December 2026)."""
    from finagent.orchestrator.module_generation import MAX_FEEDBACK_CHARS
    if len(text) + len(tail) <= MAX_FEEDBACK_CHARS:
        return text + tail
    marker = "\n(brief shortened; the approved requirements and design in your context are complete)"
    return text[:MAX_FEEDBACK_CHARS - len(tail) - len(marker)].rstrip() + marker + tail


def continue_request(workspace: Workspace, orchestrator: Orchestrator, request_id: str, note: str = "") -> str:
    """Do the next step of an approved request that needs no decision: run a phase's agent, send modules back,
    generate the next module, or prepare the release. Approvals, module acceptance, test runs and smoke tests
    stay with the developer."""
    record = get(workspace, request_id)
    if record.status == "approved":
        record = start_implementation(workspace, request_id, orchestrator.activity_log)
    if record.status not in ACTIVE:
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}; approve its proposal first")
    steps = progress(workspace, record)
    current = current_step(steps)
    if current is None:
        sync(workspace, orchestrator.activity_log)
        return "Every phase is done. Close the request after checking the release."
    if current.step == "in_progress" and current.action is None:
        return f"{current.phase} {current.artifact}: {current.note}."
    action = current.action or f"run_{current.artifact}"
    if note.strip():
        record = _save(workspace, record, "developer_note", note=note.strip(), refs=[current.artifact])
    result = _perform(workspace, orchestrator, record, current, action, note.strip())
    sync(workspace, orchestrator.activity_log)
    return result


def reviewer_feedback(workspace: Workspace, artifact: str) -> str | None:
    """The comment of the latest rejection of this artifact's proposal, if its latest decision was a rejection."""
    from finagent.ui.state import last_reject_comment   # the same rule the phase pages use

    return last_reject_comment(workspace, artifact)


def _perform(workspace: Workspace, orchestrator: Orchestrator, record: ChangeRecord, step: PhaseStep,
             action: str, note: str = "") -> str:
    feedback = reviewer_feedback(workspace, step.artifact) if action.startswith("run_") else None
    review = f"\nThe reviewer rejected the previous proposal: {feedback}" if feedback else ""
    if note:
        review += f"\nDeveloper note: {note}"
    text = brief(workspace, record, step.artifact) + review
    refs = [record.id]
    if action == "run_requirements":
        outcome = orchestrator.run_phase("requirements", "Update the requirements for this maintenance request; keep "
                                         "every requirement it does not change.", answers=[text])
        return _phase_note(outcome, "P1")
    if action == "run_design":
        outcome = orchestrator.run_phase("design", "Update the design for this maintenance request; keep every "
                                         "element it does not change.", comment=text)
        return _phase_note(outcome, "P2")
    if action == "run_code":
        return start_code_revision(workspace, orchestrator, record, note=note)
    if action == "continue_code":
        return _continue_code(workspace, orchestrator, record)
    if action == "run_tests":
        return _run_tests_step(workspace, orchestrator, record, review)
    if action == "request_test_run":
        from finagent.orchestrator.test_requests import request_test_run
        request_test_run(workspace, "developer", f"maintenance request {record.id}", orchestrator.activity_log)
        if step.artifact == "deployment":
            return ("The approved tests need a passing run before the release: click Run tests now in P5, then "
                    "Continue here to prepare the release.")
        return "The proposed tests wait for a run: click Run tests now in P5, then approve them there."
    if action == "run_deployment":
        from finagent.orchestrator.deployment import prepare_deployment
        outcome = prepare_deployment(workspace, orchestrator.activity_log)
        if outcome.status == "failed":           # S3 run: "prepared for review (failed)" hid P6's refusal
            raise MaintenanceError(f"P6 could not prepare the release: {outcome.error}"
                                   + (f" ({outcome.kept})" if outcome.kept else ""))
        return (f"Deployment v{outcome.version} prepared for review ({outcome.status}). Smoke test it in P6, then "
                "approve it there; that makes the new release.")
    if action == "smoke_test":
        return "The release is ready for its smoke test: click Smoke test in P6 (it runs in the sandbox)."
    raise MaintenanceError(f"unknown step {action}")


def _phase_note(outcome, phase: str) -> str:
    if outcome.status == "in_review":
        return f"{outcome.artifact} v{outcome.version} proposed; review and approve it in {phase}."
    if outcome.status == "needs_input":
        return f"The agent has questions in {phase}: " + "; ".join(outcome.questions or [])
    return f"The {outcome.artifact} run did not finish: {outcome.error}. Nothing was approved; try again."


# ---------- P4: targeted code revision ----------

def affected_code(workspace: Workspace, record: ChangeRecord) -> dict[str, str]:
    """Approved modules to revise -> why: modules in the impact (definite), modules of classes the design changed
    since the start, and modules importing a removed class. New classes are generated, not revised."""
    from finagent.orchestrator.module_generation import ModuleGenerator, obsolete_modules

    model = workspace.load_design()
    if model is None:
        return {}
    generator = ModuleGenerator(workspace, runner=None)
    plan = generator.plan()
    approved = generator.approved_paths(plan)
    reasons: dict[str, str] = {}
    report = impact_of(record)
    if report is not None:
        for item in report.at("definite", "module"):
            if item.id in approved:
                reasons[item.id] = item.reasons[0] if item.reasons else "in the impact analysis"
    before = _design_at(workspace, record.start.baseline if record.start else None)
    if before is not None:
        by_id = {c.id: c.module_path for c in model.classes}
        for change in compare_designs(before, model).changes:
            path = by_id.get(change.key)
            if change.group == "class" and change.kind == "modified" and path in approved:
                reasons.setdefault(path, f"{change.key} changed in the design")
    removed = set(obsolete_modules(workspace, plan))
    if removed:
        from finagent.orchestrator.module_generation import imported_modules
        for path in approved:
            source = (workspace.root / path).read_text(encoding="utf-8")
            used = imported_modules(source) & removed
            if used:
                reasons.setdefault(path, f"imports {', '.join(sorted(used))}, whose class was removed")
    return dict(sorted(reasons.items()))


def _design_at(workspace: Workspace, baseline: int | None) -> DesignModel | None:
    if not baseline:
        return None
    try:
        text = BaselineStore(workspace).files_at(baseline, ["design/model.json"]).get("design/model.json")
    except BaselineError:
        return None
    return DesignModel.model_validate_json(text) if text else None


def _requirements_at(workspace: Workspace, baseline: int | None) -> RequirementsDocument | None:
    if not baseline:
        return None
    try:
        text = BaselineStore(workspace).files_at(baseline, ["requirements.json"]).get("requirements.json")
    except BaselineError:
        return None
    return RequirementsDocument.model_validate_json(text) if text else None


def start_code_revision(workspace: Workspace, orchestrator: Orchestrator, record: ChangeRecord,
                        paths: list[str] | None = None, note: str = "") -> str:
    """Send the affected approved modules back to the Developer with the brief (no model call yet) and retire
    modules whose class left the design; the P4 module flow then regenerates them and generates new classes."""
    from finagent.orchestrator.module_generation import ModuleGenerator, ModuleGenerationError, obsolete_modules

    manifest = workspace.load_manifest()
    if manifest.blocking_inputs("code"):
        raise MaintenanceError(f"approve {', '.join(manifest.blocking_inputs('code'))} first")
    generator = ModuleGenerator(workspace, orchestrator.runner, orchestrator.activity_log)
    reasons = affected_code(workspace, record)
    chosen = paths if paths is not None else list(reasons)
    text = brief(workspace, record, "code") + (f"\nDeveloper note: {note}" if note else "")
    feedback = {p: _fit(text, f"\nWhy this module: {reasons.get(p, 'chosen by the developer')[:600]}.\nChange this "
                        "module only as far as the request and the approved design need; keep its public interface "
                        "unless the design changed it.") for p in chosen}
    retire = obsolete_modules(workspace, generator.plan())
    if manifest.state_of("code") == ArtifactState.APPROVED:          # a code-only change: a new code version
        manifest.start_draft("code")
        workspace.save_manifest(manifest)
    try:
        if feedback:
            generator.send_back_for_change(feedback, refs=[record.id])
        if retire:
            generator.retire_obsolete(retire, refs=[record.id])
    except ModuleGenerationError as exc:
        raise MaintenanceError(str(exc)) from exc
    if not feedback and not retire and workspace.load_manifest().state_of("code") == ArtifactState.STALE:
        manifest = workspace.load_manifest()
        manifest.start_draft("code")
        workspace.save_manifest(manifest)
    _save(workspace, get(workspace, record.id), "code_revision_started", actor="orchestrator",
          note=f"revise: {', '.join(chosen) or 'none'}" + (f"; retire: {', '.join(retire)}" if retire else ""),
          refs=chosen)
    missing = _missing_modules(workspace)
    return (f"Sent {len(chosen)} module(s) back to the Developer: {', '.join(chosen) or 'none'}"
            + (f"; retiring {', '.join(retire)}" if retire else "")
            + (f"; new modules to generate: {', '.join(missing)}" if missing else "")
            + ". Continue to generate them one at a time, and accept each in P4.")


def _missing_modules(workspace: Workspace) -> list[str]:
    from finagent.orchestrator.module_generation import ModuleGenerator

    generator = ModuleGenerator(workspace, runner=None)
    plan = generator.plan()
    done = generator.done_paths(plan) | set(generator.needs_changes_paths(plan))
    return [t.path for t in plan.tasks if t.path not in done]


def _continue_code(workspace: Workspace, orchestrator: Orchestrator, record: ChangeRecord) -> str:
    from finagent.orchestrator.code_assembly import AssemblyError, check_assembly, submit_code_proposal
    from finagent.orchestrator.module_generation import ModuleGenerator, ModuleGenerationError

    generator = ModuleGenerator(workspace, orchestrator.runner, orchestrator.activity_log)
    plan = generator.plan()
    waiting = generator.pending_paths()
    if waiting:
        return f"{', '.join(waiting)} waits for your review in P4: accept it or request changes."
    try:
        sent_back = generator.needs_changes_paths(plan)
        if sent_back:
            outcome = generator.regenerate_module(sent_back[0])
        else:
            outcome = generator.generate_next()
    except ModuleGenerationError as exc:
        raise MaintenanceError(str(exc)) from exc
    if outcome.status == "complete":
        check = check_assembly(workspace)
        if not check.ready:
            reasons = check.problems + [f"{p}: {why}" for p, why in check.unresolved.items()]
            return "The modules are complete but the proposal cannot be submitted yet: " + "; ".join(reasons)
        try:
            submitted = submit_code_proposal(workspace, orchestrator.activity_log)
        except AssemblyError as exc:
            raise MaintenanceError(str(exc)) from exc
        return f"Code v{submitted.version} submitted for review; review and approve it in P4."
    if outcome.status == "staged":
        return f"{outcome.staged} written by the Developer; review it in P4 and accept it or request changes."
    if outcome.status == "needs_input":
        return "The Developer has questions in P4: " + "; ".join(outcome.questions or [])
    return f"The module run did not finish: {outcome.error}. Nothing was approved; continue to try again."


# ---------- P5: tests for the new and changed requirements ----------

def changed_requirements(workspace: Workspace, record: ChangeRecord) -> dict[str, list[str]]:
    before = _requirements_at(workspace, record.start.baseline if record.start else None)
    after = workspace.load_requirements()
    if after is None:
        return {"added": [], "modified": [], "removed": []}
    comparison = compare_requirements(before, after)
    return {kind: [c.requirement_id for c in comparison.changes if c.kind == kind]
            for kind in ("added", "modified", "removed")}


def _run_tests_step(workspace: Workspace, orchestrator: Orchestrator, record: ChangeRecord, review: str = "") -> str:
    """review: the reviewer's complete feedback and the developer note. Before, only their first lines reached the
    Tester: a sent-back test run arrived as "Test run run-014 ...: 61 passed, 3 failed." without the failures, the
    diagnoses or which approved files fail, and the S1 recording (December 2026) looped round after round."""
    from finagent.orchestrator.test_run import OUTSIDE_PROPOSAL_NOTE

    changed = changed_requirements(workspace, record)
    ids = changed["added"] + changed["modified"]
    extra = review
    keep, keep_all = "Do not rewrite other tests.", "Keep every existing test exactly as it is."
    if OUTSIDE_PROPOSAL_NOTE in review:       # the feedback asks to replace a failing approved file: allow exactly that
        exception = (" Exception: include a corrected complete version of each failing approved test file the feedback "
                     "names, with every other test of that file kept unchanged.")
        keep, keep_all = keep + exception, keep_all + exception
    if reproduce_first(workspace, record):
        task = record.plan.tasks[0]
        reqs = [r for r in [*task.refs, *record.plan.affected] if re.fullmatch(r"REQ-\d{3}", r)]
        outcome = orchestrator.run_phase(
            "tests", f"Bug report (maintenance request {prompt_label(workspace, record)}): {record.request}\n{task.instruction}\nWrite a "
            "test that reproduces this bug: it must FAIL on the current code and pass once the bug is fixed. "
            f"{keep_all}{extra}", requirement_ids=list(dict.fromkeys(reqs)) or None)
        return _phase_note(outcome, "P5") + (" Run the tests: the new test should fail (it shows the bug); approve "
                                             "it, then Continue to the fix.")
    if ids:
        outcome = orchestrator.run_phase("tests", f"Write tests for the new and changed requirements of maintenance "
                                         f"request {prompt_label(workspace, record)}: {', '.join(ids)}. {keep}{extra}",
                                         requirement_ids=ids)
        return _phase_note(outcome, "P5") + " Run all tests in P5 before approving."
    from finagent.orchestrator.test_requests import request_test_run
    request_test_run(workspace, "developer", f"maintenance request {record.id}: re-run the tests on the new code",
                     orchestrator.activity_log)
    return ("No requirement was added or changed, so the existing tests check the change: click Run tests now in P5, "
            "then re-submit and approve them.")


# ---------- keep a stale artifact unchanged (explicit) ----------

def keep_unchanged(workspace: Workspace, orchestrator: Orchestrator, request_id: str, artifact: str,
                   acknowledged: bool) -> None:
    """A STALE design or code that this request does not need to change: approved again unchanged (confirmed)."""
    record = get(workspace, request_id)
    if not acknowledged:
        raise MaintenanceError(f"confirm that you checked the {artifact} against the change before keeping it")
    if artifact not in ("design", "code"):
        raise MaintenanceError("only the design or the code can be kept unchanged")
    step = next((s for s in progress(workspace, record) if s.artifact == artifact), None)
    if step is None or step.step not in ("choose", "run") or step.state != "STALE":
        raise MaintenanceError(f"the {artifact} cannot be kept now")
    if artifact == "code" and _missing_modules(workspace):
        raise MaintenanceError("the design has classes without code; generate them in P4")
    manifest = workspace.load_manifest()
    version = manifest.submit_for_review(artifact).version
    workspace.save_manifest(manifest)
    orchestrator.activity_log.record(event="decision", agent="developer", action="kept_unchanged", artifact=artifact,
                                     version=version, refs=[record.id], status="maintenance",
                                     why=f"checked against maintenance request {record.id}")
    orchestrator.approve(artifact)
    _save(workspace, get(workspace, request_id), "kept_unchanged", note=f"{artifact} v{version} kept unchanged",
          refs=[artifact])
    sync(workspace, orchestrator.activity_log)


# ---------- scope: proposed changes outside the request ----------

def scope_problems(workspace: Workspace, artifact: str) -> tuple[str, list[str]] | None:
    """(request ID, changes outside its impact) for a requirements, design or tests proposal in review during an
    active maintenance request; approving it then needs an explicit confirmation. For tests: approved tests the
    proposal removes (unless every requirement they test is in the request) and requirements left without a test."""
    record = active_request(workspace)
    if record is None or workspace.load_manifest().state_of(artifact) != ArtifactState.IN_REVIEW:
        return None
    report = impact_of(record)
    allowed = set(report.ids("definite") + report.ids("unknown")) if report else set()   # not "potential"
    allowed |= {r for t in (record.plan.tasks if record.plan else []) for r in t.refs}
    allowed |= set(record.plan.affected if record.plan else [])
    staged = workspace.staging_dir
    outside: list[str] = []
    if artifact == "tests":
        from finagent.orchestrator.test_run import removed_tests

        removed = removed_tests(workspace)
        changed = changed_requirements(workspace, record)
        allowed |= set(changed["added"] + changed["modified"] + changed["removed"])
        dropped = [test for test, reqs in removed.tests.items() if not reqs or not set(reqs) <= allowed]
        if dropped:
            outside.append(f"removes {len(dropped)} approved test(s): {', '.join(dropped[:12])}"
                           + (f" and {len(dropped) - 12} more" if len(dropped) > 12 else ""))
        if removed.uncovered:
            outside.append(f"leaves {', '.join(removed.uncovered)} without any test")
    elif artifact == "requirements":
        path = staged / "requirements.json"
        if not path.is_file():
            return None
        proposed = RequirementsDocument.model_validate_json(path.read_text(encoding="utf-8"))
        for change in compare_requirements(workspace.load_requirements(), proposed).changes:
            if change.kind in ("modified", "removed") and change.requirement_id not in allowed:
                outside.append(f"{change.requirement_id} {change.kind}")
    else:
        path = staged / "design" / "model.json"
        if not path.is_file():
            return None
        proposed = DesignModel.model_validate_json(path.read_text(encoding="utf-8"))
        elements = {e.id: e for group in (proposed.use_cases, proposed.classes, proposed.behavior) for e in group}
        for change in compare_designs(workspace.load_design(), proposed).changes:
            if change.kind in ("modified", "removed") and change.group in ("class", "use_case", "behavior"):
                traces = set(getattr(elements.get(change.key), "traces", []) or [])
                if change.key not in allowed and not traces & allowed:
                    outside.append(f"{change.label} ({change.kind})")
    return (record.id, outside) if outside else None


# ---------- verification and close ----------

class Verification(BaseModel):
    ok: bool
    checks: list[tuple[str, bool, str]] = Field(default_factory=list)


def verify(workspace: Workspace, record: ChangeRecord) -> Verification:
    from finagent.orchestrator.test_run import latest_run, run_freshness

    checks = []
    steps = progress(workspace, record)
    open_steps = [f"{s.phase} {s.artifact}" for s in steps if s.step not in ("done", "unchanged")]
    checks.append(("every phase approved", not open_steps, ", ".join(open_steps) or "all phases done"))
    run = latest_run(workspace)
    stale = run_freshness(workspace, run) if run is not None else "no test run"
    checks.append(("tests ran on the final code and passed", run is not None and run.status == "passed" and not stale,
                   f"{run.id}: {run.status}" + (f" ({stale})" if stale else "") if run else "no test run yet"))
    drift = drift_scan(workspace)
    errors = [f for f in drift.findings if f.severity == "error"]
    checks.append(("code matches the approved design", not errors,
                   "; ".join(f.detail for f in errors[:3]) or f"{drift.counts()['warning']} warning(s)"))
    if any(s.artifact == "deployment" for s in steps):
        release = _release_of(workspace, record)
        checks.append(("a new release was approved", release is not None,
                       f"deployment v{release['deployment_version']} (baseline-{release['baseline']})" if release
                       else "approve the new deployment in P6"))
    return Verification(ok=all(ok for _, ok, _ in checks), checks=checks)


def close(workspace: Workspace, request_id: str, note: str = "", activity_log: ActivityLog | None = None) -> ChangeRecord:
    sync(workspace, activity_log)
    record = get(workspace, request_id)
    if record.status not in ("deployed", "ready_for_deployment"):
        raise MaintenanceError(f"request {request_id} is {STATUS_LABELS[record.status]}; it closes after deployment")
    result = verify(workspace, record)
    if not result.ok:
        raise MaintenanceError("not verified yet: " + "; ".join(f"{name}: {detail}" for name, ok, detail
                                                                in result.checks if not ok))
    record = _save(workspace, record, "closed", "closed", note=note or "verified: " + "; ".join(
        f"{name} ({detail})" for name, _, detail in result.checks), release=_release_of(workspace, record) or record.release)
    _activity(workspace, "maintenance_closed", record, note=note or None, activity_log=activity_log)
    return record


# ---------- restore the start (after a cancelled or failed request) ----------

TRACKED = ("requirements.json", "requirements.md", "design/", "src/", "tests/", "deploy/")


ARTIFACT_PATHS = {"requirements": ("requirements.json", "requirements.md"), "design": ("design/",),
                  "code": ("src/",), "tests": ("tests/",), "deployment": ("deploy/",)}


def restorable(workspace: Workspace, record: ChangeRecord) -> list[str]:
    """Artifacts that differ from the request's start (what restore() would bring back). An approved artifact whose
    version moved on but whose files are the start's is not listed: restore() brings the start back as NEW version
    numbers, and comparing numbers only kept offering Restore start version after it was done (December 2026 browser
    run: a second click made one more identical baseline)."""
    if record.start is None or not record.start.baseline:
        return []
    manifest = workspace.load_manifest()
    start = record.start.versions
    changed = [a for a in ARTIFACTS if a in manifest.artifacts and start.get(a) is not None and (
        manifest.artifacts[a].approved_version != start[a] or manifest.state_of(a) != ArtifactState.APPROVED)]
    moved = [a for a in changed if manifest.state_of(a) == ArtifactState.APPROVED]
    if not moved:
        return changed
    try:
        old = Manifest.model_validate_json(
            BaselineStore(workspace).files_at(record.start.baseline, ["manifest.json"])["manifest.json"])
    except (BaselineError, KeyError, ValueError):
        return changed

    def files(m: Manifest, artifact: str) -> dict[str, str]:
        return {p: f.sha256 for p, f in m.files.items() if p.startswith(ARTIFACT_PATHS[artifact])}
    return [a for a in changed if a not in moved or files(manifest, a) != files(old, a)]


def restore(workspace: Workspace, orchestrator: Orchestrator, request_id: str, confirmed: bool = False) -> int:
    """Bring back the approved files of the request's start baseline as new approved versions (a new baseline, so
    the versions made by the request stay in history). Only for a cancelled or failed request."""
    record = get(workspace, request_id)
    if record.status not in ("cancelled", "failed"):
        raise MaintenanceError("only a cancelled or failed request can be restored to its start")
    if not confirmed:
        raise MaintenanceError("confirm the restore: the start versions come back as new approved versions")
    artifacts = restorable(workspace, record)
    if not artifacts:
        raise MaintenanceError("nothing differs from the start")
    number = restore_baseline(workspace, orchestrator, record.start.baseline, confirmed,
                              f"after maintenance request {record.id}", allow_current=True)
    _save(workspace, record, "restored", note=f"restored {', '.join(artifacts)} from baseline-{record.start.baseline} "
                                              f"as baseline-{number}", refs=[f"baseline-{number}"])
    return number


def baseline_differences(workspace: Workspace, number: int) -> list[str]:
    """Artifacts whose approved version or state differs from baseline-N."""
    store = BaselineStore(workspace)
    try:
        old = Manifest.model_validate_json(store.files_at(number, ["manifest.json"])["manifest.json"])
    except (BaselineError, KeyError) as exc:
        raise MaintenanceError(f"baseline-{number} is not available") from exc
    manifest = workspace.load_manifest()
    return [a for a in ARTIFACTS if a in manifest.artifacts and a in old.artifacts and (
        manifest.artifacts[a].approved_version != old.artifacts[a].approved_version
        or manifest.state_of(a) != ArtifactState.APPROVED)]


def restore_baseline(workspace: Workspace, orchestrator: Orchestrator, number: int, confirmed: bool = False,
                     reason: str = "", allow_current: bool = False) -> int:
    """Rollback (blueprint 08): restore baseline-N's approved files into a NEW baseline; nothing is deleted.
    allow_current (restore() of a request): N may be the current baseline when the request approved nothing yet and
    only its proposals differ; refusing it left "Restore start version" failing with "choose an earlier baseline"
    after a cancelled bug request (December 2026 browser run)."""
    if not confirmed:
        raise MaintenanceError(f"confirm the restore of baseline-{number}: its files come back as new approved "
                               "versions")
    if orchestrator.baselines is None:
        raise MaintenanceError("restoring needs git baselines")
    if active_request(workspace) is not None:
        raise MaintenanceError("a maintenance request is being implemented; finish or cancel it first")
    current = workspace.load_manifest().baseline
    if not (1 <= number < current or (allow_current and number == current >= 1)):
        raise MaintenanceError(f"choose an earlier baseline than the current baseline-{current}")
    artifacts = baseline_differences(workspace, number)
    if not artifacts:
        raise MaintenanceError(f"nothing differs from baseline-{number}")
    store = orchestrator.baselines
    old_files = {p for p in store.names_at(number, ["requirements.json", "requirements.md", "design", "src", "tests",
                                                    "deploy"]) if p.startswith(TRACKED)}
    contents = store.files_at(number, sorted(old_files))
    old_manifest = Manifest.model_validate_json(store.files_at(number, ["manifest.json"])["manifest.json"])
    manifest = workspace.load_manifest()
    workspace.discard_staged(workspace.staged_files())
    current = {p for p in manifest.files if p.startswith(TRACKED)}
    for path in sorted(current - old_files):                  # added by the request: removed (kept in git history)
        (workspace.root / path).unlink(missing_ok=True)
        manifest.files.pop(path, None)
    for path, text in contents.items():
        atomic_write_text(workspace.root / path, text)
        old = old_manifest.files.get(path)
        manifest.record_file(path, file_sha256(workspace.root / path), old.origin if old else "generated")
    for artifact in ARTIFACTS:                                # every restored artifact: a new approved version
        if artifact not in manifest.artifacts or artifact not in old_manifest.artifacts:
            continue
        item = manifest.artifacts[artifact]
        if artifact in artifacts:
            version = item.version + 1
            manifest.artifacts[artifact] = item.model_copy(update={"state": ArtifactState.APPROVED,
                                                                   "version": version, "approved_version": version,
                                                                   "failure_reason": None})
    for artifact in ARTIFACTS:                                # inputs: the restored versions
        if artifact in manifest.artifacts:
            manifest.artifacts[artifact] = manifest.artifacts[artifact].model_copy(
                update={"based_on": manifest._approved_inputs(artifact)})
    workspace.save_manifest(manifest)
    if (workspace.root / "deploy/run.sh").is_file():
        (workspace.root / "deploy/run.sh").chmod(0o755)
    baseline = store.commit_baseline(f"restore baseline-{number}{' ' + reason if reason else ''} "
                                     f"({', '.join(artifacts)})")
    orchestrator.activity_log.record(event="decision", agent="developer", action="baseline_restored",
                                     refs=[f"baseline-{number}"], baseline=baseline.number,
                                     observation=", ".join(artifacts), why=reason or None)
    return baseline.number


# ---------- drift remediation (A: code to design, B: design to code, C: exception) ----------

def add_drift_exception(workspace: Workspace, fingerprints: list[str], reason: str,
                        activity_log: ActivityLog | None = None, request_id: str | None = None) -> int:
    """C: a documented exception; the finding stays listed (as accepted), with its reason."""
    if not (reason or "").strip():
        raise MaintenanceError("say why this difference is accepted")
    report = drift_scan(workspace)
    found = {f.fingerprint: f for f in report.findings}
    unknown = [f for f in fingerprints if f not in found]
    if unknown or not fingerprints:
        raise MaintenanceError("choose current drift findings")
    exceptions = load_drift_exceptions(workspace)
    for fingerprint in fingerprints:
        finding = found[fingerprint]
        exceptions.append(DriftException(fingerprint=fingerprint, element=finding.element, kind=finding.kind,
                                         reason=reason.strip(), accepted_at=_now(), request_id=request_id))
    atomic_write_text(workspace.root / EXCEPTIONS_FILE,
                      json.dumps([e.model_dump() for e in exceptions], indent=2) + "\n")
    (activity_log or ActivityLog(workspace.events_path)).record(
        event="decision", agent="developer", action="drift_exception", refs=[found[f].element for f in fingerprints],
        why=reason.strip()[:300])
    return len(fingerprints)


def _element_ref(element: str) -> str:
    """The reference a ChangeTask accepts for a drift element: a method or attribute ref as written, otherwise its
    class (a constant such as Client.DEFAULT_TERMS_DAYS is no valid ref and made the B request fail; S2 recording)."""
    if REF_RE.match(element) and (element.startswith("CLS-") or "." in element):
        return element
    owner = re.match(r"^([A-Z][A-Za-z0-9]*)\.", element)
    return f"CLS-{owner.group(1)}" if owner else ""


def remediation_request(workspace: Workspace, fingerprints: list[str], option: Literal["A", "B"],
                        note: str = "", activity_log: ActivityLog | None = None) -> ChangeRecord:
    """A or B as a maintenance request with a ready proposal (no model call), reviewed like any other request.

    A (code follows the design): the Developer revises the drifting modules; hand-edited files are restored
    from the approved baseline when the request is implemented. B (design follows the code): the Designer
    updates the design from the code; hand edits are accepted through the P4 review."""
    report = drift_scan(workspace)
    found = {f.fingerprint: f for f in report.findings}
    chosen = [found[f] for f in fingerprints if f in found]
    if not chosen:
        raise MaintenanceError("choose current drift findings")
    edited = sorted({f.path for f in chosen if f.kind in ("manual_edit", "missing_file") and f.path})
    if option == "B" and edited:
        # B describes the approved code. A hand edit is approved code only after the P4 review, and that review
        # changes the approved state, so a B request made before it could never start (S2 recording, December
        # 2026: "the application changed since this analysis"). The order that works, before any request exists:
        raise MaintenanceError(f"{', '.join(edited)} changed outside FinAgent. B describes approved code: first "
                               "propose the edit for P4 review (Files edited outside FinAgent) and approve it in P4, "
                               "then choose B for the differences that remain")
    paths = sorted({f.path for f in chosen if f.path and f.path.startswith("src/")})
    elements = sorted({ref for f in chosen if (ref := _element_ref(f.element))})
    details = "\n".join(f"- {f.detail}" + (f" (design: {f.design}; code: {f.code})" if f.design or f.code else "")
                        for f in chosen)
    # The text is written here, not by the developer: it must fit the request limit (before, a long design or code
    # signature made "the request is longer than 4000 characters; shorten it", which nobody could do; S2 recording).
    room = MAX_REQUEST_CHARS - 400 - len(note.strip()[:600])
    if len(details) > room:
        details = details[:room].rstrip() + "\n(more details in P7 Design / code drift)"
    note = note.strip()[:600]
    if option == "A":
        text = f"Make the code match the approved design (drift remediation A).\n{details}"
        tasks = [ChangeTask(agent="developer", instruction="Change the listed modules so they match the approved "
                            "design exactly (names, parameters, types, attributes).", refs=paths or elements),
                 ChangeTask(agent="tester", instruction="Run the existing tests against the corrected code.")]
        origin, category = "code", "technical_debt"
    else:
        text = f"Make the design match the code (drift remediation B).\n{details}"
        tasks = [ChangeTask(agent="designer", instruction="Update the design so it describes the code as written: "
                            "the listed classes, methods, signatures and attributes. Change nothing else.",
                            refs=elements or paths)]
        origin, category = "design", "design_correction"
    if note.strip():
        text += f"\nNote: {note.strip()}"
    record = create_request(workspace, text, title=f"Drift remediation {option}: {len(chosen)} finding(s)",
                            category=category, priority="medium", activity_log=activity_log)
    plan = ChangePlan(origin=origin, summary=text.splitlines()[0], affected=[r for r in paths + elements][:30],
                      tasks=tasks, risks=["Hand-edited files are replaced by the approved version" if option == "A"
                                          else "The design changes; the code stays as it is"],
                      solution=("Revise the modules" if option == "A" else "Update the design from the code"))
    return _record_plan(workspace, record, plan, None, activity_log)


def resolve_drift_in_request(workspace: Workspace, fingerprints: list[str], note: str = "",
                             activity_log: ActivityLog | None = None) -> str:
    """A (code follows the design) inside the request being implemented. Drift that request left behind blocks its
    closing, and a separate remediation request cannot start while it is open (one change at a time), so the
    drifting modules go back to the Developer as part of the same request: P4 module review, then the tests and
    the release again, as for any code change. No model call here."""
    from finagent.orchestrator.module_generation import ModuleGenerationError, ModuleGenerator

    record = active_request(workspace)
    if record is None:
        raise MaintenanceError("no request is being implemented; A creates its own request")
    report = drift_scan(workspace)
    found = {f.fingerprint: f for f in report.findings}
    chosen = [found[f] for f in fingerprints if f in found]
    if not chosen:
        raise MaintenanceError("choose current drift findings")
    edited = sorted({f.path or f.element for f in chosen if f.kind in ("manual_edit", "missing_file")})
    if edited:
        raise MaintenanceError(f"changed outside FinAgent: {', '.join(edited)}; restore the approved version or "
                               "propose the edit for P4 review first")
    busy = in_progress(workspace)
    if busy:
        raise MaintenanceError(f"finish the open work of this request first: {', '.join(busy)}")
    generator = ModuleGenerator(workspace, runner=None, activity_log=activity_log)
    plan = generator.plan()
    targets = sorted({f.path for f in chosen if f.path}, key=lambda p: plan.paths.index(p) if p in plan.paths else 0)
    outside = [f.element for f in chosen if not f.path or f.path not in plan.paths]
    if outside:
        raise MaintenanceError(f"A works on the modules of the approved design; not a module: {', '.join(outside)}")
    details = "\n".join(f"- {f.detail}" + (f" (design: {f.design}; code: {f.code})" if f.design or f.code else "")
                        for f in chosen)
    text = _fit(f"Make this module match the approved design exactly (names, parameters, types, attributes): drift "
                f"remediation A inside maintenance request {prompt_label(workspace, record)}.\n{details}",
                f"\nNote: {note.strip()[:600]}" if note.strip() else "")
    approved = set(generator.approved_paths(plan))
    manifest = workspace.load_manifest()
    manifest.start_draft("code")                     # a new code version; missing modules are generated in P4
    workspace.save_manifest(manifest)
    try:
        feedback = {p: text for p in targets if p in approved}
        if feedback:
            generator.send_back_for_change(feedback, refs=[record.id])
    except ModuleGenerationError as exc:
        raise MaintenanceError(str(exc)) from exc
    task = ChangeTask(agent="developer", instruction="Drift remediation A: make the listed modules match the "
                      "approved design.", refs=targets)
    updated = None
    if record.plan is not None:                       # the plan keeps its agent order (developer before tester)
        tasks = list(record.plan.tasks)
        at = next((i for i, t in enumerate(tasks) if t.agent == "tester"), len(tasks))
        updated = ChangePlan.model_validate({**record.plan.model_dump(),
                                             "tasks": [t.model_dump() for t in [*tasks[:at], task, *tasks[at:]]]})
    _save(workspace, record, "drift_remediation_started", actor="developer", refs=targets,
          note=f"A inside the request: {', '.join(targets)}" + (f" ({note.strip()})" if note.strip() else ""),
          **({"plan": updated} if updated else {}))
    sync(workspace, activity_log)
    return (f"Sent {', '.join(targets)} back to the Developer inside request {record.id} (the code follows the "
            "approved design). Continue in the request card: P4 review, then the tests and the release again.")


def restore_approved_file(workspace: Workspace, path: str, activity_log: ActivityLog | None = None) -> str:
    """A for a hand-edited file: put back the approved version (the edited copy is kept in maintenance/edits/)."""
    manifest = workspace.load_manifest()
    record = manifest.files.get(path)
    if record is None:
        raise MaintenanceError(f"{path} is not an approved file")
    text = BaselineStore(workspace).files_at(record.baseline, [path]).get(path)
    if text is None:
        raise MaintenanceError(f"{path} is not in baseline-{record.baseline}")
    target = workspace.root / path
    kept = None
    if target.is_file():
        kept = f"maintenance/edits/{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}/{path}"
        atomic_write_text(workspace.root / kept, target.read_text(encoding="utf-8"))
    atomic_write_text(target, text)
    (activity_log or ActivityLog(workspace.events_path)).record(
        event="decision", agent="developer", action="manual_edit_reverted", refs=[path, *([kept] if kept else [])],
        observation=f"restored from baseline-{record.baseline}")
    return kept or ""


def accept_manual_edits(workspace: Workspace, orchestrator: Orchestrator, paths: list[str], reason: str = "") -> int:
    """B for hand-edited files: they become a code proposal (code IN_REVIEW) that P4 reviews and approves. The edit
    is logged in changes.jsonl with its reason (blueprint: manual edits detected by hash, logged with a reason)."""
    if not (reason or "").strip():
        raise MaintenanceError("say why the hand edit should be kept")
    manifest = workspace.load_manifest()
    if manifest.state_of("code") != ArtifactState.APPROVED:
        raise MaintenanceError("the code is being changed in P4 already; finish that first")
    edited = {f.path for f in drift_scan(workspace).findings if f.kind == "manual_edit"}
    if not paths or any(p not in edited or not p.startswith("src/") for p in paths):
        raise MaintenanceError("choose hand-edited files under src/")
    for path in paths:
        workspace.stage(path, (workspace.root / path).read_text(encoding="utf-8"))
        store = BaselineStore(workspace)
        approved = store.files_at(manifest.files[path].baseline, [path]).get(path)
        if approved is not None:                     # the workspace keeps the approved file until P4 approves
            atomic_write_text(workspace.root / path, approved)
    manifest.start_draft("code")
    version = manifest.submit_for_review("code").version
    workspace.save_manifest(manifest)
    orchestrator.activity_log.record(event="decision", agent="developer", action="manual_edits_submitted",
                                     artifact="code", version=version, refs=list(paths),
                                     why=reason.strip()[:300])
    now = _now()
    _log(workspace).save(ChangeRecord(
        request=f"Hand edit of {', '.join(paths)} kept: {reason.strip()}", status="planned", kind="change",
        title=f"Manual edit: {', '.join(paths)}", category="technical_debt", created_at=now,
        note=f"proposed as code v{version} for the P4 review",
        history=[HistoryEntry(at=now, action="manual_edit_detected", status="planned", refs=list(paths),
                              note="file hash differs from the approved version"),
                 HistoryEntry(at=now, action="manual_edit_submitted", status="planned", refs=list(paths),
                              note=reason.strip())]))
    return version


# ---------- history ----------

class VersionRow(BaseModel):
    baseline: int
    message: str
    date: str | None = None
    release: int | None = None
    requests: list[str] = Field(default_factory=list)


def version_history(workspace: Workspace) -> list[VersionRow]:
    """Every baseline, newest first, with the release it made and the maintenance requests it belongs to."""
    store = BaselineStore(workspace)
    try:
        history = store.history()
    except BaselineError:
        return []
    releases = {r.baseline: r.version for r in _releases(workspace)}
    by_baseline: dict[int, list[str]] = {}
    for record in requests(workspace):
        for entry in record.history:
            for ref in entry.refs:
                if ref.startswith("baseline-") and ref[9:].isdigit():
                    by_baseline.setdefault(int(ref[9:]), []).append(record.id)
    rows = []
    for baseline in reversed(history):
        try:
            date = store.commit_date(baseline.number) if hasattr(store, "commit_date") else None
        except BaselineError:
            date = None
        rows.append(VersionRow(baseline=baseline.number, message=baseline.message, date=date,
                               release=releases.get(baseline.number),
                               requests=sorted(set(by_baseline.get(baseline.number, [])))))
    return rows


def release_requests(workspace: Workspace) -> dict[int, list[ChangeRecord]]:
    """Deployment version -> the maintenance requests it shipped."""
    found: dict[int, list[ChangeRecord]] = {}
    for record in requests(workspace):
        if record.release and record.release.get("deployment_version"):
            found.setdefault(int(record.release["deployment_version"]), []).append(record)
    return found


def request_changes(workspace: Workspace, record: ChangeRecord):
    """Before/after of a request: its start baseline against the current baseline."""
    if record.start is None or not record.start.baseline:
        return None
    current = workspace.load_manifest().baseline
    if current <= record.start.baseline:
        return None
    return compare_releases(workspace, record.start.baseline, current)


# ---------- chat ----------

CHAT_TOPICS: list[tuple[str, re.Pattern]] = [
    ("pending", re.compile(r"\b(pending|open|active|outstanding)\b.*\b(requests?|changes?)\b|\b(my|the|all) "
                           r"(maintenance|change) requests\b|\bmaintenance requests?\b", re.I)),
    ("releases", re.compile(r"\bchanged between\b|\b(compare|comparison|difference|differences|diff)\b.*\breleases?\b"
                            r"|\bbetween (the )?(two |last )?releases\b", re.I)),
    ("drift", re.compile(r"\bdrift\b|\b(code|implementation)\b.*\b(match|matches|matching|consistent|agrees?)\b.*"
                         r"\bdesign\b|\bdesign\b.*\b(match|matches|matching)\b.*\bcode\b", re.I)),
    ("affected", re.compile(r"\b(what|which)\b.*\b(requirements?|classes|modules|tests|elements|files)\b.*"
                            r"\b(affected|impacted|touched|change)\b", re.I)),
    ("impact", re.compile(r"\bimpact\b", re.I)),
    ("continue", re.compile(r"\b(continue|resume|proceed|carry on|keep going|next step)\b.*\b(implement\w*|change|"
                            r"request|maintenance|work)\b", re.I)),
]
MODIFICATION = re.compile(r"^\s*(?:please\s+|can you\s+|could you\s+|i want to\s+|i'd like to\s+|we need to\s+|"
                          r"let's\s+)?(add|fix|change|modify|remove|delete|update|rename|improve|support|allow|"
                          r"introduce|make|refactor|upgrade|replace|correct|implement)\b", re.I)


def chat_topic(message: str, current_phase: str | None, maintainable: bool) -> str | None:
    """The maintenance topic of a chat message, or None (other handlers decide). New requests come from the P7 chat,
    or from any chat once the application is built and the message asks for a modification."""
    for topic, pattern in CHAT_TOPICS:
        if pattern.search(message):
            return topic
    if MODIFICATION.search(message) and (current_phase == "maintenance" or (maintainable and current_phase is None)):
        return "request"
    return None


def maintainable(workspace: Workspace) -> bool:
    """The application exists: code has been approved at least once."""
    record = workspace.load_manifest().artifacts.get("code")
    return record is not None and record.approved_version is not None


def _latest(workspace: Workspace, statuses: tuple[str, ...] = OPEN) -> ChangeRecord | None:
    return next((r for r in requests(workspace) if r.status in statuses), None)


def impact_text(record: ChangeRecord, kinds: tuple[str, ...] | None = None) -> str:
    report = impact_of(record)
    if report is None:
        return "not analysed yet"
    lines = []
    for level in ("definite", "potential", "unknown"):
        items = [i for i in report.at(level) if kinds is None or i.kind in kinds]
        if items:
            shown = ", ".join(i.id for i in items[:15]) + (f" and {len(items) - 15} more" if len(items) > 15 else "")
            lines.append(f"- {level}: {shown}")
    unaffected = [i for i in report.at("unaffected") if kinds is None or i.kind in kinds]
    lines.append(f"- unaffected: {len(unaffected)}")
    return "\n".join(lines)


def _proposal_text(record: ChangeRecord) -> str:
    plan = record.plan
    if plan is None:
        return f"Request {record.id} is {STATUS_LABELS[record.status]}."
    steps = ", ".join(f"{PHASE_CODES[AGENT_ARTIFACT[t.agent]]} {t.agent.replace('_', ' ')}" for t in plan.tasks)
    return (f"Request {record.id} ({CATEGORY_LABELS.get(record.category or '', '')}): {plan.summary}\n"
            f"Plan: {steps}. Risks: {'; '.join(plan.risks) or 'none named'}.\nImpact:\n{impact_text(record)}\n"
            "Review it in P7 Maintenance: approve, reject, or ask for a revised analysis. Approving the plan does not "
            "approve any phase.")


def maintenance_chat(workspace: Workspace, orchestrator: Orchestrator, message: str, topic: str) -> str:
    """Answer a maintenance chat message from the real records; model calls only for a new request's analysis
    and for continuing an approved request."""
    if topic == "pending":
        found = pending(workspace)
        if not found:
            return "There are no pending maintenance requests. Describe a change in the P7 chat to start one."
        return "Pending maintenance requests:\n" + "\n".join(
            f"- {r.id} [{STATUS_LABELS[r.status]}] {r.title} ({CATEGORY_LABELS.get(r.category or '', '')}, "
            f"{r.priority})" for r in found)
    if topic == "drift":
        report = drift_scan(workspace)
        if report.clean:
            notes = report.counts()["info"]
            return (f"The code matches the approved design ({report.scanned_modules} modules checked"
                    + (f"; {notes} minor note(s), such as helper attributes the design does not list" if notes else "")
                    + (f"; {len(report.accepted)} accepted exception(s)" if report.accepted else "") + ").")
        counts = report.counts()
        lines = [f"- [{f.severity}] {f.detail}" for f in report.findings[:12]]
        return (f"Design/code drift: {counts['error']} error(s), {counts['warning']} warning(s), {counts['info']} "
                "note(s).\n" + "\n".join(lines) + "\nResolve it in P7 Maintenance → Drift: A (code follows the "
                "design), B (design follows the code) or C (a documented exception).")
    if topic == "releases":
        found = _releases(workspace)
        if len(found) < 2:
            return ("There is only one release so far; nothing to compare yet." if found
                    else "There is no approved release yet (P6).")
        new, old = found[0], found[1]
        comparison = compare_releases(workspace, old.baseline, new.baseline)
        shipped = release_requests(workspace).get(new.version, [])
        return (f"Release v{new.version} (baseline-{new.baseline}) against v{old.version} (baseline-{old.baseline}):\n"
                + comparison_text(comparison)
                + (f"\nMaintenance requests in v{new.version}: " + ", ".join(f"{r.id} {r.title}" for r in shipped)
                   if shipped else ""))
    if topic in ("impact", "affected"):
        record = _latest(workspace)
        if record is None:
            return "There is no open maintenance request. Describe the change first (in the P7 chat)."
        if record.status in ("draft", "needs_input") and topic == "impact":
            record = analyze(workspace, orchestrator, record.id)
            return _proposal_text(record) if record.status == "impact_review" else (
                f"The Change Coordinator needs more detail: {record.note}" if record.status == "needs_input"
                else f"The analysis did not finish: {record.history[-1].note}")
        kinds = ("requirement",) if re.search(r"requirement", message, re.I) else None
        what = "requirements" if kinds else "elements"
        return f"Request {record.id} ({record.title}), affected {what}:\n{impact_text(record, kinds)}"
    if topic == "continue":
        record = _latest(workspace, ("approved", *ACTIVE))
        if record is None:
            waiting = _latest(workspace, ("impact_review",))
            return ("No approved request to continue." + (f" Request {waiting.id} waits for your review of its "
                                                           "proposal in P7." if waiting else ""))
        return f"Request {record.id}: " + continue_request(workspace, orchestrator, record.id)
    record = create_request(workspace, message, activity_log=orchestrator.activity_log)
    record = analyze(workspace, orchestrator, record.id)
    if record.status == "impact_review":
        return _proposal_text(record)
    if record.status == "needs_input":
        return f"I recorded request {record.id}. The Change Coordinator needs more detail first: {record.note}"
    return (f"I recorded request {record.id}, but the analysis did not finish ({record.history[-1].note}). "
            "Run the analysis again in P7.")


def comparison_text(comparison) -> str:
    lines = []
    for name, groups in (("Requirements", comparison.requirements), ("Design", comparison.design)):
        parts = [f"{kind} {len(items)} ({', '.join(items[:6])}{' …' if len(items) > 6 else ''})"
                 for kind, items in groups.items() if items]
        lines.append(f"- {name}: {'; '.join(parts) or 'unchanged'}")
    for name, files in comparison.files.items():
        parts = [f"{f.status} {f.path}" for f in files]
        lines.append(f"- {name.capitalize()} files: {', '.join(parts[:10]) or 'unchanged'}"
                     + (" …" if len(parts) > 10 else ""))
    versions = [f"{a} v{b}→v{c}" for a, (b, c) in comparison.versions.items() if b != c and c is not None]
    if versions:
        lines.append("- Versions: " + ", ".join(versions))
    return "\n".join(lines)
