"""Module-by-module code generation: the Developer implements exactly one planned module per call.

generate_next():
  1. checks the gates: requirements and design approved, no complete code proposal waiting for
     review, and no generated module still waiting for the developer's review;
  2. takes the next module from the plan derived from the approved design (module_plan.py);
  3. runs the Developer with only that module's context: its class design, relations, the
     requirements it traces (with acceptance criteria) and the interfaces of its dependencies,
     including their approved source;
  4. accepts exactly one complete Python file at the planned path; the result schema enforces this,
     so the runner can ask the model to fix a wrong reply within the step limit;
  5. checks the staging path for symbolic links and stages the file. Nothing is executed or imported.

accept_module() is the developer's module-level acceptance: the accepted source stays in staging (it
becomes part of the complete code proposal) and a "module_accepted" decision with the file's SHA-256 is
recorded in the workspace's activity log, so acceptance survives reruns and restarts. An acceptance only
counts while the staged file still has that hash. No model call, no manifest change.

request_changes() records the developer's feedback on the module in review as a
"module_changes_requested" decision and keeps a copy of the reviewed source in module_history/ (outside
staging, so it is never part of the proposal). The module is then NEEDS CHANGES: neither in review nor
accepted, and generate_next() refuses to move on. No model call. regenerate_module() is the explicit,
paid step: the Developer rewrites only that module, with the previous source and the feedback in its
context; on success the revision is staged for another review, on failure the previous source and the
feedback stay as they were.

reopen_module() (Step C-2b) is the way back to an accepted module after the final P4 review rejected the
assembled proposal: the developer picks one accepted module and gives feedback. It is recorded exactly like
a change request (same decision, same module_history/ copy and round numbering), so the module becomes
NEEDS CHANGES and the existing regenerate_module() / accept_module() / submit_code_proposal() steps take it
from there. Every other accepted module keeps its staged source and its acceptance; no model call is made.
Only one module is open at a time: reopening is refused while another module is in review or needs changes.

send_back_approved() is the way back from P5: a test failure sends one module of the approved code back to
the Developer. Its approved source is staged as the version under revision, recorded as a change request
(status "test_failure", with the test run and test as extra refs) and code starts a new DRAFT version. The
module is then NEEDS CHANGES and goes through Regenerate, Accept, Submit and the final Approve like any other;
every other approved module stays approved code in the workspace. A planned module that has a staged
revision is never counted as approved (approved_paths), so the revision is what gets submitted.

send_back_for_change() is the way back after a corrected requirement made the code STALE: the developer sends
the affected approved modules back together (status "requirement_change", with the requirement and the change
request as extra refs), each with its own feedback. They are regenerated, accepted and submitted one by one with
the same steps; every other approved module stays approved code, untouched.

The code artifact stays DRAFT while modules are generated and accepted: neither is a phase approval, and
the existing Approve button (shown only for IN_REVIEW) cannot approve the phase. A failed module
leaves the manifest and every earlier file untouched.
Only one code run per workspace at a time (run_lock.py).
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from finagent.agents.definitions import build_system_prompt
from finagent.agents.results import CodeProposal
from finagent.agents.runner import AgentRunner, AgentSpec
from finagent.artifacts.code_compare import _checked, is_code_path, read_preview
from finagent.artifacts.design import DesignClass, DesignModel
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, WorkspaceError, atomic_write_text, file_sha256
from finagent.llm.gateway import MAX_TOKENS_CEILING
from finagent.orchestrator.activity import ActivityEvent, ActivityLog
from finagent.orchestrator.code_checks import conformance_findings_for, fin_lint, safety_findings
from finagent.orchestrator.code_contracts import Constructor, constructors, contract_problems, review_notes
from finagent.orchestrator.context import public_api
from finagent.orchestrator.module_plan import (ModulePlan, ModuleTask, build_module_plan, entry_class,
                                               is_exception_class, next_task)
from finagent.orchestrator.orchestrator import MODULES_KEPT, SUBMISSION_EVENTS, OrchestratorError
from finagent.orchestrator.run_lock import RunLocked, run_lock

MODULE_MAX_TOKENS = MAX_TOKENS_CEILING   # ample room for one complete module; also the repair ceiling
MODULE_MAX_STEPS = 4                     # the first reply plus up to three corrections
NOTE_ROUNDS = 1                          # in-run corrections asked for review notes (contract problems: always)
SOURCE_LINES = 20_000                    # dependency source shown in full up to this many lines (beyond: marked cut)
DEPENDENCY_SOURCE_BUDGET = 60_000        # characters of dependency source shown in full; the rest as public API
MODULE_STAGED = "module_staged"
MODULE_ACCEPTED = "module_accepted"
MODULE_CHANGES_REQUESTED = "module_changes_requested"
MODULE_REOPENED = "reopened"             # status of a change request on an accepted module (Step C-2b)
MODULE_REOPEN_CANCELLED = "module_reopen_cancelled"   # the reopen was withdrawn: the module is as before it
TEST_FAILURE = "test_failure"            # status of a change request on approved code, sent back from P5
REQUIREMENT_CHANGE = "requirement_change"  # status of a change request on approved code after a requirement change
HISTORY_DIR = "module_history"           # earlier versions of modules sent back for changes
MODULE_RETIREMENT = "module_retirement"  # an obsolete module chosen for removal with the code version under revision
MODULE_RETIRED = "module_retired"        # removed at the code approval; its source is kept in module_history/
MAX_FEEDBACK_CHARS = 4000                # the activity log keeps messages up to this length
IMPORT_RULE = "Import other project modules as 'from src.<module> import <Class>', e.g. from src.expense import Expense."

MODULE_RULES = [
    "Implement exactly one module per reply: the file under 'Module to implement', at exactly that path, "
    "as the only entry in result.files.",
    "Write the complete, working Python source: every attribute and method the design gives this class, "
    "with real implementations. No placeholders, no TODOs, no '...' or 'pass' instead of logic.",
    "Use the class, method and parameter names and types exactly as in the design, with type hints everywhere.",
    IMPORT_RULE,
    "Use the dependencies only through the interfaces and APIs shown in the context; do not redefine them. "
    "Those APIs are exact: call the attributes and methods they list, and never probe for alternatives with "
    "getattr/hasattr or lists of possible names.",
    "Every design class lives in its own module (see 'Classes of the design'). Never define a class with the "
    "name of another design class here, not even a small exception class: import it from its module, also "
    "when that module is generated after this one.",
    "Money uses Decimal, never float. Never call datetime.now() or date.today() inside calculations; "
    "receive as_of_date as a parameter instead.",
    "Validation never changes what the user entered: a value with more decimals than allowed, out of range or "
    "malformed is rejected with a message, never rounded or clipped silently. Rounding applies to computed "
    "results only (a product, a conversion, a sum), at the step the requirements name.",
    "Use only the Python standard library plus streamlit, pytest and requests; never subprocess, eval, exec, "
    "os.system or file deletion.",
    "Stored data: a missing data file means no data yet; an existing file that cannot be read or parsed raises "
    "an error that names the file, and is never overwritten or silently replaced by empty data.",
    "A method that returns a value says in its docstring exactly what it returns, as the design's method description "
    "states ('Returns the path of the written CSV file.'); return exactly that, so the Tester (who sees the docstrings "
    "but not the bodies) and the callers agree on it.",
    "Docstrings name the requirement IDs each class or method implements; text shown to the user never does: "
    "error messages and labels speak the user's language and name records by their business identifiers (invoice "
    "number, client name), never by requirement IDs or internal ids.",
    "When the user types a path to write to, ask for a file name (e.g. 'Target CSV file [report.csv]:') and check "
    "it before anything is written: if it is an existing directory, reject it with a clear message such as "
    "'Please enter a file name, not a directory.' (never pick a file name for the user). Messages shown to the user "
    "are plain sentences: never show raw exception text or an internal path such as a temporary file.",
    "Write an `if __name__ == \"__main__\":` block only in the module the context names as the entry point of the "
    "application (when it names none: only in the user-interface module no other class uses); every other module "
    "only defines its class and never runs anything when executed.",
    "You have no tools: never reply with action 'tool'. Reply with 'final', or 'ask_user' if the design "
    "or the requirements leave a real ambiguity.",
]


UI_MODULE_RULES = [
    "This is a user interface module: it must make every user action of its requirements possible on screen. "
    "Each action (create, edit, delete, record, issue, cancel, ...) has a form or button that calls the handler; "
    "a handler that no widget calls is a missing feature.",
    "Page hierarchy: st.header title, one st.caption line saying what the page is for (with the as-of date when "
    "figures depend on it), the kept message, then the summary (st.metric), then the main table or chart, then the "
    "actions. Several actions on the same records go into st.tabs (for example Add | Edit | Delete) or "
    "st.expander, never a long column of forms. Inputs are grouped in st.form with a clear submit label; money "
    "is typed as text and parsed with Decimal; the services' validation messages are shown with st.error.",
    "After every action that changes data, keep its success or error message in st.session_state and call "
    "st.rerun(), then show the kept message at the top of the page, so the page and the message update at once.",
    "Financial formatting, the same on every page: numbers stay numbers. A table column of money holds the "
    "Decimal amount, its currency goes in the column header ('Outstanding (CHF)') or in a Currency column next to "
    "it when rows differ, and it is shown with column_config={'Outstanding (CHF)': "
    "st.column_config.NumberColumn(format='%,.2f')}, so it aligns right, sorts as a number and shows thousands "
    "separators and a minus sign for negative values. Key figures: st.metric('Total (CHF)', amount, "
    "format='%,.2f'). In sentences: f'{amount:,.2f} {currency}'. Use the decimal places the requirements give "
    "(2 unless stated), ISO currency codes (not symbols) whenever more than one currency exists, dates as date "
    "values or YYYY-MM-DD, percentages with one decimal.",
    "Tables: st.dataframe(rows, hide_index=True, width='stretch') with readable column names, in a meaningful "
    "order (newest or largest first). Never show internal ids (UUIDs) to the user: show business identifiers "
    "such as numbers and names, and select records by them.",
    "Charts answer one question a table answers less well (a comparison, a share, a trend); never chart a single "
    "number, figures the key figures above already show, or the same breakdown twice. Pass rows with x=, y= and sort=False, in a meaningful order (natural "
    "order such as aging buckets or months, largest first for rankings): st.bar_chart sorts categories "
    "alphabetically otherwise. Chart balances and amounts only as values >= 0 (split a balance into its parts, "
    "for example overdue and not yet due, stacked with y=[...]); when every value is zero or there is only one "
    "category, show st.info or a metric instead of an empty or negative axis. Name the axes (x_label, y_label "
    "with the currency). Long category names (clients, accounts) go in a table with the share as "
    "st.column_config.ProgressColumn, not in a bar chart that cuts the labels off. float() only at the chart call.",
    "Dashboards, top to bottom: key figures as st.metric(..., border=True) in st.columns (four per row, at most "
    "two rows): totals, the amount at risk with its share, counts of items that need action, recent activity, "
    "each with its context as delta text (delta_color='off', delta_arrow='off'); then at most two charts side by "
    "side; then a ranked table (largest first, top 10); then the list of items that need action. When there is "
    "no data yet, say what to do next with st.info instead of empty charts.",
    "Destructive actions (delete, void, cancel) need a confirmation checkbox. When there is no data yet, say what "
    "to do next with st.info.",
    "The application's entry module calls st.set_page_config(page_title=<the product name>, layout='wide') as its "
    "first Streamlit call and starts the app at the end with if __name__ == '__main__': (Streamlit runs the file "
    "as __main__). Use the product name from the context, never 'FinAgent Studio'. It owns only the sidebar "
    "(product name, shared inputs such as the as-of date, navigation as st.radio with the overview first) and "
    "calls the page: a page's own inputs are drawn by the page, so no input appears twice. Its build method "
    "creates the repositories and services without any Streamlit call.",
    "Pass the as-of date the caller gives; only the entry module may use date.today(), as a date input default.",
]


ENTRY_POINT_NOTE = (
    "This module starts the application, and it is the only one that does. After the class, define main(): it "
    "creates the objects the application needs (repositories, services and the other user-interface classes, with "
    "the constructor arguments their interfaces show) and starts this class. End the module with\n"
    "if __name__ == \"__main__\":\n    main()\n"
    "P6 Deployment starts the application by running this module.")


class ModuleGenerationError(OrchestratorError):
    """The next module cannot be generated in the current state."""


class AcceptOutcome(BaseModel):
    """What happened when the developer accepted a module."""

    path: str
    position: int
    total_modules: int
    next_module: str | None = None     # the module Generate next module will create, if any


class ChangeRequestOutcome(BaseModel):
    """What happened when the developer requested changes to a module."""

    path: str
    position: int
    total_modules: int
    previous: str                      # workspace path of the preserved previous version


class ModuleReview(BaseModel):
    """The developer's latest review decision on one module, from the activity log."""

    state: Literal["staged", "accepted", "changes_requested"]
    digest: str | None = None          # SHA-256 of the source the decision was about
    feedback: str | None = None        # for changes_requested
    previous: str | None = None        # for changes_requested: preserved copy in module_history/


