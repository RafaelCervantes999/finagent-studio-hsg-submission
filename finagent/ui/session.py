"""Connects the Streamlit interface to the orchestrator (blueprint section 11).

Each action builds the orchestrator for the selected workspace (cheap), performs
one workflow step, records the conversation in the activity log, and returns one
short message for the interface. Expected problems become readable messages,
never tracebacks.
"""
from __future__ import annotations

from typing import Any, Callable, Literal

from pydantic import BaseModel

from finagent.agents.runner import AgentRunner
from finagent.agents.structured_errors import RECOVERABLE_ERRORS
from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import load_config
from finagent.llm.events import EventLog
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.orchestrator import DEFAULT_TASKS, PHASES, Orchestrator, PhaseOutcome
from finagent.orchestrator.router import IntentRouter
from finagent.orchestrator.test_requests import request_test_run
from finagent.orchestrator.agent_tools import register_agent_tools
from finagent.orchestrator.deployment import tested_code_block
from finagent.tools.registry import ToolRegistry
from finagent.ui.state import (
    AGENT_LABELS,
    REJECTED_PREFIX,
    answers_since_instruction,
    last_instruction,
    last_reject_comment,
    pending_questions,
    same_text,
)

_client_factory: Callable[[], Any] | None = None  # tests inject a fake LLM client here


def set_client_factory(factory: Callable[[], Any] | None) -> None:
    global _client_factory
    _client_factory = factory


class ActionResult(BaseModel):
    """One message for the interface after an action."""

    level: Literal["success", "info", "warning", "error"]
    text: str


def build_orchestrator(workspace: Workspace) -> Orchestrator:
    """Gateway, runner, baselines and router for one workspace, using the configured LLM mode."""
    config = load_config()
    client = _client_factory() if _client_factory is not None else None
    gateway = LLMGateway(config=config, client=client, cache_dir=workspace.cache_dir,
                         event_log=EventLog(workspace.events_path))
    activity = ActivityLog(workspace.events_path)
    router = IntentRouter(gateway if config.mode != "replay" else None)  # no router cache misses in replay
    tools = register_agent_tools(ToolRegistry(), workspace, activity)  # per-agent read policies; run_tests never runs
    return Orchestrator(workspace, AgentRunner(gateway, tools, activity),
                        baselines=BaselineStore(workspace), activity_log=activity, router=router)


# ---------- helpers ----------

def _chat(orchestrator: Orchestrator, speaker: str, artifact: str | None, text: str,
          action: str | None = None) -> None:
    orchestrator.activity_log.record(event="chat", agent=speaker, artifact=artifact, message=text, action=action)


def _safe(action: Callable[[], ActionResult], prefix: str) -> ActionResult:
    try:
        return action()
    except RECOVERABLE_ERRORS as exc:
        return ActionResult(level="error", text=f"{prefix}: {exc}")


def _phase_message(orchestrator: Orchestrator, outcome: PhaseOutcome) -> ActionResult:
    agent = PHASES[outcome.artifact][0]
    label = AGENT_LABELS[agent]
    if outcome.status == "in_review":
        text = (f"The {label} proposed {outcome.artifact} v{outcome.version} "
                f"({len(outcome.staged)} staged file(s), {outcome.total_tokens} tokens). "
                "Review the pending proposal, then approve or reject it.")
        if outcome.artifact == "tests":  # the Tester asks for a run; the developer starts it
            try:
                request_test_run(orchestrator.workspace, "tester", f"The Tester proposed tests v{outcome.version}; "
                                 "run them against the approved code before deciding.", orchestrator.activity_log)
                text += " Run them first: click Run tests now in P5 Testing."
            except RECOVERABLE_ERRORS:
                pass                       # nothing can run yet (for example the code is not approved)
        _chat(orchestrator, agent, outcome.artifact, text)
        return ActionResult(level="success", text=text)
    if outcome.status == "needs_input":
        orchestrator.activity_log.record(event="decision", agent="orchestrator", action="needs_input",
                                         artifact=outcome.artifact, version=outcome.version,
                                         questions=outcome.questions)
        _chat(orchestrator, agent, outcome.artifact,
              "I need a few answers first:\n" + "\n".join(f"- {q}" for q in outcome.questions))
        return ActionResult(level="warning",
                            text=f"The {label} has {len(outcome.questions)} question(s). Answer them to continue.")
    if outcome.status == "failed":
        text = f"The {outcome.artifact} phase failed: {outcome.error}."
        text += (f" Nothing was lost: {outcome.kept}. Run it again when you are ready."
                 if outcome.kept else " Your approved artifacts are unchanged. Run it again to retry.")
        _chat(orchestrator, "orchestrator", outcome.artifact, text)
        return ActionResult(level="error", text=text)
    return ActionResult(level="info", text=f"{outcome.artifact} is back to draft.")


