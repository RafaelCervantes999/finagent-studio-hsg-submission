"""FinAgent Studio: Streamlit interface (blueprint section 11).

Run from the project root:   streamlit run app.py
Layout: a collapsible sidebar with the brand and the P1-P7 workflow, and a main area
whose top row holds the project title, the workspace selector and New workspace.
The interface keeps no state of its own beyond the selected workspace and phase;
every view is rebuilt from the workspace files on each rerun. Styling comes from
.streamlit/config.toml and finagent/ui/theme.py; the logo from finagent/ui/brand.py.
Bordered containers carry keys from theme.CARD_KEYS so they share one card style.
"""
from __future__ import annotations

import difflib
import html
import re
import time
import unicodedata
from collections import Counter
from contextlib import nullcontext

import streamlit as st
from pydantic import ValidationError

from finagent.artifacts.workspace import Workspace, WorkspaceError
from finagent.llm.config import ConfigError, load_config
from finagent.orchestrator.changes import ChangeLog
from finagent.orchestrator.orchestrator import PHASES
from finagent.orchestrator.run_lock import active_run
from finagent.ui.brand import logo_png
from finagent.ui.code_render import nodeid_label, render_code, safe_label
from finagent.ui.design_views import render_design
from finagent.ui.modules import (
    accept_module_action,
    blocked_reason,
    cancel_reopen_action,
    design_update,
    DesignUpdate,
    generate_module_action,
    ModuleProgress,
    latest_revision,
    module_counts,
    module_progress,
    module_progress_html,
    review_row_html,
    regenerate_module_action,
    reopen_module_action,
    request_changes_action,
    retire_modules_action,
    revise_for_design_action,
    submit_code_action,
)
from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator import maintenance as maint
from finagent.orchestrator.maintenance import left_open, reproduction_problem, scope_problems
from finagent.orchestrator.trace_graph import compare_releases, drift_scan, git_diff
from finagent.ui import maintenance_flow as mflow
from finagent.ui import maintenance_views as mv
from finagent.orchestrator import auto_maintenance as auto_maint
from finagent.orchestrator.module_generation import REQUIREMENT_CHANGE, open_reopen, retiring_modules
from finagent.orchestrator.test_fixes import fix_records, open_fix
from finagent.orchestrator.test_requests import pending_test_run
from finagent.orchestrator.test_revision import active_test_revision, revision_step, run_phase_block
from finagent.orchestrator.requirement_fixes import (
    active_requirement_correction,
    affected_modules,
    candidate_requirements,
    design_approval_block,
    design_scope,
    downstream_steps,
    obsolete_code,
    pending_downstream,
)
from finagent.orchestrator.requirement_fixes import run_phase_block as requirement_block
from finagent.ui.requirement_views import (
    cancel_requirement_correction_action,
    keep_unchanged_action,
    regenerate_requirement_action,
    request_requirement_fix_action,
    requirement_feedback_action,
    revise_modules_action,
    submit_requirement_correction_action,
    update_design_action,
)
from finagent.orchestrator.test_run import approval_block as tests_approval_block
from finagent.orchestrator.test_run import stale_step as stale_tests_step
from finagent.orchestrator.test_run import (failure_line, latest_run, planned_tests, run_freshness, runner_missing,
                                           runner_python)
from finagent.ui.testing_views import (
    ROUTE_LABELS,
    can_send_failures,
    diagnose_action,
    fix_candidates,
    fix_history_html,
    regenerate_test_action,
    request_fix_action,
    resubmit_tests_action,
    cancel_revision_action,
    dismiss_request_action,
    revise_test_action,
    revision_feedback_action,
    submit_test_revision_action,
    reproduction_note,
    coverage_html,
    run_summary_html,
    test_descriptions,
    test_functions,
    test_list_html,
    tests_artifact_head_html,
    run_tests_action,
    send_failures_action,
)
from finagent.orchestrator.deployment import (
    LAUNCHER,
    TERMINAL_COMMAND,
    app_log,
    approval_block,
    deploy_check,
    deployment_history,
    deployment_status,
    export_path,
    latest_smoke,
    package_files,
    package_fingerprint,
    release_kind,
    releases,
    tested_code_block,
)
from finagent.orchestrator.demo_data import blank_status, demo_log, demo_status, load_seed, seed_problem, seed_script
from finagent.orchestrator.publishing import (
    SHARE_URL,
    PublishingError,
    PublishPlan,
    load_publishing,
    pending_cloud_request,
    publish_readiness,
    release_trace,
    suggested_repository_name,
    visibility_notes,
)
from finagent.ui.deployment_views import (
    checks_html,
    cleanup_action,
    cloud_check_html,
    confirm_rendered_action,
    create_repository_action,
    blank_health_action,
    demo_health_action,
    dismiss_cloud_request_action,
    export_action,
    health_action,
    history_html,
    launch_action,
    cloud_block,
    cloud_progress,
    cloud_steps_html,
    CLOUD_STEPS,
    env_facts_html,
    env_head_html,
    environments_block,
    environments_head_html,
    file_chips_html,
    overview_blocks_html,
    package_block,
    release_block,
    launch_blank_action,
    launch_demo_action,
    link_repository_action,
    plan_action,
    plan_html,
    prepare_deployment_action,
    publish_action,
    readiness_html,
    register_url_action,
    restart_demo_action,
    smoke_html,
    smoke_test_action,
    stop_action,
    stop_blank_action,
    stop_demo_action,
    trace_html,
    unlink_repository_action,
    verify_cloud_action,
    verify_export_action,
)
from finagent.ui.navigation import phase_nav_label
from finagent.ui.questions_view import (
    answer_placeholder,
    earlier_answers_html,
    pending_questions_note,
    questions_panel_html,
)
from finagent.artifacts.compare import load_requirements_review
from finagent.ui.review_views import render_requirements, review_card_summary
from finagent.ui.scope import (ACTIVE_KEY, MESSAGE_AT_KEY, MESSAGE_HINT_KEY, PHASE_KEY, chat_input_key, enter_workspace,
                               phase_from_url, sync_url, workspace_from_url)
from finagent.ui.navigation import (
    DESIGN_SUBTITLE,
    DESIGN_TITLE,
    PHASE_NAMES,
    nav_code,
    nav_name,
    nav_status,
    nav_views,
    phase_nav_label,
)
from finagent.ui.questions_view import answer_placeholder, earlier_answers_html, questions_panel_html
from finagent.ui.discard_views import discard_panel
from finagent.ui.review_views import render_requirements
from finagent.ui.scope import enter_workspace, recover_choice
from finagent.ui.session import (
    ActionResult,
    answer_action,
    approve_action,
    chat_action,
    design_change_action,
    discard_revision_action,
    edit_requirement_action,
    explain_element_action,
    reject_action,
    maintenance_review_block,
    maintenance_run,
    run_phase_action,
)
from finagent.ui.state import (
    AGENT_LABELS,
    WORKSPACE_SLUG,
    PhaseView,
    WorkspaceEntry,
    activity_rows,
    answers_since_instruction,
    artifact_files,
    chat_history,
    create_workspace,
    last_instruction,
    last_reject_comment,
    rejected_version,
    same_text,
    list_workspaces,
    PHASE_OF,
    next_action,
    open_change_step,
    pending_questions,
    phase_overview,
    restore_damaged_files,
    staged_files_for,
    usage_today,
    workspace_problem,
    workspaces_root,
)
from finagent.ui.theme import (
    NEXT_ACTION_KEY,
    icon,
    SIDEBAR_STATUS_STYLE,
    brand_block,
    card_header,
    inject_theme,
    meta_chips,
    sidebar_footer,
    status_css,
)
from finagent.ui.trace_views import render_traceability

st.set_page_config(page_title="FinAgent Studio", page_icon=logo_png(64), layout="wide")
inject_theme()

PLACEHOLDERS = {
    "requirements": "Describe your idea, e.g. 'A personal expense tracker in CHF with monthly budgets per category.'",
    "design": "Optional: guidance for the Designer, e.g. 'Keep the service layer thin.'",
    "code": "Optional: guidance for the Developer.",
    "tests": "Optional: guidance for the Tester.",
}
LEVELS = {"success": st.success, "info": st.info, "warning": st.warning, "error": st.error}
TOAST_ICONS = {"success": ":material/check_circle:", "info": ":material/info:", "warning": ":material/warning:",
               "error": ":material/error:"}
TOAST_CHARS = 240  # the toast is the short notice; the full message stays at the top of the page
RUN_POLL_SECONDS = 3  # while a run is in progress, how often the page checks whether it finished
IN_PROGRESS = "A run of this phase is still in progress"
# Session-state key of the New workspace popover. Its open state is tracked (on_change="rerun"),
# so a successful create can close it; errors and "Use suggested name" leave it open.
NEW_WORKSPACE_POPOVER = "new_workspace_popover"

# The instruction field: P1 asks for the project idea; the other phases keep the generic wording.
INSTRUCTION_LABEL = "Instructions for the agent"
INSTRUCTION_HEIGHT = 90
COMPACT_INSTRUCTION_HEIGHT = 68           # P5: Streamlit's smallest text area, beside its label and Run phase
INSTRUCTION_TIP = ("Optional. Sent to the agent with the approved inputs when you click Run phase (or Re-run), "
                   "e.g. what to focus on or what to change.")
IDEA_LABEL = "Describe your project idea"
IDEA_HEIGHT = 160
IDEA_GUIDANCE = ("Include the intended users, the key features, any constraints, and the financial "
                 "requirements, such as currency, budgets or reporting periods.")
IDEA_REQUIRED_NOTE = "Required for the first run: the Requirements Analyst starts from this description."
# The same guidance as a scannable checklist under the field (the full sentence stays in the field's help)
IDEA_CHECKLIST = ("**Include** intended users · key features · constraints · financial requirements "
                  "(currency, budgets, reporting periods)")
# The phase page's tabs, with an icon each (December 2026 UI review); the names are unchanged
TAB_LABELS = [":material/description: Artifact", ":material/forum: Chat", ":material/account_tree: Traceability",
              ":material/history: Activity"]
P1_RUN_NOTE = "Starts the Requirements Analyst (an AI request). Nothing is approved until you approve it."
PREVIEW_CHARS = 80  # the reuse note shows at most this much of the previous instruction, on one line


# ---------- messages and callbacks ----------

# P1 action feedback is shown next to the controls that triggered it, not at the top of the page.
# store(result, at=...) tags the message with one of these places; untagged messages (P2-P7, chat)
# keep the old behaviour: shown once at the top. MESSAGE_AT_KEY is cleared on a workspace switch.
P1_ACTIONS = "p1_actions"  # under the P1 card: Run phase, Approve, Reject
P1_ACTION_KEYS = ("run_phase", "send_answers", "approve", "reject")   # buttons whose click replaces that message
P1_ANSWERS = "p1_answers"  # top of the P1 Artifact tab, where the questions card is: Send answers


CLEAR_KEYS = "_clear_on_next_run"
DEFERRED: list = []          # long actions of this run: (placeholder, spinner text, work); app.py runs anew each time


def defer(text: str, work) -> None:
    """Run a long action (an AI call) after the whole page is drawn, with its spinner where the button is.

    Run in the middle of the page, everything below kept the previous run's elements for the whole call, for
    example "Write your answers first." under "Sending your answers..." (browser run, December 2026)."""
    DEFERRED.append((st.empty(), text, work))


def run_deferred() -> None:
    for spot, text, work in DEFERRED:
        with spot.container(), st.spinner(text):
            work()
    if DEFERRED:
        st.rerun()



def clear_next_run(key: str) -> None:
    """Empty a text box at the start of the next run (a drawn widget's value cannot be changed in the same run)."""
    st.session_state.setdefault(CLEAR_KEYS, set()).add(key)


def apply_clears() -> None:
    for key in st.session_state.pop(CLEAR_KEYS, set()):
        st.session_state[key] = ""


def store(result: ActionResult, at: str | None = None) -> None:
    st.session_state["message"] = (result.level, result.text)
    st.session_state.pop(MESSAGE_HINT_KEY, None)  # a hint belongs to the message it was added to
    if at is None:
        st.session_state.pop(MESSAGE_AT_KEY, None)
    else:
        st.session_state[MESSAGE_AT_KEY] = at


def show_messages() -> None:
    """Top of the page: workspace messages and untagged action messages, each shown once.

    They are drawn in one container that exists on every rerun. Drawn straight into the page, the zero to three
    messages moved every element below them by one slot on the rerun after an action, and the browser rebuilt the
    moved expanders closed: a P5 failure card snapped shut when its "Module to fix" was chosen right after Run
    tests, hiding the note and the Send button (December 2026 browser run)."""
    with st.container():
        _show_messages()


def _show_messages() -> None:
    if "error" in st.session_state:
        st.error(st.session_state.pop("error"))
    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))
    if "message" in st.session_state and MESSAGE_AT_KEY not in st.session_state:
        level, text = st.session_state.pop("message")
        LEVELS[level](text)
        st.toast(text if len(text) <= TOAST_CHARS else text[:TOAST_CHARS].rsplit(" ", 1)[0] + " …",
                 icon=TOAST_ICONS[level])


def contextual_feedback(at: str) -> None:
    """A tagged P1 message, at its place. It stays across reruns (typing, opening a tab) until the next
    action replaces it, the phase changes or the workspace changes, so it never vanishes mid-read."""
    if st.session_state.get(MESSAGE_AT_KEY) != at or "message" not in st.session_state:
        return
    if any(st.session_state.get(key) is True for key in P1_ACTION_KEYS):
        # A new action was just clicked and runs below: the previous result would stay on screen during the whole
        # AI call ("Write your answers first." under "Sending your answers..."; browser run, December 2026). The
        # browser keeps an element until its slot is drawn again, so the slot gets an empty element now.
        drop_contextual_feedback()
        with st.container(key=f"feedback_{at}"):
            st.empty()                                  # the message
            st.empty()                                  # its tip, when it had one
        return
    level, text = st.session_state["message"]
    with st.container(key=f"feedback_{at}"):
        LEVELS[level](text)
        if MESSAGE_HINT_KEY in st.session_state:
            st.caption(f"**Tip:** {st.session_state[MESSAGE_HINT_KEY]}")


def drop_contextual_feedback() -> None:
    """Forget a tagged P1 message once P1 is no longer on screen (it would be stale when coming back)."""
    if MESSAGE_AT_KEY in st.session_state:
        st.session_state.pop(MESSAGE_AT_KEY, None)
        st.session_state.pop("message", None)
        st.session_state.pop(MESSAGE_HINT_KEY, None)


def create_workspace_callback() -> None:
    try:
        entry = create_workspace(workspaces_root(), st.session_state.get("new_slug", ""),
                                 st.session_state.get("new_project", ""))
    except (ValueError, WorkspaceError) as exc:
        # Shown inside the New workspace popover, next to the fields (see top_bar).
        st.session_state["new_workspace_error"] = f"Could not create the workspace: {exc}"
        return
    st.session_state.pop("new_workspace_error", None)
    st.session_state[NEW_WORKSPACE_POPOVER] = False  # close it so the new workspace is visible
    st.session_state["workspace"] = entry.slug
    st.session_state["phase"] = "P1"
    st.session_state["new_slug"] = ""
    st.session_state["new_project"] = ""
    st.session_state["flash"] = f"Created workspace {entry.slug}."


def suggested_slug(project: str) -> str | None:
    """A valid folder name derived from a project name ('Café Budget' -> 'cafe_budget'), or None."""
    ascii_name = unicodedata.normalize("NFKD", project).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_name.lower()).strip("_")[:41].strip("_")
    return slug if WORKSPACE_SLUG.match(slug) else None


def use_suggested_slug_callback() -> None:
    """Fills Folder name only when the user asks for it, so a typed name is never overwritten."""
    suggestion = suggested_slug(st.session_state.get("new_project", ""))
    if suggestion:
        st.session_state["new_slug"] = suggestion


def llm_mode() -> str:
    try:
        return load_config().mode
    except ConfigError:
        return "not configured"


# ---------- top bar (Step B1, refined) ----------

TOP_BAR_COLUMNS = [3, 2.5, 2]  # project title | workspace selector | New workspace (wide enough, never truncated)


def new_workspace_form() -> None:
    """Body of the New workspace popover: one column, so it stays usable on narrow screens.
    Validation stays in state.create_workspace; the hints here only guide the user."""
    st.subheader("Create a workspace", anchor=False)
    st.caption("Each workspace is one project with its own artifacts, history and baselines.")
    st.text_input("Project name", key="new_project", placeholder="Personal Expense Tracker",
                  help="Shown in the top bar and the workspace list.")
    suggestion = suggested_slug(st.session_state.get("new_project", ""))
    st.text_input("Folder name", key="new_slug", placeholder=suggestion or "s1_expense_tracker",
                  help="2-41 characters: lowercase letters, digits and underscores, starting with "
                       "a letter or digit. It cannot be changed later.")
    slug = st.session_state.get("new_slug", "").strip()
    st.button("Use suggested name", key="use_suggested_slug", type="tertiary",
              icon=":material/auto_fix_high:", on_click=use_suggested_slug_callback,
              disabled=suggestion is None or suggestion == slug)
    if WORKSPACE_SLUG.match(slug):
        st.caption(f"Will be created at `{workspaces_root().name}/{slug}`")
    if "new_workspace_error" in st.session_state:
        st.error(st.session_state.pop("new_workspace_error"), icon=":material/error:")
    st.button("Create workspace", key="create_workspace", type="primary",
              icon=":material/create_new_folder:", width="stretch",
              on_click=create_workspace_callback)


def top_bar(workspaces: list[WorkspaceEntry]) -> Workspace | None:
    """Project title and metadata chips, then the workspace selector and New workspace, in one
    wrapping row. Side by side while both blocks fit their minimum widths (theme.TOP_BAR); when they
    do not (tablet widths, narrow windows), the controls wrap onto a second row below the title.
    Inside the controls, the selector and the button wrap the same way instead of truncating."""
    selected, problem, entry = None, None, None
    top = st.container(horizontal=True, vertical_alignment="center", gap="medium", key="top_bar")
    title_col = top.container(key="top_bar_title")
    controls = top.container(horizontal=True, horizontal_alignment="right",
                             vertical_alignment="center", key="top_bar_controls")

    if workspaces:
        slugs = [w.slug for w in workspaces]
        # Labels must be unique: Streamlit maps a selectbox choice back through its label, so two workspaces with
        # the same project name would silently switch to the last one at the next rerun. Repeated names show
        # their folder.
        names = Counter(w.project for w in workspaces)
        labels = {w.slug: w.project if names[w.project] == 1 else f"{w.project} ({w.slug})" for w in workspaces}
        workspace_from_url(st.session_state, st.query_params, slugs)     # a refresh reopens the same workspace
        if st.session_state.get("workspace") not in slugs:
            st.session_state["workspace"] = slugs[0]
        # The label stays the accessible name ("Workspace"); it is only hidden visually, so the
        # selector lines up with the New workspace button. The title above already names the project.
        slug = controls.selectbox(
            ":material/folder: Workspace", slugs, key="workspace", format_func=labels.get,
            label_visibility="collapsed",
            help="Each workspace is one project with its own artifacts, history and baselines.",
        )
        # Runs before any project widget (including the sidebar's phase radio): on a switch it
        # clears project inputs and resets the phase to P1. See finagent/ui/scope.py.
        new_session = ACTIVE_KEY not in st.session_state
        if enter_workspace(st.session_state, slug) and new_session:
            phase_from_url(st.session_state, st.query_params)          # ... and the same phase
        entry = next(w for w in workspaces if w.slug == slug)
        problem = entry.problem or workspace_problem(entry.path)
        if problem is None:
            selected = Workspace.open(entry.path)

    with controls.popover("New workspace", icon=":material/add:", key=NEW_WORKSPACE_POPOVER,
                         on_change="rerun"):
        new_workspace_form()

    with title_col:
        if selected is None and problem is not None:
            st.title(entry.project)
        elif selected is None:
            st.title("FinAgent Studio")
        else:
            st.title(selected.project)
            st.markdown(meta_chips(selected.root.name, selected.load_manifest().baseline, llm_mode()),
                        unsafe_allow_html=True)

    st.divider()
    if problem is not None:
        damaged_workspace_panel(entry, problem)
    return selected


