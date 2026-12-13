"""P7 execution modes in the interface: the mode selector, the AI Automatic progress card and the Maintenance
workflow — Manual card with the current phase's review inline.

Every status shown comes from the records (changes.jsonl, the manifest, test and smoke runs). Every action calls the
backend the phase pages use (approve_action, reject_action, run_tests_action, smoke_test_action, ...), so P7 adds no
second approval system: approving here is approving in the phase. Keys start with "mw_" (buttons) or
"comment_mw_" (texts, cleared when the workspace changes) so they never clash with the requests panel below.
"""
from __future__ import annotations

import difflib
import html

import streamlit as st

from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator import auto_maintenance as auto
from finagent.orchestrator import maintenance as m
from finagent.orchestrator.changes import ChangeRecord
from finagent.ui import maintenance_views as mv
from finagent.ui.navigation import nav_code
from finagent.ui.scope import MESSAGE_AT_KEY, MESSAGE_HINT_KEY, PHASE_KEY
from finagent.ui.session import ActionResult, _safe, approve_action, build_orchestrator, reject_action

MODE_KEY = "maint_exec_mode"                  # survives reruns and form interactions; AI Automatic by default
FEEDBACK = "comment_mw_feedback"
NOTE = "comment_mw_note"
CLARIFY = "comment_mw_clarify"
ACK = "comment_mw_ack"
SCOPE_ACK = "comment_mw_scope_ack"
DISCARD_ACK = "comment_mw_discard_ack"
POLL_SECONDS = 2.0
PHASE_OF_STEP = {"update": "P4", "test": "P5", "validate": "P6"}
PHASE_OF_ARTIFACT = dict(m.PHASE_CODES)
E = html.escape


def _store(result: ActionResult) -> None:
    st.session_state["message"] = (result.level, result.text)
    st.session_state.pop(MESSAGE_HINT_KEY, None)
    st.session_state.pop(MESSAGE_AT_KEY, None)


def _open(code: str) -> None:
    st.session_state[PHASE_KEY] = nav_code(code)


def selected_mode() -> str:
    mode = st.session_state.get(MODE_KEY)
    if mode not in mv.MODES:
        mode = st.session_state[MODE_KEY] = "automatic"
    return mode


def _pick(mode: str) -> None:
    st.session_state[MODE_KEY] = mode


# ---------- the mode selector (inside the create card) ----------

def mode_selector() -> str:
    """Two side-by-side cards; the whole card is the button (a transparent button laid over it, see theme)."""
    mode = selected_mode()
    st.markdown('<div class="fa-mode-label" id="fa-mode-label">Execution mode <span class="fa-mode-help" '
                'title="How FinAgent carries out this request: AI Automatic runs the agents, tests and release '
                'for low-risk changes; Manual lets you review and approve each phase.">ⓘ</span></div>',
                unsafe_allow_html=True)
    columns = st.columns(2, gap="small")
    for column, key in zip(columns, ("automatic", "manual")):
        with column, st.container(key=f"mw_mode_{key}{'_on' if mode == key else ''}"):
            st.markdown(mv.mode_card_html(key, mode == key), unsafe_allow_html=True)
            title = mv.MODES[key][1]
            st.button(f"{title}{' (selected)' if mode == key else ''}", key=f"mw_pick_{key}", on_click=_pick,
                      args=(key,), help=mv.MODES[key][2], width="stretch")
    return mode


# ---------- which request each card follows ----------

def automatic_record(records: list[ChangeRecord]) -> ChangeRecord | None:
    """The newest AI Automatic request that still has something to show: running, stopped, waiting for the user,
    a saved draft, or a completed run whose summary was not dismissed."""
    for record in records:
        if record.kind != "maintenance" or record.mode != "automatic":
            continue
        state = record.automation
        if state is None:
            return record if record.status in ("draft", "needs_input") else None
        if state.get("status") == "completed":
            return None if state.get("dismissed") else record
        if record.status in m.TERMINAL:
            return None
        return record
    return None


def manual_record(workspace: Workspace, records: list[ChangeRecord]) -> ChangeRecord | None:
    """The request the Manual workflow follows: the one being implemented, else the newest open manual one."""
    active = m.active_request(workspace)
    if active is not None:
        return None if active.mode == "automatic" else active
    return next((r for r in records if r.kind == "maintenance" and r.mode != "automatic" and r.status in m.OPEN),
                None)


def render_workflows(workspace: Workspace, records: list[ChangeRecord]) -> tuple | None:
    """The AI Automatic card and/or the Manual workflow card, above the create card. Returns a Manual action."""
    record = automatic_record(records)
    if record is not None:
        automatic_card(workspace, record)
    manual = manual_record(workspace, records)
    if manual is not None:
        return manual_card(workspace, manual)
    return None