class ModuleOutcome(BaseModel):
    """What happened when the next module was requested."""

    status: Literal["staged", "needs_input", "failed", "complete"]
    module: ModuleTask | None = None
    total_modules: int = 0
    staged: str | None = None
    run_id: str | None = None
    steps: int = 0
    total_tokens: int = 0
    questions: list[str] = Field(default_factory=list)
    error: str | None = None
    notes: list[str] = Field(default_factory=list)     # review notes the staged source still has (code_contracts)


ACTION_VERBS = ("create", "add", "update", "edit", "delete", "remove", "record", "issue", "void", "cancel", "set",
                "save", "submit", "register", "approve", "reject", "close", "reopen", "archive", "import", "pay",
                "mark", "assign", "rename", "change", "apply", "allocate", "post", "reverse", "write_off")


def ui_actions(model: DesignModel, task: ModuleTask) -> list[tuple[str, str, list[str]]]:
    """The data-changing service methods a UI module should offer on screen: (service, method, requirement IDs)
    for each method of a service it depends on whose name is an action verb and whose requirements this UI class
    also traces. Trial #2: views without client edit, line removal, draft deletion or rate edit were sent back by
    hand; the design listed those methods on the services only."""
    if task.layer != "ui":
        return []
    by_id = {c.id: c for c in model.classes}
    view = by_id.get(task.class_id)
    if view is None:
        return []
    traces = set(view.traces) | {t for m in view.methods for t in m.traces}
    found = []
    for dependency in task.depends_on:
        service = by_id.get(dependency)
        if service is None or service.layer != "service":
            continue
        for method in service.methods:
            shared = sorted((set(method.traces) or set(service.traces)) & traces)
            if shared and any(method.name == verb or method.name.startswith(verb + "_") for verb in ACTION_VERBS):
                found.append((service.name, method.name, shared))
    return found