# ---------- actions ----------

def maintenance_run(workspace: Workspace, artifact: str | None) -> str | None:
    """The id of the maintenance request whose next step is this phase's agent run, or None.

    Such a run must get the request's brief (request, plan, impact) as P7 Continue sends it. The phase page sent the
    original project idea instead: after a P7 proposal was rejected in P1, Run phase (and Send answers after the
    agent's questions) there would have re-run the Analyst without the change (December 2026 browser journey)."""
    from finagent.orchestrator import maintenance as maint     # imports the orchestrator's maintenance flow

    record = maint.active_request(workspace)
    if record is None or artifact is None:
        return None
    current = maint.current_step(maint.progress(workspace, record))
    if current is None or current.artifact != artifact:
        return None
    return record.id if current.action == f"run_{artifact}" else None


def maintenance_review_block(workspace: Workspace, artifact: str | None) -> str | None:
    """Why Re-run is paused: the pending proposal belongs to a maintenance request. Re-running from the page would
    drop the request (the agent would get the first project idea); a rejection with a comment gets a revised one."""
    from finagent.orchestrator import maintenance as maint

    record = maint.active_request(workspace)
    if record is None or artifact is None:
        return None
    current = maint.current_step(maint.progress(workspace, record))
    if current is None or current.artifact != artifact or current.state != "IN_REVIEW":
        return None
    return (f"this proposal belongs to maintenance request {record.id}; reject it with a comment to get a revised "
            "one, which keeps the request")


def _through_request(workspace: Workspace, artifact: str, request_id: str, note: str) -> ActionResult:
    """Run the phase as the request's next step: exactly what P7 Continue does, with the page's text as the note."""
    from finagent.orchestrator import maintenance as maint

    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        text = maint.continue_request(workspace, orchestrator, request_id, note)
        _chat(orchestrator, "orchestrator", artifact, f"Request {request_id}: {text}")
        level = "warning" if "has questions" in text else "error" if "did not finish" in text else "success"
        return ActionResult(level=level, text=f"Maintenance request {request_id}: {text}")

    return _safe(action, f"Could not run the {artifact} phase for request {request_id}")


def run_phase_action(workspace: Workspace, artifact: str | None, instruction: str = "",
                     comment: str | None = None) -> ActionResult:
    """Run the phase's agent with the developer's instruction (or the previous one). comment: feedback for this run
    (a design change request for one element); without it, the last rejection comment is used."""
    if artifact not in PHASES:
        return ActionResult(level="warning", text=f"The {artifact or 'maintenance'} phase cannot be run here yet.")
    instruction = (instruction or "").strip()
    request_id = maintenance_run(workspace, artifact)
    if request_id is not None:
        return _through_request(workspace, artifact, request_id, instruction or comment or "")
    paused = maintenance_review_block(workspace, artifact)
    if paused:
        return ActionResult(level="warning", text=f"Re-run is paused: {paused}.")
    previous = last_instruction(workspace, artifact)
    if instruction and same_text(instruction, previous):
        instruction = ""            # the same idea again: a continuation, its answers stay (answers_since_instruction)
    if artifact == "requirements" and not instruction and not previous and workspace.load_requirements() is None:
        return ActionResult(level="warning", text=(
            "Describe your idea first, for example: 'A personal expense tracker in CHF with monthly budgets.'"))
    comment = (comment or "").strip() or last_reject_comment(workspace, artifact)
    answers = [] if instruction else answers_since_instruction(workspace, artifact)

    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        if instruction:
            _chat(orchestrator, "developer", artifact, instruction, action="instruction")
        task = instruction or previous
        kwargs: dict[str, Any] = {}
        if artifact == "requirements":
            extra = answers + ([comment] if comment else [])
            if extra:
                kwargs["answers"] = extra
        elif artifact == "design" and comment:
            kwargs["comment"] = comment
        elif comment:
            task = f"{task or DEFAULT_TASKS[artifact]}\nDeveloper feedback: {comment}"
        return _phase_message(orchestrator, orchestrator.run_phase(artifact, task, **kwargs))

    return _safe(action, f"Could not run the {artifact} phase")