# ---------- AI Automatic ----------

def start_automatic(workspace: Workspace, request_id: str, retry: bool = False) -> ActionResult:
    def action() -> ActionResult:
        auto.start(workspace, request_id, build_orchestrator, retry=retry)
        return ActionResult(level="info", text=f"AI Automatic {'resumed' if retry else 'started'} for request "
                            f"{request_id}. Follow its progress in the AI Maintenance card; you can leave the page.")
    return _safe(action, "Could not start AI Automatic")


def automatic_card(workspace: Workspace, record: ChangeRecord) -> None:
    running = m.automation_running(record) or auto.is_running(workspace)

    def body() -> None:
        latest = m.get(workspace, record.id)
        state = latest.automation or {}
        status = state.get("status")
        with st.container(border=True, key="mw_auto_card"):
            if state:
                st.markdown(mv.auto_head_html(latest), unsafe_allow_html=True)
                st.markdown(mv.auto_steps_html(latest), unsafe_allow_html=True)
            else:
                st.markdown(mv.section_head_html("zap", "AI Automatic — draft", f"{latest.id} · {latest.title}"),
                            unsafe_allow_html=True)
            if status == "running":
                st.caption(":material/autorenew: The agents are working. This card updates by itself; you can leave "
                           "the page and come back. Nothing needs your input.")
            elif status == "completed":
                _completed(workspace, latest)
            elif status in ("failed", "interrupted"):
                _failed(workspace, latest)
            elif status == "needs_review":
                _needs_review(workspace, latest)
            elif status == "needs_input" or latest.status == "needs_input":
                _needs_input(workspace, latest)
            else:
                _draft(workspace, latest)
        if running and status != "running":
            st.rerun()                                       # the run finished: refresh the whole page

    # Poll only while the run is active: a button callback inside a fragment reruns just the fragment, so the
    # navigation buttons of a finished run (Go to Deployment, Open Pn) must render in the full page.
    if running:
        st.fragment(body, run_every=POLL_SECONDS)()
    else:
        body()


def _act(result: ActionResult) -> None:
    _store(result)
    st.rerun()


def _completed(workspace: Workspace, record: ChangeRecord) -> None:
    st.markdown(mv.auto_summary_html(record), unsafe_allow_html=True)
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="mw_auto_done_actions"):
        st.button("Go to Deployment", key="mw_go_deploy", icon=":material/rocket_launch:", type="primary",
                  help="Opens P6 Deployment, where Run App launches the new release", on_click=_open, args=("P6",))
        if st.button("Dismiss", key="mw_auto_dismiss", help="Hide this summary (the request keeps its history)"):
            auto._write(workspace, record.id, dismissed=True)
            st.rerun()


def _failed(workspace: Workspace, record: ChangeRecord) -> None:
    state = record.automation or {}
    st.markdown(f'<div class="fa-maint-warn" role="alert"><b>What went wrong:</b> {E(state.get("error") or "")}'
                '<br><b>Your application is safe:</b> the release in use was not replaced; every approval made so '
                'far is a complete baseline in the history.</div>', unsafe_allow_html=True)
    failed = state.get("failed_step")
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="mw_auto_fail_actions"):
        if st.button("Retry", key="mw_auto_retry", icon=":material/refresh:", type="primary",
                     help="Resumes at the failed step: no new request, no repeated approvals"):
            _act(start_automatic(workspace, record.id, retry=True))
        if st.button("Continue in Manual mode", key="mw_auto_manual", icon=":material/tune:",
                     help="Review and approve the remaining phases yourself in the Maintenance workflow card"):
            _act(_safe(lambda: (m.set_mode(workspace, record.id, "manual", "after the automatic run stopped"),
                                ActionResult(level="info", text="The request continues in Manual mode: the "
                                             "Maintenance workflow card shows the next step."))[1],
                       "Could not switch to Manual mode"))
        if failed in PHASE_OF_STEP:
            st.button(f"Open {PHASE_OF_STEP[failed]} for details", key="mw_auto_open", icon=":material/open_in_new:",
                      on_click=_open, args=(PHASE_OF_STEP[failed],))
    with st.expander("Discard the changes and restore the previous version", icon=":material/history:"):
        st.caption("Cancels the request and brings back its start version as a new baseline (nothing is deleted).")
        ack = st.checkbox("Restore the previous version", key=DISCARD_ACK)
        if st.button("Discard & restore", key="mw_auto_discard", icon=":material/restore:", disabled=not ack):
            _act(_safe(lambda: ActionResult(level="info", text=auto.discard(
                workspace, build_orchestrator(workspace), record.id)), "Could not restore the previous version"))


