"""P4 module-by-module generation in the interface: progress view and the Generate next module action.

module_progress()       reads the plan, the approved modules and the module waiting for review (no writes)
module_progress_html()  the progress list for the P4 card; every value is HTML-escaped
blocked_reason()        why Generate next module is disabled, or None
generate_module_action() runs ModuleGenerator.generate_next() with the runner the rest of the
                        interface uses (session.build_orchestrator), and turns the outcome into one message
accept_module_action()  the developer accepts the module waiting for review: no model call, no manifest
                        change; the accepted source stays staged for the complete code proposal
request_changes_action() sends the module in review back with feedback: no model call; it is NEEDS CHANGES
regenerate_module_action() the explicit, paid request to rewrite only that module with the feedback
reopen_module_action()  after the final review rejected the assembled proposal: reopens one accepted module
                        with feedback (Step C-2b). No model call; it becomes NEEDS CHANGES and goes through
                        Regenerate module and Accept module again, every other accepted module is kept
retire_modules_action() retires approved modules whose class left the approved design (removed at the code
                        approval, kept in module_history/). No model call
submit_code_action()    submits every accepted module as the complete code proposal (code DRAFT -> IN_REVIEW)
                        for the existing final review: no model call; approval stays a separate decision
latest_revision()       the latest feedback round of a module: feedback, round number, previous source

P4 uses only this module-by-module path; the old whole-application run is no longer offered for code.
Staging a module is not an approval: the code artifact stays DRAFT until the complete proposal is
submitted for the existing final review.
"""
from __future__ import annotations

import html
import json
import re
from typing import Literal

from pydantic import BaseModel, Field

from finagent.ui.theme import icon, language_icon
from finagent.artifacts.baseline import BaselineError, BaselineStore
from finagent.artifacts.code_compare import _checked, read_preview
from finagent.artifacts.design import DesignModel
from finagent.artifacts.design_compare import compare_designs
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.code_assembly import submit_code_proposal
from finagent.orchestrator.module_generation import (
    MAX_FEEDBACK_CHARS,
    MODULE_CHANGES_REQUESTED,
    REQUIREMENT_CHANGE,
    ModuleGenerationError,
    ModuleGenerator,
    ModuleOutcome,
    changes_requested,
    final_rejection,
    obsolete_modules,
    open_reopen,
    retiring_modules,
    submission_blocked,
)
from finagent.orchestrator.module_plan import ModuleTask
from finagent.ui.session import ActionResult, _chat, _safe, build_orchestrator

# approved: final P4 approval (code in the workspace); accepted: accepted in module review (still staged)
ModuleStatus = Literal["approved", "accepted", "needs_changes", "in_review", "next", "pending"]
STATUS_LABELS = {"approved": "APPROVED", "accepted": "ACCEPTED", "needs_changes": "NEEDS CHANGES",
                 "in_review": "IN REVIEW", "next": "NEXT", "pending": "PENDING"}
STATUS_CHIPS = {"approved": "added", "accepted": "added", "needs_changes": "removed", "in_review": "modified",
                "next": "modified", "pending": "unchanged"}
_ROUND = re.compile(r"\.r(\d+)$")


class ModuleProgress(BaseModel):
    """Where the module-by-module generation of one workspace stands."""

    tasks: list[ModuleTask] = Field(default_factory=list)
    status: dict[str, ModuleStatus] = Field(default_factory=dict)   # module path -> status
    purposes: dict[str, str] = Field(default_factory=dict)          # module path -> design rationale
    current: ModuleTask | None = None                               # waiting for review, else next to generate
    rejected: bool = False               # the final review rejected the assembled proposal; code is DRAFT again
    rejection_comment: str | None = None                            # the reviewer's comment on that rejection
    blocked: list[str] = Field(default_factory=list)   # why the complete proposal cannot be submitted (reopen one)
    obsolete: list[str] = Field(default_factory=list)   # approved modules whose class left the design, not retired
    retiring: list[str] = Field(default_factory=list)   # obsolete modules removed with the code version in revision

    @property
    def approved(self) -> list[str]:
        return [t.path for t in self.tasks if self.status[t.path] == "approved"]

    @property
    def accepted(self) -> list[str]:
        return [t.path for t in self.tasks if self.status[t.path] == "accepted"]

    @property
    def in_review(self) -> list[str]:
        return [t.path for t in self.tasks if self.status[t.path] == "in_review"]

    @property
    def needs_changes(self) -> list[str]:
        return [t.path for t in self.tasks if self.status[t.path] == "needs_changes"]

    @property
    def complete(self) -> bool:
        return bool(self.tasks) and len(self.approved) + len(self.accepted) == len(self.tasks)

    @property
    def reopenable(self) -> list[str]:
        """Modules that can be reopened now: after a final rejection, while no module is open (accepted ones, and
        approved code outside a revision: the final review covers the whole code)."""
        if not (self.rejected or self.blocked) or self.in_review or self.needs_changes:
            return []
        return [t.path for t in self.tasks if self.status[t.path] in ("accepted", "approved")]