def missing_actions(source: str, actions: list[tuple[str, str, list[str]]]) -> list[str]:
    """A note for the actions of ui_actions() that the source never calls."""
    called = set(re.findall(r"\.([A-Za-z_]\w*)\s*\(", source))
    missing = [f"{service}.{method} ({', '.join(traces)})" for service, method, traces in actions
               if method not in called]
    if not missing:
        return []
    return [f"the user cannot do these on screen: {', '.join(missing)}; add a form or button that calls each "
            "(the requirements need them)"]


def module_result_schema(path: str, known: dict[str, Constructor] | None = None, layer: str = "",
                         note_rounds: int = 0,
                         actions: list[tuple[str, str, list[str]]] | None = None,
                         required: tuple[str, list[str]] | None = None,
                         local: frozenset[str] = frozenset()) -> type[CodeProposal]:
    """CodeProposal restricted to exactly one syntactically valid Python file at `path`. With `known` (the
    constructors of the other project modules), calls that cannot match a real constructor are refused too, so
    the Developer corrects them in the same run (see code_contracts). With note_rounds > 0 the first
    `note_rounds` replies that have review notes (requirement IDs in user text, guessed names, actions without
    a widget) are sent back once each; after that the notes no longer block and go to the reviewer instead, so a
    heuristic never stops a run. With `required` (the design class and its methods) the module must define them
    (conformance_check), and dangerous calls or imports are always refused (safety_scan); both are corrected in
    the same run. fin_lint notes join the review notes."""
    rounds = {"left": note_rounds}

    class ModuleProposal(CodeProposal):
        @model_validator(mode="after")
        def one_planned_module(self) -> "ModuleProposal":
            paths = [f.path for f in self.files]
            if paths != [path]:
                raise ValueError(f"result.files must contain exactly one file, {path}; got {', '.join(paths)}")
            try:
                ast.parse(self.files[0].content, filename=path)
            except SyntaxError as exc:
                raise ValueError(f"{path} is not valid Python: line {exc.lineno}: {exc.msg}") from None
            except ValueError as exc:
                raise ValueError(f"{path} is not valid Python: {exc}") from None
            problems = contract_problems(self.files[0].content, known or {})
            if problems:
                raise ValueError(f"{path} calls project classes with arguments that do not match their real "
                                 f"constructors (see the APIs in the context): {'; '.join(problems[:8])}. "
                                 "Fix every such call")
            source = self.files[0].content
            unsafe = safety_findings(source)
            if unsafe:
                raise ValueError(f"{path} uses calls or imports a generated application must not use: "
                                 f"{'; '.join(unsafe[:8])}. Remove them and reply with the complete file")
            from finagent.orchestrator.deployment import ALLOWED_PACKAGES, third_party_imports  # deployment's rule
            refused = sorted(third_party_imports({path: source}) - set(ALLOWED_PACKAGES) - local)
            if refused:
                raise ValueError(f"{path} imports {', '.join(refused)}, which the deployment refuses: only "
                                 f"{', '.join(sorted(ALLOWED_PACKAGES))} and the standard library are allowed. "
                                 "Remove them and reply with the complete file")
            if required is not None:
                missing = conformance_findings_for(required[0], required[1], path, source)
                if missing:
                    raise ValueError(f"{missing}. The code must follow the approved design: define it exactly as "
                                     "in the design interface and reply with the complete file")
            notes = (review_notes(source, layer) + fin_lint(source, layer) + missing_actions(source, actions or [])
                     if rounds["left"] > 0 else [])
            if notes:
                rounds["left"] -= 1
                raise ValueError(f"{path} needs these fixes before review: {'; '.join(notes)}. Reply again with "
                                 "the complete corrected file")
            return self

    ModuleProposal.__name__ = "ModuleProposal"
    return ModuleProposal


def module_spec(task: ModuleTask, known: dict[str, Constructor] | None = None,
                actions: list[tuple[str, str, list[str]]] | None = None,
                methods: list[str] | None = None, local: frozenset[str] = frozenset()) -> AgentSpec:
    """The Developer, restricted to one module: no tools, one-file result schema (with the contract, conformance
    and safety checks and one correction round for review notes)."""
    schema = module_result_schema(task.path, known, task.layer, NOTE_ROUNDS, actions,
                                  None if methods is None else (task.class_name, methods), local)
    rules = MODULE_RULES + (UI_MODULE_RULES if task.layer == "ui" else [])
    prompt = build_system_prompt(
        "Developer", "implement one Python module of the approved design per reply, completely.",
        (), rules, schema)
    return AgentSpec(name="developer", system_prompt=prompt, tools=(), result_schema=schema,
                     max_steps=MODULE_MAX_STEPS, max_tokens=MODULE_MAX_TOKENS, reasoning_effort="high")


def _interface(design_class: DesignClass) -> str:
    lines = [f"{design_class.kind} {design_class.name} ({design_class.layer}) in {design_class.module_path}"]
    if design_class.values:
        lines.append(f"  values: {', '.join(design_class.values)}")
    lines += [f"  {a.name}: {a.type}" for a in design_class.attributes]
    lines += [f"  def {m.signature()}" for m in design_class.methods]
    return "\n".join(lines)


def mentioned_classes(model: DesignModel, design_class: DesignClass) -> list[str]:
    """IDs of the other design classes named anywhere in this class's design (for example a method description
    "raises ValidationError"), in design order: not every use of a class is a relation or a type."""
    text = design_class.model_dump_json(by_alias=True)
    return [c.id for c in model.classes
            if c.id != design_class.id and re.search(rf"(?<![A-Za-z0-9_]){re.escape(c.name)}(?![A-Za-z0-9_])", text)]


def _class_index(model: DesignModel) -> str:
    return "\n".join(f"{c.name}: {c.module_path} ({c.kind}, {c.layer})" for c in model.classes)


def _requirements(document: RequirementsDocument | None, ids: list[str]) -> tuple[str, list[str]]:
    if document is None or not ids:
        return "", list(ids)
    known = set(document.ids())
    items = [{"id": r.id, "title": r.title, "statement": r.statement,
              "acceptance": [c.model_dump() for c in r.acceptance],
              "examples": [e.model_dump(exclude_none=True) for e in r.examples]}
             for r in document.requirements if r.id in ids]
    return json.dumps(items, indent=2, ensure_ascii=False), [i for i in ids if i not in known]


def _feedback(feedback: str | None) -> str:
    """The developer's feedback on a module: required and bounded (the activity log keeps it whole)."""
    text = (feedback or "").strip()
    if not text:
        raise ModuleGenerationError("describe the changes you want before sending the module back")
    if len(text) > MAX_FEEDBACK_CHARS:
        raise ModuleGenerationError(f"feedback is limited to {MAX_FEEDBACK_CHARS} characters")
    return text


def module_reviews(workspace: Workspace) -> dict[str, ModuleReview]:
    """Module path -> the latest review decision on it (staged, accepted or changes requested)."""
    reviews: dict[str, ModuleReview] = {}
    for event in ActivityLog(workspace.events_path).read():
        if event.event != "decision" or event.artifact != "code" or not event.refs:
            continue
        path = event.refs[0]
        if event.action == MODULE_STAGED:
            reviews[path] = ModuleReview(state="staged")
        elif event.action == MODULE_ACCEPTED and event.observation:
            reviews[path] = ModuleReview(state="accepted", digest=event.observation)
        elif event.action == MODULE_CHANGES_REQUESTED:
            reviews[path] = ModuleReview(state="changes_requested", digest=event.observation,
                                         feedback=event.message,
                                         previous=event.refs[1] if len(event.refs) > 1 else None)
        elif event.action == MODULE_REOPEN_CANCELLED:
            if event.observation:                       # accepted again, exactly as before the reopen
                reviews[path] = ModuleReview(state="accepted", digest=event.observation)
            else:                                       # approved code again: no review of this version is open
                reviews.pop(path, None)
    return reviews