def _needs_review(workspace: Workspace, record: ChangeRecord) -> None:
    reasons = (record.automation or {}).get("reasons") or []
    items = "".join(f"<li>{E(r)}</li>" for r in reasons)
    st.markdown(f'<div class="fa-summary-note">AI Automatic did not change anything. This change needs your review '
                f'because:</div><ul class="fa-list">{items}</ul>', unsafe_allow_html=True)
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="mw_auto_review_actions"):
        if st.button("Review in Manual mode", key="mw_auto_to_manual", icon=":material/tune:", type="primary",
                     help="The proposal waits for your approval in the Maintenance workflow card"):
            _act(_safe(lambda: (m.set_mode(workspace, record.id, "manual", "needs review"),
                                ActionResult(level="info", text="Review the proposal in the Maintenance workflow "
                                             "card below."))[1], "Could not switch to Manual mode"))
        if st.button("Cancel request", key="mw_auto_cancel", icon=":material/block:"):
            _act(mv.cancel_action(workspace, record.id, "not run: AI Automatic needed a review"))


def _needs_input(workspace: Workspace, record: ChangeRecord) -> None:
    st.markdown(f'<div class="fa-summary-note"><b>Questions:</b> {E(record.note or "")}</div>',
                unsafe_allow_html=True)
    st.text_area("Your answer (kept with the request)", key=CLARIFY, height=80)
    if st.button("Answer & run again", key="mw_auto_clarify", icon=":material/send:", type="primary"):
        def action() -> ActionResult:
            m.clarify(workspace, record.id, st.session_state.get(CLARIFY, ""))
            st.session_state.pop(CLARIFY, None)
            return start_automatic(workspace, record.id)
        _act(_safe(action, "Could not add the answer"))


def _draft(workspace: Workspace, record: ChangeRecord) -> None:
    st.caption("A saved AI Automatic draft. Running it authorizes the agents to implement, test and release it if "
               "it is low risk.")
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="mw_auto_draft_actions"):
        if st.button("Run with AI Automatic", key="mw_auto_run", icon=":material/bolt:", type="primary"):
            _act(start_automatic(workspace, record.id))
        if st.button("Switch to Manual", key="mw_auto_draft_manual", icon=":material/tune:"):
            _act(_safe(lambda: (m.set_mode(workspace, record.id, "manual"),
                                ActionResult(level="info", text="The draft continues in Manual mode."))[1],
                       "Could not switch to Manual mode"))


# ---------- Manual: the workflow card ----------

def manual_card(workspace: Workspace, record: ChangeRecord) -> tuple | None:
    rows = mv.workflow_rows(workspace, record)
    action = None
    with st.container(border=True, key="mw_manual_card"):
        st.markdown(mv.section_head_html("sliders", "Maintenance workflow — Manual",
                                         f"{record.id} · {record.title}", m.STATUS_LABELS.get(record.status, "")),
                    unsafe_allow_html=True)
        st.markdown(mv.workflow_table_html(rows), unsafe_allow_html=True)
        current = next((r for r in rows if r.status in ("current", "failed")), None)
        busy = next((r for r in rows if r.status == "busy"), None)
        with st.container(key="mw_current"):
            if busy is not None:
                st.markdown(_panel_head(busy.phase, busy.label), unsafe_allow_html=True)
                st.caption(busy.action + ". This card shows the result when it is done.")
            elif current is not None:
                st.markdown(_panel_head(current.phase, current.label), unsafe_allow_html=True)
                action = _current_panel(workspace, record, current)
            else:
                action = _finish_panel(workspace, record)
        done = [r for r in rows if r.status == "done" and r.key != "proposal"]
        if done or record.plan is not None:
            with st.expander("View changes so far", icon=":material/difference:"):
                if record.plan is not None:
                    st.markdown(mv.proposal_html(record), unsafe_allow_html=True)
                changes = m.request_changes(workspace, record) if record.status in m.ACTIVE else None
                if changes is not None:
                    st.markdown("**Approved so far** (start baseline → current baseline)")
                    st.markdown(mv.comparison_summary_html(changes), unsafe_allow_html=True)
    return action


def _panel_head(phase: str, label: str) -> str:
    return (f'<div class="fa-wf-now"><span class="fa-wf-now-kicker">Current step</span>'
            f'<span class="fa-wf-now-title">{E(phase)} — {E(label)}</span></div>')


def _feedback(label: str = "Feedback (optional; required to reject)") -> None:
    st.text_area(label, key=FEEDBACK, height=70, placeholder="What should change? The agent receives this text.")


def _details_button(code: str, key: str = "mw_details") -> None:
    """Opens the phase page (optional: everything needed to decide is in this card). Navigation happens in the
    click callback, before the sidebar's phase widget is drawn."""
    st.button("View full details", key=key, icon=":material/open_in_new:", on_click=_open, args=(code,),
              help=f"Opens {code} with every detail of this phase (optional)")