def damaged_workspace_panel(entry: WorkspaceEntry, problem: str) -> None:
    """A workspace whose files cannot be read: what is damaged and the way back, instead of a traceback."""
    st.error(f"This workspace cannot be opened: {problem}. Your other workspaces are not affected.",
             icon=":material/report:")
    st.markdown("The file was probably cut off by an interrupted write or edited by hand. FinAgent can put back "
                "the damaged file as it was at the **latest baseline** (your last approval). The damaged file is "
                "kept beside it as `<name>.damaged-<time>`, so nothing is lost; work done after that approval "
                "(proposals under review) may need to be submitted again.")
    confirmed = st.checkbox("I understand: restore the damaged file from the latest baseline",
                            key=f"confirm_restore_damaged_{entry.slug}")
    if st.button("Restore from the latest baseline", key="restore_damaged", icon=":material/restore:",
                 disabled=not confirmed, type="primary"):
        try:
            number, names = restore_damaged_files(entry.path)
        except (ValueError, OSError) as exc:
            st.error(f"Could not restore: {exc}")
        else:
            st.session_state["flash"] = (f"Restored {', '.join(names)} from baseline-{number}. "
                                         "The damaged copy was kept.")
            st.rerun()


# ---------- sidebar: brand and the P1-P7 workflow ----------

def phase_label(phase: PhaseView) -> str:
    """Fixed phase name, status badge and optional version (see finagent/ui/navigation.py)."""
    return phase_nav_label(phase)


def phase_card_status(state: str) -> tuple[str, str | None]:
    """Style key and label for a P1-P6 phase-card pill. A phase that has not started (MISSING) reads
    'Not started' in neutral grey, as in the sidebar; every other state keeps its usual pill."""
    if state in SIDEBAR_STATUS_STYLE:
        return SIDEBAR_STATUS_STYLE[state], nav_status(state)
    return state, None


def design_update_pending(workspace: Workspace) -> bool:
    """True while an open maintenance request still has to update the design (its design step is not done): the
    Design & Refinement entry must not read Approved then, although the last approved design is unchanged."""
    record = maint.active_request(workspace)
    if record is None:
        return False
    return any(s.artifact == "design" and s.step not in ("done", "unchanged")
               for s in maint.progress(workspace, record))


def sidebar(workspace: Workspace | None) -> list[PhaseView]:
    phases: list[PhaseView] = []
    with st.sidebar:
        st.markdown(brand_block(), unsafe_allow_html=True)
        st.divider()
        st.caption("PROJECT WORKFLOW")
        if workspace is None:
            st.caption("Create a workspace, or choose one that opens, to see its phases.")
        else:
            phases = phase_overview(workspace)
            # Six entries: P3 Design Refinement is shown by the unified Design & Refinement entry (P2). The pages
            # still receive every internal phase view (phases), so the actions keep their real phase and state.
            entries = nav_views(phases, design_update_pending(workspace))
            by_code = {p.code: p for p in entries}
            st.session_state["phase"] = nav_code(st.session_state.get("phase"))     # P3 (a link, a button) -> P2
            recover_choice(st.session_state, "phase", list(by_code), lambda code: f"**{nav_name(by_code[code])}**")
            if st.session_state.get("phase") not in by_code:
                st.session_state["phase"] = "P1"
            st.radio("Phase", list(by_code), key="phase", label_visibility="collapsed",
                     format_func=lambda code: phase_label(by_code[code]))
            sync_url(st.query_params, workspace.root.name, st.session_state.get("phase"))
            # Exact status colours for the badges in the phase labels (from theme.STATUS_STYLES)
            st.markdown(f"<style>{status_css([p.state for p in entries])}</style>", unsafe_allow_html=True)

        # Today's usage; the LLM mode is in the top-bar chips, so it appears here only without a workspace
        if workspace is None:
            st.markdown(sidebar_footer(llm_mode=llm_mode()), unsafe_allow_html=True)
        else:
            usage = usage_today(workspace)
            st.markdown(sidebar_footer(usage=(usage.calls, usage.live_tokens, usage.billed_cost_usd,
                                              usage.avoided_cost_usd)), unsafe_allow_html=True)
    return phases


# ---------- controls ----------

def idea_required(workspace: Workspace) -> bool:
    """True before the first P1 run: no instruction given yet and no approved requirements.
    Mirrors the check in session.run_phase_action, which stays the one that enforces it."""
    if last_instruction(workspace, "requirements"):
        return False
    try:
        return workspace.load_requirements() is None
    except ValidationError:
        return False  # an unreadable file is reported by the Artifact view, not here


def instruction_input(workspace: Workspace, artifact: str) -> None:
    """The instruction field of the execution card. P1 asks for the project idea, with guidance and,
    before the first run, a note that it is required; other phases keep the generic field."""
    key = f"instruction_{artifact}"
    if artifact != "requirements":
        st.text_area(INSTRUCTION_LABEL, key=key, height=INSTRUCTION_HEIGHT, placeholder=PLACEHOLDERS[artifact])
        request_id = maintenance_run(workspace, artifact)
        if request_id is not None:
            st.markdown(maintenance_run_note(request_id), unsafe_allow_html=True)
        return
    st.text_area(IDEA_LABEL, key=key, height=IDEA_HEIGHT, placeholder=PLACEHOLDERS[artifact], help=IDEA_GUIDANCE)
    guidance = f":material/tips_and_updates: {IDEA_CHECKLIST}"
    st.caption(f"**{IDEA_REQUIRED_NOTE}**  \n{guidance}" if idea_required(workspace) else guidance)
    request_id = maintenance_run(workspace, artifact)
    reuse_note = (maintenance_run_note(request_id) if request_id is not None   # the request, not the first idea
                  else rerun_note(last_instruction(workspace, artifact), st.session_state.get(key, "")))
    if reuse_note:
        st.markdown(reuse_note, unsafe_allow_html=True)


def compact_label_html(label: str, tip: str) -> str:
    """A field label for a one-row layout (label, field, button), with its explanation on hover of (i)."""
    return (f'<div class="fa-inline-label">{html.escape(label)}<span class="fa-info" title="{html.escape(tip)}" '
            f'aria-label="{html.escape(tip)}">i</span></div>')


def maintenance_run_note(request_id: str) -> str:
    return ('<div class="fa-summary-note" role="status">Run phase continues maintenance request '
            f'{html.escape(request_id)}, like Continue in P7: the agent receives the request, its plan and your '
            'review comment. Text typed above is sent with it as a note.</div>')


def instruction_preview(text: str, limit: int = PREVIEW_CHARS) -> str:
    """A short, one-line, HTML-escaped preview: whitespace collapsed, cut at `limit` characters."""
    flat = " ".join(text.split())
    if len(flat) > limit:
        flat = flat[:limit - 1].rstrip() + "…"
    return html.escape(flat)


def rerun_note(previous: str | None, typed: str) -> str:
    """Explains which instruction the next P1 run uses (session.run_phase_action: the typed text,
    or the previous instruction when the field is empty). Empty when there is nothing to reuse.
    Raw HTML with escaped text, so the preview is never interpreted as Markdown or HTML."""
    if not previous:
        return ""
    if typed.strip():
        text = "Your new text will be used for this run instead of the previous instruction."
    else:
        text = (f"Leave the field empty to reuse your previous instruction: "
                f"<q>{instruction_preview(previous)}</q>")
    return f'<div class="fa-summary-note fa-reuse" role="status">{icon("replay")}<span>{text}</span></div>'
def draft_step(workspace: Workspace):
    """For next_action: what a draft waits for when it is not the agent's questions (the same reasons that pause
    Run phase on the phase page, and a new run after a rejection)."""
    def step(artifact: str) -> str | None:
        if active_run(workspace.root, artifact) is not None:
            return f"a {PHASE_OF[artifact]} run is in progress; wait for it to finish"
        left = left_open(workspace, artifact)
        if left:
            return f"{left}: discard it with Restore start version in P7, or continue it here"
        if artifact == "code":
            return code_step(workspace)
        if artifact == "deployment":   # no agent questions and no Run phase in P6 (December 2026 browser run)
            return "prepare the package again in P6 (Prepare package); it is built from the approved code and tests"
        block = (revision_step(workspace) or run_phase_block(workspace) if artifact == "tests"
                 else requirement_block(workspace) if artifact == "requirements" else None)
        if block:
            return block
        request_id = maintenance_run(workspace, artifact)
        if request_id is not None and not pending_questions(workspace, artifact):
            return (f"run it again for maintenance request {request_id} (Run phase here or Continue in P7); the "
                    "agent receives the request and your review comment")
        if artifact not in PHASES or pending_questions(workspace, artifact):
            return None                                # the generic text: answer the agent's questions
        if not rejected_version(workspace, artifact):  # e.g. the last run stopped before it proposed anything
            return f"run the phase in {PHASE_OF[artifact]} (Run phase) to get a proposal"
        agent = AGENT_LABELS[PHASES[artifact][0]]
        return (f"run the phase again; the {agent} receives your review comment"
                if last_reject_comment(workspace, artifact) else "run the phase again for a revised proposal")
    return step


def stale_step(workspace: Workspace):
    """For next_action: what a STALE artifact waits for. During a maintenance request whose next step is this phase,
    the request (the header said "Update design: one of its inputs changed" while P2 and P7 both said the Designer
    updates it for the request; December 2026 browser run); STALE tests otherwise name their run, fix or Re-submit."""
    def step(artifact: str) -> str | None:
        request_id = maintenance_run(workspace, artifact)
        if request_id is not None:                   # P4 has no Run phase: its modules are sent from P7
            where = {"code": "Continue in P7", "deployment": "Prepare package here or Continue in P7"}.get(
                artifact, "Run phase here or Continue in P7")
            return f"update it for maintenance request {request_id} ({where})"
        return stale_tests_step(workspace) if artifact == "tests" else None
    return step


def code_step(workspace: Workspace) -> str | None:
    """For next_action: the P4 step of a code draft, named like its button (generic text before: "generate the
    next module, or submit the code once every module is accepted", whatever the modules waited for)."""
    progress = module_progress(workspace)
    if progress is None or not progress.tasks:
        return None
    total = len(progress.tasks)
    if progress.in_review:
        return f"review {progress.in_review[0]} in the Artifact tab (Accept module or Request changes)"
    if progress.needs_changes:
        path = progress.needs_changes[0]
        sent = open_reopen(workspace, path)
        if sent is not None and sent.status == REQUIREMENT_CHANGE:
            return (f"regenerate {path} for the change request (Regenerate module), or keep it as approved if the "
                    "request does not need it changed (Keep unchanged)")
        return f"regenerate {path} (Regenerate module); it needs changes"
    if not progress.complete:
        task = progress.current
        return f"generate module {task.position} of {total}, {task.path} (Generate next module)"
    if progress.obsolete:
        return f"retire the obsolete module(s) {', '.join(progress.obsolete)}"
    if progress.blocked:
        return "the code cannot be submitted yet: reopen the module that needs the fix (shown in P4)"
    if progress.rejected:
        return "reopen a module to revise it after the final review, or submit the code again"
    return f"{module_counts(progress)}: submit the code for final review (Submit code for final review)"


def review_step(workspace: Workspace):
    """For next_action: what a proposal in review needs before Approve is enabled (the same checks as the button)."""
    def block(artifact: str) -> str | None:
        left = left_open(workspace, artifact)
        if left:
            return f"{left}: discard it with Restore start version in P7, or check it"
        if artifact == "tests":
            return tests_approval_block(workspace) or reproduction_problem(workspace)
        if artifact == "deployment":
            return approval_block(workspace)
        return None
    return block


def pending_comment_note(comment: str | None, agent: str) -> str:
    """While a rejected proposal waits for its next run, says that the reviewer's comment goes with it
    (session.run_phase_action sends last_reject_comment). Without it the page forgot the comment as soon as the
    one-time Reject message was gone: after a P2 rejection and a visit to another phase, nothing showed what the
    next run would use (December 2026 browser journey). Raw HTML with escaped text, like rerun_note."""
    if not comment:
        return ""
    return (f'<div class="fa-summary-note" role="status">Your review comment goes to the {html.escape(agent)} '
            f'with the next run: <q>{instruction_preview(comment)}</q></div>')


def action_row():
    """Action buttons and their short note in one row. Buttons keep their natural width (never squeezed
    into a narrow column); when space runs out the note, or the next button, wraps onto a new line."""
    return st.container(horizontal=True, vertical_alignment="center", gap="small")


def note(text: str) -> None:
    """A caption inside an action_row: sized to its text, so it wraps below the buttons rather than
    shrinking into a narrow column."""
    st.caption(text, width="content")


def runner_notice() -> None:
    """P5 and P6 run generated code with the runner interpreter: say before any click when it is not installed."""
    python = runner_python()
    if not python.is_file():
        st.warning(f"Generated code cannot run on this computer yet: {runner_missing(python)}.",
                   icon=":material/build:")


def deployment_controls(workspace: Workspace, phase: PhaseView) -> None:
    """P6: prepare the package (templates + deploy_check), smoke test it, approve it in the review card, then launch,
    check and stop the approved app on this computer in three environments (saved data, blank, demo), publish it
    to the cloud, or export a portable package. No AI request is made in P6 except writing demo data."""
    state = phase.state
    in_review, approved = state == "IN_REVIEW", state == "APPROVED"
    block = tested_code_block(workspace)
    action: str | None = None
    busy = deployment_in_progress(workspace)
    status = deployment_status(workspace)
    found = releases(workspace)
    cli = release_kind(workspace) == "script" if found else False     # a command-line app, not a web page
    current = next((r for r in found if r.current), None)
    blank, demo = blank_status(workspace), demo_status(workspace)
    show_release = approved or bool(found) or status.deployment is not None
    with st.container(border=True, key="exec_card"):
        style, label = phase_card_status(state)
        st.markdown(card_header("P6 Deployment", "Handled by the Developer: run the approved app on this computer, "
                                "publish it to the cloud or export a portable package", style, phase.detail,
                                label=label), unsafe_allow_html=True)
        runner_notice()
        if show_release and not cli:
            try:
                published = load_publishing(workspace)
            except PublishingError:
                published = None
            latest_release = current or (found[0] if found else None)      # STALE: the last approved release
            package_version = latest_release.version if latest_release is not None else None
            exported = package_version is not None and export_path(workspace, package_version).is_file()
            st.markdown(overview_blocks_html([
                release_block(state, latest_release),
                environments_block({"saved": status.running, "blank": blank.running, "demo": demo.running},
                                   approved),
                cloud_block(published, cli),
                package_block(package_version, exported)]), unsafe_allow_html=True)
        prepare_label = "Prepare again" if state in ("IN_REVIEW", "APPROVED", "STALE") else "Prepare package"
        prepare_note = (f"Waiting: {block}." if block else
                        "Fills deploy/run.sh, requirements.txt, .env.example and README.md from the approved, tested "
                        "code and design, then runs deploy_check. No AI request is made."
                        + (" Preparing again replaces the package in review." if in_review else ""))
        prepare_box = (st.expander("Package preparation and checks (Prepare again, deploy_check, smoke test)",
                                   icon=":material/inventory_2:", key=f"p6_prepare_{workspace.root.name}")
                       if approved else st.container())
        with prepare_box:
            if approved:
                st.caption("The approved package passed deploy_check and the smoke test before its approval. "
                           "Preparing again proposes a new package for review (then smoke test and approve it).")
            with action_row():
                if st.button(prepare_label, key="prepare_deployment", icon=":material/inventory_2:",
                             disabled=block is not None or busy is not None, help=block or busy):
                    action = "prepare"
                note(prepare_note)
        if state == "STALE":
            st.markdown('<div class="fa-summary-note">The code, design or tests changed since this package was '
                        'approved. Prepare it again, smoke test it and approve it.</div>', unsafe_allow_html=True)
        if state == "FAILED":
            failure = workspace.load_manifest().artifacts["deployment"].failure_reason
            st.markdown(f'<div class="fa-summary-note">Last attempt failed: {html.escape(failure or "unknown")}</div>',
                        unsafe_allow_html=True)

    if in_review:
        files = package_files(workspace, "review")
        smoke = latest_smoke(workspace)
        smoke_current = smoke is not None and smoke.fingerprint == package_fingerprint(workspace, files)
        with st.container(border=True, key="test_run_card"):
            st.markdown(card_header("Smoke test", "Starts the package from deploy/run.sh in a sandboxed copy, checks "
                                    "its health URL and page, then stops it"), unsafe_allow_html=True)
            st.markdown(checks_html(deploy_check(workspace, files)), unsafe_allow_html=True)
            with action_row():
                if st.button("Run smoke test", key="smoke_test", icon=":material/rocket_launch:",
                             disabled=busy is not None, help=busy):
                    action = "smoke"
                note("Runs on this computer only (127.0.0.1), without internet or API keys; takes a few seconds.")
            if smoke is not None:
                st.markdown(smoke_html(smoke, smoke_current), unsafe_allow_html=True)
                with st.expander("App output during the smoke test", icon=":material/terminal:"):
                    st.code(smoke.log or "(no output)", language="text")
        version = workspace.load_manifest().artifacts["deployment"].version
        approve_block = approval_block(workspace)
        with st.container(border=True, key="review_card"):
            st.markdown(card_header("Review decision", f"deployment v{version} prepared by the Developer",
                                    "IN_REVIEW"), unsafe_allow_html=True)
            st.caption("Review the launch details in the Artifact tab (run.sh, requirements.txt, .env.example, "
                       "README.md). Approving commits them as a new baseline.")
            st.text_input("Review comment (kept with the rejection)", key="comment_deployment")
            with action_row():
                if st.button("Approve", key="approve", icon=":material/check:",
                             disabled=approve_block is not None or busy is not None, help=approve_block or busy):
                    action = "approve"
                if st.button("Reject", key="reject", icon=":material/close:", disabled=busy is not None, help=busy):
                    action = "reject"
                if approve_block:
                    note(f"To approve: {approve_block}.")

    selected = choice = None
    archive = None
    if show_release:
        if cli:
            action = cli_deployment_card(workspace, status, busy) or action
        else:
            st.markdown(environments_head_html(), unsafe_allow_html=True)
            saved_col, blank_col, demo_col = st.columns(3, gap="small")
            with saved_col:
                saved_action, selected, choice = saved_data_card(workspace, status, found, approved, busy)
                action = saved_action or action
            with blank_col:
                action = blank_copy_card(blank, approved, busy) or action
            with demo_col:
                action = populated_demo_card(workspace, demo, approved, busy) or action

        version = choice.version if choice is not None else (
            workspace.load_manifest().artifacts["deployment"].approved_version if approved else None)
        archive = export_path(workspace, version) if version else None
        if found and not cli:
            cloud_col, package_col = st.columns([1.55, 1], gap="small")
        else:
            cloud_col = package_col = st.container()
        if found:
            with cloud_col:
                cloud_publishing(workspace, found)
        with package_col:
            action = export_card(workspace, version, archive, cli, busy) or action

        with st.container(key="p6_more"):
            with st.expander("Release traceability", icon=":material/account_tree:"):
                try:
                    st.markdown(trace_html(release_trace(workspace)), unsafe_allow_html=True)
                except PublishingError as exc:
                    st.warning(f"The release trace cannot be shown: {exc}.", icon=":material/warning:")
            with st.expander("Deployment history", icon=":material/history:"):
                st.markdown(history_html(deployment_history(workspace)), unsafe_allow_html=True)
            package = artifact_files(workspace, "deployment")
            with st.expander(f"Deployment artifacts ({len(package)} files)", icon=":material/folder_zip:"):
                st.markdown(file_chips_html(package) if package else "No approved deployment files yet.",
                            unsafe_allow_html=True)
                st.caption("Their contents are in the Artifact tab below.")

    if busy is not None and action not in (None, "health", "blank_health", "demo_health"):
        action = None              # a click sent while another P6 operation runs (the page showed it enabled)
    if action == "prepare":
        with st.spinner("The Developer is filling the deployment templates and running deploy_check..."):
            store(prepare_deployment_action(workspace))
    elif action == "smoke":
        with st.spinner("Starting the app from deploy/run.sh in the sandbox..."):
            store(smoke_test_action(workspace))
    elif action == "approve":
        store(approve_action(workspace, "deployment"))
    elif action == "reject":
        store(reject_action(workspace, "deployment", st.session_state.get("comment_deployment", "")))
    elif action == "launch":
        with st.spinner("Starting the app and waiting for its health check..."):
            store(launch_action(workspace, None if choice is None or choice.current else choice.baseline))
    elif action == "health":
        store(health_action(workspace))
    elif action in ("demo_launch", "demo_regenerate"):
        with st.spinner("Preparing the populated demo. When there is no demo data for this release yet, the Developer "
                        "writes it and it is validated in a sandboxed dry run first (one AI request, about a minute)..."):
            store(launch_demo_action(workspace, regenerate=action == "demo_regenerate"))
    elif action == "demo_restart":
        with st.spinner("Restarting the demo with fresh sample data..."):
            store(restart_demo_action(workspace))
    elif action == "blank_launch":
        with st.spinner("Starting a fresh, empty copy of the approved app..."):
            store(launch_blank_action(workspace))
    elif action == "blank_health":
        store(blank_health_action(workspace))
    elif action == "blank_stop":
        with st.spinner("Stopping the blank copy and deleting it..."):
            store(stop_blank_action(workspace))
    elif action == "demo_health":
        store(demo_health_action(workspace))
    elif action == "demo_stop":
        with st.spinner("Stopping the demo and deleting its sample data..."):
            store(stop_demo_action(workspace))
    elif action == "stop":
        with st.spinner("Stopping the app..."):
            store(stop_action(workspace))
    elif action == "cleanup":
        with st.spinner("Stopping the app and cleaning up..."):
            store(cleanup_action(workspace))
    elif action == "export":
        store(export_action(workspace, None if choice is None or choice.current else choice.baseline))
    elif action == "verify":
        with st.spinner("Installing the package in a clean folder and starting it (a few minutes)..."):
            store(verify_export_action(workspace, str(archive)))
    if action is not None:
        st.rerun()


