"""Interface helpers for the Streamlit app (blueprint section 11).

Plain functions over the workspace files. The app keeps no state of its own
beyond the selected workspace and phase, so every view (including pending
questions and the chat) is recomputed from disk on each rerun.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel

from finagent.artifacts.manifest import ARTIFACT_ORDER, ArtifactState, Manifest
from finagent.artifacts.baseline import BaselineError, BaselineStore
from finagent.artifacts.workspace import WORKSPACE_FILE, Workspace, atomic_write_text
from finagent.llm.config import PROJECT_ROOT
from finagent.llm.events import EventLog, UsageSummary
from finagent.orchestrator.activity import ActivityEvent, ActivityLog
from finagent.orchestrator.changes import ChangeLog
from finagent.orchestrator.orchestrator import STAGED_PREFIXES, SUBMISSION_EVENTS

WORKSPACE_SLUG = re.compile(r"^[a-z0-9][a-z0-9_]{1,40}$")
# Open change requests: the P5 correction / plan_change statuses and the P7 maintenance lifecycle before closing
OPEN_CHANGE_STATES = {"planned", "approved", "needs_input", "draft", "analyzing", "impact_review", "implementing",
                      "testing", "ready_for_deployment", "deployed"}
# Prefix of the developer's chat line for a rejection; the full comment follows it (see last_reject_comment)
REJECTED_PREFIX = "Rejected: "

# (code, title, artifact) for the blueprint phases P1-P7
PHASES_UI: list[tuple[str, str, str | None]] = [
    ("P1", "Requirements", "requirements"),
    ("P2", "Design & Refinement", "design"),       # P2 and P3 share one page (navigation.NAV_CODES)
    ("P3", "Design refinement", "design"),
    ("P4", "Code", "code"),
    ("P5", "Testing", "tests"),
    ("P6", "Deployment", "deployment"),
    ("P7", "Maintenance", None),
]
STATE_COLORS = {
    "APPROVED": "green", "IN_REVIEW": "blue", "DRAFT": "orange",
    "STALE": "violet", "FAILED": "red", "MISSING": "gray",
}
ARTIFACT_DIRS = {"code": ("src",), "tests": ("tests",), "deployment": ("deploy",)}
AGENT_LABELS = {
    "developer": "You",
    "orchestrator": "FinAgent",
    "router": "Router",
    "requirements_analyst": "Requirements Analyst",
    "designer": "Designer",
    "tester": "Tester",
    "change_coordinator": "Change Coordinator",
}


# ---------- workspaces ----------

class WorkspaceEntry(BaseModel):
    slug: str
    project: str
    path: Path
    problem: str | None = None          # a file Studio needs cannot be read (see workspace_problem)


def workspaces_root() -> Path:
    """Where workspaces live: FINAGENT_WORKSPACES_DIR, or <project>/workspaces (git-ignored)."""
    configured = os.environ.get("FINAGENT_WORKSPACES_DIR", "").strip()
    return Path(configured) if configured else PROJECT_ROOT / "workspaces"


# Optional file in the workspaces root that names the workspaces the selector shows, in order:
#   {"visible": ["personal_expense_tracker", "global_ar_manager"]}
# Every other workspace stays on disk untouched (baselines, versions, test data) and is only hidden from the
# selector. Deleting the file, or setting FINAGENT_SHOW_ALL_WORKSPACES=1, shows them all again.
VISIBLE_WORKSPACES_FILE = "studio_workspaces.json"
SHOW_ALL_ENV = "FINAGENT_SHOW_ALL_WORKSPACES"


def visible_slugs(root: Path) -> list[str] | None:
    """The slugs the visibility file names, or None when every workspace is shown (no file, a damaged file, or
    the FINAGENT_SHOW_ALL_WORKSPACES override)."""
    if os.environ.get(SHOW_ALL_ENV, "").strip().lower() in ("1", "true", "yes"):
        return None
    return _visible_file_slugs(root)


def _visible_file_slugs(root: Path) -> list[str] | None:
    path = root / VISIBLE_WORKSPACES_FILE
    if not path.is_file():
        return None
    try:
        visible = json.loads(path.read_text(encoding="utf-8")).get("visible")
    except (ValueError, OSError, AttributeError):
        return None                     # a damaged file must not hide workspaces by accident
    if not isinstance(visible, list) or not all(isinstance(slug, str) for slug in visible):
        return None
    return visible


def list_workspaces(root: Path) -> list[WorkspaceEntry]:
    """The workspaces the selector offers: all of them, or the ones VISIBLE_WORKSPACES_FILE names, in its order."""
    entries = all_workspaces(root)
    visible = visible_slugs(root)
    if visible is None:
        return entries
    by_slug = {entry.slug: entry for entry in entries}
    shown = [by_slug[slug] for slug in dict.fromkeys(visible) if slug in by_slug]
    return shown or entries             # never an empty selector while workspaces exist


def all_workspaces(root: Path) -> list[WorkspaceEntry]:
    if not root.exists():
        return []
    entries = []
    for folder in sorted(p for p in root.iterdir() if (p / WORKSPACE_FILE).exists()):
        try:
            entries.append(WorkspaceEntry(slug=folder.name, project=Workspace.open(folder).project, path=folder))
        except (ValueError, OSError) as exc:        # one damaged workspace must not stop Studio for the others
            entries.append(WorkspaceEntry(slug=folder.name, project=f"{folder.name} (damaged)", path=folder,
                                          problem=f"{WORKSPACE_FILE} cannot be read ({_short(exc)})"))
    return entries


# Files every view reads. A damaged one (cut off by a crash, edited by hand) is reported with a way back instead of
# a traceback; the workspace's other files and the other workspaces stay usable.
INTEGRITY_FILES = ("manifest.json", "requirements.json", "design/model.json")


def _short(exc: Exception) -> str:
    errors = getattr(exc, "errors", None)
    if callable(errors):
        try:
            first = errors()[0]
            return f"{first.get('msg', exc)}"[:160]
        except Exception:  # noqa: BLE001 - only a nicer message
            pass
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0][:160]


def workspace_problem(path: Path) -> str | None:
    """Why the workspace cannot be shown (the damaged file and the reason), or None."""
    try:
        workspace = Workspace.open(path)
    except (ValueError, OSError) as exc:
        return f"{WORKSPACE_FILE} cannot be read ({_short(exc)})"
    loaders = {"manifest.json": workspace.load_manifest, "requirements.json": workspace.load_requirements,
               "design/model.json": workspace.load_design}
    for name, load in loaders.items():
        try:
            load()
        except (ValueError, OSError) as exc:
            return f"{name} cannot be read ({_short(exc)})"
    return None


def damaged_files(path: Path) -> list[str]:
    """The files among workspace.json and INTEGRITY_FILES that exist but cannot be read, or that are missing
    (manifest.json, workspace.json)."""
    found = []
    try:
        workspace = Workspace.open(path)
    except (ValueError, OSError):
        return [WORKSPACE_FILE]
    for name in INTEGRITY_FILES:
        if not (path / name).exists():
            if name == "manifest.json":
                found.append(name)
            continue
        try:
            {"manifest.json": workspace.load_manifest, "requirements.json": workspace.load_requirements,
             "design/model.json": workspace.load_design}[name]()
        except (ValueError, OSError):
            found.append(name)
    return found


def restore_damaged_files(path: Path) -> tuple[int, list[str]]:
    """Put back each damaged file as it was at the latest baseline (the last approval). The damaged file is kept
    beside it as <name>.damaged-<time>, so nothing is lost. Returns (baseline, restored files). Raises ValueError
    when there is no baseline or the file was never approved."""
    names = damaged_files(path)
    if not names:
        raise ValueError("no damaged file was found")
    store = BaselineStore(Workspace(path, _info_for_recovery(path)))
    try:
        history = store.history()
    except BaselineError as exc:
        raise ValueError(f"the workspace history cannot be read: {exc}") from exc
    if not history:
        raise ValueError("there is no approved baseline to restore from; repair the file by hand")
    number = history[-1].number
    try:
        approved = {name: store.files_at(number, [name]).get(name) for name in names}
    except BaselineError as exc:
        raise ValueError(f"baseline-{number} cannot be read: {exc}") from exc
    missing = [name for name, text in approved.items() if text is None]
    if missing:
        raise ValueError(f"{', '.join(missing)} is not in baseline-{number}; repair it by hand")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    for name, text in approved.items():
        target = path / name
        if target.exists():
            target.replace(target.with_name(f"{target.name}.damaged-{stamp}"))
        atomic_write_text(target, text)
    ActivityLog(path / "events.jsonl").record(event="decision", agent="developer", action="damaged_files_restored",
                                              refs=names, baseline=number, ok=True,
                                              observation=f"restored from baseline-{number}; damaged copies kept "
                                                          f"as *.damaged-{stamp}")
    return number, names


def _info_for_recovery(path: Path):
    """WorkspaceInfo even when workspace.json itself is the damaged file (only git is used)."""
    from finagent.artifacts.workspace import WorkspaceInfo
    try:
        return Workspace.open(path).info
    except (ValueError, OSError):
        return WorkspaceInfo(project=path.name)


def create_workspace(root: Path, slug: str, project: str) -> WorkspaceEntry:
    slug, project = slug.strip(), project.strip()
    if not WORKSPACE_SLUG.match(slug):
        raise ValueError("folder name must be 2-41 lowercase letters, digits or underscores, e.g. s1_expense_tracker")
    if not project:
        raise ValueError("project name is required")
    if (root / slug).exists():
        raise ValueError(f"workspace {slug} already exists")
    workspace = Workspace.create(root / slug, project)
    visible = _visible_file_slugs(root)
    if visible is not None:             # a new workspace is always offered in the selector
        atomic_write_text(root / VISIBLE_WORKSPACES_FILE, json.dumps({"visible": [*visible, slug]}, indent=2) + "\n")
    return WorkspaceEntry(slug=slug, project=project, path=workspace.root)


# ---------- phases, badges and next action ----------

class PhaseView(BaseModel):
    code: str
    title: str
    artifact: str | None
    state: str
    color: str
    detail: str = ""


def badge(state: str, color: str | None = None) -> str:
    """Streamlit markdown badge, e.g. :green-background[APPROVED]."""
    return f":{color or STATE_COLORS.get(state, 'gray')}-background[{state}]"


def phase_overview(workspace: Workspace) -> list[PhaseView]:
    manifest = workspace.load_manifest()
    views = []
    for code, title, artifact in PHASES_UI:
        if artifact is None:  # P7: open change requests
            changes = ChangeLog(workspace.changes_path).all()
            open_count = sum(change.status in OPEN_CHANGE_STATES for change in changes)
            views.append(PhaseView(code=code, title=title, artifact=None, state=f"{open_count} open",
                                   color="blue" if open_count else "gray",
                                   detail=f"{len(changes)} change requests"))
            continue
        record = manifest.artifacts.get(artifact)
        state = record.state.value if record else "MISSING"
        views.append(PhaseView(code=code, title=title, artifact=artifact, state=state,
                               color=STATE_COLORS[state], detail=f"v{record.version}" if record else ""))
    return views


class NextAction(BaseModel):
    artifact: str | None
    label: str
    kind: Literal["run", "review", "answer", "retry", "update", "done"]


PHASE_OF = {"requirements": "P1", "design": "P2", "code": "P4", "tests": "P5", "deployment": "P6"}


def next_action(manifest: Manifest, deployment_block: Callable[[], str | None] | None = None,
                draft_step: Callable[[str], str | None] | None = None,
                open_change: Callable[[], str | None] | None = None,
                review_block: Callable[[str], str | None] | None = None,
                stale_step: Callable[[str], str | None] | None = None) -> NextAction:
    """The single next step the header shows (blueprint section 11). deployment_block (deployment.tested_code_block
    for the workspace) says why P6 cannot prepare yet, so the header never points at a disabled button.
    draft_step(artifact) names what a draft waits for when it is not the agent's questions (an open test revision
    or requirement correction pauses Run phase; a rejected proposal waits for a new run). Without it the header
    said "answer the agent's questions or run the phase again" with no questions and Run phase paused (December
    2026 browser journey, P2, P3 and P5). open_change (open_change_step) names an open P7 request once every phase
    is approved: the header asked to submit a change request while one waited in impact review. review_block(artifact)
    says what a proposal in review still needs before Approve is enabled (a run of the tests in review, a smoke
    test): the header said "Review and approve tests v3" while Approve waited for a test run. stale_step(artifact)
    names what a STALE artifact waits for (the tests after a P4 fix: a run, a fix, or Re-submit)."""
    for artifact in ARTIFACT_ORDER:
        state = manifest.state_of(artifact)
        if state == ArtifactState.APPROVED:
            continue
        if state == ArtifactState.FAILED:
            return NextAction(artifact=artifact, label=f"Retry the {artifact} phase (the last run failed)", kind="retry")
        if state == ArtifactState.IN_REVIEW:
            version = manifest.artifacts[artifact].version
            block = review_block(artifact) if review_block is not None else None
            if block:
                return NextAction(artifact=artifact, kind="run",
                                  label=f"In {PHASE_OF[artifact]}: {block}, then approve {artifact} v{version}")
            return NextAction(artifact=artifact, label=f"Review and approve {artifact} v{version}", kind="review")
        if state == ArtifactState.DRAFT and artifact == "code":      # P4 works module by module, no phase run
            step = draft_step(artifact) if draft_step is not None else None
            return NextAction(artifact=artifact, kind="run", label=f"Continue the code in P4: {step}" if step else
                              "Continue the code in P4: generate the next module, or submit the code once every "
                              "module is accepted")
        if state == ArtifactState.DRAFT:
            step = draft_step(artifact) if draft_step is not None else None
            if step:
                return NextAction(artifact=artifact, kind="run", label=f"Continue {artifact}: {step}")
            return NextAction(artifact=artifact, kind="answer",
                              label=f"Continue {artifact}: answer the agent's questions or run the phase again")
        if artifact == "deployment":      # also when stale: Prepare again waits for the same passing run
            block = deployment_block() if deployment_block is not None else None
            if block:
                # the block names the step itself: "Run the approved tests" in front of it was wrong once the
                # tests had run and failed (December 2026 browser run: "Run the approved tests in P5 before
                # deploying (the last test run did not pass ...)" right after Run tests)
                return NextAction(artifact="tests", kind="run", label=f"Before deploying: {block}")
        if state == ArtifactState.STALE:
            step = stale_step(artifact) if stale_step is not None else None
            if step:
                return NextAction(artifact=artifact, kind="update",
                                  label=f"Update {artifact} in {PHASE_OF[artifact]}: {step}")
            return NextAction(artifact=artifact, label=f"Update {artifact}: one of its inputs changed", kind="update")
        if artifact == "deployment":
            return NextAction(artifact=artifact, label="Prepare the deployment package in P6", kind="run")
        if artifact == "code":
            return NextAction(artifact=artifact, label="Generate the code module by module in P4", kind="run")
        return NextAction(artifact=artifact, label=f"Run the {artifact} phase", kind="run")
    step = open_change() if open_change is not None else None
    if step:
        return NextAction(artifact=None, label=step, kind="review")
    return NextAction(artifact=None, label="All phases approved. Submit a change request to continue.", kind="done")


def open_change_step(workspace: Workspace) -> str | None:
    """For next_action: the latest open change request (P7), or None."""
    open_changes = [c for c in ChangeLog(workspace.changes_path).all() if c.status in OPEN_CHANGE_STATES]
    if not open_changes:
        return None
    from finagent.orchestrator import maintenance as maint        # imports the orchestrator

    latest = open_changes[-1]
    # The stored status of a request that changes the artifacts is brought up to date when P7 renders (maint.sync),
    # after this header: right after P6 approved the release it still said "ready for deployment" (December 2026
    # browser journey). Derive it from the manifest instead.
    status = maint.derived_status(workspace, latest) if latest.status in maint.ACTIVE else latest.status
    more = f" ({len(open_changes)} open)" if len(open_changes) > 1 else ""
    label = maint.STATUS_LABELS.get(status, status.replace("_", " "))
    return f"Continue change request {latest.id} in P7 Maintenance (status: {label}){more}"


# ---------- files ----------

def staged_files_for(workspace: Workspace, artifact: str | None) -> list[str]:
    prefixes = STAGED_PREFIXES.get(artifact or "", ())
    return [p for p in workspace.staged_files()
            if any(p == prefix or (prefix.endswith("/") and p.startswith(prefix)) for prefix in prefixes)]


def artifact_files(workspace: Workspace, artifact: str | None) -> list[str]:
    """Approved files of the code, tests or deployment artifact."""
    files = []
    for folder in ARTIFACT_DIRS.get(artifact or "", ()):
        base = workspace.root / folder
        if base.exists():
            files += [p.relative_to(workspace.root).as_posix() for p in base.rglob("*")
                      if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"]
    return sorted(files)


# ---------- usage and activity ----------

def usage_today(workspace: Workspace, day: str | None = None) -> UsageSummary:
    today = day or datetime.now(timezone.utc).date().isoformat()
    return EventLog(workspace.events_path).summary(day=today)


def _detail(event: ActivityEvent) -> str:
    if event.event == "agent_step":
        text = f"step {event.step}: {event.action}"
        if event.tool:
            text += f" {event.tool}"
        if event.ok is not None:
            text += " (ok)" if event.ok else " (error)"
        return text
    if event.event == "agent_run":
        return f"run {event.status}" + (f": {event.error}" if event.error else "")
    if event.event == "handoff":
        return f"-> {event.recipient}: {event.why or ''}".strip()
    if event.event == "chat":
        message = event.message or ""
        return message[:80] + ("..." if len(message) > 80 else "")
    text = event.action or "decision"
    if event.artifact:
        text += f" {event.artifact}" + (f" v{event.version}" if event.version else "")
    if event.baseline:
        text += f" -> baseline-{event.baseline}"
    if event.recipient and not event.artifact:
        text += f" -> {event.recipient}"
    if event.observation:
        text += f" ({event.observation})"
    return text


def activity_rows(workspace: Workspace, limit: int = 50) -> list[dict[str, str]]:
    """Newest first, ready for st.dataframe."""
    events = ActivityLog(workspace.events_path).read()[::-1][:limit]
    return [{"time": e.timestamp[11:19], "agent": e.agent, "event": e.event, "detail": _detail(e)} for e in events]


# ---------- conversation state, read back from the activity log ----------

def _events(workspace: Workspace) -> list[ActivityEvent]:
    return ActivityLog(workspace.events_path).read()


def _last_decision(workspace: Workspace, artifact: str) -> ActivityEvent | None:
    for event in reversed(_events(workspace)):
        if event.event == "decision" and event.artifact == artifact:
            return event
    return None


def pending_questions(workspace: Workspace, artifact: str | None) -> list[str]:
    """Questions an agent asked and nobody answered yet (the artifact is still a draft)."""
    if artifact is None or workspace.load_manifest().state_of(artifact) != ArtifactState.DRAFT:
        return []
    decision = _last_decision(workspace, artifact)
    if decision is not None and decision.action == "needs_input":
        return list(decision.questions or [])
    return []


def last_instruction(workspace: Workspace, artifact: str | None) -> str | None:
    for event in reversed(_events(workspace)):
        if event.event == "chat" and event.artifact == artifact and event.action == "instruction":
            return event.message
    return None


def same_text(a: str | None, b: str | None) -> bool:
    return " ".join((a or "").split()) == " ".join((b or "").split())


def answers_since_instruction(workspace: Workspace, artifact: str | None) -> list[str]:
    """All answers given since the latest instruction (kept across several question rounds). The same instruction
    sent again (it stayed in the box) is no new instruction: before, it silently dropped every earlier answer and
    the Analyst asked them all again (browser run, December 2026)."""
    answers: list[str] = []
    latest = last_instruction(workspace, artifact)
    for event in reversed(_events(workspace)):
        if event.event != "chat" or event.artifact != artifact:
            continue
        if event.action == "instruction" and not same_text(event.message, latest):
            break
        if event.action == "answer" and event.message:
            answers.append(event.message)
    return answers[::-1]


def last_reject_comment(workspace: Workspace, artifact: str | None) -> str | None:
    """The developer's complete comment, if the latest decision on this artifact was a rejection.

    The rejection decision keeps only a short summary of the comment (its observation is cut to
    MAX_LOGGED_TEXT characters). The complete comment is in the developer's rejection chat line,
    written right after that decision. Rejections without such a line (older events, or a direct
    Orchestrator.reject call) fall back to the summary.

    Only a review decision ends the comment's life (a new proposal, a submission, another rejection or an
    approval). A failed run, a round of questions or a scope confirmation does not: the agent that is run
    again must still receive the reviewer's comment (Trial #2 lost it after a run hit the step limit).
    """
    if artifact is None:
        return None
    events = _events(workspace)
    position = next((i for i in range(len(events) - 1, -1, -1)
                     if events[i].event == "decision" and events[i].artifact == artifact
                     and events[i].action in SUBMISSION_EVENTS), None)
    if position is None or events[position].action != "reject":
        return None
    for event in events[position + 1:]:
        if (event.event == "chat" and event.artifact == artifact and event.agent == "developer"
                and event.action == "reject" and (event.message or "").startswith(REJECTED_PREFIX)):
            return event.message[len(REJECTED_PREFIX):]
    return events[position].observation


def rejected_version(workspace: Workspace, artifact: str) -> int | None:
    """The version the reviewer rejected, when the latest review decision on this artifact was a rejection."""
    for event in reversed(_events(workspace)):
        if event.event == "decision" and event.artifact == artifact and event.action in SUBMISSION_EVENTS:
            return event.version if event.action == "reject" else None
    return None


class ChatLine(BaseModel):
    speaker: str
    label: str
    role: Literal["user", "assistant"]
    text: str


def chat_history(workspace: Workspace, artifact: str | None, limit: int = 40) -> list[ChatLine]:
    events = [e for e in _events(workspace) if e.event == "chat" and e.artifact == artifact][-limit:]
    return [ChatLine(speaker=e.agent, label=AGENT_LABELS.get(e.agent, e.agent),
                     role="user" if e.agent == "developer" else "assistant", text=e.message or "")
            for e in events]