def _current_panel(workspace: Workspace, record: ChangeRecord, row: mv.WorkflowRow) -> tuple | None:
    if row.key == "proposal":
        return _proposal_panel(workspace, record)
    if record.status == "approved":
        st.caption("The proposal is approved. Starting runs the first planned phase (an AI request for an agent "
                   "phase); you review its result here.")
        if st.button("Start implementation", key="mw_start", icon=":material/play_arrow:", type="primary"):
            return ("continue", record.id)
        return None
    step = next(s for s in m.progress(workspace, record) if s.artifact == row.key)
    artifact = step.artifact
    code = PHASE_OF_ARTIFACT[artifact]
    if step.step == "failed":
        st.markdown(f'<div class="fa-maint-warn" role="alert">{E(step.note)}</div>', unsafe_allow_html=True)
        return _row_buttons(("Retry", "continue", record.id, "refresh"), code)
    if step.step == "choose":
        st.caption(step.note)
        st.checkbox(f"I checked that {artifact} v{step.version} is still right for this request", key=ACK)
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            if st.button(f"Keep {artifact} unchanged", key="mw_keep", icon=":material/done_all:", type="primary"):
                return ("keep", record.id, artifact)
            if st.button(f"Update the {artifact}", key="mw_update", icon=":material/play_arrow:"):
                return ("continue", record.id)
        return None
    if step.state == "IN_REVIEW":
        return _review_panel(workspace, record, artifact)
    if step.step == "run":
        return _run_panel(workspace, record, step)
    if artifact == "code":
        return _code_draft_panel(workspace, record)
    feedback = m.reviewer_feedback(workspace, artifact)
    if feedback:
        st.markdown(f'<div class="fa-summary-note"><b>You rejected the proposal:</b> {E(feedback)}<br>Next: the '
                    f'{mv.AGENTS.get(artifact, "agent")} prepares a revised proposal with your feedback.</div>',
                    unsafe_allow_html=True)
    else:
        st.caption(step.note)
    if step.action is not None:
        return _row_buttons((f"Run the {mv.AGENTS.get(artifact, 'agent')} again", "continue", record.id,
                             "play_arrow"), code)
    return _row_buttons(None, code)


def _row_buttons(primary: tuple | None, code: str) -> tuple | None:
    action = None
    with st.container(horizontal=True, gap="small", vertical_alignment="center", key="mw_row_actions"):
        if primary is not None:
            label, kind, target, icon_name = primary
            if st.button(label, key="mw_primary", icon=f":material/{icon_name}:", type="primary"):
                action = (kind, target)
        _details_button(code)
    return action


def _proposal_panel(workspace: Workspace, record: ChangeRecord) -> tuple | None:
    status = record.status
    if status in ("draft", "failed"):
        last = record.history[-1].note if record.history else None
        if last and status == "draft" and record.history[-1].action in ("analysis_failed", "analysis_interrupted"):
            st.warning(last)
        st.caption("The Change Coordinator reads the approved artifacts and proposes which phases change (one AI "
                   "request). Nothing changes until you approve.")
        if st.button("Analyse request", key="mw_analyse", icon=":material/insights:", type="primary"):
            return ("analyse", record.id)
        return None
    if status == "needs_input":
        st.markdown(f'<div class="fa-summary-note"><b>Questions:</b> {E(record.note or "")}</div>',
                    unsafe_allow_html=True)
        st.text_area("Your answer (kept with the request)", key=CLARIFY, height=80)
        if st.button("Answer & analyse again", key="mw_clarify", icon=":material/send:", type="primary"):
            return ("clarify", record.id)
        return None
    if m.impact_outdated(workspace, record):
        st.warning("The application changed since this analysis: request a revised analysis before approving.")
    st.markdown(mv.proposal_html(record), unsafe_allow_html=True)
    planned = sorted(m.planned_artifacts(record), key=m.ARTIFACTS.index)
    skipped = [a for a in m.ARTIFACTS if a not in planned and a in workspace.load_manifest().artifacts]
    st.markdown(f'<div class="fa-summary-note"><b>Phases to update:</b> '
                f'{E(", ".join(mv.PHASE_TITLES[a] for a in planned) or "none")}'
                + (f' · <b>Not required:</b> {E(", ".join(mv.PHASE_TITLES[a] for a in skipped))}' if skipped else "")
                + "</div>", unsafe_allow_html=True)
    with st.expander("Impact analysis", icon=":material/account_tree:"):
        st.markdown(mv.impact_html(m.impact_of(record)), unsafe_allow_html=True)
    _feedback()
    with st.container(horizontal=True, gap="small", vertical_alignment="center", key="mw_proposal_actions"):
        if st.button("Approve", key="mw_approve_proposal", icon=":material/check:", type="primary",
                     help="Approves the plan; each phase is then reviewed here, one at a time"):
            return ("approve_proposal", record.id)
        if st.button("Reject", key="mw_reject_proposal", icon=":material/close:"):
            return ("reject_proposal", record.id)
        if st.button("Request revised analysis", key="mw_revise", icon=":material/refresh:",
                     help="Your feedback goes to the Change Coordinator (an AI request)"):
            return ("revise", record.id)
    return None