def _launch_block(approved: bool, busy: str | None, running: bool = False) -> str | None:
    """Why a launch button is disabled, said in its tooltip (None when it can be clicked)."""
    if busy:
        return busy
    if running:
        return "It is running: stop it first."
    return None if approved else "Approve the deployment package first."


def short_note(text: str, limit: int = 60) -> str:
    """The start of a long note for a narrow card: its first clause, cut at a word boundary with an ellipsis."""
    first = text.split(";")[0].strip()
    if len(first) <= limit:
        return first
    return first[:limit].rsplit(" ", 1)[0].rstrip(",:") + "…"


def env_status(text: str) -> None:
    """A stopped environment's one-line state, in the card's small text."""
    st.markdown(f'<div class="fa-env-status">{html.escape(text)}</div>', unsafe_allow_html=True)


def _open_button(key: str, url: str, label: str) -> None:
    with st.container(key=key):
        st.link_button(label, url, icon=":material/open_in_new:", width="stretch")


def cli_deployment_card(workspace: Workspace, status, busy: str | None) -> str | None:
    """A command-line release: no Launch, Blank, Demo or health check here; the developer runs it in Terminal."""
    action = None
    with st.container(border=True, key="deployment_card"):
        st.markdown(card_header("Local deployment", "A command-line app: you run it yourself in Terminal",
                                "APPROVED" if status.running else None,
                                label="RUNNING" if status.running else None), unsafe_allow_html=True)
        st.info("This release is a command-line app with an interactive prompt. FinAgent cannot run an "
                "interactive terminal app inside this page, so there is no Launch, Blank, Demo or Check "
                "health here. Open Terminal and run it from the workspace folder:", icon=":material/terminal:")
        st.code(f'cd "{workspace.root}"', language="bash")
        st.code(TERMINAL_COMMAND, language="bash")
        if status.stale:
            st.warning(f"{status.note}.", icon=":material/warning:")
        elif status.note:
            st.caption(status.note)
        with action_row():
            if st.button("Stop app", key="stop_app", icon=":material/stop:",
                         disabled=status.deployment is None or busy is not None):
                action = "stop"
            if st.button("Clean up", key="cleanup_app", icon=":material/cleaning_services:", disabled=busy is not None,
                         help="Stops the app and removes its local copy and log. Your data is kept."):
                action = "cleanup"
        log = app_log(workspace)
        if log:
            with st.expander("App output", icon=":material/description:"):
                st.code(log, language="text")
    return action


def saved_data_card(workspace: Workspace, status, found: list, approved: bool, busy: str | None):
    """P6 Saved Data: an approved release (rollback: an earlier one) with the records entered before.
    Returns (action, selected baseline, chosen release)."""
    action = selected = None
    current = next((r for r in found if r.current), None)
    running = status.running and status.deployment is not None
    with st.container(border=True, key="deployment_card"):
        st.markdown(env_head_html("saved", running, status.healthy), unsafe_allow_html=True)
        if running:
            st.markdown(env_facts_html("SAVED DATA", status.deployment, status.healthy, status.health, "saved records (kept)"),
                        unsafe_allow_html=True)
        elif status.stale:
            st.warning(f"{status.note}.", icon=":material/warning:")
        else:
            env_status(status.note or "Stopped. Your records stay in runtime/app/data between launches.")
        if (running and current is not None and status.deployment.deployment_version != current.version):
            st.info(f"Deployment v{current.version} is approved; the app still runs "
                    f"v{status.deployment.deployment_version}. Stop it, then Launch with Saved Data to run "
                    f"v{current.version}; your data is kept.", icon=":material/upgrade:")
        if current is not None and st.session_state.get(RELEASE_SEEN_KEY) != current.baseline:
            # a new approval selects the new release: the choice kept from before offered "Roll back to v1"
            # as the only launch while v2 waited (December 2026 browser run, P7 redeployment)
            st.session_state.pop("release_choice", None)
            st.session_state[RELEASE_SEEN_KEY] = current.baseline
        if found:
            labels = {r.baseline: f"v{r.version} (baseline-{r.baseline})"
                      + (" — approved now" if r.current else " — earlier release") for r in found}
            found_by = {r.baseline: r.version for r in found}
            recover_choice(st.session_state, "release_choice", list(labels), lambda n: f"v{found_by[n]} (baseline-{n})")
            selected = st.selectbox("Release", list(labels), format_func=labels.get, key="release_choice",
                                    help="Choosing an earlier release and launching it is a rollback. Your data "
                                         "is kept; nothing in the workspace changes.")
        choice = next((r for r in found if r.baseline == selected), None)
        if running:
            _open_button("open_saved", status.deployment.url, "Open app")
        # Running: Open replaces Launch, unless another release is chosen (a new approval or a rollback) — then the
        # launch stays visible, disabled until Stop, so the way to run the chosen release is never hidden.
        if not running or (choice is not None and choice.version != status.deployment.deployment_version):
            reason = _launch_block(approved or choice is not None, busy, running)
            if st.button("Launch with Saved Data" if choice is None or choice.current
                         else f"Roll back to v{choice.version}", key="launch_app", icon=":material/play_arrow:",
                         disabled=reason is not None, help=reason, width="stretch"):
                action = "launch"
        with st.container(horizontal=True, gap="small"):
            if st.button("Check health", key="check_health", icon=":material/monitor_heart:", disabled=not running,
                         help=None if running else "Launch it first.", width="stretch"):
                action = "health"
            if st.button("Stop", key="stop_app", icon=":material/stop:", width="stretch",
                         disabled=status.deployment is None or busy is not None,
                         help=busy or (None if status.deployment is not None else "It is not running.")):
                action = "stop"
        if st.button("Clean up", key="cleanup_app", icon=":material/cleaning_services:", disabled=busy is not None,
                     width="stretch", help=busy or "Stops the app and removes its local copy and log. Your data is "
                                                   "kept."):
            action = "cleanup"
        with st.expander("Details", icon=":material/info:"):
            st.caption("Your data stays in the workspace's runtime/app/data folder between launches, versions and "
                       "clean-ups. If a new release does not start, the last working one is restored automatically. "
                       "Local only (127.0.0.1), in the OS sandbox.")
            log = app_log(workspace)
            if log:
                st.code(log, language="text")
    return action, selected, choice


def blank_copy_card(blank, approved: bool, busy: str | None = None) -> str | None:
    """P6 Launch Blank Application: the approved release with an empty dataset in a temporary sandboxed copy,
    labelled BLANK. Returns the chosen action."""
    action = None
    running = blank.running and blank.deployment is not None
    with st.container(border=True, key="blank_card"):
        st.markdown(env_head_html("blank", running, blank.healthy), unsafe_allow_html=True)
        if running:
            st.markdown(env_facts_html("BLANK", blank.deployment, blank.healthy, blank.health, "It started with no records."),
                        unsafe_allow_html=True)
        elif blank.stale:
            st.warning(f"{blank.note}.", icon=":material/warning:")
        else:
            env_status("Stopped. Starts empty every time; anything entered is deleted when you stop it.")
        if running:
            _open_button("open_blank", blank.deployment.url, "Open blank app")
        else:
            reason = _launch_block(approved, busy)
            if st.button("Launch Blank Application", key="launch_blank", icon=":material/note_add:",
                         disabled=reason is not None, help=reason, width="stretch"):
                action = "blank_launch"
        with st.container(horizontal=True, gap="small"):
            if st.button("Check health", key="check_blank", icon=":material/monitor_heart:", disabled=not running,
                         help=None if running else "Launch it first.", width="stretch"):
                action = "blank_health"
            if st.button("Stop blank copy", key="stop_blank", icon=":material/stop:", width="stretch",
                         disabled=blank.deployment is None or busy is not None,
                         help=busy or (None if blank.deployment is not None else "It is not running.")):
                action = "blank_stop"
        with st.expander("Details", icon=":material/info:"):
            st.caption("Starts empty every time and is labelled BLANK inside the app. Your saved data is not used or "
                       "changed; anything entered in this copy is deleted when you stop it. Local only (127.0.0.1).")
    return action


def populated_demo_card(workspace: Workspace, demo, approved: bool, busy: str | None = None) -> str | None:
    """P6 Launch Populated Demo: the approved release with generated, validated sample data in a temporary sandboxed
    copy, labelled DEMO. Returns the chosen action."""
    action = None
    seed = load_seed(workspace)
    issue = seed_problem(workspace) if approved else None
    running = demo.running and demo.deployment is not None
    with st.container(border=True, key="demo_card"):
        st.markdown(env_head_html("demo", running, demo.healthy), unsafe_allow_html=True)
        if running:
            st.markdown(env_facts_html("DEMO", demo.deployment, demo.healthy, demo.health,
                                       short_note(demo.deployment.note or "sample records")),
                        unsafe_allow_html=True)        # the full summary is under Details and sample data
        elif demo.stale:
            st.warning(f"{demo.note}.", icon=":material/warning:")
        elif seed is not None:
            passed = sum(c.ok for c in seed.checks)
            env_status(f"Stopped. Demo data {seed.id} for v{seed.deployment_version}: {passed} of "
                       f"{len(seed.checks)} dry-run checks passed." + (f" Outdated: {issue}." if issue else ""))
        else:
            env_status("Stopped. No demo data yet: the first launch asks the Developer to write it (one AI request).")
        if running:
            _open_button("open_demo", demo.deployment.url, "Open Demo")
        else:
            reason = _launch_block(approved, busy)
            if st.button("Launch Populated Demo", key="launch_demo", icon=":material/dataset:",
                         disabled=reason is not None, help=reason, width="stretch"):
                action = "demo_launch"
        with st.container(horizontal=True, gap="small"):
            if st.button("Restart with fresh data", key="restart_demo", icon=":material/restart_alt:", width="stretch",
                         disabled=not running or not approved or busy is not None,
                         help=busy or (None if running else "Launch the demo first.")):
                action = "demo_restart"
            if st.button("Check health", key="check_demo", icon=":material/monitor_heart:", disabled=not running,
                         help=None if running else "Launch it first.", width="stretch"):
                action = "demo_health"
        with st.container(horizontal=True, gap="small"):
            if st.button("Stop demo", key="stop_demo", icon=":material/stop:", width="stretch",
                         disabled=demo.deployment is None or busy is not None,
                         help=busy or (None if demo.deployment is not None else "It is not running.")):
                action = "demo_stop"
            regenerate_block = busy or ("Stop the demo first." if running else None) or _launch_block(approved, None)
            if st.button("Generate new demo data", key="regenerate_demo", icon=":material/auto_awesome:",
                         width="stretch", disabled=regenerate_block is not None,
                         help=regenerate_block or "Asks the Developer for a new demo-data script (one AI request), "
                                                  "checks it in a dry run, then starts the demo with it."):
                action = "demo_regenerate"
        with st.expander("Details and sample data", icon=":material/fact_check:"):
            st.caption("Local only (127.0.0.1) and labelled DEMO inside the app; not a cloud publication. It never "
                       "touches your saved data, the approved code or the baselines, and its sample data is deleted "
                       "when the demo stops.")
            if seed is not None:
                passed = sum(c.ok for c in seed.checks)
                st.caption(f"Demo data {seed.id}: written by the Developer on {seed.created_at[:16].replace('T', ' ')} "
                           f"(UTC) for v{seed.deployment_version}, validated in a sandboxed dry run ({passed} of "
                           f"{len(seed.checks)} checks passed)."
                           + (f" Now outdated: {issue}; it is generated again at the next launch." if issue else ""))
                if running and demo.deployment.note:
                    st.caption(f"Sample data: {demo.deployment.note}")
            else:
                st.caption("No demo data yet. The first launch asks the Developer to write it from the approved "
                           "requirements, design and code (one AI request), then checks it in a sandboxed dry run "
                           "before the demo starts.")
            script = seed_script(workspace) if seed is not None else None
            if script:
                st.markdown("".join(f'<div class="fa-summary-note">{"OK" if c.ok else "FAILED"} '
                                    f'{html.escape(c.name)}: {html.escape(c.detail)}</div>' for c in seed.checks),
                            unsafe_allow_html=True)
                if seed.summary:
                    st.caption(seed.summary)
                with st.expander("Demo data script", icon=":material/code:"):
                    st.code(script, language="python")
            log = demo_log(workspace)
            if log:
                with st.expander("Demo output", icon=":material/description:"):
                    st.code(log, language="text")
    return action


def export_card(workspace: Workspace, version: int | None, archive, cli: bool, busy: str | None) -> str | None:
    """P6 Portable package: a self-contained copy of the chosen release, its download, a clean-folder check and
    instructions to run or host it. Returns the chosen action."""
    action = None
    with st.container(border=True, key="export_card"):
        st.markdown(card_header("Portable package", "A self-contained copy of the release to run on another "
                                "computer" + ("" if cli else " or a Streamlit-compatible host")),
                    unsafe_allow_html=True)
        reason = busy or (None if version else "Approve a release first.")
        if st.button("Export package", key="export_package", icon=":material/archive:", disabled=reason is not None,
                     help=reason, width="stretch"):
            action = "export"
        if archive is not None and archive.is_file():
            with st.container(horizontal=True, gap="small"):
                st.download_button("Download", archive.read_bytes(), file_name=archive.name, mime="application/zip",
                                   key="download_package", icon=":material/download:", width="stretch")
                if st.button("Verify in a clean folder", key="verify_export", icon=":material/verified:",
                             disabled=busy is not None, width="stretch",
                             help=busy or "Installs the pinned requirements from the internet into a fresh "
                                          "environment and starts the app from the package alone (a few minutes; "
                                          "no API keys)."):
                    action = "verify"
        st.caption("Contains the approved code and tests, deploy/run.sh, " + ("" if cli else "the Streamlit start "
                   "file, ") + "pinned requirements, .env.example and README. Never .env, API keys, your data or "
                   "FinAgent's history.")
        verified = latest_smoke(workspace, "export")
        if verified is not None:
            st.markdown(smoke_html(verified, True), unsafe_allow_html=True)
        with st.expander("Run it yourself in a plain Terminal", icon=":material/terminal:"):
            st.markdown("Unzip the package (or use the workspace folder), then from that folder:")
            st.code(TERMINAL_COMMAND, language="bash")
            st.caption("The first start creates .venv and installs deploy/requirements.txt (needs internet). "
                       + ("Then the app's prompt appears in the same Terminal: type its commands there and its "
                          "quit command to leave (Ctrl+C also stops it). " if cli else
                          "Then open http://127.0.0.1:8501; stop with Ctrl+C. ")
                       + "This runs outside the FinAgent sandbox, like any program you start yourself.")
        if not cli:
            with st.expander("Host it on a Streamlit-compatible service", icon=":material/cloud:"):
                st.markdown(
                    "FinAgent never publishes the app or connects to an account from here. When you decide to host it:\n"
                    "1. Put the unzipped package in a **private** Git repository of your own.\n"
                    f"2. On the hosting service, create an app from that repository with main file "
                    f"`{LAUNCHER}`; dependencies come from `requirements.txt`.\n"
                    "3. Enter any settings listed in `deploy/.env.example` in the service's secrets panel — "
                    "never commit a `.env` file or a real key.\n"
                    "4. Files the app writes under `data/` are temporary on most hosts: export them regularly.\n"
                    "The package's README.md repeats these steps.")
    return action


PLAN_KEY = "publish_plan"


def _set_state(key: str, value) -> None:
    st.session_state[key] = value


def repository_facts_html(target, cli: bool) -> str:
    """Step 1 once the repository exists: repository, visibility, branch and main file as a small grid."""
    rows = [("Repository", f'<a href="{html.escape(target.url)}" target="_blank">{html.escape(target.repository)}</a>'),
            ("Visibility", html.escape(f"{target.visibility}" + (" · created by FinAgent" if target.created_by_finagent
                                                                  else " · linked"))),
            ("Branch", f"<code>{html.escape(target.branch)}</code>")]
    if not cli:
        rows.append(("Main file", f"<code>{html.escape(target.main_file)}</code>"))
    return '<dl class="fa-cfacts">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"


def _release_label(release) -> str:
    return f"v{release.version} (baseline-{release.baseline})" + (" — approved now" if release.current
                                                                  else " — earlier release")