def explain_element_action(workspace: Workspace, element_id: str) -> ActionResult:
    """P2/P3 "Why?": the selected design element explained from the saved design. Read-only, no model call; the
    question and the answer are kept in the design chat and the Activity log."""
    from finagent.orchestrator.design_explain import design_on_screen, element_options, explain_design

    def action() -> ActionResult:
        model = design_on_screen(workspace)
        label = element_options(model).get(element_id, element_id) if model else element_id
        activity = ActivityLog(workspace.events_path)
        activity.record(event="chat", agent="developer", artifact="design", message=f"Why {label}?",
                        action="explain")
        text = explain_design(workspace, "", element_id=element_id, activity_log=activity)
        activity.record(event="chat", agent="designer", artifact="design", message=text)
        return ActionResult(level="info", text=text)

    return _safe(action, "Could not explain the design")


def design_change_action(workspace: Workspace, element_id: str, request: str) -> ActionResult:
    """P3 "Request change" for one selected element: a comment naming it goes to the Designer through the normal
    run-phase path, which stages an ordinary design proposal for review. Nothing is changed in place."""
    from finagent.orchestrator.design_explain import design_on_screen, element_options

    request = (request or "").strip()
    if not request:
        return ActionResult(level="warning", text="Describe the change you want for this element first.")
    model = design_on_screen(workspace)
    label = element_options(model).get(element_id, element_id) if model else element_id
    comment = (f"Change request for {label}: {request}\n"
               "Change this element as asked and every element and diagram it affects, so that all diagrams stay "
               "consistent; keep everything else unchanged.")
    ActivityLog(workspace.events_path).record(event="chat", agent="developer", artifact="design",
                                              message=f"Change request for {label}: {request}", action="design_change")
    return run_phase_action(workspace, "design", comment=comment)


def edit_requirement_action(workspace: Workspace, target: str, title: str, statement: str, acceptance: str,
                            priority: str = "must", type_: str = "functional", remove: bool = False) -> ActionResult:
    """P1: the developer's own edit of one requirement (target "new" adds one), staged as a proposal for review.
    No model call; nothing changes before approval."""
    from finagent.orchestrator.requirement_edits import (
        RequirementEdit,
        RequirementEditError,
        parse_acceptance,
        propose_requirement_edit,
    )

    try:
        criteria = [] if remove else parse_acceptance(acceptance)
        edit = RequirementEdit(id=None if target == "new" else target, title=title, statement=statement,
                               acceptance=criteria, priority=priority, type=type_, remove=remove)
        activity = ActivityLog(workspace.events_path)
        outcome = propose_requirement_edit(workspace, edit, activity_log=activity)
    except RequirementEditError as exc:
        return ActionResult(level="warning", text=f"Not saved: {exc}.")
    verb = {"modified": "Changed", "added": "Added", "removed": "Removed"}[outcome.change]
    text = (f"{verb} {outcome.requirement_id} in requirements v{outcome.version}, now waiting for your review. "
            "Approve it to make it the requirements (design and later phases then update); nothing has changed yet.")
    activity.record(event="chat", agent="developer", artifact="requirements", action="requirement_edit",
                    message=f"{verb} {outcome.requirement_id} myself.")
    return ActionResult(level="success", text=text)


def answer_action(workspace: Workspace, artifact: str, answers_text: str) -> ActionResult:
    """Send answers to the agent's questions; earlier answers are kept."""
    text = (answers_text or "").strip()
    if not text:
        return ActionResult(level="warning", text="Write your answers first.")
    request_id = maintenance_run(workspace, artifact)
    if request_id is not None:
        return _through_request(workspace, artifact, request_id, f"Answers to your questions: {text}")

    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        previous_answers = answers_since_instruction(workspace, artifact)
        _chat(orchestrator, "developer", artifact, text, action="answer")
        task = last_instruction(workspace, artifact)
        kwargs: dict[str, Any] = {}
        if artifact == "requirements":
            kwargs["answers"] = [*previous_answers, text]
        elif artifact == "design":
            kwargs["comment"] = text
        else:
            task = f"{task or DEFAULT_TASKS[artifact]}\nDeveloper answers: {text}"
        return _phase_message(orchestrator, orchestrator.run_phase(artifact, task, **kwargs))

    return _safe(action, f"Could not continue the {artifact} phase")