def _review_panel(workspace: Workspace, record: ChangeRecord, artifact: str) -> tuple | None:
    """The proposal waiting in its phase: what changes against the approved version, and Approve / Reject."""
    code = PHASE_OF_ARTIFACT[artifact]
    block = None
    if artifact == "requirements":
        _requirements_comparison(workspace)
    elif artifact == "design":
        from finagent.artifacts.design_compare import load_design_review
        from finagent.ui.design_views import compare_card_html
        st.markdown(compare_card_html(load_design_review(workspace)), unsafe_allow_html=True)
    elif artifact == "code":
        _code_comparison(workspace)
    elif artifact == "tests":
        from finagent.orchestrator.test_run import approval_block
        block = approval_block(workspace)
        _test_results(workspace)
        if block:
            st.caption(f"Before approving: {block}.")
            return _row_buttons(("Run tests (sandbox)", "run_tests", "", "science"), code)
    elif artifact == "deployment":
        from finagent.orchestrator.deployment import approval_block
        block = approval_block(workspace)
        _release_status(workspace)
        if block:
            st.caption(f"Before approving: {block}.")
            return _row_buttons(("Run smoke test (sandbox)", "smoke", "", "health_and_safety"), code)
    scope = m.scope_problems(workspace, artifact) if artifact in ("requirements", "design", "tests") else None
    if scope is not None:
        st.warning("This proposal also changes what the request does not cover: " + "; ".join(scope[1]))
        st.checkbox("I checked these extra changes and want them", key=SCOPE_ACK)
    _feedback()
    action = None
    with st.container(horizontal=True, gap="small", vertical_alignment="center", key="mw_review_actions"):
        label = "Approve release" if artifact == "deployment" else "Approve"
        if st.button(label, key="mw_approve", icon=":material/check:", type="primary"):
            action = ("approve", artifact)
        if st.button("Reject", key="mw_reject", icon=":material/close:"):
            action = ("reject", artifact)
        _details_button(code)
    return action


def _requirements_comparison(workspace: Workspace) -> None:
    from finagent.artifacts.compare import load_requirements_review
    from finagent.ui.review_views import modified_card, requirement_card, summary_html

    review = load_requirements_review(workspace)
    comparison = review.comparison
    if comparison is None:
        st.caption(review.error or "No proposal to compare.")
        return
    st.markdown(f'<div class="fa-summary-note">Requirements v{comparison.approved_version} (approved) → '
                f'v{comparison.proposed_version} (proposed)</div>' + summary_html(comparison),
                unsafe_allow_html=True)
    cards = []
    for change in comparison.changes:
        if change.kind == "added":
            cards.append(requirement_card(change.after, "added"))
        elif change.kind == "modified":
            cards.append(modified_card(change, comparison.approved_version, comparison.proposed_version))
        elif change.kind == "removed":
            cards.append(requirement_card(change.before, "removed"))
    if cards:
        st.markdown("".join(cards), unsafe_allow_html=True)


def _diff(before: str, after: str, path: str) -> str:
    return "".join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                        fromfile=f"approved/{path}", tofile=f"proposed/{path}", n=2))


def _code_comparison(workspace: Workspace) -> None:
    staged = [p for p in workspace.staged_files() if p.startswith("src/")]
    changed = []
    for path in staged:
        before = (workspace.root / path).read_text(encoding="utf-8") if (workspace.root / path).is_file() else ""
        after = (workspace.staging_dir / path).read_text(encoding="utf-8")
        if before != after:
            changed.append((path, before, after))
    manifest = workspace.load_manifest()
    record = manifest.artifacts["code"]
    st.markdown(f'<div class="fa-summary-note">Code v{record.approved_version} (approved) → v{record.version} '
                f'(proposed): {len(changed)} file(s) changed.</div>', unsafe_allow_html=True)
    for index, (path, before, after) in enumerate(changed):
        added = sum(1 for line in difflib.ndiff(before.splitlines(), after.splitlines()) if line.startswith("+ "))
        removed = sum(1 for line in difflib.ndiff(before.splitlines(), after.splitlines()) if line.startswith("- "))
        with st.expander(f"{path} · +{added} −{removed}", icon=":material/code:", expanded=index == 0):
            st.code(_diff(before, after, path) or "(no textual change)", language="diff")