def cloud_publishing(workspace: Workspace, found: list) -> None:
    """P6 cloud publishing: the app's own GitHub repository, confirmed pushes of approved releases, the one-time
    Streamlit app creation (a browser step of the developer's), URL registration and verification, rollback."""
    try:
        state = load_publishing(workspace)
    except PublishingError as exc:      # a damaged publishing file pauses cloud publishing only, never the phase
        with st.container(border=True, key="cloud_damaged_card"):
            st.markdown(card_header("Cloud publishing", "Paused: its record cannot be read"), unsafe_allow_html=True)
            st.error(f"{exc}. Nothing was sent to GitHub or Streamlit.", icon=":material/error:")
            st.caption("Launching on this computer, the blank copy, the demo and the export still work. To publish "
                       "again, restore publishing/publishing.json from a backup, or move it aside to set up the "
                       "repository link again (the GitHub repository itself is not changed).")
        return
    target = state.target
    latest = state.publications[-1] if state.publications else None
    request = pending_cloud_request(workspace)
    cli = release_kind(workspace) == "script"          # a command-line app: GitHub only, not hosted on Streamlit
    action: tuple | None = None

    if request is not None:
        with st.container(border=True, key="cloud_request_card"):
            what = (f"publish release v{request.version}" if request.kind == "publish"
                    else f"roll back to release v{request.version}")
            where = ("on this computer" if request.target != "cloud" else "to GitHub" if cli
                     else "to the cloud (GitHub, then Streamlit)")
            st.markdown(card_header("Request from chat", f"You asked to {what} {where}"), unsafe_allow_html=True)
            st.caption(f"“{request.reason}” — nothing was sent or started. Confirm it here, or dismiss it.")
            with action_row():
                if request.target == "cloud":
                    if st.button("Review it", key="review_request", icon=":material/fact_check:",
                                 disabled=target is None, help=None if target else "create the repository first"):
                        action = ("plan", request.baseline)
                elif st.button(f"Roll back now to v{request.version}", key="local_rollback_request",
                               icon=":material/history:"):
                    action = ("local_rollback", request.baseline)
                if st.button("Dismiss", key="dismiss_request", icon=":material/close:"):
                    action = ("dismiss", None)

    with st.container(border=True, key="cloud_card"):
        st.markdown(card_header("Cloud publishing", "Approved release → its own GitHub repository"
                                + ("" if cli else " → Streamlit Community Cloud")
                                + ". Nothing is sent without your confirmation."), unsafe_allow_html=True)
        first_open, done = cloud_progress(state, cli)
        last = 2 if cli else len(CLOUD_STEPS)
        step_key, seen_key = f"cloud_step_{workspace.root.name}", f"cloud_step_seen_{workspace.root.name}"
        if st.session_state.get(seen_key) != first_open:      # progress moved on: show the step now to do
            st.session_state[step_key] = first_open
            st.session_state[seen_key] = first_open
        step = min(max(int(st.session_state.get(step_key, first_open)), 1), last)
        st.markdown(cloud_steps_html(step, done, last), unsafe_allow_html=True)

        with st.container(border=True, key="cloud_step_card"):
            st.markdown(f'<div class="fa-cstep-title">Step {step} · {CLOUD_STEPS[step - 1]}</div>',
                        unsafe_allow_html=True)
            if step == 1 and target is None:
                name = st.text_input("Repository name", value=suggested_repository_name(workspace), key="repo_name",
                                     help="A new repository on your GitHub account, only for this app (never "
                                          "FinAgent's development repository).")
                visibility = st.radio("Repository visibility", ["private", "public"], key="repo_visibility",
                                      horizontal=True, format_func=lambda v: {"private": "Private (recommended)",
                                                                              "public": "Public: anyone can read the code"}[v])
                confirmed = st.checkbox(f"I confirm: create the {visibility} repository “{name}” on my GitHub "
                                        "account", key="confirm_create_repo")
                with action_row():
                    if st.button("Create repository", key="create_repo", icon=":material/add:", disabled=not confirmed,
                                 help=None if confirmed else "Tick the confirmation first."):
                        action = ("create", (name, visibility))
                    note("The repository stays empty until you confirm the first publication.")
                with st.expander("Use an existing repository of yours instead", icon=":material/link:"):
                    existing = st.text_input("Repository (owner/name)", key="repo_existing")
                    if st.button("Link repository", key="link_repo", icon=":material/link:", disabled=not existing):
                        action = ("link", existing)
            elif step == 1:
                st.markdown(repository_facts_html(target, cli), unsafe_allow_html=True)
                with st.expander("Repository link", icon=":material/settings:"):
                    st.caption("Forgetting the link changes nothing on GitHub or Streamlit; the history is kept.")
                    if st.button("Forget this link", key="unlink_repo", icon=":material/link_off:"):
                        action = ("unlink", None)
            elif target is None:
                st.caption("Create or link the GitHub repository first (step 1).")
            elif step == 2:
                labels = {r.baseline: _release_label(r) for r in found}
                if st.session_state.get("publish_release_next") in labels:     # chosen by "Review it" (before the widget)
                    st.session_state["publish_release"] = st.session_state.pop("publish_release_next")
                versions = {r.baseline: r.version for r in found}
                recover_choice(st.session_state, "publish_release", list(labels),
                               lambda n: f"v{versions[n]} (baseline-{n})")
                chosen = st.selectbox("Release to publish", list(labels), format_func=labels.get, key="publish_release",
                                      help="Publishing an earlier release than the one online is a rollback: a new "
                                           "commit with the earlier files; the history is kept and nothing is forced.")
                choice = next(r for r in found if r.baseline == chosen)
                with action_row():
                    if st.button("Review publication", key="plan_publication", icon=":material/fact_check:"):
                        action = ("plan", None if choice.current else choice.baseline)
                    note("Reads the repository and lists exactly what would change. Nothing is sent.")
                stored_plan = st.session_state.get(PLAN_KEY)
                plan = PublishPlan.model_validate(stored_plan) if stored_plan else None
                if plan is not None and plan.repository == target.repository and plan.baseline == choice.baseline:
                    st.markdown(plan_html(plan), unsafe_allow_html=True)
                    if plan.ok and not plan.up_to_date:
                        count = len(plan.added) + len(plan.changed) + len(plan.removed)
                        verb = "roll back to" if plan.kind == "rollback" else "publish"
                        confirmed = st.checkbox(f"I confirm: {verb} release v{plan.version} by pushing {count} file "
                                                f"change(s) to {plan.repository} ({plan.visibility}), branch "
                                                f"{plan.branch}", key="confirm_publish")
                        if st.button("Roll back on GitHub" if plan.kind == "rollback" else "Publish to GitHub",
                                     key="publish_github", icon=":material/cloud_upload:", disabled=not confirmed,
                                     help=None if confirmed else "Tick the confirmation first."):
                            action = ("publish", plan)
                if latest is not None:
                    st.caption(f"Latest on GitHub: v{latest.version} in commit {latest.commit[:12]}.")
                if cli:
                    st.caption(f"A command-line app is not hosted on Streamlit: others clone the repository and run "
                               f"`{TERMINAL_COMMAND}` in Terminal.")
            elif latest is None:
                st.caption("Publish a release to GitHub first (step 2); then create the app on Streamlit Community "
                           "Cloud.")
            elif step == 3 and not target.streamlit_url:
                st.markdown(
                    f"Create the app once in your browser (Streamlit has no official way to do this for you):\n"
                    f"1. Open [{SHARE_URL}]({SHARE_URL}), signed in with your GitHub account, and click **Create "
                    "app**, then **Deploy a public app from GitHub** (the repository may stay private).\n"
                    f"2. Repository: `{target.repository}` · Branch: `{target.branch}` · Main file path: "
                    f"`{target.main_file}`\n"
                    "3. App URL: choose a name. Advanced settings: Python 3.13 if offered (the app was tested with "
                    "3.13); Secrets: leave empty — this app needs none"
                    + ("" if not target.visibility == "private" else
                       "; for a private repository, Streamlit asks once to authorise private repositories") + ".\n"
                    "4. Click **Deploy**, wait until the app shows, then copy its address here.")
                url = st.text_input("App URL", placeholder="https://your-app-name.streamlit.app", key="app_url")
                app_visibility = st.radio(
                    "App visibility (set in the app's Share settings on Streamlit)", ["public", "private"],
                    key="app_visibility", horizontal=True,
                    format_func=lambda v: {"public": "Public: anyone with the link",
                                           "private": "Private: only viewers you invite"}[v])
                st.caption("Repository visibility (GitHub) and app visibility (Streamlit) are separate: a private "
                           "repository can serve a public app.")
                if st.button("Register and check", key="register_app", icon=":material/verified:", disabled=not url,
                             help=None if url else "Enter the app's address first."):
                    action = ("register", (url, app_visibility))
            elif step == 3:
                st.markdown(f"Registered: [{target.streamlit_url}]({target.streamlit_url}) — "
                            f"**{target.app_visibility} app** (code: {target.visibility} repository)")
                st.caption("To register another address, forget the repository link in step 1 and link it again.")
            elif not target.streamlit_url:
                st.caption("Create the app on Streamlit and register its address first (step 3).")
            else:
                st.markdown(f"[{target.streamlit_url}]({target.streamlit_url}) — **{target.app_visibility} app** "
                            f"(code: {target.visibility} repository)")
                check = latest.cloud
                for message in visibility_notes(target, check):
                    st.caption(message)
                if check is not None:
                    st.markdown(cloud_check_html(check), unsafe_allow_html=True)
                state_text = ("pushed to GitHub; the hosted app is not verified yet" if check is None
                              else f"verified live on Streamlit (serves v{check.served_version})"
                              if check.status == "live" and check.release_matches
                              else "healthy on Streamlit; the release it runs is not confirmed"
                              if check.status == "live"
                              else f"pushed to GitHub; hosted app: {check.status.replace('_', ' ')}")
                st.caption(f"Latest: v{latest.version} in commit {latest.commit[:12]} — {state_text}"
                           + ("; you confirmed it works" if latest.confirmed_by_user else ""))
                with action_row():
                    if st.button("Verify hosted app", key="verify_cloud", icon=":material/monitor_heart:"):
                        action = ("verify", None)
                    if st.button("I opened it and it works", key="confirm_rendered", icon=":material/thumb_up:",
                                 disabled=latest.confirmed_by_user,
                                 help="Already confirmed for this release." if latest.confirmed_by_user else None):
                        action = ("confirm", None)
                note("FinAgent reads the app's health and the release it serves; whether the page renders "
                     "correctly only you can see in the browser.")
                if check is not None and check.failure:
                    earlier = [r for r in found if r.version < latest.version]
                    if earlier:
                        st.warning(f"The hosted app is not healthy on v{latest.version}. To roll back, choose "
                                   f"{_release_label(earlier[0])} under Release to publish (step 2) and review it.",
                                   icon=":material/warning:")

        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center",
                          key="cloud_nav"):
            if step > 1:
                st.button(f"← {CLOUD_STEPS[step - 2]}", key="cloud_back", on_click=_set_state,
                          args=(step_key, step - 1), help="Shows the previous step; nothing is sent.")
            else:
                st.markdown("")
            if step < last:
                st.button(f"Next: {CLOUD_STEPS[step]} →", key="cloud_next", on_click=_set_state,
                          args=(step_key, step + 1), help="Shows the next step; nothing is sent.")
        with st.expander("Is it ready to publish?", icon=":material/checklist:"):
            if st.button("Check now (reads your GitHub sign-in)", key="check_readiness", icon=":material/refresh:"):
                st.session_state["publish_readiness"] = [i.model_dump() for i in publish_readiness(workspace)]
            stored = st.session_state.get("publish_readiness")
            items = publish_readiness(workspace, check_github=False) if stored is None else stored
            from finagent.orchestrator.publishing import ReadinessItem
            st.markdown(readiness_html([i if isinstance(i, ReadinessItem) else ReadinessItem(**i) for i in items]),
                        unsafe_allow_html=True)

    if action is None:
        return
    kind, value = action
    if kind == "plan":
        st.session_state[step_key] = 2              # the plan is shown under step 2 (Release)
        result, plan = plan_action(workspace, value)
        st.session_state[PLAN_KEY] = plan.model_dump() if plan is not None else None
        if plan is not None:
            st.session_state["publish_release_next"] = plan.baseline
        store(result)
    elif kind == "publish":
        with st.spinner("Pushing the release to GitHub..."):
            store(publish_action(workspace, value, st.session_state.get("confirm_publish", False)))
        st.session_state.pop(PLAN_KEY, None)
    elif kind == "create":
        with st.spinner("Creating the repository on GitHub..."):
            store(create_repository_action(workspace, value[0], value[1],
                                           st.session_state.get("confirm_create_repo", False)))
    elif kind == "link":
        store(link_repository_action(workspace, value))
    elif kind == "unlink":
        store(unlink_repository_action(workspace))
        st.session_state.pop(PLAN_KEY, None)
    elif kind == "register":
        with st.spinner("Checking the hosted app..."):
            store(register_url_action(workspace, value[0], value[1]))
    elif kind == "verify":
        with st.spinner("Checking the hosted app (up to 45 s while Streamlit redeploys)..."):
            store(verify_cloud_action(workspace))
    elif kind == "confirm":
        store(confirm_rendered_action(workspace))
    elif kind == "dismiss":
        store(dismiss_cloud_request_action(workspace))
    elif kind == "local_rollback":
        with st.spinner("Starting the earlier release..."):
            store(launch_action(workspace, value))
    st.rerun()


def controls(workspace: Workspace, phase: PhaseView) -> None:
    artifact = phase.artifact
    if phase.code == "P7":
        maintenance_controls(workspace)
        return
    maintenance_banner(workspace, phase)
    if artifact == "deployment":
        deployment_controls(workspace, phase)
        return
    if artifact not in PHASES:
        with st.container(border=True, key="phase_info_card"):
            st.markdown(card_header(f"{phase.code} {phase.title}", "No agent run in the interface yet",
                                    None, phase.detail), unsafe_allow_html=True)
        return
    manifest = workspace.load_manifest()
    blocking = manifest.blocking_inputs(artifact)
    agent = AGENT_LABELS[PHASES[artifact][0]]
    in_review = phase.state == "IN_REVIEW"
    busy = run_in_progress(workspace, artifact)

    # Execution card: P4 generates one module at a time; the other phases run their agent once
    run_clicked = generate_clicked = False
    module_action: tuple[str, str] | None = None
    if artifact == "code":
        agent = "Developer"
        generate_clicked, module_action = module_card(workspace, phase, blocking, in_review, busy)
    else:
        with st.container(border=True, key="exec_card"):
            style, label = phase_card_status(phase.state)
            if artifact == "design":          # P2 and P3 on one page; the stage line says which one runs
                st.markdown(card_header(DESIGN_TITLE, DESIGN_SUBTITLE, style,
                                        phase.detail, label=label, stacked=True)
                            + design_stage_html(*design_stage(workspace)), unsafe_allow_html=True)
            else:
                st.markdown(card_header(f"{phase.code} {phase.title}", f"Handled by the {agent}",
                                        style, phase.detail, label=label, stacked=artifact == "requirements"),
                            unsafe_allow_html=True)
            run_label = "Re-run" if in_review else "Run phase"
            if artifact == "requirements":
                waiting = len(pending_questions(workspace, artifact))
                if waiting:  # P1 only: point to the questions panel; contrast answering with running again
                    st.markdown(pending_questions_note(waiting, agent, run_label), unsafe_allow_html=True)
            compact = artifact == "tests"          # P5: label, instructions and Run phase on one row
            revision_block = (run_phase_block(workspace) if artifact == "tests"
                              else requirement_block(workspace) if artifact == "requirements" else None)
            revision_block = revision_block or (maintenance_review_block(workspace, artifact) if in_review else None)
            if compact:
                label_col, field_col, run_row = st.columns([1.15, 3.2, 0.9], vertical_alignment="center",
                                                           gap="small")
                with label_col:
                    st.markdown(compact_label_html(INSTRUCTION_LABEL, INSTRUCTION_TIP), unsafe_allow_html=True)
                with field_col:
                    st.text_area(INSTRUCTION_LABEL, key=f"instruction_{artifact}", height=COMPACT_INSTRUCTION_HEIGHT,
                                 placeholder=PLACEHOLDERS[artifact], label_visibility="collapsed")
                request_id = maintenance_run(workspace, artifact)
            else:
                instruction_input(workspace, artifact)
            comment_note = "" if in_review else pending_comment_note(last_reject_comment(workspace, artifact), agent)
            if comment_note and not compact:
                st.markdown(comment_note, unsafe_allow_html=True)
            if not compact:
                run_row = (st.container(horizontal=True, vertical_alignment="center", gap="small", key="p1_run_row")
                           if artifact == "requirements" else action_row())
            with run_row:
                run_clicked = st.button(
                    run_label, key="run_phase",
                    icon=":material/refresh:" if in_review else ":material/play_arrow:",
                    disabled=bool(blocking) or revision_block is not None or busy is not None,
                    help=f"Approve first: {', '.join(blocking)}" if blocking else revision_block or busy,
                    width="stretch" if compact else "content",
                )
            if compact:
                if request_id is not None:
                    st.markdown(maintenance_run_note(request_id), unsafe_allow_html=True)
                if comment_note:
                    st.markdown(comment_note, unsafe_allow_html=True)
            run_note = (busy if busy else f"Waiting for approval of: {', '.join(blocking)}" if blocking
                        else f"{run_label} is paused: {revision_block}." if revision_block
                        else "Re-running replaces the pending proposal." if in_review
                        else P1_RUN_NOTE if artifact == "requirements" else None)
            if run_note:
                with run_row if not compact else action_row():
                    note(run_note)

    # P1: feedback for Run phase, Approve and Reject, right under the card (where the review card is or was)
    feedback_at = P1_ACTIONS if artifact == "requirements" else None
    if feedback_at:
        contextual_feedback(feedback_at)
    # controls() only renders the selected phase. Once P2 is approved too, the card offered "Continue to P2 Design"
    # under a header saying "All phases approved. Submit a change request" (December 2026 UI review): two next steps.
    if (artifact == "requirements" and phase.state == "APPROVED"
            and workspace.load_manifest().state_of("design") != ArtifactState.APPROVED):
        p1_next_step(phase)
    correction_action = requirement_correction_panel(workspace) if artifact == "requirements" else None
    change_action = (requirement_change_card(workspace, phase.code.lower())
                     if phase.code in ("P1", "P2", "P4", "P5") else None)

    # P5: run the tests against the approved code and review the results before the decision
    test_action = test_run_card(workspace) if artifact == "tests" else None

    # Review decision card, only while a proposal waits for a decision
    approve_clicked = reject_clicked = False
    if in_review:
        version = manifest.artifacts[artifact].version
        with st.container(border=True, key="review_card"):
            st.markdown(card_header("Review decision", f"{artifact} v{version} proposed by the {agent}",
                                    "IN_REVIEW", stacked=artifact in ("requirements", "design")), unsafe_allow_html=True)
            if artifact == "requirements":
                approve_clicked, reject_clicked = p1_review_body(workspace)
            else:
                # Full-width comment, then the decision buttons at their natural width (never squeezed)
                st.text_input("Review comment (sent to the agent if you reject)", key=f"comment_{artifact}")
                scope = design_approval_block(workspace) if artifact == "design" else None
                if scope is not None:
                    requirement, unrelated = scope
                    st.warning(f"This design update for {requirement} also changes elements that do not trace it: "
                               f"{'; '.join(unrelated)}. Approve only if these changes are intended; otherwise "
                               "reject with a comment.")
                    st.checkbox(f"I reviewed and accept the changes outside {requirement}", key=SCOPE_ACK_KEY)
                elif artifact in ("design", "tests") and maintenance_scope_note(workspace, artifact):
                    scope = ("maintenance", [])
                retiring = retiring_modules(workspace) if artifact == "code" else []
                if retiring:
                    note(f"Approving also retires {', '.join(retiring)} (its class left the design): removed from "
                         "the workspace and kept in module_history/.")
                left = left_open(workspace, artifact)
                if left:
                    st.info(f"{left[0].upper()}{left[1:]}. Restore start version in P7 discards it; approve it only "
                            "if you still want it.", icon=":material/block:")
                untested = tests_approval_block(workspace) if artifact == "tests" else None
                not_reproduced = reproduction_problem(workspace) if artifact == "tests" and not untested else None
                if not_reproduced:
                    st.warning(f"Not reproduced: {not_reproduced}.", icon=":material/bug_report:")
                    st.checkbox("No test can show this bug: approve these tests anyway", key=REPRO_ACK_KEY)
                with action_row():
                    approve_clicked = st.button("Approve", key="approve", icon=":material/check:",
                                                disabled=untested is not None or (
                                                    scope is not None
                                                    and not st.session_state.get(SCOPE_ACK_KEY, False)) or (
                                                    not_reproduced is not None
                                                    and not st.session_state.get(REPRO_ACK_KEY, False)),
                                                help=untested)
                    reject_clicked = st.button("Reject", key="reject", icon=":material/close:")
                    if artifact == "design":
                        note(f"Approve: design v{version} becomes the approved design. Reject: it is set aside and "
                             "the Designer gets your comment on the next run.")
                    if untested:
                        note(f"To approve: {untested}.")

    if discard_panel(workspace, artifact):
        store(discard_revision_action(workspace, artifact))
        st.rerun()

    if run_clicked:
        def run_agent() -> None:
            typed = st.session_state.get(f"instruction_{artifact}", "")
            store(run_phase_action(workspace, artifact, typed), at=feedback_at)
            if typed.strip() and same_text(typed, last_instruction(workspace, artifact)):
                clear_next_run(f"instruction_{artifact}")      # sent: left in the box it would be sent again
        defer(f"The {agent} is working. Live calls can take a minute.", run_agent)
    if generate_clicked:
        defer("The Developer is writing the next module. Live calls can take a few minutes.",
              lambda: store(generate_module_action(workspace)))
    if module_action is not None:
        kind, path = module_action
        if kind == "accept":
            store(accept_module_action(workspace, path))
        elif kind == "submit":
            store(submit_code_action(workspace))
        elif kind == "retire":
            progress = module_progress(workspace)
            store(retire_modules_action(workspace, progress.obsolete if progress else []))
        elif kind == "design_revise":
            result = revise_for_design_action(workspace, st.session_state.get(DESIGN_MODULES_KEY) or [],
                                              st.session_state.get(DESIGN_NOTE_KEY, ""))
            store(result)
            if result.level == "success":
                st.session_state.pop(DESIGN_MODULES_KEY, None)
                st.session_state.pop(DESIGN_NOTE_KEY, None)
        elif kind == "cancel_reopen":
            store(cancel_reopen_action(workspace, path))
        elif kind == "reopen":
            result = reopen_module_action(workspace, path, st.session_state.get(REOPEN_FEEDBACK_KEY, ""))
            store(result)
            if result.level == "success":
                st.session_state.pop(REOPEN_FEEDBACK_KEY, None)
        elif kind == "request_changes":
            result = request_changes_action(workspace, path, st.session_state.get(FEEDBACK_KEY, ""))
            store(result)
            if result.level == "success":
                st.session_state.pop(FEEDBACK_KEY, None)
        else:
            with st.spinner(f"The Developer is revising {path}. Live calls can take a few minutes."):
                store(regenerate_module_action(workspace, path))
        st.rerun()
    if test_action is not None:
        kind, target = test_action
        if kind == "run_tests":
            with st.spinner("Running the tests in the isolated runner environment..."):
                store(run_tests_action(workspace))
        elif kind == "diagnose":
            with st.spinner("The Tester is diagnosing the failure. Live calls can take a minute."):
                store(diagnose_action(workspace, *target))
        elif kind == "request_fix":
            run_id, nodeid, module, note_key = target
            result = request_fix_action(workspace, run_id, nodeid, module, st.session_state.get(note_key, ""))
            store(result)
            if result.level == "success":
                st.session_state.pop(note_key, None)
        elif kind == "request_requirement_fix":
            run_id, nodeid, requirement_key, note_key = target
            result = request_requirement_fix_action(workspace, run_id, nodeid,
                                                    st.session_state.get(requirement_key, ""),
                                                    st.session_state.get(note_key, ""))
            store(result)
            if result.level == "success":
                st.session_state.pop(note_key, None)
        elif kind == "resubmit":
            store(resubmit_tests_action(workspace))
        elif kind == "dismiss_request":
            store(dismiss_request_action(workspace))
        elif kind == "revise_test":
            run_id, nodeid, note_key = target
            result = revise_test_action(workspace, run_id, nodeid, st.session_state.get(note_key, ""))
            store(result)
            if result.level == "success":
                st.session_state.pop(note_key, None)
        elif kind == "regenerate_test":
            with st.spinner("The Tester is revising the test. Live calls can take a minute."):
                store(regenerate_test_action(workspace))
        elif kind == "test_feedback":
            result = revision_feedback_action(workspace, st.session_state.get(TEST_REVISION_FEEDBACK_KEY, ""))
            store(result)
            if result.level == "success":
                st.session_state.pop(TEST_REVISION_FEEDBACK_KEY, None)
        elif kind == "submit_test_revision":
            store(submit_test_revision_action(workspace))
        elif kind == "cancel_test_revision":
            store(cancel_revision_action(workspace))
        else:
            result = send_failures_action(workspace, st.session_state.get(TEST_NOTE_KEY, ""))
            store(result)
            if result.level != "error":
                st.session_state.pop(TEST_NOTE_KEY, None)
        st.rerun()
    if correction_action is not None:
        kind = correction_action[0]
        if kind == "regenerate_requirement":
            with st.spinner("The Requirements Analyst is correcting the requirement. Live calls can take a minute."):
                store(regenerate_requirement_action(workspace), at=feedback_at)
        elif kind == "requirement_feedback":
            result = requirement_feedback_action(workspace, st.session_state.get(REQUIREMENT_FEEDBACK_KEY, ""))
            store(result, at=feedback_at)
            if result.level == "success":
                st.session_state.pop(REQUIREMENT_FEEDBACK_KEY, None)
        elif kind == "submit_requirement_correction":
            store(submit_requirement_correction_action(workspace), at=feedback_at)
        else:
            store(cancel_requirement_correction_action(workspace), at=feedback_at)
        st.rerun()
    if change_action is not None:
        if change_action[0] == "keep":
            result = keep_unchanged_action(workspace, change_action[1], bool(st.session_state.get(change_action[2])))
            store(result, at=feedback_at)
            if result.level == "success":
                st.session_state.pop(change_action[2], None)
        elif change_action[0] == "update_design":
            with st.spinner("The Designer is updating the design. Live calls can take a minute."):
                store(update_design_action(workspace), at=feedback_at)
        else:
            _, modules_key, note_key = change_action
            result = revise_modules_action(workspace, st.session_state.get(modules_key) or [],
                                           st.session_state.get(note_key, ""))
            store(result, at=feedback_at)
            if result.level == "success":
                st.session_state.pop(note_key, None)
                st.session_state.pop(modules_key, None)
        st.rerun()
    if approve_clicked:
        result = approve_action(workspace, artifact, confirmed_scope=bool(st.session_state.get(SCOPE_ACK_KEY)))
        store(result, at=feedback_at)
        if result.level == "success":
            st.session_state.pop(SCOPE_ACK_KEY, None)
            st.session_state.pop(REPRO_ACK_KEY, None)
        st.rerun()
    if reject_clicked:
        comment = st.session_state.get(f"comment_{artifact}", "")
        result = reject_action(workspace, artifact, comment)
        store(result, at=feedback_at)
        if artifact == "requirements" and not comment.strip() and result.level != "error":
            st.session_state[MESSAGE_HINT_KEY] = REJECT_WITHOUT_FEEDBACK_HINT  # non-blocking: the reject happened
        st.rerun()


