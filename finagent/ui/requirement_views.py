"""Interface actions for P5 -> P1 requirement corrections and the downstream updates after them.

request_requirement_fix_action()   P5: send a failure diagnosed as a requirements defect to the Requirements Analyst.
regenerate_requirement_action()    P1: the Analyst corrects only that requirement (one new AI request).
requirement_feedback_action()      P1: another feedback round. No model call.
submit_requirement_correction_action() / cancel_requirement_correction_action()  P1. No model call.
keep_unchanged_action()            keep a STALE design or code as it is (explicitly acknowledged; recorded as reused).
update_design_action()             run the Designer with the change brief (one new AI request); P2 reviews it.
revise_modules_action()            send the affected approved modules back to the Developer and retire the modules
                                   whose class the design update removed. No model call.
"""
from __future__ import annotations

from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.requirement_fixes import (
    cancel_requirement_correction,
    keep_unchanged,
    obsolete_code,
    pending_downstream,
    regenerate_requirement,
    request_requirement_changes_again,
    request_requirement_correction,
    revise_modules,
    submit_requirement_correction,
    update_design,
)
from finagent.ui.session import ActionResult, _chat, _safe, build_orchestrator


def request_requirement_fix_action(workspace: Workspace, run_id: str, nodeid: str, requirement_id: str,
                                   note: str = "") -> ActionResult:
    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        correction = request_requirement_correction(workspace, run_id, nodeid, requirement_id, note, activity)
        text = (f"Sent {requirement_id} back to the Requirements Analyst for {nodeid} ({run_id}): requirements "
                f"v{correction.version} is a draft, recorded as change request {correction.change_id}. The "
                f"approved requirements are kept in {correction.previous}; no other requirement changes. Open P1 "
                "and click Regenerate requirement when you are ready; that sends a new AI request.")
        activity.record(event="chat", agent="orchestrator", artifact="requirements", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not send the requirement back")


def regenerate_requirement_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        outcome = regenerate_requirement(workspace, orchestrator.runner, orchestrator.activity_log)
        if outcome.status == "staged":
            text = (f"The Requirements Analyst corrected {outcome.requirement_id} ({outcome.total_tokens} tokens). "
                    "Compare the versions, then submit it for review or request changes again.")
            level = "success"
        elif outcome.status == "needs_input":
            text = ("The Requirements Analyst has questions; answer them with Request changes again:\n"
                    + "\n".join(f"- {q}" for q in outcome.questions))
            level = "warning"
        else:
            text = (f"Correcting {outcome.requirement_id} failed: {outcome.error}. The feedback is kept; click "
                    "Regenerate requirement to try again.")
            level = "error"
        _chat(orchestrator, "requirements_analyst", "requirements", text)
        return ActionResult(level=level, text=text)

    return _safe(action, "Could not correct the requirement")


def requirement_feedback_action(workspace: Workspace, feedback: str) -> ActionResult:
    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        correction = request_requirement_changes_again(workspace, feedback, activity)
        text = (f"Saved your feedback (round {correction.round}). Click Regenerate requirement when you are ready; "
                "that sends a new AI request.")
        activity.record(event="chat", agent="orchestrator", artifact="requirements", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not request changes")


def submit_requirement_correction_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        version = submit_requirement_correction(workspace, activity)
        text = (f"Submitted requirements v{version} with the corrected requirement for review. Approve or reject "
                "it in the review card; approving marks the approved design, code and tests STALE.")
        activity.record(event="chat", agent="orchestrator", artifact="requirements", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not submit the corrected requirement")


def cancel_requirement_correction_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        version = cancel_requirement_correction(workspace, activity)
        text = (f"Cancelled the requirement correction. Requirements v{version} are approved again and nothing "
                "downstream changed; the corrected version is kept in requirement_history/.")
        activity.record(event="chat", agent="orchestrator", artifact="requirements", message=text)
        return ActionResult(level="info", text=text)

    return _safe(action, "Could not cancel the correction")


def keep_unchanged_action(workspace: Workspace, artifact: str, acknowledged: bool) -> ActionResult:
    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        outcome = keep_unchanged(workspace, orchestrator, artifact, acknowledged)
        text = (f"Reused {artifact} v{outcome.version} unchanged by your decision and approved it again for the "
                "corrected requirement" + (f" as baseline-{outcome.baseline}" if outcome.baseline is not None else "")
                + ". It was not regenerated; the tests decide whether it satisfies the requirement.")
        _chat(orchestrator, "developer", artifact, text)
        return ActionResult(level="success", text=text)

    return _safe(action, f"Could not keep the {artifact}")


def update_design_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        outcome = update_design(workspace, orchestrator)
        if outcome.status == "in_review":
            text = (f"The Designer proposed design v{outcome.version} for the corrected requirement "
                    f"({outcome.total_tokens} tokens). Review the changes in P2, then approve or reject them.")
            level = "success"
        elif outcome.status == "needs_input":
            text = "The Designer has questions:\n" + "\n".join(f"- {q}" for q in outcome.questions)
            level = "warning"
        else:
            text = f"Updating the design failed: {outcome.error}. Run it again from the guide or from P2."
            level = "error"
        _chat(orchestrator, "designer", "design", text)
        return ActionResult(level=level, text=text)

    return _safe(action, "Could not update the design")


def revise_modules_action(workspace: Workspace, paths: list[str], note: str = "") -> ActionResult:
    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        record = pending_downstream(workspace)
        retire = obsolete_code(workspace)
        sent = revise_modules(workspace, None, list(paths), note, activity, retire=retire)
        change = record.requirement_id if record else "the change"
        parts = []
        if sent:
            parts.append(f"Sent {len(sent)} module(s) back to the Developer for {change}: {', '.join(sent)}. Each is "
                         "NEEDS CHANGES with its approved source kept in module_history/; every other module stays "
                         "approved.")
        if retire:
            parts.append(f"Retiring {', '.join(retire)} (its class left the design): it is removed when P4 approves "
                         "the code and kept in module_history/.")
        parts.append("Regenerate, accept and submit in P4 (each regeneration is a new AI request)." if sent
                     else "Submit the code for the final review in P4.")
        text = " ".join(parts)
        activity.record(event="chat", agent="orchestrator", artifact="code", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not send the modules back")