def _test_results(workspace: Workspace) -> None:
    from finagent.orchestrator.test_run import latest_run, run_freshness
    from finagent.ui.testing_views import run_summary_html

    run = latest_run(workspace)
    if run is None:
        st.caption("No test run yet.")
        return
    st.markdown(run_summary_html(run, run_freshness(workspace, run)), unsafe_allow_html=True)
    if run.failures:
        lines = "".join(f"<li><code>{E(c.nodeid)}</code> {E((c.message or '').splitlines()[0][:200] if c.message else '')}"
                        "</li>" for c in run.failures[:6])
        st.markdown(f'<ul class="fa-rows">{lines}</ul>', unsafe_allow_html=True)


def _release_status(workspace: Workspace) -> None:
    from finagent.orchestrator.deployment import latest_smoke

    version = workspace.load_manifest().artifacts["deployment"].version
    smoke = latest_smoke(workspace)
    text = f"Release package v{version} is prepared from the approved, tested code."
    if smoke is not None:
        checks = ", ".join(f"{c.name} {'ok' if c.ok else 'FAILED'}" for c in smoke.checks[:6])
        text += f" Latest smoke test {smoke.id}: {smoke.status}" + (f" ({checks})" if checks else "") + "."
    st.markdown(f'<div class="fa-summary-note">{E(text)}</div>', unsafe_allow_html=True)


def _run_panel(workspace: Workspace, record: ChangeRecord, step) -> tuple | None:
    artifact = step.artifact
    code = PHASE_OF_ARTIFACT[artifact]
    if artifact == "deployment" and step.action == "request_test_run":
        _test_results(workspace)
        st.caption("A release is prepared only after a passing run of the approved tests on the current code.")
        return _row_buttons(("Run tests (sandbox)", "run_tests", "", "science"), code)
    if artifact == "deployment":
        st.caption("Builds the release package from the approved code and tests (no AI request); you then smoke "
                   "test and approve it here.")
        return _row_buttons(("Prepare the release", "prepare", "", "inventory_2"), code)
    changed = m.changed_requirements(workspace, record)
    if artifact == "tests" and not (changed["added"] or changed["modified"]):
        from finagent.orchestrator.test_run import latest_run, run_freshness
        run = latest_run(workspace)
        fresh = run is not None and not run_freshness(workspace, run)
        if fresh:
            _test_results(workspace)
        st.caption("No requirement changed, so the approved tests check the change: run them against the new code "
                   "(no AI request), then approve them.")
        if fresh and run.status == "passed":
            return _row_buttons(("Approve tests", "approve_tests", "", "check"), code)
        return _row_buttons(("Run tests (sandbox)", "run_tests", "", "science"), code)
    agent = mv.AGENTS.get(artifact, "agent")
    st.caption(f"{step.note[0].upper()}{step.note[1:]}. One AI request; you review the result here.")
    st.text_input(f"Note for the {agent} (optional)", key=NOTE)
    return _row_buttons((f"Run the {agent}", "continue", record.id, "play_arrow"), code)


def _code_draft_panel(workspace: Workspace, record: ChangeRecord) -> tuple | None:
    """P4 module flow: a module waiting for review (accept or request changes), else generate the next one or
    submit the complete code for review."""
    from finagent.orchestrator.module_generation import ModuleGenerator

    generator = ModuleGenerator(workspace, runner=None)
    waiting = generator.pending_paths()
    if waiting:
        path = waiting[0]
        approved = workspace.root / path               # compared with the approved version (P4 shows each round)
        before = approved.read_text(encoding="utf-8") if approved.is_file() else ""
        after = (workspace.staging_dir / path).read_text(encoding="utf-8")
        st.markdown(f'<div class="fa-summary-note">The Developer revised <code>{E(path)}</code>. Accept it, or '
                    'request changes with feedback.</div>', unsafe_allow_html=True)
        st.code(_diff(before, after, path) or "(no textual change)", language="diff")
        _feedback("Feedback (required to request changes)")
        with st.container(horizontal=True, gap="small", vertical_alignment="center", key="mw_module_actions"):
            if st.button("Accept module", key="mw_accept_module", icon=":material/check:", type="primary"):
                return ("accept_module", path)
            if st.button("Request changes", key="mw_module_changes", icon=":material/edit:"):
                return ("module_changes", path)
            _details_button("P4")
        return None
    # A module sent back shows the feedback the Developer receives on Continue (the card said only "revises the
    # next module" after Request changes; December 2026 browser walkthrough)
    from finagent.orchestrator.module_generation import module_reviews
    reviews = module_reviews(workspace)
    for path in generator.needs_changes_paths(generator.plan()):
        review = reviews.get(path)
        if review is not None and review.state == "changes_requested" and review.feedback:
            st.markdown(f'<div class="fa-summary-note"><b>Your feedback on <code>{E(path)}</code></b> (the '
                        f'Developer receives it on Continue): {E(review.feedback)}</div>', unsafe_allow_html=True)
    st.caption("Next: the Developer revises the next module, or the complete code is submitted for your review.")
    return _row_buttons(("Continue", "continue", record.id, "play_arrow"), "P4")