CONTINUE_TO_P2_KEY = "continue_to_p2"


def go_to_p2() -> None:
    """Select P2 Design through the sidebar's own phase state (the same as clicking P2 there).
    It only changes what is shown: it runs no agent and touches no artifact, baseline or approval."""
    st.session_state[PHASE_KEY] = "P2"


def p1_next_step(phase: PhaseView) -> None:
    """After P1 is approved: say so, name the next phase and offer to open it."""
    with st.container(border=True, key="p1_next_step"):
        st.markdown(card_header("Next step: P2 Design",
                                f"Requirements {phase.detail} are approved. The next step is the design phase, "
                                "where the Designer turns them into a design model.", stacked=True),
                    unsafe_allow_html=True)
        st.button("Continue to P2 Design", key=CONTINUE_TO_P2_KEY, type="primary", icon=":material/arrow_forward:",
                  on_click=go_to_p2, help="Opens P2 Design. Nothing runs until you start that phase.")
        st.caption("Opening P2 does not start the Designer: you run it from the P2 card when you are ready.")


REVIEW_FEEDBACK_LABEL = "Feedback for the Requirements Analyst"
REVIEW_FEEDBACK_NOTE = ("Optional when you approve. Recommended when you reject: "
                        "the Requirements Analyst receives it on the next run.")
REJECT_WITHOUT_FEEDBACK_HINT = ("No feedback was sent with this rejection. Before running again, describe what "
                                "should change in the project idea field, so the Requirements Analyst knows what to fix.")


def p1_review_body(workspace: Workspace) -> tuple[bool, bool]:
    """P1 review card: a summary of the proposed changes, a pointer to the full proposal, multiline
    feedback (same comment_requirements key) and the unchanged Approve / Reject buttons."""
    st.markdown(review_card_summary(load_requirements_review(workspace)), unsafe_allow_html=True)
    st.caption("Read the full proposal in the **Artifact** tab below before you decide.")
    st.text_area(REVIEW_FEEDBACK_LABEL, key="comment_requirements", height=110, help=REVIEW_FEEDBACK_NOTE,
                 placeholder="e.g. 'Add a requirement for exporting expenses as CSV.'")
    st.caption(REVIEW_FEEDBACK_NOTE)
    scope = maintenance_scope_note(workspace, "requirements")
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):  # wraps on narrow screens
        approve_clicked = st.button("Approve", key="approve", icon=":material/check:",
                                    disabled=scope and not st.session_state.get(SCOPE_ACK_KEY, False))
        reject_clicked = st.button("Reject", key="reject", icon=":material/close:")
    return approve_clicked, reject_clicked


def maintenance_scope_note(workspace: Workspace, artifact: str) -> bool:
    """A proposal made for a maintenance request that also changes what the request does not cover: a warning
    and the confirmation checkbox (approving needs it). Returns True when the confirmation is needed."""
    outside = scope_problems(workspace, artifact)
    if outside is None:
        return False
    request_id, changes = outside
    st.warning(f"This {artifact} proposal for maintenance request {request_id} also changes what the request does "
               f"not cover: {'; '.join(changes)}. Approve only if these changes are intended; otherwise reject it "
               "with a comment.")
    st.checkbox(f"I reviewed and accept the changes outside request {request_id}", key=SCOPE_ACK_KEY)
    return True


FEEDBACK_KEY = "comment_module_feedback"  # "comment_" keys are cleared when the workspace changes
REOPEN_PATH_KEY = "comment_reopen_module"
REOPEN_FEEDBACK_KEY = "comment_reopen_feedback"
DESIGN_MODULES_KEY = "comment_p4_design_modules"  # P4 after a design change (cleared on a workspace switch)
DESIGN_NOTE_KEY = "comment_p4_design_note"


def run_in_progress(workspace: Workspace, artifact: str) -> str | None:
    """A run of this phase still in progress (its run lock is live), shown above the phase card; None when idle.

    Streamlit's fastReruns start a new page run as soon as the developer clicks anything while an agent works: the
    spinner of the first run disappears and the page looks idle. The run lock outlives that, so the page can still
    say a run is going on, disable the buttons that would start another one, and refresh itself when it ends."""
    started = active_run(workspace.root, artifact)
    if started is None:
        return None
    with st.container(key="run_in_progress"):
        st.info(f"{IN_PROGRESS} (started {int(time.time() - started)} s ago). This page updates by itself when it "
                "finishes; until then the buttons that would start another run are disabled.",
                icon=":material/hourglass_top:")
        await_run_end(str(workspace.root), artifact)
    return f"{IN_PROGRESS}; wait for it to finish."


# The P6 operations that hold a run lock (orchestrator/deployment.py, demo_data.py), with what the page calls them
P6_RUNS = (("deployment", "Preparing the deployment package"),
           ("deployment_smoke", "A smoke test (or the check of an exported package)"),
           ("deployment_local", "Launching the app with saved data"),
           ("deployment_demo", "Preparing the populated demo"),
           ("deployment_blank", "Starting the blank copy"))


def deployment_in_progress(workspace: Workspace) -> str | None:
    """run_in_progress for P6, whose operations hold their own locks. December 2026: the first Launch Populated Demo
    of a release asks the Developer for demo data (about a minute); a click during it started a new page run that
    showed every P6 button enabled, a second launch then failed with "another run of this phase is still in
    progress", and the page kept that error although the first launch had started the demo."""
    for lock, what in P6_RUNS:
        started = active_run(workspace.root, lock)
        if started is None:
            continue
        with st.container(key="run_in_progress"):
            st.info(f"{what} is still in progress (started {int(time.time() - started)} s ago). This page updates "
                    "by itself when it finishes; until then the P6 buttons that would start or stop something are "
                    "disabled.", icon=":material/hourglass_top:")
            await_run_end(str(workspace.root), lock)
        return f"{what} is still in progress; wait for it to finish"
    return None


@st.fragment(run_every=RUN_POLL_SECONDS)
def await_run_end(root: str, artifact: str) -> None:
    """Polls the run lock; once the run released it, reruns the whole page so its result and new state show."""
    if active_run(root, artifact) is None:
        st.rerun(scope="app")


def module_card(workspace: Workspace, phase: PhaseView, blocking: list[str],
                in_review: bool, busy: str | None = None) -> tuple[bool, tuple[str, str] | None]:
    """P4 execution card: module progress, Generate next module, and the review of the current module.

    A module in review gets Accept module and Request changes (with feedback); a module that needs changes
    gets Regenerate module (a new AI request). After the final review rejected the assembled proposal, one
    accepted module can be reopened with feedback (Step C-2b). Returns (Generate next module clicked,
    (action, path) or None) with action "accept", "request_changes", "regenerate", "reopen" or "submit"
    (every planned module accepted).
    """
    progress = module_progress(workspace)
    reason = busy or blocked_reason(progress, blocking, in_review)
    active = progress is not None and not in_review
    reviewing = progress.in_review[0] if active and progress.in_review else None
    revising = progress.needs_changes[0] if active and progress.needs_changes else None
    reopened = next((p for p in (reviewing, revising) if p and open_reopen(workspace, p)), None)
    action: tuple[str, str] | None = None
    with st.container(border=True, key="exec_card"):
        style, label = phase_card_status(phase.state)
        st.markdown(card_header(f"{phase.code} {phase.title}", "Handled by the Developer, one module at a time",
                                style, phase.detail, label=label, stacked=True), unsafe_allow_html=True)
        if progress is not None:
            manifest = workspace.load_manifest()
            design, code = manifest.artifacts.get("design"), manifest.artifacts.get("code")
            feedback = {path: revision.feedback for path in progress.needs_changes
                        if (revision := latest_revision(workspace, path)) is not None}
            with st.container(key=f"p4_modules_{workspace.root.name}"):   # a new workspace resets Show all/Expand all
                st.markdown(module_progress_html(
                    progress, scope=workspace.root.name, design_version=design.approved_version if design else None,
                    built_on=code.based_on.get("design") if code else None, notes=feedback,
                    running=busy is not None), unsafe_allow_html=True)
        fix_loop_note(workspace)
        # the module waiting for a decision: its controls in a panel styled as that module's expanded row
        current = reviewing or revising
        with st.container(key="p4_module_review") if current is not None else nullcontext():
            if current is not None:
                st.markdown(review_row_html(progress, current), unsafe_allow_html=True)
            if reviewing is not None:
                with action_row():
                    if st.button("Accept module", key="accept_module", icon=":material/check:"):
                        action = ("accept", reviewing)
                    note(f"Accepting keeps {reviewing} for the final code proposal. It does not approve the P4 phase.")
                st.text_area("Requested changes", key=FEEDBACK_KEY, height=90,
                             placeholder="Describe what the Developer should change in this module.")
                with action_row():
                    if st.button("Request changes", key="request_changes", icon=":material/edit_note:"):
                        action = ("request_changes", reviewing)
                    note("Saves your feedback and marks the module NEEDS CHANGES. No AI request is made.")
            if revising is not None:
                revision = latest_revision(workspace, revising)
                if revision is not None:
                    st.markdown(f'<div class="fa-summary-note">Your feedback (round {revision.round}): '
                                f'{html.escape(revision.feedback)}</div>', unsafe_allow_html=True)
                with action_row():
                    if st.button("Regenerate module", key="regenerate_module", icon=":material/refresh:", disabled=busy is not None,
                                 help="Sends a new request to the AI model."):
                        action = ("regenerate", revising)
                    note(f"Sends a new AI request (a paid call) to rewrite only {revising} with your feedback.")
            if reopened is not None:
                for_request = open_reopen(workspace, reopened).status == REQUIREMENT_CHANGE
                with action_row():
                    if st.button("Keep unchanged" if for_request else "Cancel reopen", key="cancel_reopen",
                                 icon=":material/undo:", disabled=busy is not None):
                        action = ("cancel_reopen", reopened)
                    note(f"Keeps {reopened} exactly as approved: the change request does not need it changed. No AI "
                         "request is made." if for_request else
                         f"Puts {reopened} back exactly as it was before you reopened it. No AI request is made.")
        if active and progress.reopenable and not blocking:
            action = reopen_section(progress) or action
        if active and progress.obsolete and not blocking:
            st.markdown('<div class="fa-summary-note">The approved design no longer has a class for '
                        f'{html.escape(", ".join(progress.obsolete))}. Retire it so it does not stay in the '
                        'application; the code cannot be submitted until then.</div>', unsafe_allow_html=True)
            with action_row():
                if st.button("Retire obsolete modules", key="retire_modules", icon=":material/delete:"):
                    action = ("retire", "code")
                note("Removed only when the final review approves the code; the source is kept in "
                     "module_history/. No AI request is made.")
        update = design_update(workspace) if active and not blocking else None
        if update is not None and design_update_section(update):
            action = ("design_revise", "code")
        if (active and progress.complete and (progress.accepted or progress.retiring) and not progress.obsolete
                and not blocking):
            with action_row():
                if st.button("Submit code for final review", key="submit_code", icon=":material/send:",
                             disabled=bool(progress.blocked)):
                    action = ("submit", "code")
                retiring = f" and retires {', '.join(progress.retiring)}" if progress.retiring else ""
                note("Submission is paused until the problem above is fixed in a reopened module."
                     if progress.blocked else
                     f"Submits the code ({module_counts(progress)}){retiring} as one proposal for your "
                     "final review. No AI request is made; approving it is a separate step.")
        with action_row():
            clicked = st.button("Generate next module", key="generate_module", icon=":material/play_arrow:",
                                disabled=reason is not None, help=reason)
            if reason:
                note(reason)
    current = reviewing or revising
    if current is not None:
        revision_history(workspace, current)
    return clicked, action


def design_update_section(update: DesignUpdate) -> bool:
    """P4 when the approved design changed under approved code: choose the modules to send back to the Developer.
    Without it every module is approved and P4 has no action left (Generate, Submit and Reopen do not apply)."""
    since = f"design v{update.built_on}" if update.built_on else "an earlier design"
    st.markdown("**Update the code for the new design**")
    st.caption(f"The approved code was built on {since}; design v{update.current} is approved now. Choose the modules "
               "to revise. The modules whose class changed are preselected.")
    if update.changed:
        st.markdown('<ul class="fa-rows">' + "".join(
            f'<li><span class="fa-req-id">{html.escape(p)}</span> <span class="fa-muted">{html.escape(why)}</span></li>'
            for p, why in update.changed.items()) + "</ul>", unsafe_allow_html=True)
    chosen = st.session_state.get(DESIGN_MODULES_KEY)
    st.session_state[DESIGN_MODULES_KEY] = ([p for p in chosen if p in update.modules] if isinstance(chosen, list)
                                            else list(update.changed))
    st.multiselect("Modules to revise", update.modules, key=DESIGN_MODULES_KEY)
    st.text_area("Note for the Developer (optional)", key=DESIGN_NOTE_KEY, height=70)
    with action_row():
        clicked = st.button("Send modules to the Developer", key="p4_design_revise", icon=":material/undo:")
        note("Each chosen module becomes NEEDS CHANGES with the design change as feedback; every other module stays "
             "approved. No AI request is made now.")
    return clicked