def module_progress(workspace: Workspace) -> ModuleProgress | None:
    """Plan and status of every module; None when there is no design to implement."""
    model = workspace.load_design()
    if model is None:
        return None
    generator = ModuleGenerator(workspace, runner=None)  # read-only queries need no runner
    plan = generator.plan()
    approved = generator.approved_paths(plan)
    accepted = generator.accepted_paths(plan)
    sent_back = set(generator.needs_changes_paths(plan))
    waiting = set(generator.pending_paths())
    status: dict[str, ModuleStatus] = {}
    current = None
    for task in plan.tasks:
        if task.path in approved:
            status[task.path] = "approved"
        elif task.path in accepted:
            status[task.path] = "accepted"
        elif task.path in sent_back:
            status[task.path] = "needs_changes"
            current = current or task
        elif task.path in waiting:
            status[task.path] = "in_review"
            current = current or task
        elif current is None:
            status[task.path] = "next"
            current = task
        else:
            status[task.path] = "pending"
    purposes = {c.module_path: c.rationale for c in model.classes if c.rationale}
    rejection = final_rejection(workspace)
    retiring = retiring_modules(workspace)
    complete = bool(plan.tasks) and all(s in ("approved", "accepted") for s in status.values())
    # also after a final rejection: a revision made then can break the whole (December 2026 browser journey: a
    # reopened module changed a constructor its caller did not follow; the card still offered Submit)
    blocked = submission_blocked(workspace) if complete else []
    return ModuleProgress(tasks=plan.tasks, status=status, purposes=purposes, current=current,
                          rejected=rejection is not None,
                          rejection_comment=rejection.observation if rejection is not None else None,
                          blocked=blocked,
                          obsolete=[p for p in obsolete_modules(workspace, plan) if p not in retiring],
                          retiring=retiring)


def module_counts(progress: ModuleProgress) -> str:
    """The modules of a complete plan in one consistent vocabulary: ACCEPTED in this round's module review (they
    wait for the final code review) and APPROVED (part of the approved code, unchanged in this round). Before, both
    read APPROVED in the list, the head said "All 32 modules are approved" before any final approval, and Submit
    counted only the accepted ones ("13 accepted" beside "All 32 modules are still accepted")."""
    total, accepted, approved = len(progress.tasks), len(progress.accepted), len(progress.approved)
    if not accepted:
        return f"all {total} modules are approved"
    if not approved:
        return f"all {total} modules are accepted"
    return (f"all {total} modules are ready: {accepted} accepted in this round, {approved} approved and "
            "unchanged")


VISIBLE_MODULES = 4      # module rows shown before "Show all N modules"
# Module state -> (badge text, icon) in the module overview; STATUS_LABELS stays the vocabulary of messages
MODULE_BADGES = {"approved": ("Approved", "check"), "accepted": ("Accepted", "check"),
                 "in_review": ("Awaiting review", "clock"), "needs_changes": ("Needs changes", "alert"),
                 "next": ("Next to generate", "code"), "pending": ("Not generated", "file"),
                 "running": ("Generating", "loader"), "obsolete": ("Obsolete", "alert"),
                 "retiring": ("Retiring", "alert")}
# Where the source of a module can be read (opened on demand in the Artifact tab; nothing is rendered here)
SOURCE_NOTES = {
    "approved": "Artifact tab › Approved files: open this file to read its source.",
    "accepted": "Artifact tab › Files in this proposal: open this file to read its source.",
    "in_review": "Artifact tab › Files in this proposal: open this file to read its source.",
    "needs_changes": "Artifact tab › Files in this proposal: the version you sent back.",
}
STATUS_NOTES = {
    "approved": "Part of the approved code.",
    "accepted": "Accepted in this round's module review; it waits for the final code review.",
    "in_review": "Generated and waiting for your review: its source and checks are in the Artifact tab, the "
                 "decision under the module overview.",
    "needs_changes": "Sent back with your feedback; Regenerate module rewrites only this module.",
    "next": "Next to generate: Generate next module writes it.",
    "pending": "Not generated yet; modules are written one at a time, in plan order.",
    "running": "The Developer is writing this module now.",
    "obsolete": "Its class is no longer in the approved design; retire it.",
    "retiring": "Removed when the code is approved; kept in module_history/.",
}