def _finish_panel(workspace: Workspace, record: ChangeRecord) -> tuple | None:
    if record.status not in m.ACTIVE:
        return None
    result = m.verify(workspace, record)
    st.markdown(_panel_head("Completion", "Verify and close"), unsafe_allow_html=True)
    st.markdown(mv.verification_html(result), unsafe_allow_html=True)
    with st.container(horizontal=True, gap="small", vertical_alignment="center", key="mw_close_actions"):
        if st.button("Close request", key="mw_close", icon=":material/task_alt:", type="primary",
                     disabled=not result.ok):
            return ("close", record.id)
        st.button("Go to Deployment", key="mw_close_deploy", icon=":material/rocket_launch:", on_click=_open,
                  args=("P6",))
    return None


# ---------- running a Manual action ----------

LONG = {"analyse": "The Change Coordinator is analysing the request.",
        "clarify": "The Change Coordinator is analysing the request again.",
        "revise": "The Change Coordinator is revising the analysis.",
        "continue": "Working on the next step (an agent run can take a minute or more).",
        "run_tests": "Running the tests in the sandbox.", "smoke": "Smoke-testing the release in the sandbox.",
        "prepare": "Preparing the release package.", "approve": "Approving and recording the new baseline."}


def dispatch(workspace: Workspace, action: tuple | None) -> None:
    if action is None:
        return
    kind, target = action[0], action[1]
    with st.spinner(LONG.get(kind, "Working…")):
        result = _perform(workspace, kind, target, action[2:] if len(action) > 2 else ())
    _store(result)
    if result.level != "error":
        for key in (FEEDBACK, NOTE, CLARIFY, ACK, SCOPE_ACK):
            st.session_state.pop(key, None)
    st.rerun()


def _perform(workspace: Workspace, kind: str, target: str, extra: tuple) -> ActionResult:
    feedback = (st.session_state.get(FEEDBACK) or "").strip()
    if kind == "analyse":
        return mv.analyse_action(workspace, target)
    if kind == "clarify":
        def clarified() -> ActionResult:
            m.clarify(workspace, target, st.session_state.get(CLARIFY, ""))
            return mv.analyse_action(workspace, target)
        return _safe(clarified, "Could not add the answer")
    if kind == "approve_proposal":
        result = mv.approve_proposal_action(workspace, target, feedback)
        if result.level == "error":
            return result
        return ActionResult(level="success", text=f"Proposal approved. Next: {_next(workspace, target)}")
    if kind == "reject_proposal":
        if not feedback:
            return ActionResult(level="error", text="Write why the proposal is rejected in the feedback box first.")
        return mv.reject_proposal_action(workspace, target, feedback)
    if kind == "revise":
        if not feedback:
            return ActionResult(level="error", text="Write what the revised analysis should change first.")
        return mv.revision_action(workspace, target, feedback)
    if kind == "continue":
        result = mv.continue_action(workspace, target, st.session_state.get(NOTE, ""))
        return _with_next(workspace, result, replace=True)    # the P4 message points at P4's buttons
    if kind == "approve":
        result = approve_action(workspace, target, confirmed_scope=bool(st.session_state.get(SCOPE_ACK)))
        return _with_next(workspace, result, replace=True)
    if kind == "reject":
        if not feedback:
            return ActionResult(level="error", text="Write what should change in the feedback box first: the agent "
                                                    "receives it with the revision.")
        result = reject_action(workspace, target, feedback)
        if result.level != "error" and target == "code":
            return _reopen_code(workspace, feedback)
        if result.level != "error":
            nxt = {"deployment": "prepare the release again"}.get(target, f"run the {mv.AGENTS.get(target, 'agent')} "
                                                                           "again with your feedback")
            return ActionResult(level="info", text=f"Rejected the {target} proposal; your feedback is kept. Next: "
                                                   f"{nxt} (in this card).")
        return result
    if kind == "run_tests":
        from finagent.ui.testing_views import run_tests_action
        return run_tests_action(workspace)
    if kind == "approve_tests":
        from finagent.ui.testing_views import resubmit_tests_action
        if workspace.load_manifest().state_of("tests") == ArtifactState.STALE:
            result = resubmit_tests_action(workspace)
            if result.level == "error":
                return result
        return _with_next(workspace, approve_action(workspace, "tests"), replace=True)
    if kind == "prepare":
        from finagent.ui.deployment_views import prepare_deployment_action
        return prepare_deployment_action(workspace)
    if kind == "smoke":
        from finagent.ui.deployment_views import smoke_test_action
        return smoke_test_action(workspace)
    if kind in ("accept_module", "module_changes"):
        from finagent.orchestrator.module_generation import ModuleGenerator

        def module() -> ActionResult:
            generator = ModuleGenerator(workspace, runner=None)
            if kind == "accept_module":
                generator.accept_module(target)
                return ActionResult(level="success", text=f"Accepted {target}. Next: Continue (the next module or "
                                                          "the complete code for review).")
            if not feedback:
                return ActionResult(level="error", text="Write what should change in the feedback box first.")
            generator.request_changes(target, feedback)
            return ActionResult(level="info", text=f"{target} goes back to the Developer with your feedback. Next: "
                                                   "Continue to get the revision.")
        return _safe(module, "Could not update the module")
    if kind == "keep":
        return mv.keep_action(workspace, target, extra[0] if extra else "", bool(st.session_state.get(ACK)))
    if kind == "close":
        result = mv.close_action(workspace, target)
        if result.level == "error":
            return result
        record = m.get(workspace, target)
        release = record.release or {}
        return ActionResult(level="success", text=f"Maintenance completed: request {target} is verified and closed"
                            + (f"; release v{release.get('deployment_version')} (baseline-{release.get('baseline')})"
                               " is ready to run in P6 Deployment." if release else "."))
    return ActionResult(level="error", text=f"Unknown action {kind}")