def fix_loop_note(workspace: Workspace) -> None:
    """P4 side of the fix loop: where an open fix came from, and the way back to P5 once it is approved."""
    fixing = open_fix(workspace)
    if fixing is not None:
        st.markdown(f'<div class="fa-summary-note">Fixing {html.escape(fixing.path)} for the failing test '
                    f'{html.escape(fixing.nodeid)} from P5 {html.escape(fixing.run_id)}. After the final approval, '
                    'run the tests again in P5.</div>', unsafe_allow_html=True)
        return
    waiting = [r for r in fix_records(workspace) if r.status == "awaiting_rerun" and r.artifact == "code"]
    if waiting:
        st.markdown(f'<div class="fa-summary-note">Code v{waiting[-1].version} with the fix for '
                    f'{html.escape(waiting[-1].nodeid)} is approved. Run the tests again in P5.</div>',
                    unsafe_allow_html=True)
        st.button("Open P5 Testing", key="open_p5", icon=":material/arrow_forward:", on_click=open_phase,
                  args=("P5",))


def reopen_section(progress: ModuleProgress) -> tuple[str, str] | None:
    """After a final rejection, or while the complete proposal cannot be submitted: pick one accepted module,
    describe the changes, Reopen module."""
    if progress.rejected and not progress.blocked:
        st.markdown("**Revise after the final review**")
        st.caption("The final review rejected the code proposal. Every accepted module is kept. "
                   "Reopen the one module that needs changes (an accepted module or approved code), "
                   "or submit the code again unchanged.")
    else:
        st.markdown("**Fix what stops the submission**")
        st.caption("Every module is accepted, but the application as a whole has a problem no single module review "
                   "shows. Reopen the module that needs the fix and say what to change; the others stay as they are.")
    for problem in progress.blocked[:5]:
        st.markdown(f'<div class="fa-summary-note">{html.escape(problem)}</div>', unsafe_allow_html=True)
    if progress.rejection_comment:
        st.markdown(f'<div class="fa-summary-note">Final review comment: '
                    f'{html.escape(progress.rejection_comment)}</div>', unsafe_allow_html=True)
    options = progress.reopenable
    if st.session_state.get(REOPEN_PATH_KEY) not in options:
        st.session_state.pop(REOPEN_PATH_KEY, None)
    path = st.selectbox("Module to reopen", options, key=REOPEN_PATH_KEY)
    st.text_area("Changes for the reopened module", key=REOPEN_FEEDBACK_KEY, height=90,
                 placeholder="Describe what the Developer should change in this module.")
    with action_row():
        clicked = st.button("Reopen module", key="reopen_module", icon=":material/undo:")
        note("Saves your feedback and marks only this module NEEDS CHANGES. No AI request is made; "
             "the other accepted modules stay exactly as they are.")
    return ("reopen", path) if clicked and path else None


def revision_history(workspace: Workspace, path: str) -> None:
    """Read-only comparison of the version that was sent back and the version shown now."""
    revision = latest_revision(workspace, path)
    if revision is None or revision.previous_source is None:
        return
    with st.expander(f"Revision history: {safe_label(path)}, round {revision.round}", icon=":material/history:"):
        st.markdown(f'<div class="fa-summary-note">Feedback: {html.escape(revision.feedback)}</div>',
                    unsafe_allow_html=True)
        st.caption(f"Previous version (round {revision.round}, kept in {revision.previous})")
        st.code(revision.previous_source, language="python")
        if revision.current_source is not None and revision.current_source != revision.previous_source:
            st.caption("Revised version")
            st.code(revision.current_source, language="python")
            st.caption("Changes from the previous version")
            st.code("".join(difflib.unified_diff(
                revision.previous_source.splitlines(keepends=True), revision.current_source.splitlines(keepends=True),
                fromfile=f"previous/{path}", tofile=f"revised/{path}")), language="diff")


TEST_NOTE_KEY = "comment_test_failures"  # "comment_" keys are cleared when the workspace changes
TEST_REVISION_FEEDBACK_KEY = "comment_test_revision_feedback"


def test_request_card(workspace: Workspace, where: str) -> str | None:
    """A pending request to run the tests (from chat or the Tester): Run tests now or Dismiss.
    Nothing runs until the developer clicks. Returns "run", "dismiss" or None."""
    request = pending_test_run(workspace)
    if request is None:
        return None
    plan = planned_tests(workspace)
    who = "You asked in the chat" if request.requested_by == "developer" else "The Tester asks"
    choice = None
    with st.container(border=True, key=f"{where}_test_request_card"):
        st.markdown(card_header("Test run requested", f"{who} to run the tests"), unsafe_allow_html=True)
        st.markdown(f'<div class="fa-summary-note">{html.escape(request.reason)}</div>', unsafe_allow_html=True)
        if plan.blocked:
            st.caption(f"Cannot run now: {plan.blocked}")
        else:
            what = "proposed" if plan.source == "proposal" else "approved"
            st.caption(f"Runs the {what} tests v{plan.tests_version} against the approved code v{plan.code_version} "
                       "in the isolated runner environment (a clean temporary copy, no secrets, time limits). "
                       "Generated code runs only when you click Run tests now.")
        with action_row():
            if st.button("Run tests now", key=f"{where}_confirm_run", icon=":material/science:",
                         disabled=plan.blocked is not None):
                choice = "run"
            if st.button("Dismiss", key=f"{where}_dismiss_run", icon=":material/close:"):
                choice = "dismiss"
    return choice


def test_revision_panel(workspace: Workspace) -> tuple[str, None] | None:
    """The one test under revision: feedback, Regenerate test, then compare, submit or request changes again;
    Cancel revision at any point (also once submitted) restores the test as it was."""
    revision = active_test_revision(workspace)
    if revision is None:
        return None
    action = None
    with st.container(border=True, key="test_revision_card"):
        submitted = revision.state == "submitted"
        st.markdown(card_header("Test revision", f"{revision.label}, round {revision.round}",
                                "IN_REVIEW" if submitted else "DRAFT"), unsafe_allow_html=True)
        with action_row():
            if st.button("Cancel revision", key="cancel_test_revision", icon=":material/cancel:"):
                action = ("cancel_test_revision", None)
            note("Restores the test exactly as it was before this revision (approved, or as proposed) and the "
                 "tests' earlier state. Every revised version stays in test_history/. No AI request is made.")
        if submitted:
            st.markdown('<div class="fa-summary-note">The revised test is in the review card. Run the tests, then '
                        'approve or reject it there.</div>', unsafe_allow_html=True)
            return action
        with st.expander("Feedback for the Tester", icon=":material/feedback:"):
            st.code(revision.feedback, language="text")
        if revision.error:
            st.markdown(f'<div class="fa-summary-note">Last attempt failed: {html.escape(revision.error)}</div>',
                        unsafe_allow_html=True)
        if revision.state == "needs_regeneration":
            with action_row():
                if st.button("Regenerate test", key="regenerate_test", icon=":material/refresh:",
                             help="Sends a new request to the AI model."):
                    action = ("regenerate_test", None)
                note(f"Sends a new AI request (a paid call) to correct {revision.path} so pytest can collect it; "
                     "every test and requirement tag of the file must stay, and no other file changes."
                     if revision.whole_file else
                     f"Sends a new AI request (a paid call) to rewrite only {revision.target}; every other test "
                     "of the file must stay unchanged.")
            return action
        if revision.previous_source is not None and revision.current_source is not None:
            with st.expander("Changes to the file" if revision.whole_file else "Changes to the test", expanded=True,
                             icon=":material/difference:"):
                st.code("".join(difflib.unified_diff(
                    revision.previous_source.splitlines(keepends=True), revision.current_source.splitlines(keepends=True),
                    fromfile=f"previous/{revision.path}", tofile=f"revised/{revision.path}")) or "(no changes)",
                    language="diff")
        with action_row():
            if st.button("Submit revised test for review", key="submit_test_revision", icon=":material/send:"):
                action = ("submit_test_revision", None)
            note("Run tests checks the revision against the approved code; approving it applies only this file.")
        st.text_area("Requested changes", key=TEST_REVISION_FEEDBACK_KEY, height=80,
                     placeholder="Describe what the Tester should change in the revised test.")
        with action_row():
            if st.button("Request changes again", key="test_changes_again", icon=":material/edit_note:"):
                action = ("test_feedback", None)
            note("Saves your feedback for another round. No AI request is made.")
    return action


REQUIREMENT_FEEDBACK_KEY = "comment_requirement_correction_feedback"
SCOPE_ACK_KEY = "comment_design_scope_ack"   # confirms design changes outside a corrected requirement
REPRO_ACK_KEY = "comment_repro_ack"          # approves reproducing tests that pass on the buggy code
RELEASE_SEEN_KEY = "release_choice_current"  # the approved release the Release choice was made under
STEP_CHIPS = {"done": ("added", "DONE"), "choose": ("modified", "NEXT"), "rerun": ("modified", "NEXT"),
              "in_progress": ("modified", "IN PROGRESS"), "waiting": ("unchanged", "WAITING")}


def requirement_correction_panel(workspace: Workspace) -> tuple[str, None] | None:
    """P1: the one requirement under correction from P5: feedback, Regenerate requirement, compare, submit or
    request changes again; Cancel correction at any point restores the approved requirements."""
    correction = active_requirement_correction(workspace)
    if correction is None:
        return None
    action = None
    with st.container(border=True, key="requirement_correction_card"):
        submitted = correction.state == "submitted"
        st.markdown(card_header("Requirement correction", f"{correction.requirement_id} from the failing test "
                                f"{correction.nodeid} ({correction.run_id}), round {correction.round}",
                                "IN_REVIEW" if submitted else "DRAFT"), unsafe_allow_html=True)
        st.caption(f"Change request {correction.change_id}: only {correction.requirement_id} may change. After "
                   "approval, the approved design, code and tests become STALE and are kept or updated in order.")
        with action_row():
            if st.button("Cancel correction", key="cancel_requirement_correction", icon=":material/cancel:"):
                action = ("cancel_requirement_correction", None)
            note("Restores the approved requirements; nothing downstream changes. The corrected version stays in "
                 "requirement_history/. No AI request is made.")
        if submitted:
            st.markdown('<div class="fa-summary-note">The corrected requirement is in the review card below. '
                        'Approve it, or reject it with a comment for another round.</div>', unsafe_allow_html=True)
            return action
        with st.expander("Failure, diagnosis and feedback for the Requirements Analyst", icon=":material/feedback:"):
            st.code(correction.feedback, language="text")
        if correction.error:
            st.markdown(f'<div class="fa-summary-note">Last attempt failed: {html.escape(correction.error)}</div>',
                        unsafe_allow_html=True)
        if correction.state == "needs_regeneration":
            with action_row():
                if st.button("Regenerate requirement", key="regenerate_requirement", icon=":material/refresh:",
                             help="Sends a new request to the AI model."):
                    action = ("regenerate_requirement", None)
                note(f"Sends a new AI request (a paid call) to correct only {correction.requirement_id}; every "
                     "other requirement must stay unchanged.")
            return action
        with st.expander(f"Changes to {correction.requirement_id}", expanded=True, icon=":material/difference:"):
            st.code("".join(difflib.unified_diff(
                (correction.previous_requirement or "").splitlines(keepends=True),
                (correction.current_requirement or "").splitlines(keepends=True),
                fromfile=f"previous/{correction.requirement_id}", tofile=f"corrected/{correction.requirement_id}"))
                or "(no changes)", language="diff")
        with action_row():
            if st.button("Submit corrected requirement for review", key="submit_requirement_correction",
                         icon=":material/send:"):
                action = ("submit_requirement_correction", None)
            note("The review card decides; approving applies only requirements.json and requirements.md.")
        st.text_area("Requested changes", key=REQUIREMENT_FEEDBACK_KEY, height=80,
                     placeholder="Describe what the Requirements Analyst should change in the corrected requirement.")
        with action_row():
            if st.button("Request changes again", key="requirement_changes_again", icon=":material/edit_note:"):
                action = ("requirement_feedback", None)
            note("Saves your feedback for another round. No AI request is made.")
    return action


def requirement_change_card(workspace: Workspace, where: str) -> tuple | None:
    """After an approved requirement correction: design, code and tests in order, what traces the requirement,
    and the next step: update the design with the Designer, revise the affected modules with the Developer, or
    (explicitly confirmed) reuse an unchanged version; then run and re-submit the tests in P5."""
    record = pending_downstream(workspace)
    if record is None:
        return None
    action = None
    steps = downstream_steps(workspace, record)
    with st.container(border=True, key=f"{where}_requirement_change_card"):
        st.markdown(card_header("Requirement change: downstream updates",
                                f"{record.requirement_id} was corrected for {record.nodeid} ({record.run_id}); "
                                f"change request {record.change_id}"), unsafe_allow_html=True)
        rows = []
        for step in steps:
            chip, label = ("unchanged", "REUSED") if step.kept else STEP_CHIPS[step.step]
            traced = f" · traces: {', '.join(step.affected[:6])}" if step.affected else ""
            rows.append(f'<li><span class="fa-chip fa-chip-{chip}">{label}</span> '
                        f'<span class="fa-req-id">{step.phase} {html.escape(step.artifact)} v{step.version}</span> '
                        f'<span class="fa-muted">{html.escape(step.note + traced)}</span></li>')
        st.markdown(f'<ul class="fa-rows">{"".join(rows)}</ul>', unsafe_allow_html=True)
        current = next((s for s in steps if s.step != "done"), None)
        if current is None:
            return None
        if current.artifact == "design" and current.step == "choose":
            with action_row():
                if st.button("Update design with the Designer", key=f"{where}_update_design",
                             icon=":material/edit:", help="Sends a new request to the AI model."):
                    action = ("update_design",)
                note("A new AI request: the Designer gets the requirement before and after and keeps every other "
                     "element. You review and approve the proposal in P2.")
        if current.artifact == "design" and current.step == "in_progress":
            unrelated = design_scope(workspace, record)
            if unrelated:
                st.markdown('<div class="fa-summary-note">The proposal also changes elements that do not trace '
                            f'{html.escape(record.requirement_id)}: {html.escape(", ".join(unrelated))}. Approving '
                            'it in P2 needs your explicit confirmation of these changes.</div>',
                            unsafe_allow_html=True)
        missing: list[str] = []
        obsolete: list[str] = []
        if current.artifact == "code" and current.step == "choose":
            progress = module_progress(workspace)
            approved = progress.approved if progress else []
            missing = [t.path for t in (progress.tasks if progress else []) if t.path not in approved]
            obsolete = obsolete_code(workspace)
            affected = affected_modules(workspace, record)
            if approved or obsolete:
                st.markdown("**Revise the affected modules with the Developer**")
                if affected:
                    st.markdown('<ul class="fa-rows">' + "".join(
                        f'<li><span class="fa-req-id">{html.escape(p)}</span> '
                        f'<span class="fa-muted">{html.escape(why)}</span></li>' for p, why in affected.items())
                        + "</ul>", unsafe_allow_html=True)
                st.multiselect("Modules to revise", approved, default=[p for p in affected if p in approved],
                               key=f"comment_{where}_modules")
                if obsolete:
                    st.markdown('<div class="fa-summary-note">The updated design no longer has a class for '
                                f'{html.escape(", ".join(obsolete))}. It is retired with this revision: listed in the '
                                'P4 final review, removed at the approval and kept in module_history/.</div>',
                                unsafe_allow_html=True)
                st.text_area("Note for the Developer (optional)", key=f"comment_{where}_module_note", height=70)
                with action_row():
                    label = ("Send to the Developer and retire obsolete modules" if obsolete
                             else "Send modules to the Developer")
                    if st.button(label, key=f"{where}_revise_modules", icon=":material/undo:"):
                        action = ("revise_modules", f"comment_{where}_modules", f"comment_{where}_module_note")
                    note("Each chosen module becomes NEEDS CHANGES in P4 with the change as feedback; every other "
                         "module stays approved. No AI request is made now.")
            if missing:
                st.markdown(f'<div class="fa-summary-note">The updated design adds {html.escape(", ".join(missing))}: '
                            'generate it with Generate next module in P4.</div>', unsafe_allow_html=True)
        if current.step == "choose" and not missing and not obsolete:  # reuse needs exactly the planned modules
            ack_key = f"comment_{where}_ack_{current.artifact}"
            st.checkbox(f"I checked {current.artifact} v{current.version} against the corrected "
                        f"{record.requirement_id} and it still satisfies it", key=ack_key)
            with action_row():
                if st.button(f"Reuse {current.artifact} v{current.version} unchanged",
                             key=f"{where}_keep_{current.artifact}", icon=":material/check:",
                             disabled=not st.session_state.get(ack_key, False)):
                    action = ("keep", current.artifact, ack_key)
                note(f"Approves the same {current.artifact} again by your decision; it is recorded as reused, not "
                     "updated. No AI request is made.")
        if current.phase.lower() != where:
            st.button(f"Open {PHASE_NAMES[nav_code(current.phase)]}", key=f"{where}_open_{current.phase.lower()}",
                      icon=":material/arrow_forward:", on_click=open_phase, args=(current.phase,),
                      help=f"Continue with the {current.artifact} there.")
    return action


def design_stage(workspace: Workspace) -> tuple[str, str]:
    """Which design phase the unified page works in, from the manifest: P2 until a design has been approved (the
    first architecture), P3 afterwards (every run or change request refines the approved design into a new
    proposal). Both run the Designer on the same design artifact with the same review and approval gates."""
    record = workspace.load_manifest().artifacts.get("design")
    approved = record.approved_version if record is not None else None
    if approved is None:
        in_review = record is not None and record.state == ArtifactState.IN_REVIEW
        return "P2", ("Review the first design proposal: approve it, or reject it with a comment for the Designer."
                      if in_review else "Run phase asks the Designer for the first architecture of the approved "
                                        "requirements.")
    if record.state == ArtifactState.IN_REVIEW:
        return "P3", (f"A refinement of the approved design v{approved} is in review: compare it below, then approve "
                      "or reject it. The approved design stays in force until you approve.")
    return "P3", (f"Run phase (or Request change on a design element) asks the Designer to refine the approved design "
                  f"v{approved}; the result is a new proposal you review. The approved design is never overwritten.")


def design_stage_html(code: str, text: str) -> str:
    label = "P2 · First design" if code == "P2" else "P3 · Refinement"
    return (f'<div class="fa-design-stage"><span class="fa-stage-chip">{label}</span>'
            f'<span>{html.escape(text)}</span></div>')


def open_phase(code: str) -> None:
    """Select a phase through the sidebar's own phase state (only changes what is shown); P3 opens the unified
    Design & Refinement page (P2)."""
    st.session_state[PHASE_KEY] = nav_code(code)