def module_head(progress: ModuleProgress) -> str:
    """One sentence on where the generation stands (the module overview's note)."""
    total = len(progress.tasks)
    if progress.complete and progress.blocked:
        return (f"{module_counts(progress).capitalize()}, but the code cannot be submitted yet: reopen the module "
                "that needs the fix.")
    if progress.complete and progress.rejected:
        return (f"The final review rejected the code proposal; {module_counts(progress)}: reopen one to revise "
                "it, or submit the code again.")
    if progress.complete:
        return f"{module_counts(progress).capitalize()}" + (
            "." if not progress.accepted else ": submit the code for final review.")
    task = progress.current
    state = {"in_review": "waiting for your review",
             "needs_changes": "needs changes"}.get(progress.status[task.path], "next to generate")
    return f"Module {task.position} of {total}: {task.path} (class {task.class_name}), {state}"


def module_badge(state: str) -> str:
    text, name = MODULE_BADGES[state]
    return f'<span class="fa-mstatus fa-ms-{state}">{icon(name)}{html.escape(text)}</span>'


def module_stats_html(progress: ModuleProgress) -> str:
    """The four counts: ready, awaiting review, need changes, still to generate."""
    states = list(progress.status.values())
    total = len(progress.tasks)
    done = sum(state in ("approved", "accepted") for state in states)
    review = sum(state == "in_review" for state in states)
    changes = sum(state == "needs_changes" for state in states)
    todo = total - done - review - changes
    cards = [(f"{done} / {total}", "Modules ready", "check_circle", "good" if total and done == total else "ready"),
             (str(review), "Awaiting review", "clock", "review"),
             (str(changes), "Need changes", "alert", "changes"),
             (str(todo), "Still to generate", "code", "todo")]
    items = "".join(
        f'<div class="fa-stat fa-stat-{tone}{" fa-stat-zero" if value == "0" else ""}">'
        f'<span class="fa-stat-icon">{icon(name)}</span><div><div class="fa-stat-value">{html.escape(value)}</div>'
        f'<div class="fa-stat-label">{html.escape(label)}</div></div></div>'
        for value, label, name, tone in cards)
    return f'<div class="fa-stat-wrap"><div class="fa-stats">{items}</div></div>'


def _module_row(scope: str, index: int, path: str, state: str, description: str, facts: list[tuple[str, str]],
                meta: list[str], extra: bool) -> str:
    """One module: a clickable row (chevron, status, path, description) and its detail panel."""
    toggle = f"fa-mod-{scope}-{index}"
    rows = "".join(f"<dt>{html.escape(k)}</dt><dd>{v}</dd>" for k, v in facts)
    return (f'<div class="fa-mod{" fa-mod-extra" if extra else ""}">'
            f'<input type="checkbox" class="fa-mod-tg" id="{toggle}" aria-label="Details of {html.escape(path)}">'
            f'<label class="fa-mod-row" for="{toggle}">{module_badge(state)}'
            f'<span class="fa-mod-path">{html.escape(path)}</span>'
            f'<span class="fa-mod-desc">{html.escape(description)}</span></label>'
            f'<div class="fa-mod-detail"><div class="fa-meta-strip">{"".join(meta)}</div>'
            f'<dl class="fa-mod-facts">{rows}</dl></div></div>')