def open_reopen(workspace: Workspace, path: str) -> ActivityEvent | None:
    """The reopen of `path` still in progress (its module is not accepted again or cancelled since), else None.

    Rounds after the reopen (request changes again, a regenerated version in review) belong to the same reopen. A
    module a P7 change request sent back (status REQUIREMENT_CHANGE) counts too: the impact analysis is cautious and
    sent 13 modules back for a display-only fix, validation_error.py among them, with no way to keep one as approved
    (December 2026 browser run); cancelling restores the approved version exactly."""
    found = None
    for event in ActivityLog(workspace.events_path).read():
        if event.event != "decision" or event.artifact != "code" or not event.refs or event.refs[0] != path:
            continue
        if event.action == MODULE_CHANGES_REQUESTED and event.status in (MODULE_REOPENED, REQUIREMENT_CHANGE):
            found = found or event                      # the first round of this reopen keeps the source before it
        elif event.action in (MODULE_ACCEPTED, MODULE_REOPEN_CANCELLED):
            found = None
    return found


def accepted_modules(workspace: Workspace) -> dict[str, str]:
    """Module path -> SHA-256 of the staged source the developer accepted (latest decision wins).

    Staging the module again or requesting changes withdraws an earlier acceptance.
    """
    return {path: review.digest for path, review in module_reviews(workspace).items()
            if review.state == "accepted" and review.digest}


def changes_requested(workspace: Workspace) -> dict[str, ModuleReview]:
    """Modules whose latest review decision is a change request (NEEDS CHANGES)."""
    return {path: review for path, review in module_reviews(workspace).items()
            if review.state == "changes_requested"}


def submission_blocked(workspace: Workspace) -> list[str]:
    """Why the complete proposal (every module accepted) cannot be submitted, for example nothing starts the app:
    whole-application problems no single module review sees. Reopening the module that needs the fix is then the
    way forward, as after a final rejection. Empty while the code is not DRAFT or a module is still open."""
    if workspace.load_manifest().state_of("code") != ArtifactState.DRAFT:
        return []
    from finagent.orchestrator.code_assembly import check_assembly   # code_assembly imports this module
    check = check_assembly(workspace)
    return [] if check.unresolved else list(check.problems)


def final_rejection(workspace: Workspace) -> ActivityEvent | None:
    """The rejection of an assembled code proposal, if it is the latest final-review decision on code.

    Read from the persisted decision log, so it survives restarts. None when code is not DRAFT, or when
    the latest submission, rejection or approval of code is anything else (for example a new submission).
    """
    if workspace.load_manifest().state_of("code") != ArtifactState.DRAFT:
        return None
    for event in reversed(ActivityLog(workspace.events_path).read()):
        if event.event == "decision" and event.artifact == "code" and event.action in SUBMISSION_EVENTS:
            return event if event.action == "reject" and event.status == MODULES_KEPT else None
    return None


def accepted_paths(workspace: Workspace) -> set[str]:
    """Accepted modules whose staged source is still exactly the accepted one."""
    valid = set()
    for path, digest in accepted_modules(workspace).items():
        staged = workspace.staging_dir / path
        if staged.is_file() and not staged.is_symlink() and file_sha256(staged) == digest:
            valid.add(path)
    return valid


def module_context(workspace: Workspace, model: DesignModel, document: RequirementsDocument | None,
                   plan: ModulePlan, task: ModuleTask, accepted: set[str] | frozenset[str] = frozenset()) -> str:
    """Only what this one module needs: its design, relations, requirements and dependency interfaces.

    A dependency's source comes from its accepted (staged) version if it has one, else from approved code.
    """
    design_class = model.get_class(task.class_id)
    sections = [
        ("Module to implement", f"{task.position} of {len(plan.tasks)}: {task.path} (class {task.class_name}, "
                                f"layer {task.layer})"),
        ("Product", (document.project if document is not None and document.project else workspace.project)
         + " (the name the application shows to its users)"),
        ("Design of this class", json.dumps(design_class.model_dump(by_alias=True, exclude_none=True),
                                            indent=2, ensure_ascii=False)),
        ("Classes of the design (one module each; import a class from its module, never redefine it)",
         _class_index(model)),
    ]
    if entry_class(model) == task.class_id:
        sections.append(("Entry point of the application", ENTRY_POINT_NOTE))
    relations = [f"{r.source} -> {r.target} ({r.kind}{', ' + r.label if r.label else ''})"
                 for r in model.relations if task.class_id in (r.source, r.target)]
    if relations:
        sections.append(("Design relations of this class", "\n".join(relations)))
    details, unknown = _requirements(document, task.requirements)
    if details:
        sections.append(("Requirements this module implements (acceptance criteria and worked examples)", details))
    if unknown:
        sections.append(("Requirement IDs traced in the design but not found", ", ".join(unknown)))
    mentioned = [c for c in mentioned_classes(model, design_class) if c not in task.depends_on]
    sources = {}
    for dependency_id in [*task.depends_on, *mentioned]:
        path = model.get_class(dependency_id).module_path
        sources[dependency_id] = read_preview(workspace, path, proposed=path in accepted, max_lines=SOURCE_LINES)
    in_full = _full_sources(sources)
    for dependency_id in [*task.depends_on, *mentioned]:
        dependency = model.get_class(dependency_id)
        title = (f"Dependency interface: {dependency.name}" if dependency_id in task.depends_on else
                 f"Interface of {dependency.name}, named in this class's design (import it from "
                 f"src.{dependency.module_path[4:-3]})")
        sections.append((title, _interface(dependency)))
        source = sources[dependency_id]
        if source is None:
            continue
        origin = "Accepted" if dependency.module_path in accepted else "Approved"
        if dependency_id in in_full:
            sections.append((f"{origin} source of {dependency.module_path}", source))
        else:
            sections.append((f"{origin} public API of {dependency.module_path} (its full source is left out to keep "
                             "this request small)", public_api(source) or source))
    shown = {task.class_id, *task.depends_on, *mentioned}
    exceptions = [c.id for c in model.classes if is_exception_class(c) and c.id not in shown]
    if exceptions:
        sections.append(("Exception classes of the design (raise and catch these, with exactly these constructors)",
                         _apis(workspace, model, exceptions, accepted)))
    reached = [cid for cid in _reachable(plan, [*task.depends_on, *mentioned])
               if cid not in shown and cid not in exceptions]
    if reached:
        sections.append(("Classes reached through your dependencies (their objects come back from the methods above): "
                         "public API. Use exactly these attributes and methods; never guess other names or probe "
                         "with getattr/hasattr", _apis(workspace, model, reached, accepted)))
    return "\n\n".join(f"## {title}\n{body}" for title, body in sections)


def _full_sources(sources: dict[str, str | None]) -> set[str]:
    """The dependencies shown with their full source: the smallest first, within DEPENDENCY_SOURCE_BUDGET
    characters; the others are shown as their public API (an app shell depends on every service and view,
    and their whole source made one request 200,000 characters)."""
    chosen: set[str] = set()
    used = 0
    for cid, source in sorted(((c, s) for c, s in sources.items() if s), key=lambda item: len(item[1])):
        if used + len(source) > DEPENDENCY_SOURCE_BUDGET:
            break
        chosen.add(cid)
        used += len(source)
    return chosen