def approve_action(workspace: Workspace, artifact: str, confirmed_scope: bool = False) -> ActionResult:
    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        outcome = orchestrator.approve(artifact, confirmed_scope=confirmed_scope)
        from finagent.orchestrator.requirement_fixes import sync_requirement_changes  # imports the orchestrator
        sync_requirement_changes(workspace)           # a requirement correction's change request may be done now
        parts = [f"Approved {artifact} v{outcome.version}"
                 + (f" as baseline-{outcome.baseline}" if outcome.baseline is not None else "") + "."]
        if outcome.made_stale:
            parts.append(f"Now stale: {', '.join(outcome.made_stale)}.")
        if outcome.retired:
            parts.append(f"Retired (kept in module_history/): {', '.join(outcome.retired)}.")
        if outcome.handoff is not None:
            recipient = outcome.handoff.recipient
            parts.append("Your turn: generate the code module by module in P4 Code." if recipient == "developer"
                         else f"Handed over to the {AGENT_LABELS[recipient]}.")
        if artifact == "tests":
            block = tested_code_block(workspace)
            parts.append("Next: prepare the deployment package in P6 Deployment." if block is None else
                         "Next: run the approved tests in P5 Testing (Run tests now); P6 prepares the deployment "
                         f"only after a passing run of the approved tests ({block}).")
        text = " ".join(parts)
        _chat(orchestrator, "orchestrator", artifact, text)
        return ActionResult(level="success", text=text)

    return _safe(action, f"Could not approve {artifact}")


def reject_action(workspace: Workspace, artifact: str, comment: str = "") -> ActionResult:
    comment = (comment or "").strip()

    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        outcome = orchestrator.reject(artifact, comment or None)  # an assembled code proposal keeps its modules
        if comment:
            _chat(orchestrator, "developer", artifact, f"{REJECTED_PREFIX}{comment}", action="reject")
        if outcome.staged:
            text = (f"Rejected code v{outcome.version}. All {len(outcome.staged)} accepted modules are kept. "
                    "Reopen the module that needs changes in the P4 card, or submit the code again unchanged.")
        elif artifact == "deployment":   # P6 has no agent run: the package is built from the approved code and tests
            text = ("Rejected the deployment package. Click Prepare package in P6 to build it again from the approved "
                    "code and tests (no AI request)." + (" Your comment is kept in the Chat tab." if comment else ""))
        else:
            text = (f"Rejected the {artifact} proposal. Run the phase again"
                    + (" and the agent will receive your comment." if comment else "."))
        _chat(orchestrator, "orchestrator", artifact, text)
        return ActionResult(level="info", text=text)

    return _safe(action, f"Could not reject {artifact}")


def chat_action(workspace: Workspace, artifact: str | None, message: str, phase: str | None = None) -> ActionResult:
    """Pending questions take the message as an answer; otherwise the intent router decides. `phase` names a page
    without an artifact (P7: "maintenance")."""
    text = (message or "").strip()
    if not text:
        return ActionResult(level="warning", text="Type a message first.")
    if artifact is not None and pending_questions(workspace, artifact):
        return answer_action(workspace, artifact, text)

    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        _chat(orchestrator, "developer", artifact, text)
        result = orchestrator.handle_message(text, current_phase=phase or artifact)
        if result.phase is not None:
            return _phase_message(orchestrator, result.phase)
        if result.change is not None:
            change = result.change
            if change.status == "planned" and change.plan is not None:
                reply = (f"I planned change {change.change_id}: {change.plan.summary} "
                         f"({len(change.plan.tasks)} task(s)). Review it under P7 Maintenance.")
                level = "success"
            elif change.status == "needs_input":
                reply = "I need more detail before planning:\n" + "\n".join(f"- {q}" for q in change.questions)
                level = "warning"
            else:
                reply = f"Planning the change failed: {change.error}"
                level = "error"
            _chat(orchestrator, "change_coordinator", artifact, reply)
            return ActionResult(level=level, text=reply)
        _chat(orchestrator, result.route.agent, artifact, result.note or "No action taken.")
        return ActionResult(level="info", text=result.note or "No action taken.")

    return _safe(action, "Could not handle the message")


def discard_revision_action(workspace: Workspace, artifact: str) -> ActionResult:
    """WP6: drop the pending revision of the requirements or the design; the approved version applies again.
    No model call, no baseline; refused (with the reason) when it is not possible."""
    from finagent.orchestrator.revision_discard import DiscardError, discard_revision

    try:
        outcome = discard_revision(workspace, artifact)
    except DiscardError as exc:
        return ActionResult(level="warning", text=f"Not discarded: {exc}.")
    state = ("approved" if outcome.state.value == "APPROVED"
             else "STALE: its inputs changed since it was approved, so run the phase again")
    return ActionResult(level="success", text=(
        f"Discarded {artifact} v{outcome.discarded_version}. {artifact.capitalize()} v{outcome.restored_version} "
        f"applies again ({state}). Nothing was sent to an agent."))