def module_progress_html(progress: ModuleProgress, scope: str = "p4", design_version: int | None = None,
                         built_on: int | None = None, notes: dict[str, str] | None = None,
                         running: bool = False) -> str:
    """The four counts, then the module overview: one row per planned module (the first four, the rest behind
    "Show all N modules"), each opening to its file, language, design version, purpose and state. Show all and
    Expand all are visually hidden checkboxes: they change only the page, never the workspace. `scope` keeps the
    checkbox ids unique per workspace; `notes` adds, per module, the reason it needs changes."""
    from finagent.artifacts.code_compare import language_of

    total = len(progress.tasks)
    if total == 0:
        return '<div class="fa-summary-note">The approved design has no classes to implement.</div>'
    scope = re.sub(r"[^A-Za-z0-9_-]", "_", scope)
    notes = notes or {}
    names = {t.class_id: t.class_name for t in progress.tasks}
    current = progress.current.path if progress.current is not None and not progress.complete else None
    entries: list[tuple[str, str, str, list[tuple[str, str]], int | None]] = []
    for task in progress.tasks:
        state = progress.status[task.path]
        if running and state == "next":
            state = "running"
        facts = [("Purpose", html.escape(progress.purposes.get(task.path) or "No purpose recorded in the design.")),
                 ("Design class", f"{html.escape(task.class_name)} <span class=\"fa-muted\">({html.escape(task.class_id)}"
                                  f", {html.escape(task.layer)} layer)</span>"),
                 ("Requirements", html.escape(", ".join(task.requirements) or "none traced")),
                 ("Depends on", html.escape(", ".join(names.get(d, d.removeprefix("CLS-")) for d in task.depends_on)
                                            or "no other module")),
                 ("Status", html.escape(STATUS_NOTES[state]))]
        if task.path in notes:
            facts.append(("Feedback", html.escape(notes[task.path])))
        where = SOURCE_NOTES.get(state)
        if where:
            facts.append(("Source", html.escape(where)))
        version = built_on if state == "approved" and built_on is not None else design_version
        entries.append((task.path, state, progress.purposes.get(task.path) or f"class {task.class_name}", facts,
                        version))
    for path, state in [(p, "obsolete") for p in progress.obsolete] + [(p, "retiring") for p in progress.retiring]:
        entries.append((path, state, STATUS_NOTES[state], [("Status", html.escape(STATUS_NOTES[state]))], None))

    rows = []
    for index, (path, state, description, facts, version) in enumerate(entries):
        language = language_of(path)
        meta = [f'<span class="fa-meta">{icon("file")}<code>{html.escape(path)}</code></span>',
                f'<span class="fa-meta">{language_icon(language)}{html.escape(language)}</span>']
        if version is not None:
            meta.append(f'<span class="fa-meta">{icon("layers")}Design: v{version}</span>')
        hidden = index >= VISIBLE_MODULES and path != current
        rows.append(_module_row(scope, index, path, state, description, facts, meta, hidden))
    hidden_count = sum(index >= VISIBLE_MODULES and entry[0] != current for index, entry in enumerate(entries))

    done = sum(progress.status[t.path] in ("approved", "accepted") for t in progress.tasks)
    tools = [f'<span class="fa-mods-summary">{done} of {total} ready</span>',
             f'<label class="fa-mods-btn fa-mods-btn-all" for="fa-mods-all-{scope}"><span class="fa-on">Expand all'
             '</span><span class="fa-off">Collapse all</span></label>']
    if hidden_count:
        tools.append(f'<label class="fa-mods-btn fa-mods-btn-more" for="fa-mods-more-{scope}">'
                     f'<span class="fa-on">Show all {len(entries)} modules</span>'
                     '<span class="fa-off">Show fewer modules</span></label>')
    return (module_stats_html(progress)
            + f'<div class="fa-mods-wrap">'
            f'<input type="checkbox" class="fa-mods-tg fa-mods-all" id="fa-mods-all-{scope}" aria-label="Expand all modules">'
            + (f'<input type="checkbox" class="fa-mods-tg fa-mods-more" id="fa-mods-more-{scope}" '
               'aria-label="Show all modules">' if hidden_count else "")
            + f'<div class="fa-mods-head"><span class="fa-mods-title">{icon("layers")}Module overview</span>'
            f'<span class="fa-mods-tools">{"".join(tools)}</span></div>'
            f'<div class="fa-mods-note">{html.escape(module_head(progress))}</div>'
            f'<div class="fa-mods">{"".join(rows)}</div></div>')


def review_row_html(progress: ModuleProgress, path: str) -> str:
    """The header of the module review panel: the same badge, path and purpose as the module's row."""
    task = next(t for t in progress.tasks if t.path == path)
    state = progress.status[path]
    title = "Review this module" if state == "in_review" else "This module needs changes"
    return (f'<div class="fa-review-row"><span class="fa-review-row-title">{title} · module {task.position} of '
            f'{len(progress.tasks)}</span>{module_badge(state)}<span class="fa-mod-path">{html.escape(path)}</span>'
            f'<span class="fa-mod-desc">{html.escape(progress.purposes.get(path) or "class " + task.class_name)}'
            '</span></div>')