def _reopen_code(workspace: Workspace, feedback: str) -> ActionResult:
    """Rejecting the complete code in P7 sends its changed module back to the Developer with the feedback (P4's
    Reopen), so Continue produces a revision instead of submitting the same code again."""
    from finagent.orchestrator.module_generation import ModuleGenerator

    def action() -> ActionResult:
        generator = ModuleGenerator(workspace, runner=None)
        staged = [p for p in workspace.staged_files() if p.startswith("src/")
                  and (workspace.staging_dir / p).read_text(encoding="utf-8") != (
                      (workspace.root / p).read_text(encoding="utf-8") if (workspace.root / p).is_file() else "")]
        if not staged:
            return ActionResult(level="info", text="Rejected the code proposal. Next: Continue in this card.")
        generator.reopen_module(staged[0], feedback)
        more = f" (also changed: {', '.join(staged[1:])}; reopen them in P4 if needed)" if staged[1:] else ""
        return ActionResult(level="info", text=f"Rejected the code: {staged[0]} goes back to the Developer with your "
                            f"feedback{more}. Next: Continue in this card to get the revision.")
    return _safe(action, "Rejected the code, but could not reopen its module")


def _next(workspace: Workspace, request_id: str) -> str:
    record = m.get(workspace, request_id)
    rows = mv.workflow_rows(workspace, record)
    current = next((r for r in rows if r.status in ("current", "failed")), None)
    if current is None:
        return "verify and close the request in the Maintenance workflow card." if record.status in m.ACTIVE else \
            "see the Maintenance workflow card."
    return f"{current.phase} — {current.action} (in the Maintenance workflow card)."


def header_step(workspace: Workspace, phase: str | None) -> str | None:
    """The header's Next line while a maintenance request changes the artifacts. In P7 it names the Manual
    workflow card's step (the header said "Continue the code in P4: Regenerate module" while the card showed
    Continue; December 2026 browser walkthrough); the phase pages keep their own steps, which already say
    "... or Continue in P7". An AI Automatic run is named on every page: nothing waits for the user there."""
    record = m.active_request(workspace)
    if record is None or record.kind != "maintenance":
        return None
    if record.mode == "automatic":
        if m.automation_running(record) or auto.is_running(workspace):
            return f"AI Automatic is working on change request {record.id}: follow its progress in P7 Maintenance"
        return f"Change request {record.id} (AI Automatic) stopped: see its card in P7 Maintenance"
    if phase != "P7":
        return None
    return f"Change request {record.id} in P7 Maintenance: {_next(workspace, record.id).rstrip('.')}"


def _with_next(workspace: Workspace, result: ActionResult, replace: bool = False) -> ActionResult:
    """After a step: say what comes next, in this card (the phase pages' own messages point at other pages)."""
    if result.level == "error":
        return result
    record = m.active_request(workspace)
    if record is None:
        return result
    m.sync(workspace)
    first = result.text.split(". ")[0].rstrip(".") + "." if replace else result.text
    return ActionResult(level=result.level, text=f"{first} Next: {_next(workspace, record.id)}")