def test_run_card(workspace: Workspace) -> tuple[str, tuple[str, ...] | None] | None:
    """P5 test execution: Run tests, the latest results per requirement, each failure with its details, the
    Tester's diagnosis and Send to the Developer (a P4 fix), Send failures to the Tester while the proposed
    tests are in review, Re-submit after a code fix, and the history of fixes.
    Returns ("run_tests" | "diagnose" | "request_fix" | "send_failures" | "resubmit", args) or None."""
    plan = planned_tests(workspace)
    run = latest_run(workspace)
    outdated = run_freshness(workspace, run) if run is not None else None
    code_approved = workspace.load_manifest().state_of("code") == ArtifactState.APPROVED
    fixing = open_fix(workspace)
    revising = active_test_revision(workspace)
    correcting = active_requirement_correction(workspace)
    request = test_request_card(workspace, "p5")
    action = test_revision_panel(workspace)
    if request is not None:
        action = ("run_tests", None) if request == "run" else ("dismiss_request", None)
    if plan.blocked:
        description = plan.blocked
    else:
        what = "proposed" if plan.source == "proposal" else "approved"
        description = (f"Runs the {what} tests v{plan.tests_version} ({len(plan.files)} file(s)) against the "
                       f"approved code v{plan.code_version}. No AI request is made.")
    with st.container(border=True, key="test_run_card"):
        head, side = st.columns([1.1, 1], vertical_alignment="top", gap="medium")
        with head:
            st.markdown(card_header("Test execution", "Runs the tests against the approved code in the isolated "
                                    "runner environment"), unsafe_allow_html=True)
        with side, st.container(horizontal_alignment="right", gap="small", key="test_run_action"):
            if st.button("Run tests", key="run_tests", icon=":material/play_arrow:", disabled=plan.blocked is not None,
                         help=plan.blocked):
                action = ("run_tests", None)
            note(description)
        runner_notice()
        if fixing is not None:
            st.markdown(f'<div class="fa-summary-note">{html.escape(fixing.path)} is being fixed in P4 for '
                        f'{html.escape(fixing.nodeid)} ({html.escape(fixing.run_id)}). Regenerate, accept and approve '
                        'it there, then run the tests again here.</div>', unsafe_allow_html=True)
            st.button("Open P4 Code", key="open_p4", icon=":material/arrow_back:", on_click=open_phase, args=("P4",))
        if correcting is not None:
            st.markdown(f'<div class="fa-summary-note">{html.escape(correcting.requirement_id)} is being corrected '
                        f'in P1 for {html.escape(correcting.nodeid)} ({html.escape(correcting.run_id)}). After its '
                        'approval, update the design, code and tests in order, then run the tests again.</div>',
                        unsafe_allow_html=True)
            st.button("Open P1 Requirements", key="open_p1", icon=":material/arrow_back:", on_click=open_phase,
                      args=("P1",))
        if plan.stale and not plan.blocked:
            ready = run is not None and outdated is None
            st.markdown('<div class="fa-summary-note">The code changed since these tests were reviewed. Run them '
                        'against the new code, then re-submit them for review (or run the Tester again).</div>',
                        unsafe_allow_html=True)
            with action_row():
                if st.button("Re-submit tests for review", key="resubmit_tests", icon=":material/send:",
                             disabled=not ready, help=None if ready else "Run the tests against the new code first."):
                    action = ("resubmit", None)
                note("No AI request is made; approving them stays your decision.")
        expected = reproduction_note(workspace)
        if expected:
            st.markdown(f'<div class="fa-callout fa-callout-info">{html.escape(expected)}</div>', unsafe_allow_html=True)
        if run is None:
            return action
        st.markdown(run_summary_html(run, outdated), unsafe_allow_html=True)
        if run.error:
            st.markdown(f'<div class="fa-summary-note">Problem: {html.escape(run.error)}</div>',
                        unsafe_allow_html=True)
    current = outdated is None
    with st.container(border=True, key="test_coverage_card"):
        if run.cases:
            st.markdown(coverage_html(run, outdated, test_descriptions(workspace, run), workspace.root.name),
                        unsafe_allow_html=True)
        if run.collection_errors:
            files = ", ".join(c.nodeid for c in run.collection_errors)
            st.markdown('<div class="fa-summary-note"><span class="fa-chip fa-chip-removed">NOT COLLECTED</span> '
                        f'{html.escape(f"pytest could not collect {files}, so none of its tests ran; the other test files ran normally. Open the file below to see the error and send it back to the Tester.")}'
                        '</div>', unsafe_allow_html=True)
        for index, case in enumerate(run.failures):
            title = "NOT COLLECTED" if case.collection_error else case.outcome.upper()
            with st.expander(f"{title}: {nodeid_label(case.nodeid)}", icon=":material/error:"):
                if case.collection_error:
                    st.caption("pytest could not import or collect this file, so none of its tests ran. "
                               f"Requirements tagged in the file: {', '.join(case.requirements) or 'none found'}")
                    st.markdown(f'<div class="fa-summary-note"><strong>Error:</strong> '
                                f'{html.escape(failure_line(case))}</div>', unsafe_allow_html=True)
                else:
                    st.caption(f"Requirements: {', '.join(case.requirements) or 'none tagged'}")
                st.code(case.message or "(no details)", language="text")
                diagnosis = run.diagnoses.get(case.nodeid)
                if diagnosis is not None:
                    text = f"Tester diagnosis ({ROUTE_LABELS[diagnosis.route]}): {diagnosis.diagnosis}"
                    if diagnosis.proposed_fix:
                        text += f" Proposed fix: {diagnosis.proposed_fix}"
                    st.markdown(f'<div class="fa-summary-note">{html.escape(text)}</div>', unsafe_allow_html=True)
                if not current:
                    continue
                if st.button("Diagnose with the Tester", key=f"diagnose_{index}", icon=":material/troubleshoot:",
                             help="Sends a new request to the AI model."):
                    action = ("diagnose", (run.id, case.nodeid))
                if diagnosis is not None and diagnosis.route == "environment":
                    st.markdown('<div class="fa-summary-note">An environment or setup problem: fix the runner '
                                'environment (see the pytest output) and run the tests again. It is not a '
                                'requirements defect and is not sent to P1.</div>', unsafe_allow_html=True)
                candidates = (candidate_requirements(workspace, run, case.nodeid)
                              if diagnosis is not None and diagnosis.route == "requirements_analyst" else [])
                if candidates and revising is None and fixing is None and correcting is None:
                    st.markdown("**Correct the requirement in P1** (the Tester's diagnosis says the requirement is "
                                "wrong or incomplete)")
                    st.selectbox("Requirement to correct", candidates, key=f"comment_req_id_{index}")
                    st.text_area("Note for the Requirements Analyst (optional)", key=f"comment_req_note_{index}",
                                 height=70, placeholder="What the requirement should say, if you know it.")
                    with action_row():
                        if st.button("Send to the Requirements Analyst", key=f"request_requirement_fix_{index}",
                                     icon=":material/assignment_return:"):
                            action = ("request_requirement_fix", (run.id, case.nodeid, f"comment_req_id_{index}",
                                                                  f"comment_req_note_{index}"))
                        note("Opens a change request and a draft of the requirements in P1 where only this "
                             "requirement may change. No AI request is made.")
                if correcting is not None:
                    continue                                   # one correction at a time: P1 first
                if revising is None and case.collection_error:
                    st.markdown("**Correct the test file**")
                    st.text_area("Note for the Tester (optional)", key=f"comment_rev_note_{index}", height=70,
                                 placeholder="What the Tester should know about the error, if anything.")
                    with action_row():
                        if st.button("Send file to the Tester", key=f"revise_test_{index}", icon=":material/undo:"):
                            action = ("revise_test", (run.id, case.nodeid, f"comment_rev_note_{index}"))
                        note("Only this file is corrected: its imports, fixtures, helpers and tests may change, but "
                             "every test and requirement tag stays. The other test files stay approved. No AI "
                             "request is made.")
                elif revising is None and "::" in case.nodeid:
                    test_is_wrong = diagnosis is not None and diagnosis.route == "rewrite_test"
                    st.markdown("**Revise the test**" + (" (the Tester's diagnosis says the test is wrong)"
                                                         if test_is_wrong else ""))
                    st.text_area("Note for the Tester (optional)", key=f"comment_rev_note_{index}", height=70,
                                 placeholder="What is wrong with this test, if the diagnosis does not say it.")
                    with action_row():
                        if st.button("Send test to the Tester", key=f"revise_test_{index}", icon=":material/undo:"):
                            action = ("revise_test", (run.id, case.nodeid, f"comment_rev_note_{index}"))
                        note("Only this test is revised, even if it was approved; every other test stays "
                             "approved. No AI request is made.")
                candidates = fix_candidates(workspace, run, case.nodeid) if code_approved else []
                if candidates:
                    st.markdown("**Fix the code in P4**")
                    module = st.selectbox("Module to fix", candidates, key=f"comment_fix_module_{index}")
                    st.text_area("Note for the Developer (optional)", key=f"comment_fix_note_{index}", height=70,
                                 placeholder="What the fix should do, if the failure does not say it already.")
                    with action_row():
                        if st.button("Send to the Developer", key=f"request_fix_{index}", icon=":material/build:",
                                     disabled=revising is not None):
                            action = ("request_fix", (run.id, case.nodeid, module, f"comment_fix_note_{index}"))
                        note("Marks only this module NEEDS CHANGES in P4 with the failure as feedback; the other "
                             "modules stay approved. No AI request is made.")
        if current and revising is None and can_send_failures(workspace, run):
            st.text_area("Note for the Tester (optional)", key=TEST_NOTE_KEY, height=80,
                         placeholder="Anything to add to the failures, e.g. which tests look wrong.")
            with action_row():
                if st.button("Send failures to the Tester", key="send_failures", icon=":material/reply:"):
                    action = ("send_failures", None)
                note("Rejects the proposed tests with every failure and diagnosis as feedback. "
                     "Then click Run phase so the Tester revises them.")
    records = fix_records(workspace)
    with st.container(key="test_more"):
        if records:
            with st.expander(f"Fixes from test failures ({len(records)})", icon=":material/build:"):
                st.markdown(fix_history_html(records), unsafe_allow_html=True)
        with st.expander("pytest output", icon=":material/terminal:"):
            st.code(run.output or "(no output)", language="text")
    return action


def questions_panel(workspace: Workspace, artifact: str | None) -> None:
    """Compact card: numbered questions, earlier answers, one answer box and Send answers."""
    questions = pending_questions(workspace, artifact)
    feedback_at = P1_ANSWERS if artifact == "requirements" else None
    if not questions:
        if feedback_at:
            contextual_feedback(feedback_at)  # answers accepted: the card is gone, its feedback takes its place
        return
    agent = AGENT_LABELS[PHASES[artifact][0]]
    earlier = answers_since_instruction(workspace, artifact)
    with st.container(border=True, key="questions_card"):
        st.markdown(questions_panel_html(questions, agent, len(earlier) + 1), unsafe_allow_html=True)
        if earlier:
            with st.expander(f"Your earlier answers ({len(earlier)})"):
                st.markdown(earlier_answers_html(earlier), unsafe_allow_html=True)
        st.text_area("Your answers", key=f"answers_{artifact}", height=140,
                     placeholder=answer_placeholder(len(questions)))
        with action_row():
            send_clicked = st.button("Send answers", key="send_answers", icon=":material/send:")
            note("Answer every question in one message. Numbering your answers helps the agent match them.")
    if feedback_at:
        contextual_feedback(feedback_at)  # under the card, next to Send answers (e.g. new questions, a warning)
    if send_clicked:
        def send() -> None:
            typed = st.session_state.get(f"answers_{artifact}", "")
            store(answer_action(workspace, artifact, typed), at=feedback_at)
            if typed.strip() and typed.strip() in answers_since_instruction(workspace, artifact):
                # Sent and kept (see "Your earlier answers"). Left in the box, the next round's answers were typed
                # into the old text and both were sent (browser run, December 2026).
                clear_next_run(f"answers_{artifact}")
        defer(f"Sending your answers to the {agent}...", send)


# ---------- tabs ----------

def render_artifact(workspace: Workspace, phase: PhaseView) -> None:
    questions_panel(workspace, phase.artifact)
    staged = staged_files_for(workspace, phase.artifact)

    if phase.artifact == "requirements":
        edit = render_requirements(workspace, staged)  # human-readable review, technical diff collapsed
        if edit is not None:                          # the developer's own edit, saved as a proposal (no AI)
            store(edit_requirement_action(workspace, **edit))
            st.rerun()
        return
    if phase.artifact == "design":            # P2 and P3 share the design artifact
        action = render_design(workspace, staged, design_stage(workspace)[0])   # P2 first design or P3 refinement
        if action is not None and action[0] == "explain":
            store(explain_element_action(workspace, action[1]))
            st.rerun()
        elif action is not None:
            with st.spinner("The Designer is preparing a proposal for this change..."):
                store(design_change_action(workspace, action[1], action[2]))
            st.rerun()
        return
    if phase.artifact == "code":              # P4: read-only code review; approval stays in the review card
        render_code(workspace)
        return

    if staged:  # tests get a human-readable review in Step 2b-5C
        with st.expander(f"Pending proposal: {len(staged)} staged file(s)", expanded=True):
            st.code(workspace.diff_staged(staged) or "(no changes)", language="diff")

    if phase.artifact == "tests":
        render_tests_artifact(workspace)
    elif phase.artifact == "deployment":
        files = artifact_files(workspace, phase.artifact)
        if not files:
            st.caption(f"No approved {phase.artifact} files yet.")
        for relpath in files:
            with st.expander(relpath):
                language = ("python" if relpath.endswith(".py") else "markdown" if relpath.endswith(".md")
                            else "text" if relpath.endswith((".txt", ".example")) else "bash")
                st.code((workspace.root / relpath).read_text(encoding="utf-8"), language=language)
    else:  # P7 maintenance
        render_maintenance(workspace)


def render_tests_artifact(workspace: Workspace) -> None:
    """P5 Artifact view: the approved test files in one card, each a compact row with its test cases (name and
    description) and, on demand, its source. Read-only; a proposal stays in the staged diff above."""
    files = artifact_files(workspace, "tests")
    manifest = workspace.load_manifest()
    record, code = manifest.artifacts.get("tests"), manifest.artifacts.get("code")
    version = record.approved_version if record is not None else None
    if not files or version is None:
        st.caption("No approved tests files yet.")
        return
    sources = {path: (workspace.root / path).read_text(encoding="utf-8", errors="replace") for path in files}
    tests = {path: test_functions(text) if path.endswith(".py") else [] for path, text in sources.items()}
    with st.container(border=True, key="tests_artifact_card"):
        st.markdown(tests_artifact_head_html({p: len(t) for p, t in tests.items()}, version,
                                             code.approved_version if code is not None else None),
                    unsafe_allow_html=True)
        for index, path in enumerate(files):
            count = len(tests[path])
            with st.expander(f"{path} `{count} test case{'' if count == 1 else 's'}`", icon=":material/science:",
                             key=f"tests_file_{workspace.root.name}_{index}"):
                st.markdown(test_list_html(tests[path]), unsafe_allow_html=True)
                lines = sources[path].count("\n") + 1
                with st.expander(f"Source · {lines} lines · tests v{version}", icon=":material/code:"):
                    language = "python" if path.endswith(".py") else "text"
                    st.code(sources[path], language=language, line_numbers=True)


# ---------- P7 Maintenance ----------

MAINT_SELECTED = "comment_maint_selected"      # "comment_" keys are cleared when the workspace changes
MAINT_TEXT = "comment_maint_request"
MAINT_FEEDBACK = "comment_maint_feedback"
MAINT_CLARIFY = "comment_maint_clarify"
MAINT_ACK = "comment_maint_ack"
MAINT_RESTORE_ACK = "comment_maint_restore_ack"
MAINT_DRIFT = "comment_maint_drift"
MAINT_DRIFT_NOTE = "comment_maint_drift_note"
MAINT_FROM, MAINT_TO = "comment_maint_from", "comment_maint_to"
CATEGORY_AUTO = "Detect automatically"


def maintenance_banner(workspace: Workspace, phase: PhaseView) -> None:
    """P1-P6: the maintenance request being implemented, and what it needs in this phase."""
    record = maint.active_request(workspace)
    if record is None:
        return
    step = next((s for s in maint.progress(workspace, record) if s.phase == phase.code
                 or (phase.code in ("P2", "P3") and s.artifact == "design")), None)
    with st.container(border=True, key="maintenance_banner"):
        st.markdown(card_header("Maintenance request in progress", f"{record.id} · {record.title}",
                                mv.STATUS_PILLS.get(record.status), label=maint.STATUS_LABELS[record.status].upper()),
                    unsafe_allow_html=True)
        if maint.automation_running(record):
            st.caption(":material/bolt: AI Automatic is working on this request; nothing needs your input here.")
        elif step is not None:
            st.markdown(mv.progress_html([step]), unsafe_allow_html=True)
        with action_row():
            st.button("Open the maintenance workflow", key="maintenance_banner_p7", icon=":material/build:",
                      help="P7 shows every phase of this request, the current step and its Approve / Reject",
                      on_click=open_phase, args=("P7",))
            note("You can also approve or reject the proposal here; P7 guides you through every step.")


def maintenance_controls(workspace: Workspace) -> None:
    """P7: the header with the open count, a new request, then design/code drift and versions side by side. The
    requests themselves (proposal, impact, review, progress, close, restore) are in the Artifact tab's requests
    panel (render_maintenance). AI requests: Analyse, Request revised analysis and Continue only."""
    auto_maint.recover(workspace)                    # a run stopped by a restart: interrupted, with Retry
    maint.sync(workspace)
    records = maint.requests(workspace)
    action = None
    with st.container(border=True, key="exec_card"):
        st.markdown(mv.header_html(mv.open_count(records)), unsafe_allow_html=True)
    mflow.dispatch(workspace, mflow.render_workflows(workspace, records))
    with st.container(border=True, key="maint_create_card"):
        st.markdown(mv.section_head_html("clipboard", "Create a maintenance request", ""), unsafe_allow_html=True)
        if not maint.maintainable(workspace):
            st.caption("Maintenance starts once the application's code has been approved (P4).")
        else:
            describe, details = st.columns([3, 2], gap="medium")
            with describe:
                st.text_area("Describe the change", key=MAINT_TEXT, height=122,
                             placeholder="e.g. Change the accent colour to royal blue, adjust the font size, or "
                                         "add a monthly spending budget.")
            with details:
                st.selectbox("Category", [CATEGORY_AUTO, *maint.CATEGORY_LABELS.values()], key="maint_category")
                st.selectbox("Priority", ["medium", "high", "critical", "low"], key="maint_priority")
            mode = mflow.mode_selector()
            busy = mode == "automatic" and auto_maint.is_running(workspace)
            with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center",
                              gap="small", key="maint_create_actions"):
                if st.button("Create & analyse", key="maint_create_analyse", icon=":material/insights:",
                             disabled=busy,
                             help=("Creates the request and runs AI Automatic: analysis, implementation, tests and "
                                   "release for a low-risk change (AI requests)" if mode == "automatic" else
                                   "Creates the request and asks the Change Coordinator for a proposal (an AI "
                                   "request)")):
                    action = ("create", True)
                if st.button("Save draft", key="maint_create", icon=":material/save:",
                             help="Creates the request as a draft; no AI request"):
                    action = ("create", False)
            st.caption(":material/info: " + mv.MODE_NOTES[mode]
                       + (" AI Automatic is already running in this workspace; wait for it to finish." if busy else ""))
    drift_column, versions_column = st.columns(2, gap="medium")
    with drift_column:
        action = drift_card(workspace) or action
    with versions_column:
        action = versions_card(workspace) or action
    maintenance_dispatch(workspace, action)