def blocked_reason(progress: ModuleProgress | None, blocking: list[str], in_review: bool) -> str | None:
    """Why Generate next module cannot run now, or None."""
    if blocking:
        return f"Waiting for approval of: {', '.join(blocking)}"
    if progress is None:
        return "There is no approved design to implement yet."
    if in_review:
        return "The complete code proposal is waiting for your final review."
    if progress.in_review:
        return f"{', '.join(progress.in_review)} is waiting for your review in the Artifact tab."
    if progress.needs_changes:
        if len(progress.needs_changes) == 1:
            return f"{progress.needs_changes[0]} needs changes; regenerate it first."
        return (f"{len(progress.needs_changes)} modules need changes ({', '.join(progress.needs_changes)}); "
                "regenerate them one at a time first, starting with the one shown.")
    if progress.complete:
        return (f"{module_counts(progress).capitalize()}."
                + (" Submit the code for final review." if progress.accepted and not progress.blocked else ""))
    if not progress.tasks:
        return "The approved design has no classes to implement."
    return None


def _module_message(orchestrator, outcome: ModuleOutcome) -> ActionResult:
    task = outcome.module
    where = f"module {task.position} of {outcome.total_modules}: {task.path}" if task else ""
    if outcome.status == "staged":
        text = (f"The Developer generated {where} ({outcome.total_tokens} tokens). "
                "Its source is shown in the Artifact tab.")
        level = "success"
        if outcome.notes:
            text += ("\nAutomatic checks still see (check them before accepting):\n"
                     + "\n".join(f"- {n}" for n in outcome.notes))
            level = "warning"
    elif outcome.status == "needs_input":
        text = (f"The Developer has questions about {where}:\n"
                + "\n".join(f"- {q}" for q in outcome.questions))
        level = "warning"
    elif outcome.status == "failed":
        text = f"Generating {where} failed: {outcome.error}. Click Generate next module to try again."
        level = "error"
    else:
        text = f"All {outcome.total_modules} planned modules are approved."
        level = "info"
    _chat(orchestrator, "orchestrator", "code", text)
    return ActionResult(level=level, text=text)


class Revision(BaseModel):
    """The latest feedback round on one module (read-only)."""

    path: str
    round: int
    feedback: str
    previous: str                      # workspace path of the preserved previous version
    previous_source: str | None = None
    current_source: str | None = None  # the staged source now under review (the revision, once regenerated)


def latest_revision(workspace: Workspace, path: str) -> Revision | None:
    """The latest change request on `path` with both versions, or None if it was never sent back."""
    latest = None
    for event in ActivityLog(workspace.events_path).read():
        if (event.event == "decision" and event.artifact == "code" and event.action == MODULE_CHANGES_REQUESTED
                and event.refs and len(event.refs) > 1 and event.refs[0] == path):
            latest = event
    if latest is None:
        return None
    previous = latest.refs[1]
    match = _ROUND.search(previous)
    kept, reason = _checked(workspace, workspace.root, previous)
    previous_source = kept.read_text(encoding="utf-8") if not reason and kept.is_file() else None
    return Revision(path=path, round=int(match.group(1)) if match else 1, feedback=latest.message or "",
                    previous=previous, previous_source=previous_source,
                    current_source=read_preview(workspace, path, proposed=True))