def _reachable(plan: ModulePlan, start: list[str]) -> list[str]:
    """Class IDs reachable from `start` through the plan's dependencies (transitively), in plan order."""
    depends = {t.class_id: t.depends_on for t in plan.tasks}
    seen: set[str] = set()
    todo = list(start)
    while todo:
        cid = todo.pop()
        for dependency in depends.get(cid, []):
            if dependency not in seen:
                seen.add(dependency)
                todo.append(dependency)
    return [t.class_id for t in plan.tasks if t.class_id in seen]


def _apis(workspace: Workspace, model: DesignModel, class_ids: list[str], accepted: set[str] | frozenset[str]) -> str:
    """The public API of each class: from its accepted or approved source when it exists (the truth the code must
    use), else from the design. Bodies are left out, so this stays small even for a large application."""
    blocks = []
    for cid in class_ids:
        design_class = model.get_class(cid)
        path = design_class.module_path
        source = read_preview(workspace, path, proposed=path in accepted, max_lines=SOURCE_LINES)
        api = public_api(source) if source else ""
        origin = ("accepted source" if path in accepted else "approved source") if api else "design, not generated yet"
        blocks.append(f"# {path} ({origin})\n{api or _interface(design_class)}")
    return "\n\n".join(blocks)


def _definitions(tree: ast.Module) -> dict[str, str]:
    """Qualified function and method names -> their parameter lists."""
    found: dict[str, str] = {}

    def visit(nodes, prefix: str) -> None:
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                visit(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found[f"{prefix}{node.name}"] = ast.unparse(node.args)
    visit(tree.body, "")
    return found


def _messages(tree: ast.Module) -> set[str]:
    """String literals of the source that are not docstrings (user-facing messages, labels, keys)."""
    docstrings = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    return {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and id(node) not in docstrings and len(node.value.strip()) >= 12}


def _words(text: str) -> str:
    return " ".join(re.sub(r"[\"'`]", "", text).split())


def _kept(message: str, tree: ast.Module) -> bool:
    """The message is still there: its opening words appear in the revised strings, even when the revision split it
    over lines or built its numbers from constants (only the wording counts, not the layout)."""
    revised = " ".join(_words(node.value) for node in ast.walk(tree)
                       if isinstance(node, ast.Constant) and isinstance(node.value, str))
    opening = " ".join(_words(message).split()[:5])
    return opening in revised


def unrequested_changes(previous: str, revised: str) -> str | None:
    """What a revision removed or changed in the previous version, as one review note, or None. A revision should
    change only what its feedback asks (S3 Treasury run, 2026-12-07: a one-line chart fix came back with methods
    removed and messages reworded). Additions are not listed: new code is what a fix usually needs."""
    try:
        before, after = ast.parse(previous), ast.parse(revised)
    except SyntaxError:
        return None
    old, new = _definitions(before), _definitions(after)
    removed = sorted(name for name in old if name not in new)
    changed = sorted(name for name in old if name in new and old[name] != new[name])
    dropped = sorted(text for text in _messages(before) if not _kept(text, after))
    parts = []
    if removed:
        parts.append(f"removed {', '.join(removed)}")
    if changed:
        parts.append(f"changed the signature of {', '.join(changed)}")
    if dropped:
        shown = "; ".join(f'"{text[:60]}"' for text in dropped[:3])
        parts.append(f"dropped or reworded {len(dropped)} message(s): {shown}")
    if not parts:
        return None
    return ("The revision also changed what the feedback did not ask for: " + "; ".join(parts) + ". Check that "
            "these changes are intended before accepting it, or request changes again.")


class ModuleGenerator:
    """Generates the next planned module for one workspace, one call at a time."""

    def __init__(self, workspace: Workspace, runner: AgentRunner, activity_log: ActivityLog | None = None) -> None:
        self.workspace = workspace
        self.runner = runner
        self.activity_log = activity_log or ActivityLog(workspace.events_path)

    def plan(self) -> ModulePlan:
        model = self.workspace.load_design()
        if model is None:
            raise ModuleGenerationError("there is no approved design to implement")
        return build_module_plan(model)

    def approved_paths(self, plan: ModulePlan) -> set[str]:
        """Planned modules that are approved code in this workspace (final P4 approval).

        A module with a staged revision (for example one sent back from P5) is being revised, not approved.
        """
        files = self.workspace.load_manifest().files
        staged = set(self.workspace.staged_files())
        return {p for p in plan.paths if p in files and (self.workspace.root / p).is_file() and p not in staged}

    def accepted_paths(self, plan: ModulePlan) -> set[str]:
        """Planned modules the developer accepted; their source waits in staging for the final proposal."""
        return accepted_paths(self.workspace) & set(plan.paths)

    def done_paths(self, plan: ModulePlan) -> set[str]:
        """Planned modules that need no generation: approved code or accepted in module review."""
        return self.approved_paths(plan) | self.accepted_paths(plan)

    def needs_changes_paths(self, plan: ModulePlan) -> list[str]:
        """Planned modules sent back with feedback; only regenerate_module() moves them on."""
        return [p for p in plan.paths if p in changes_requested(self.workspace)]

    def pending_paths(self) -> list[str]:
        """Generated code files that are staged and still waiting for the developer's review."""
        settled = accepted_paths(self.workspace) | set(changes_requested(self.workspace))
        return sorted(p for p in self.workspace.staged_files() if is_code_path(p) and p not in settled)

    def accept_module(self, path: str) -> AcceptOutcome:
        """Accept the module waiting for review. No model call; the manifest is not changed."""
        try:
            with run_lock(self.workspace.root, "code"):
                return self._accept_module(path)
        except RunLocked as exc:
            raise ModuleGenerationError(str(exc)) from exc

    def _accept_module(self, path: str) -> AcceptOutcome:
        if self.workspace.load_manifest().state_of("code") == ArtifactState.IN_REVIEW:
            raise ModuleGenerationError("the complete code proposal is waiting for review; modules cannot change now")
        plan = self.plan()
        if path not in plan.paths:
            raise ModuleGenerationError(f"{path} is not a module of the approved design")
        if path not in self.pending_paths():
            raise ModuleGenerationError(f"{path} is not waiting for review")
        staged, reason = _checked(self.workspace, self.workspace.staging_dir, path)
        if reason:
            raise ModuleGenerationError(f"refused to accept: {reason}")
        try:
            ast.parse(staged.read_text(encoding="utf-8"), filename=path)
        except (SyntaxError, ValueError, UnicodeDecodeError) as exc:
            raise ModuleGenerationError(f"{path} is not valid Python and cannot be accepted: {exc}") from None
        task = plan.task_for(path)
        self.activity_log.record(event="decision", agent="developer", action=MODULE_ACCEPTED, artifact="code",
                                 refs=[path], observation=file_sha256(staged))
        following = next_task(plan, self.done_paths(plan))
        return AcceptOutcome(path=path, position=task.position, total_modules=len(plan.tasks),
                             next_module=following.path if following else None)

    def request_changes(self, path: str, feedback: str) -> ChangeRequestOutcome:
        """Send the module in review back with feedback. No model call; the manifest is not changed."""
        try:
            with run_lock(self.workspace.root, "code"):
                return self._request_changes(path, feedback)
        except RunLocked as exc:
            raise ModuleGenerationError(str(exc)) from exc

    def _request_changes(self, path: str, feedback: str) -> ChangeRequestOutcome:
        text = _feedback(feedback)
        if self.workspace.load_manifest().state_of("code") == ArtifactState.IN_REVIEW:
            raise ModuleGenerationError("the complete code proposal is waiting for review; modules cannot change now")
        plan = self.plan()
        if path not in plan.paths:
            raise ModuleGenerationError(f"{path} is not a module of the approved design")
        if path not in self.pending_paths():
            raise ModuleGenerationError(f"{path} is not waiting for review")
        return self._send_back(plan, path, text)

    def reopen_module(self, path: str, feedback: str) -> ChangeRequestOutcome:
        """Reopen one module after the final P4 review rejected the assembled proposal.

        No model call, no manifest change. The module (accepted for this proposal, or approved code outside a
        revision) becomes NEEDS CHANGES with the feedback; every other module, the revision history and the
        staged sources stay exactly as they were.
        """
        try:
            with run_lock(self.workspace.root, "code"):
                return self._reopen_module(path, feedback)
        except RunLocked as exc:
            raise ModuleGenerationError(str(exc)) from exc

    def _reopen_module(self, path: str, feedback: str) -> ChangeRequestOutcome:
        text = _feedback(feedback)
        if self.workspace.load_manifest().state_of("code") == ArtifactState.IN_REVIEW:
            raise ModuleGenerationError("the complete code proposal is waiting for review; reject it before "
                                        "reopening a module")
        if final_rejection(self.workspace) is None and not submission_blocked(self.workspace):
            raise ModuleGenerationError("an accepted module can only be reopened after the final code review "
                                        "rejected the assembled proposal, or while the complete proposal cannot "
                                        "be submitted")
        plan = self.plan()
        if path not in plan.paths:
            raise ModuleGenerationError(f"{path} is not a module of the approved design")
        open_modules = self.pending_paths() + self.needs_changes_paths(plan)
        if open_modules:
            raise ModuleGenerationError(f"{', '.join(open_modules)} is still open; accept it before reopening "
                                        "another module")
        if path in self.approved_paths(plan):
            # The final review covers the whole code: an approved module outside the rejected revision can be
            # reopened too; its approved source becomes the version under revision (kept in module_history/).
            source, reason = _checked(self.workspace, self.workspace.root, path)
            if reason:
                raise ModuleGenerationError(f"refused to read {path}: {reason}")
            self.workspace.stage(path, source.read_text(encoding="utf-8"))
        elif path not in self.accepted_paths(plan):
            raise ModuleGenerationError(f"{path} is not an accepted or approved module of this code version")
        return self._send_back(plan, path, text, status=MODULE_REOPENED)

    def cancel_reopen(self, path: str) -> str:
        """Withdraw the reopen of `path` (no model call, no manifest change): an accepted module is accepted again
        with exactly its source before the reopen; reopened approved code is approved code again (its staged copy
        is removed). A version regenerated meanwhile stays in module_history/. Returns "accepted" or "approved".

        Before, a reopen could only be finished by regenerating the module (a paid call) and accepting it again
        (December 2026 browser journey)."""
        try:
            with run_lock(self.workspace.root, "code"):
                return self._cancel_reopen(path)
        except RunLocked as exc:
            raise ModuleGenerationError(str(exc)) from exc

    def _cancel_reopen(self, path: str) -> str:
        if self.workspace.load_manifest().state_of("code") != ArtifactState.DRAFT:
            raise ModuleGenerationError("there is no code revision open in P4")
        reopen = open_reopen(self.workspace, path)
        if reopen is None:
            raise ModuleGenerationError(f"{path} is not reopened")
        digest = reopen.observation
        before, reason = _checked(self.workspace, self.workspace.root, reopen.refs[1])
        if reason or not before.is_file() or file_sha256(before) != digest:
            raise ModuleGenerationError(f"the version of {path} before the reopen is missing or changed; it cannot "
                                        "be restored")
        approved, reason = _checked(self.workspace, self.workspace.root, path)
        was_approved = (not reason and path in self.workspace.load_manifest().files and approved.is_file()
                        and file_sha256(approved) == digest)
        staged = self.workspace.staging_dir / path
        if staged.is_file() and file_sha256(staged) != digest:          # a regenerated version: keep it first
            self._keep_version(path, staged.read_text(encoding="utf-8"))
        if was_approved:
            self.workspace.discard_staged([path])
        else:
            self.workspace.stage(path, before.read_text(encoding="utf-8"))
        self.activity_log.record(event="decision", agent="developer", action=MODULE_REOPEN_CANCELLED,
                                 artifact="code", refs=[path], observation=None if was_approved else digest)
        return "approved" if was_approved else "accepted"

    def _keep_version(self, path: str, source: str) -> str:
        """Keep `source` in module_history/ under the next free round name (an earlier round is never overwritten)."""
        revision = 1
        while True:
            name = f"{HISTORY_DIR}/{path}.r{revision}"
            target, reason = _checked(self.workspace, self.workspace.root, name)
            if reason:
                raise ModuleGenerationError(f"refused to keep the version: {reason}")
            if not target.exists():
                atomic_write_text(target, source)
                return name
            revision += 1

    def send_back_approved(self, path: str, feedback: str, refs: list[str] | None = None) -> ChangeRequestOutcome:
        """Send one module of the approved code back for changes (from a P5 test failure). No model call.

        Code APPROVED -> DRAFT (a new version); only `path` becomes NEEDS CHANGES, with its approved source
        kept in module_history/. `refs` (for example the test run and the failing test) are recorded with it.
        """
        try:
            with run_lock(self.workspace.root, "code"):
                return self._send_back_approved(path, feedback, refs or [])
        except RunLocked as exc:
            raise ModuleGenerationError(str(exc)) from exc

    def _send_back_approved(self, path: str, feedback: str, refs: list[str]) -> ChangeRequestOutcome:
        text = _feedback(feedback)
        manifest = self.workspace.load_manifest()
        blocking = manifest.blocking_inputs("code")
        if blocking:
            raise ModuleGenerationError(f"cannot revise code: input(s) not approved: {', '.join(blocking)}")
        if manifest.state_of("code") != ArtifactState.APPROVED:
            raise ModuleGenerationError(f"code is {manifest.state_of('code')}; a fix can only start from approved "
                                        "code (finish the code revision already open in P4 first)")
        plan = self.plan()
        if path not in plan.paths:
            raise ModuleGenerationError(f"{path} is not a module of the approved design")
        if path not in self.approved_paths(plan):
            raise ModuleGenerationError(f"{path} is not approved code in this workspace")
        if any(is_code_path(p) for p in self.workspace.staged_files()):
            raise ModuleGenerationError("other code is staged; resolve it in P4 before sending a module back")
        source, reason = _checked(self.workspace, self.workspace.root, path)
        if reason:
            raise ModuleGenerationError(f"refused to read {path}: {reason}")
        self.workspace.stage(path, source.read_text(encoding="utf-8"))   # the version under revision
        outcome = self._send_back(plan, path, text, status=TEST_FAILURE, extra_refs=refs)
        manifest = self.workspace.load_manifest()
        manifest.start_draft("code")                                      # a new code version; nothing approved yet
        self.workspace.save_manifest(manifest)
        return outcome

    def send_back_for_change(self, feedback: dict[str, str], refs: list[str] | None = None) -> list[ChangeRequestOutcome]:
        """Send approved modules back after a requirement change (code STALE, or the DRAFT this started). No model
        call. Each path in `feedback` becomes NEEDS CHANGES with its approved source in module_history/."""
        try:
            with run_lock(self.workspace.root, "code"):
                return self._send_back_for_change(feedback, refs or [])
        except RunLocked as exc:
            raise ModuleGenerationError(str(exc)) from exc

    def _send_back_for_change(self, feedback: dict[str, str], refs: list[str]) -> list[ChangeRequestOutcome]:
        if not feedback:
            raise ModuleGenerationError("choose at least one module to revise")
        texts = {path: _feedback(text) for path, text in feedback.items()}
        manifest = self.workspace.load_manifest()
        blocking = manifest.blocking_inputs("code")
        if blocking:
            raise ModuleGenerationError(f"cannot revise code: input(s) not approved: {', '.join(blocking)}")
        state = manifest.state_of("code")
        if state not in (ArtifactState.STALE, ArtifactState.DRAFT):
            raise ModuleGenerationError(f"code is {state}; modules are sent back for a requirement change only "
                                        "while the code is STALE (or already being revised)")
        plan = self.plan()
        open_modules = self.pending_paths() + self.needs_changes_paths(plan)
        if open_modules:
            raise ModuleGenerationError(f"{', '.join(open_modules)} is still open; accept it first")
        for path in texts:
            if path not in plan.paths:
                raise ModuleGenerationError(f"{path} is not a module of the approved design")
            if path not in self.approved_paths(plan):
                raise ModuleGenerationError(f"{path} is not approved code in this workspace")
        outcomes = []
        for path, text in texts.items():
            source, reason = _checked(self.workspace, self.workspace.root, path)
            if reason:
                raise ModuleGenerationError(f"refused to read {path}: {reason}")
            self.workspace.stage(path, source.read_text(encoding="utf-8"))   # the version under revision
            outcomes.append(self._send_back(plan, path, text, status=REQUIREMENT_CHANGE, extra_refs=refs))
        if state == ArtifactState.STALE:
            manifest = self.workspace.load_manifest()
            manifest.start_draft("code")                                  # a new code version on the new inputs
            self.workspace.save_manifest(manifest)
        return outcomes

    def _send_back(self, plan: ModulePlan, path: str, text: str, status: str | None = None,
                   extra_refs: list[str] | None = None) -> ChangeRequestOutcome:
        """Keep the staged source in module_history/ and record the feedback: the module NEEDS CHANGES."""
        staged, reason = _checked(self.workspace, self.workspace.staging_dir, path)
        if reason:
            raise ModuleGenerationError(f"refused to read {path}: {reason}")
        source = staged.read_text(encoding="utf-8")
        revision = 1 + sum(1 for e in ActivityLog(self.workspace.events_path).read()
                           if e.action == MODULE_CHANGES_REQUESTED and e.refs and e.refs[0] == path)
        while True:
            previous = f"{HISTORY_DIR}/{path}.r{revision}"
            target, reason = _checked(self.workspace, self.workspace.root, previous)
            if reason:
                raise ModuleGenerationError(f"refused to keep the previous version: {reason}")
            if not target.exists():   # an earlier round is never overwritten
                break
            revision += 1
        atomic_write_text(target, source)
        self.activity_log.record(event="decision", agent="developer", action=MODULE_CHANGES_REQUESTED,
                                 artifact="code", refs=[path, previous, *(extra_refs or [])],
                                 observation=file_sha256(staged), message=text, status=status)
        task = plan.task_for(path)
        return ChangeRequestOutcome(path=path, position=task.position, total_modules=len(plan.tasks),
                                    previous=previous)

    def retire_obsolete(self, paths: list[str], refs: list[str] | None = None) -> list[str]:
        """Remove approved modules whose class left the approved design, with the next code version. No model call.

        Code STALE -> DRAFT (or the DRAFT already open). Nothing is deleted now: each module is listed in the
        final review and removed at the code approval, with its source kept in module_history/."""
        try:
            with run_lock(self.workspace.root, "code"):
                return self._retire_obsolete(list(paths), refs or [])
        except RunLocked as exc:
            raise ModuleGenerationError(str(exc)) from exc

    def _retire_obsolete(self, paths: list[str], refs: list[str]) -> list[str]:
        if not paths:
            raise ModuleGenerationError("choose at least one obsolete module to retire")
        manifest = self.workspace.load_manifest()
        blocking = manifest.blocking_inputs("code")
        if blocking:
            raise ModuleGenerationError(f"cannot revise code: input(s) not approved: {', '.join(blocking)}")
        state = manifest.state_of("code")
        if state not in (ArtifactState.STALE, ArtifactState.DRAFT):
            raise ModuleGenerationError(f"code is {state}; obsolete modules are retired while the code is STALE or "
                                        "being revised in P4")
        obsolete = obsolete_modules(self.workspace, self.plan())
        unknown = [p for p in paths if p not in obsolete]
        if unknown:
            raise ModuleGenerationError(f"{', '.join(unknown)} is not an obsolete module: its class is still in the "
                                        "approved design, or it is not approved code")
        if state == ArtifactState.STALE:
            manifest.start_draft("code")                                  # a new code version on the new inputs
            self.workspace.save_manifest(manifest)
        version = self.workspace.load_manifest().artifacts["code"].version
        retiring = set(retiring_modules(self.workspace))
        for path in paths:
            if path not in retiring:
                self.activity_log.record(event="decision", agent="developer", action=MODULE_RETIREMENT,
                                         artifact="code", version=version, refs=[path, *refs],
                                         observation=file_sha256(self.workspace.root / path))
        return paths

    def regenerate_module(self, path: str) -> ModuleOutcome:
        """Rewrite only `path`, which was sent back with feedback (a model call)."""
        try:
            with run_lock(self.workspace.root, "code"):
                return self._regenerate_module(path)
        except RunLocked as exc:
            raise ModuleGenerationError(str(exc)) from exc

    def _regenerate_module(self, path: str) -> ModuleOutcome:
        manifest = self.workspace.load_manifest()
        blocking = manifest.blocking_inputs("code")
        if blocking:
            raise ModuleGenerationError(f"cannot generate code: input(s) not approved: {', '.join(blocking)}")
        if manifest.state_of("code") == ArtifactState.IN_REVIEW:
            raise ModuleGenerationError("the complete code proposal is waiting for review; modules cannot change now")
        plan = self.plan()
        if path not in plan.paths:
            raise ModuleGenerationError(f"{path} is not a module of the approved design")
        review = changes_requested(self.workspace).get(path)
        if review is None:
            raise ModuleGenerationError(f"{path} has no requested changes; only a module sent back can be regenerated")
        if manifest.state_of("code") != ArtifactState.DRAFT:
            manifest.start_draft("code")
            self.workspace.save_manifest(manifest)

        task = plan.task_for(path)
        model = self.workspace.load_design()
        context = module_context(self.workspace, model, self.workspace.load_requirements(), plan, task,
                                 self.accepted_paths(plan))
        previous_source = None
        if review.previous:
            kept, reason = _checked(self.workspace, self.workspace.root, review.previous)
            if not reason and kept.is_file():
                previous_source = kept.read_text(encoding="utf-8")
        if previous_source is not None:
            context += f"\n\n## Previous implementation of {path} (sent back by the developer)\n{previous_source}"
        context += f"\n\n## Developer feedback to address\n{review.feedback}"
        request = (f"Revise module {task.position} of {len(plan.tasks)}: {path}. Address the developer feedback "
                   "while keeping to the design. Change only what the feedback requires: keep every other "
                   "function, method, signature and message of the previous implementation exactly as it is. "
                   "Reply with action 'final'; result.files must contain exactly this one file with its complete "
                   "revised source.")
        outcome = self._run_module(plan, task, context, request)
        if outcome.status == "staged" and previous_source is not None:
            revised = self.workspace.staging_dir / path
            note = unrequested_changes(previous_source, revised.read_text(encoding="utf-8")) \
                if revised.is_file() else None
            if note:
                outcome.notes.append(note)
        return outcome

    def generate_next(self, instruction: str | None = None) -> ModuleOutcome:
        try:
            with run_lock(self.workspace.root, "code"):
                return self._generate_next(instruction)
        except RunLocked as exc:
            raise ModuleGenerationError(str(exc)) from exc

    def _generate_next(self, instruction: str | None) -> ModuleOutcome:
        manifest = self.workspace.load_manifest()
        blocking = manifest.blocking_inputs("code")
        if blocking:
            raise ModuleGenerationError(f"cannot generate code: input(s) not approved: {', '.join(blocking)}")
        if manifest.state_of("code") == ArtifactState.IN_REVIEW:
            raise ModuleGenerationError("the complete code proposal is waiting for review; approve or reject it first")
        pending = self.pending_paths()
        if pending:
            raise ModuleGenerationError(
                f"{', '.join(pending)} is waiting for your review; accept or reject it before the next module")

        plan = self.plan()
        sent_back = self.needs_changes_paths(plan)
        if sent_back:
            raise ModuleGenerationError(
                f"{', '.join(sent_back)} needs changes; regenerate it before the next module" if len(sent_back) == 1
                else f"{', '.join(sent_back)} need changes; regenerate them before the next module")
        task = next_task(plan, self.done_paths(plan))
        if task is None:
            return ModuleOutcome(status="complete", total_modules=len(plan.tasks))

        if manifest.state_of("code") != ArtifactState.DRAFT:
            manifest.start_draft("code")
            self.workspace.save_manifest(manifest)

        model = self.workspace.load_design()
        context = module_context(self.workspace, model, self.workspace.load_requirements(), plan, task,
                                 self.accepted_paths(plan))
        request = instruction or (f"Implement module {task.position} of {len(plan.tasks)}: {task.path}. "
                                  f"Reply with action 'final'; result.files must contain exactly this one file "
                                  "with its complete source.")
        return self._run_module(plan, task, context, request)

    def _run_module(self, plan: ModulePlan, task: ModuleTask, context: str, request: str) -> ModuleOutcome:
        """One Developer run for one module; on success the file is staged for review."""
        known = self._constructors(plan, task)
        model = self.workspace.load_design()
        actions = ui_actions(model, task)
        try:
            methods = [m.name for m in model.get_class(task.class_name).methods] if model is not None else None
        except KeyError:
            methods = None
        local = frozenset(PurePosixPath(t.path).stem for t in plan.tasks)   # the project's own modules
        run = self.runner.run(module_spec(task, known, actions, methods, local), request, context=context)
        base = {"module": task, "total_modules": len(plan.tasks), "run_id": run.run_id,
                "steps": len(run.steps), "total_tokens": run.usage.total_tokens}

        if run.status == "ask_user":
            return ModuleOutcome(status="needs_input", questions=run.questions, **base)
        if run.status == "failed":
            return self._failed(task, run.error or "agent run failed", base)
        try:
            proposal = module_result_schema(task.path, known, local=local).model_validate(run.result)
        except ValidationError as exc:
            return self._failed(task, f"invalid module result: {exc.errors()[0]['msg']}", base)
        target, reason = _checked(self.workspace, self.workspace.staging_dir, task.path)
        if reason:
            return self._failed(task, f"refused to stage: {reason}", base)
        try:
            staged = self.workspace.stage(task.path, proposal.files[0].content)
        except WorkspaceError as exc:
            return self._failed(task, f"could not stage: {exc}", base)
        notes = review_notes(proposal.files[0].content, task.layer) + missing_actions(
            proposal.files[0].content, actions)
        self.activity_log.record(event="decision", agent="orchestrator", action=MODULE_STAGED,
                                 artifact="code", run_id=run.run_id, refs=[staged],
                                 observation=f"{staged} (module {task.position} of {len(plan.tasks)})"
                                 + (f"; review notes: {'; '.join(notes)}" if notes else ""))
        return ModuleOutcome(status="staged", staged=staged, notes=notes, **base)

    def _constructors(self, plan: ModulePlan, task: ModuleTask) -> dict[str, Constructor]:
        """Constructors of the other planned modules that exist: accepted (staged) or approved source."""
        accepted = self.accepted_paths(plan)
        sources = {}
        for path in plan.paths:
            if path == task.path:
                continue
            source = read_preview(self.workspace, path, proposed=path in accepted, max_lines=SOURCE_LINES)
            if source:
                sources[path] = source
        return constructors(sources)

    def _failed(self, task: ModuleTask, error: str, base: dict) -> ModuleOutcome:
        self.activity_log.record(event="decision", agent="orchestrator", action="module_failed",
                                 artifact="code", run_id=base.get("run_id"), observation=task.path, error=error)
        return ModuleOutcome(status="failed", error=error, **base)
    

# ---------- obsolete modules: classes removed from the design ----------

def imported_modules(source: str) -> set[str]:
    """Project module paths (src/<name>.py) that `source` imports; empty when it does not parse."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
            names |= {f"{node.module}.{alias.name}" for alias in node.names}
        elif isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
    return {f"src/{parts[1]}.py" for name in names if len(parts := name.split(".")) >= 2 and parts[0] == "src"}


def obsolete_modules(workspace: Workspace, plan: ModulePlan) -> list[str]:
    """Approved source modules (src/*.py) that no class of the approved design needs any more."""
    planned = set(plan.paths)
    return sorted(p for p in workspace.load_manifest().files
                  if p.startswith("src/") and p.endswith(".py") and p not in planned
                  and (workspace.root / p).is_file())


def retiring_modules(workspace: Workspace) -> list[str]:
    """Obsolete modules chosen for removal with the code version being revised (removed at its approval)."""
    manifest = workspace.load_manifest()
    record = manifest.artifacts.get("code")
    if record is None or manifest.state_of("code") not in (ArtifactState.DRAFT, ArtifactState.IN_REVIEW):
        return []
    chosen = {e.refs[0] for e in ActivityLog(workspace.events_path).read()
              if e.action == MODULE_RETIREMENT and e.version == record.version and e.refs}
    return sorted(p for p in chosen if p in manifest.files and (workspace.root / p).is_file())


def apply_retirements(workspace: Workspace, activity_log: ActivityLog) -> list[str]:
    """At the code approval: keep each retiring module in module_history/, then remove it from the workspace."""
    paths = retiring_modules(workspace)
    if not paths:
        return []
    manifest = workspace.load_manifest()
    version = manifest.artifacts["code"].version
    for path in paths:
        source, reason = _checked(workspace, workspace.root, path)
        if reason:
            raise ModuleGenerationError(f"refused to retire {path}: {reason}")
        revision = 1
        while (workspace.root / f"{HISTORY_DIR}/{path}.r{revision}").exists():   # never overwrite a round
            revision += 1
        kept = f"{HISTORY_DIR}/{path}.r{revision}"
        target, reason = _checked(workspace, workspace.root, kept)
        if reason:
            raise ModuleGenerationError(f"refused to keep {path}: {reason}")
        sha = file_sha256(source)
        atomic_write_text(target, source.read_text(encoding="utf-8"))
        source.unlink()
        manifest.files.pop(path, None)
        activity_log.record(event="decision", agent="orchestrator", action=MODULE_RETIRED, artifact="code",
                            version=version, refs=[path, kept], observation=sha,
                            why="its class is no longer in the approved design")
    workspace.save_manifest(manifest)
    return paths