def maintenance_dispatch(workspace: Workspace, action: tuple | None) -> None:
    """Runs one P7 action, from the controls above the tabs or the requests panel, then reruns the page."""
    if action is None:
        return
    kind = action[0]
    if kind == "create":
        label = st.session_state.get("maint_category", CATEGORY_AUTO)
        category = next((k for k, v in maint.CATEGORY_LABELS.items() if v == label), None)
        mode = mflow.selected_mode()
        spinner = ("Starting AI Automatic maintenance." if mode == "automatic" else
                   "The Change Coordinator is analysing the request. Live calls can take a minute.")
        with st.spinner(spinner):
            result = mv.create_request_action(workspace, st.session_state.get(MAINT_TEXT, ""), category,
                                              st.session_state.get("maint_priority", "medium"), analyse=action[1],
                                              mode=mode)
        store(result)
        if result.level != "error":
            st.session_state.pop(MAINT_TEXT, None)
    elif kind in ("analyse", "revise", "continue"):
        spinner = {"analyse": "The Change Coordinator is analysing the request.",
                   "revise": "The Change Coordinator is revising the analysis.",
                   "continue": "Working on the next step."}[kind]
        with st.spinner(spinner + " Live calls can take a minute or more."):
            if kind == "analyse":
                store(mv.analyse_action(workspace, action[1]))
            elif kind == "revise":
                store(mv.revision_action(workspace, action[1], st.session_state.get(MAINT_FEEDBACK, "")))
            else:
                store(mv.continue_action(workspace, action[1], st.session_state.get("comment_maint_note", "")))
                st.session_state.pop("comment_maint_note", None)
    else:
        request_id = action[1]
        feedback = st.session_state.get(MAINT_FEEDBACK, "")
        result = {
            "approve": lambda: mv.approve_proposal_action(workspace, request_id, feedback),
            "reject": lambda: mv.reject_proposal_action(workspace, request_id, feedback),
            "cancel": lambda: mv.cancel_action(workspace, request_id, feedback),
            "reopen": lambda: mv.reopen_action(workspace, request_id),
            "clarify": lambda: mv.clarify_action(workspace, request_id, st.session_state.get(MAINT_CLARIFY, "")),
            "keep": lambda: mv.keep_action(workspace, request_id, action[2] if len(action) > 2 else "",
                                           bool(st.session_state.get(MAINT_ACK))),
            "close": lambda: mv.close_action(workspace, request_id),
            "restore": lambda: mv.restore_action(workspace, request_id, bool(st.session_state.get(MAINT_RESTORE_ACK))),
            "supersede": lambda: mv.supersede_action(workspace, request_id, action[2] if len(action) > 2 else ""),
            "details": lambda: mv.details_action(
                workspace, request_id,
                next((k for k, v in maint.CATEGORY_LABELS.items()
                      if v == st.session_state.get("comment_maint_edit_category")), None),
                st.session_state.get("comment_maint_edit_priority")),
            "refresh": lambda: mv.refresh_impact_action(workspace, request_id),
            "exception": lambda: mv.drift_exception_action(workspace, action[2], st.session_state.get(MAINT_DRIFT_NOTE, "")),
            "drift_a": lambda: mv.drift_request_action(workspace, action[2], "A", st.session_state.get(MAINT_DRIFT_NOTE, "")),
            "drift_b": lambda: mv.drift_request_action(workspace, action[2], "B", st.session_state.get(MAINT_DRIFT_NOTE, "")),
            "restore_file": lambda: mv.restore_file_action(workspace, action[2]),
            "accept_edits": lambda: mv.accept_edits_action(workspace, action[2],
                                                           st.session_state.get(MAINT_DRIFT_NOTE, "")),
            "restore_baseline": lambda: mv.restore_baseline_action(
                workspace, action[2], bool(st.session_state.get("comment_maint_restore_baseline_ack")),
                st.session_state.get("comment_maint_restore_reason", "")),
        }[kind]()
        store(result)
        if result.level != "error":
            for key in (MAINT_FEEDBACK, MAINT_CLARIFY, MAINT_ACK, MAINT_RESTORE_ACK, MAINT_DRIFT_NOTE):
                st.session_state.pop(key, None)
    st.rerun()


def maintenance_request_card(workspace: Workspace, records: list) -> tuple | None:
    action = None
    ids = [r.id for r in records]
    labels = {r.id: f"{r.id} · {maint.STATUS_LABELS[r.status]} · {r.title}" for r in records}
    active = maint.active_request(workspace)
    recover_choice(st.session_state, MAINT_SELECTED, ids, lambda i: f"{i} · ")
    if st.session_state.get(MAINT_SELECTED) not in ids:
        st.session_state[MAINT_SELECTED] = active.id if active else ids[0]
    with st.container(border=True, key="maintenance_card"):
        st.markdown(card_header("Maintenance request", "Proposal, impact, review, progress and history"),
                    unsafe_allow_html=True)
        selected = st.selectbox("Request", ids, key=MAINT_SELECTED, format_func=lambda i: labels[i])
        record = maint.get(workspace, selected)
        st.markdown(mv.request_html(record), unsafe_allow_html=True)
        status = record.status
        if status in ("draft", "needs_input", "failed", "impact_review", "approved"):
            with st.expander("Category and priority"):
                labels_list = list(maint.CATEGORY_LABELS.values())
                st.selectbox("Category", labels_list, key="comment_maint_edit_category",
                             index=labels_list.index(maint.CATEGORY_LABELS.get(record.category or "", labels_list[0])))
                levels = ["low", "medium", "high", "critical"]
                st.selectbox("Priority", levels, key="comment_maint_edit_priority",
                             index=levels.index(record.priority or "medium"))
                if st.button("Save details", key="maint_details"):
                    action = ("details", record.id)
        if status in ("draft", "needs_input", "failed"):
            st.text_input("Clarification (kept with the original request)", key=MAINT_CLARIFY)
            with action_row():
                if st.button("Analyse with the Change Coordinator", key="maint_analyse", icon=":material/insights:",
                             help="An AI request; reads the approved artifacts with impact_query, drift_scan and "
                                  "git_diff"):
                    action = ("analyse", record.id)
                if st.button("Add clarification", key="maint_clarify", icon=":material/add_comment:"):
                    action = ("clarify", record.id)
        if status == "impact_review":
            if maint.impact_outdated(workspace, record):
                st.warning("The application changed since this analysis. Request a revised analysis before "
                           "approving.")
            st.markdown("**Proposal**")
            st.markdown(mv.proposal_html(record), unsafe_allow_html=True)
            with st.expander("Impact analysis", expanded=True, icon=":material/account_tree:"):
                st.markdown(mv.impact_html(maint.impact_of(record)), unsafe_allow_html=True)
                if st.button("Refresh impact", key="maint_refresh", icon=":material/refresh:",
                             help="Computes the impact again on the current approved state (no AI request)"):
                    action = ("refresh", record.id)
            st.text_area("Feedback or reason (kept with the request)", key=MAINT_FEEDBACK, height=70)
            with action_row():
                if st.button("Approve proposal", key="maint_approve", icon=":material/check:",
                             help="Approves the plan only; every phase is still reviewed on its own"):
                    action = ("approve", record.id)
                if st.button("Request revised analysis", key="maint_revise", icon=":material/refresh:",
                             help="Your feedback goes to the Change Coordinator (an AI request)"):
                    action = ("revise", record.id)
                if st.button("Reject", key="maint_reject", icon=":material/close:"):
                    action = ("reject", record.id)
            others = [r.id for r in records if r.id != record.id and r.status not in maint.TERMINAL]
            if others:
                with st.expander("Supersede by a newer request"):
                    newer = st.selectbox("Newer request", others, format_func=lambda i: labels[i],
                                         key="comment_maint_newer")
                    if st.button("Supersede", key="maint_supersede"):
                        action = ("supersede", record.id, newer)
        if status == "approved":
            st.markdown(mv.proposal_html(record), unsafe_allow_html=True)
            with action_row():
                if st.button("Start implementation", key="maint_continue", icon=":material/play_arrow:",
                             help="Runs the first phase of the plan (an AI request for P1, P2 or P5)"):
                    action = ("continue", record.id)
                note("One request is implemented at a time. Each phase is reviewed in its own page.")
        if status in maint.ACTIVE:
            steps = maint.progress(workspace, record)
            st.markdown("**Progress** — every phase keeps its own review and approval")
            st.markdown(mv.progress_html(steps), unsafe_allow_html=True)
            current = maint.current_step(steps)
            if current is not None and current.step == "choose" and current.artifact in ("design", "code"):
                st.checkbox(f"I checked that {current.artifact} v{current.version} is still right for this request",
                            key=MAINT_ACK)
                if st.button(f"Keep {current.artifact} unchanged", key="maint_keep", icon=":material/done_all:"):
                    action = ("keep", record.id, current.artifact)
            if current is not None and current.action is not None and current.action.startswith("run_"):
                st.text_input("Note for the next agent (optional)", key="comment_maint_note")
            with action_row():
                if current is not None and current.action is not None:
                    if st.button("Continue", key="maint_continue", icon=":material/play_arrow:",
                                 help="The next step that needs no decision (it may be an AI request)"):
                        action = ("continue", record.id)
                    note(f"Next: {current.phase} {current.artifact} — {current.note}.")
                elif current is not None:
                    note(f"{current.phase} {current.artifact}: {current.note}.")
            if current is None or record.status in ("deployed", "ready_for_deployment"):
                result = maint.verify(workspace, record)
                st.markdown("**Verification before closing**")
                st.markdown(mv.verification_html(result), unsafe_allow_html=True)
                if st.button("Close request", key="maint_close", icon=":material/task_alt:", disabled=not result.ok):
                    action = ("close", record.id)
        if status not in maint.TERMINAL and status not in ("deployed",):
            with st.expander("Cancel this request"):
                st.text_input("Reason", key=MAINT_FEEDBACK if status != "impact_review" else "comment_maint_cancel")
                if st.button("Cancel request", key="maint_cancel", icon=":material/block:"):
                    if status == "impact_review":
                        st.session_state[MAINT_FEEDBACK] = st.session_state.get("comment_maint_cancel", "")
                    action = ("cancel", record.id)
        if status in ("cancelled", "failed"):
            changed = maint.restorable(workspace, record)
            if changed:
                st.markdown(f'<div class="fa-summary-note">Changed since the start: {html.escape(", ".join(changed))}'
                            f'. Restoring brings back baseline-{record.start.baseline} as new approved versions.</div>',
                            unsafe_allow_html=True)
                st.checkbox("Restore the start version (the request's versions stay in the history)",
                            key=MAINT_RESTORE_ACK)
                if st.button("Restore start version", key="maint_restore", icon=":material/history:"):
                    action = ("restore", record.id)
        if status in ("rejected", "cancelled", "failed"):
            if st.button("Reopen", key="maint_reopen", icon=":material/undo:"):
                action = ("reopen", record.id)
        with st.expander("History", icon=":material/history:"):
            st.markdown(mv.history_html(record), unsafe_allow_html=True)
            changes = maint.request_changes(workspace, record)
            if changes is not None:
                st.markdown("**Before / after** (start baseline against the current baseline)")
                st.markdown(mv.comparison_html(changes), unsafe_allow_html=True)
    return action


def drift_card(workspace: Workspace) -> tuple | None:
    action = None
    report = drift_scan(workspace)
    with st.container(border=True, key="drift_card"):
        st.markdown(mv.section_head_html("code", "Design / code drift",
                                         "Compare the approved design with the current workspace code."),
                    unsafe_allow_html=True)
        st.markdown(mv.drift_metrics_html(report), unsafe_allow_html=True)
        listed = len(report.findings) + len(report.accepted)
        with st.expander(f"Review notes ({listed})", icon=":material/fact_check:"):
            if listed:
                st.markdown(mv.drift_findings_html(report), unsafe_allow_html=True)
            else:
                st.caption("Nothing to review: no differences and no documented exceptions.")
        edited = [f.path for f in report.findings if f.kind == "manual_edit" and f.path]
        if edited:
            st.markdown("**Files edited outside FinAgent**")
            path = st.selectbox("File", edited, key="comment_maint_edited")
            with action_row():
                if st.button("Restore the approved version", key="maint_restore_file"):
                    action = ("restore_file", "", path)
                if st.button("Propose the edit for P4 review", key="maint_accept_edits",
                             disabled=not path.startswith("src/")):
                    action = ("accept_edits", "", [path])
        with st.expander("Resolve design/code differences", icon=":material/rule:"):
            if not report.findings:
                st.caption("No differences to resolve. When the code and the approved design differ, choose them "
                           "here and resolve them with one of these options:")
                st.markdown(mv.drift_options_html(), unsafe_allow_html=True)
                return action
            labels = {f.fingerprint: f"[{f.severity}] {f.element}: {f.detail}"[:160] for f in report.findings}
            chosen = st.multiselect("Differences to resolve", list(labels), format_func=lambda k: labels[k],
                                    key=MAINT_DRIFT)
            st.text_input("Reason or note", key=MAINT_DRIFT_NOTE)
            st.markdown(mv.drift_options_html(), unsafe_allow_html=True)
            with action_row():
                if st.button("A: code follows the design", key="maint_drift_a", disabled=not chosen):
                    action = ("drift_a", "", chosen)
                if st.button("B: design follows the code", key="maint_drift_b", disabled=not chosen):
                    action = ("drift_b", "", chosen)
                if st.button("C: documented exception", key="maint_drift_c", disabled=not chosen):
                    action = ("exception", "", chosen)
            active = maint.active_request(workspace)
            st.caption(f"Request {active.id} is open: A sends the modules back to the Developer inside it (P4 review, "
                       "tests and release again); B can follow as its own request once it is closed. Nothing changes "
                       "silently." if active is not None else
                       "A and B become maintenance requests reviewed like any other; nothing changes silently.")
    return action


def versions_card(workspace: Workspace) -> tuple | None:
    rows = maint.version_history(workspace)
    action = None
    with st.container(border=True, key="versions_card"):
        st.markdown(mv.section_head_html("history", "Versions & releases", "Compare baselines and see what changed.",
                                         f"{len(rows)} baselines" if rows else ""), unsafe_allow_html=True)
        if not rows:
            st.caption("No baselines yet: the first approval creates baseline-1.")
            return None
        numbers = [r.baseline for r in rows]
        releases = [r for r in rows if r.release]
        default_to = numbers[0]
        default_from = releases[1].baseline if len(releases) > 1 else numbers[min(1, len(numbers) - 1)]
        with st.container(horizontal=True, gap="small"):
            older = st.selectbox("From", numbers, index=numbers.index(default_from), key=MAINT_FROM,
                                 format_func=lambda n: f"baseline-{n}")
            newer = st.selectbox("To", numbers, index=numbers.index(default_to), key=MAINT_TO,
                                 format_func=lambda n: f"baseline-{n}")
        comparison = None
        if older != newer:
            low, high = sorted((older, newer))
            comparison = compare_releases(workspace, low, high)
            st.markdown(mv.comparison_summary_html(comparison), unsafe_allow_html=True)
        else:
            st.caption("Choose two different baselines to compare them.")
        with st.expander("File diff", icon=":material/difference:"):
            if comparison is None:
                st.caption("Choose two different baselines to see what changed.")
            else:
                st.markdown(mv.comparison_html(comparison), unsafe_allow_html=True)
                changed = [f.path for files in comparison.files.values() for f in files]
                if changed:
                    path = st.selectbox("File", changed, key="comment_maint_diff_file")
                    st.code(git_diff(workspace, low, high, path).diff or "(no textual change)", language="diff")
        with st.expander("All baselines", icon=":material/list:"):
            shipped = maint.release_requests(workspace)
            if shipped:
                st.markdown("**Requests in each release**")
                st.markdown('<ul class="fa-rows">' + "".join(
                    f'<li><span class="fa-req-id">v{v}</span> {html.escape(", ".join(f"{r.id} {r.title}" for r in rs))}'
                    "</li>" for v, rs in sorted(shipped.items(), reverse=True)) + "</ul>", unsafe_allow_html=True)
            st.markdown(mv.versions_html(rows), unsafe_allow_html=True)
        if len(rows) > 1:
            with st.container(key="maint_rollback"):
                with st.expander("Rollback / restore earlier baseline", icon=":material/warning:"):
                    st.markdown('<div class="fa-maint-warn">Consequential: the chosen baseline\'s approved files '
                                'come back as a new baseline and replace the current ones. Nothing is deleted; every '
                                'later version stays in the history. Not possible while a request is being '
                                'implemented.</div>', unsafe_allow_html=True)
                    target = st.selectbox("Baseline to restore", numbers[1:], key="comment_maint_restore_baseline",
                                          format_func=lambda n: f"baseline-{n}")
                    st.text_input("Reason", key="comment_maint_restore_reason")
                    st.checkbox(f"Restore baseline-{target} as a new baseline (nothing is deleted)",
                                key="comment_maint_restore_baseline_ack")
                    if st.button("Restore baseline", key="maint_restore_baseline", icon=":material/restore:"):
                        action = ("restore_baseline", "", target)
    return action


def render_maintenance(workspace: Workspace) -> None:
    """The Artifact tab of P7: every request in a compact list, then the chosen maintenance request with its
    proposal, impact, review, progress, verification and history (maintenance_request_card)."""
    records = maint.requests(workspace, include_changes=True)
    requests = [r for r in records if r.kind == "maintenance"]
    with st.container(border=True, key="maint_requests_panel"):
        st.markdown(mv.section_head_html("list", "Maintenance requests", "Each request keeps its proposal, "
                                         "approvals, progress and history.", f"{len(records)} total"),
                    unsafe_allow_html=True)
        if not records:
            st.markdown(mv.empty_requests_html(), unsafe_allow_html=True)
            return
        if requests:
            st.markdown(mv.dashboard_html(requests), unsafe_allow_html=True)
        st.markdown(mv.requests_list_html(records), unsafe_allow_html=True)
        action = maintenance_request_card(workspace, requests) if requests else None
    maintenance_dispatch(workspace, action)


def render_chat(workspace: Workspace, phase: PhaseView) -> None:
    questions = pending_questions(workspace, phase.artifact)
    if questions:  # same panel as the Artifact tab, read-only: the chat box takes the answer
        agent = AGENT_LABELS[PHASES[phase.artifact][0]]
        round_number = len(answers_since_instruction(workspace, phase.artifact)) + 1
        with st.container(border=True, key="chat_questions_card"):
            st.markdown(questions_panel_html(questions, agent, round_number, where="chat"), unsafe_allow_html=True)
    history = chat_history(workspace, phase.artifact)
    if not history:
        st.caption("No messages yet. Answers, design comments and change requests can all be typed here.")
    for line in history:
        with st.chat_message(line.role):
            st.markdown(f"**{line.label}**  \n{line.text}")
    # P5 shows the request above the tabs; other phases show it here, where "run the tests" was typed
    choice = test_request_card(workspace, "chat") if phase.artifact != "tests" else None
    if choice == "run":
        with st.spinner("Running the tests in the isolated runner environment..."):
            store(run_tests_action(workspace))
        st.rerun()
    elif choice == "dismiss":
        store(dismiss_request_action(workspace))
        st.rerun()
    prompt = st.chat_input(f"Message the agents about {phase.title}", key=chat_input_key(workspace.root.name))
    if prompt:
        with st.spinner("Working on it..."):
            store(chat_action(workspace, phase.artifact, prompt, phase="maintenance" if phase.code == "P7" else None))
        st.rerun()


def render_activity(workspace: Workspace) -> None:
    rows = activity_rows(workspace)
    if rows:
        st.dataframe(rows, hide_index=True)
    else:
        st.caption("No activity yet. Agent steps, decisions, handoffs and chat appear here.")


# ---------- page: top bar first, then messages, sidebar and content ----------

def main() -> None:
    apply_clears()
    workspaces = list_workspaces(workspaces_root())
    workspace = top_bar(workspaces)
    show_messages()
    phases = sidebar(workspace)
    if workspace is None:
        if not workspaces:
            st.info("Create a workspace with **New workspace** in the top right to start.")
        return

    manifest = workspace.load_manifest()
    with st.container(key=NEXT_ACTION_KEY):  # keyed so theme.py can give this alert the brand styling
        # an active P7 request leads: its workflow card (P7) drives the phases it changes
        label = mflow.header_step(workspace, st.session_state.get("phase")) or next_action(
            manifest, lambda: tested_code_block(workspace), draft_step(workspace), lambda: open_change_step(workspace),
            review_step(workspace), stale_step(workspace)).label
        st.info(f"Next: {label}", icon=":material/arrow_forward:")

    drift = drift_scan(workspace)          # blueprint: drift is scanned when a workspace opens (and on demand in P7)
    serious = [f for f in drift.findings if f.severity == "error" or f.kind in ("manual_edit", "missing_file")]
    if serious:
        st.warning(f"Design/code drift: {len(serious)} difference(s) between the approved artifacts and the files "
                   f"(for example: {serious[0].detail}). Review them in P7 Maintenance → Design / code drift.",
                   icon=":material/report:")
    phase = next(p for p in phases if p.code == st.session_state["phase"])
    if phase.code != "P1":
        drop_contextual_feedback()  # P1 feedback belongs to P1's controls; leaving P1 retires it
    controls(workspace, phase)

    tab_artifact, tab_chat, tab_trace, tab_activity = st.tabs(TAB_LABELS)
    with tab_artifact:
        render_artifact(workspace, phase)
    with tab_chat:
        render_chat(workspace, phase)
    with tab_trace:
        try:
            traces = release_trace(workspace)
        except PublishingError as exc:
            traces = []
            st.warning(f"The release history cannot be shown: {exc}", icon=":material/report:")
        render_traceability(workspace)
        if traces:
            st.markdown("**Releases** — what each approved deployment was built from, tested with and published to")
            st.markdown(trace_html(traces), unsafe_allow_html=True)
    with tab_activity:
        render_activity(workspace)
    run_deferred()


main()