def request_changes_action(workspace: Workspace, path: str, feedback: str) -> ActionResult:
    """Save feedback on the module in review; it becomes NEEDS CHANGES. No model call."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        outcome = ModuleGenerator(workspace, runner=None, activity_log=activity).request_changes(path, feedback)
        text = (f"Saved your feedback on module {outcome.position} of {outcome.total_modules}: {outcome.path}. "
                "It now needs changes. Click Regenerate module when you are ready; that sends a new AI request.")
        activity.record(event="chat", agent="developer", artifact="code", message=feedback.strip(),
                        action="module_feedback")
        activity.record(event="chat", agent="orchestrator", artifact="code", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not request changes")


def reopen_module_action(workspace: Workspace, path: str, feedback: str) -> ActionResult:
    """Reopen one accepted module after the final rejection; it becomes NEEDS CHANGES. No model call."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        outcome = ModuleGenerator(workspace, runner=None, activity_log=activity).reopen_module(path, feedback)
        text = (f"Reopened module {outcome.position} of {outcome.total_modules}: {outcome.path}. Its accepted "
                f"version is kept in {outcome.previous}; every other accepted module is unchanged. Click "
                "Regenerate module when you are ready; that sends a new AI request.")
        activity.record(event="chat", agent="developer", artifact="code", message=feedback.strip(),
                        action="module_feedback")
        activity.record(event="chat", agent="orchestrator", artifact="code", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not reopen the module")


def cancel_reopen_action(workspace: Workspace, path: str) -> ActionResult:
    """Withdraw a module reopen: the module is back exactly as before it. No model call."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        opened = open_reopen(workspace, path)
        restored = ModuleGenerator(workspace, runner=None, activity_log=activity).cancel_reopen(path)
        if opened is not None and opened.status == REQUIREMENT_CHANGE:
            text = (f"Kept {path} unchanged: it stays {restored} exactly as before the change request. "
                    "No AI request was made.")
        else:
            text = (f"Cancelled the reopen of {path}: it is {restored} again, exactly as before the reopen. "
                    "No AI request was made.")
        activity.record(event="chat", agent="orchestrator", artifact="code", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not cancel the reopen")


def regenerate_module_action(workspace: Workspace, path: str) -> ActionResult:
    """Rewrite only `path` with the recorded feedback (one new AI request)."""

    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        generator = ModuleGenerator(workspace, orchestrator.runner, orchestrator.activity_log)
        outcome = generator.regenerate_module(path)
        where = f"module {outcome.module.position} of {outcome.total_modules}: {path}"
        if outcome.status == "staged":
            text = (f"The Developer revised {where} ({outcome.total_tokens} tokens). Review the revised source, "
                    "then accept it or request changes again.")
            level = "success"
        elif outcome.status == "needs_input":
            text = (f"The Developer has questions about {where}:\n"
                    + "\n".join(f"- {q}" for q in outcome.questions))
            level = "warning"
        else:
            text = (f"Regenerating {where} failed: {outcome.error}. Your feedback and the previous source are "
                    "kept; click Regenerate module to try again.")
            level = "error"
        _chat(orchestrator, "orchestrator", "code", text)
        return ActionResult(level=level, text=text)

    return _safe(action, "Could not regenerate the module")


def accept_module_action(workspace: Workspace, path: str) -> ActionResult:
    """Accept the module waiting for review. No model call and no manifest change."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        outcome = ModuleGenerator(workspace, runner=None, activity_log=activity).accept_module(path)
        text = f"Accepted module {outcome.position} of {outcome.total_modules}: {outcome.path}."
        if outcome.next_module:
            # a module sent back (a P7 revision, a P5 fix) is rewritten with Regenerate module; Generate next module
            # is disabled then (December 2026 browser journey: 13 messages named the disabled button)
            button = ("Regenerate module" if outcome.next_module in changes_requested(workspace)
                      else "Generate next module")
            text += f" Next: {outcome.next_module}. Click {button} to continue."
        else:
            text += " Every planned module is accepted."
        activity.record(event="chat", agent="orchestrator", artifact="code", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not accept the module")


def submit_code_action(workspace: Workspace) -> ActionResult:
    """Submit the accepted modules for the final P4 review. No model call; nothing is approved yet."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        outcome = submit_code_proposal(workspace, activity)
        text = (f"Submitted code v{outcome.version} for the final review: {len(outcome.files)} accepted module(s)"
                + (f", retiring {', '.join(outcome.retiring)}" if outcome.retiring else "")
                + ". Approve it to write the code into the workspace and unlock P5 Testing.")
        if outcome.warnings:
            text += " Warnings: " + "; ".join(outcome.warnings)
        activity.record(event="chat", agent="orchestrator", artifact="code", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not submit the code proposal")


def retire_modules_action(workspace: Workspace, paths: list[str]) -> ActionResult:
    """Retire obsolete modules with the next code version. No model call; nothing is deleted before approval."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        retired = ModuleGenerator(workspace, None, activity).retire_obsolete(list(paths))
        text = (f"Retiring {', '.join(retired)}: its class is no longer in the approved design. It stays in the "
                "workspace until the final review approves the code, then it is removed and kept in module_history/.")
        activity.record(event="chat", agent="orchestrator", artifact="code", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not retire the modules")


def generate_module_action(workspace: Workspace) -> ActionResult:
    """Generate the next planned module with the interface's runner and gateway."""

    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        generator = ModuleGenerator(workspace, orchestrator.runner, orchestrator.activity_log)
        return _module_message(orchestrator, generator.generate_next())

    return _safe(action, "Could not generate the next module")


# ---------- P4 after a design change under approved code ----------

class DesignUpdate(BaseModel):
    """The approved code was built on an older approved design: which approved modules can be sent back."""

    built_on: int | None                                  # the design version the approved code was built on
    current: int                                          # the design version approved now
    modules: list[str] = Field(default_factory=list)      # approved modules the developer can send back
    changed: dict[str, str] = Field(default_factory=dict) # suggested: module -> why (its class changed)


def _design_at_version(workspace: Workspace, version: int | None) -> DesignModel | None:
    """The approved design/model.json of `version`, read from the latest baseline that has it (git only)."""
    if version is None:
        return None
    store = BaselineStore(workspace)
    try:
        for baseline in reversed(store.history()):
            files = store.files_at(baseline.number, ["manifest.json", "design/model.json"])
            manifest = json.loads(files.get("manifest.json") or "{}")
            if manifest.get("artifacts", {}).get("design", {}).get("approved_version") == version:
                text = files.get("design/model.json")
                return DesignModel.model_validate_json(text) if text else None
    except (BaselineError, ValueError):
        return None
    return None


def design_update(workspace: Workspace) -> DesignUpdate | None:
    """P4's way out when the design changed under approved code; None when it does not apply.

    It applies when the code is STALE, its inputs are approved and no module is open (in review or needing
    changes). Without it every planned module is approved, so Generate, Submit and Reopen are all unavailable.
    A requirement correction from P5 or an active P7 request has its own downstream card, so it is left to them.
    """
    from finagent.orchestrator.maintenance import active_request
    from finagent.orchestrator.requirement_fixes import pending_downstream

    manifest = workspace.load_manifest()
    if manifest.state_of("code") != ArtifactState.STALE or manifest.blocking_inputs("code"):
        return None
    if pending_downstream(workspace) is not None or active_request(workspace) is not None:
        return None
    progress = module_progress(workspace)
    if progress is None or progress.in_review or progress.needs_changes or not progress.approved:
        return None
    code, design = manifest.artifacts["code"], manifest.artifacts["design"]
    built_on = code.based_on.get("design")
    update = DesignUpdate(built_on=built_on, current=design.approved_version, modules=progress.approved)
    before, now = _design_at_version(workspace, built_on), workspace.load_design()
    if before is not None and now is not None:
        paths = {c.id: c.module_path for c in now.classes}
        for change in compare_designs(before, now).changes:
            path = paths.get(change.key)
            if change.group == "class" and change.kind == "modified" and path in progress.approved:
                update.changed[path] = f"{change.key} changed: {'; '.join(change.details[:3])}"
    return update


def revise_for_design_action(workspace: Workspace, paths: list[str], note: str = "") -> ActionResult:
    """Send the chosen approved modules back to the Developer for the new design. No model call: each becomes
    NEEDS CHANGES (code STALE -> DRAFT) and goes through Regenerate, Accept and the final review as usual."""

    def action() -> ActionResult:
        update = design_update(workspace)
        if update is None:
            raise ModuleGenerationError("the code is not waiting for a design update")
        if not paths:
            raise ModuleGenerationError("choose at least one module to revise")
        since = f"design v{update.built_on} to v{update.current}" if update.built_on else f"design v{update.current}"
        extra = f"\nDeveloper note: {note.strip()}" if note.strip() else ""
        feedback = {path: (f"The approved design changed ({since}) after this module was approved."
                           + (f" {update.changed[path]}." if path in update.changed else "") + extra
                           + f"\nUpdate this module so it matches the approved design v{update.current}; keep its "
                           "public interface unless the design changed it.")[:MAX_FEEDBACK_CHARS] for path in paths}
        activity = ActivityLog(workspace.events_path)
        ModuleGenerator(workspace, None, activity).send_back_for_change(feedback, refs=[f"design-v{update.current}"])
        text = (f"Sent {', '.join(paths)} back to the Developer for {since}. Each is NEEDS CHANGES: click Regenerate "
                "module (a paid AI request), accept it, then submit the code for the final review. "
                "No AI request was made now; every other module stays approved.")
        activity.record(event="chat", agent="orchestrator", artifact="code", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not send the modules back")
