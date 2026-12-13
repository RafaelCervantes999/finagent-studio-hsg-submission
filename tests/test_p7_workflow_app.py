"""P7 execution modes in the real app.py: the mode cards (AI Automatic by default, persisted across reruns), an AI
Automatic request from the create card to the success card and Go to Deployment, a risky change routed to Manual,
and the Maintenance workflow — Manual card: every phase's status from the records, the current step's review with
Approve / Reject inline, rejection with feedback and recovery, refresh and workspace switching. The model is
scripted; tests, smoke tests and baselines are real."""
import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator import auto_maintenance as auto
from finagent.orchestrator import maintenance as m
from finagent.orchestrator.test_run import runner_python
from finagent.ui import maintenance_flow as mflow
from finagent.ui import session
from tests.test_change_requests import final
from tests.test_p7_automatic import BLUE, STYLED, UI_PLAN, module_result
from tests.test_p7_maintenance_app import APP, click, root, text, use_model  # noqa: F401 (root is a fixture)

needs_runner = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


@pytest.fixture
def released(root):
    if not runner_python().is_file():
        pytest.skip("the runner environment is not installed")
    from tests.test_p6_deployment import make_workspace
    from tests.test_p6_deployment_completeness import release

    workspace = make_workspace(root, app=STYLED)          # root/ws
    release(workspace)
    return workspace


@pytest.fixture
def foreground(monkeypatch):
    """AI Automatic runs in a background thread in the app; here it runs in the foreground, so each click finishes
    the run before the next assertion (the run itself is unchanged)."""
    real = auto.start
    monkeypatch.setattr(auto, "start", lambda *a, **k: real(*a, **{**k, "background": False}))


def p7(mode=None):
    app = AppTest.from_file(str(APP), default_timeout=120)
    if mode:
        app.session_state[mflow.MODE_KEY] = mode
    app.run()
    app.radio(key="phase").set_value("P7").run()
    assert not app.exception, [e.value for e in app.exception]
    return app


def _find(app, key):
    """The keyed container (its block id ends with -<key>), or KeyError."""
    stack = [app.main]
    while stack:
        current = stack.pop()
        if getattr(getattr(current, "proto", None), "id", "").endswith(f"-{key}"):
            return current
        stack.extend(getattr(current, "children", {}).values())
    raise KeyError(key)


def card_text(app, key):
    block = _find(app, key)
    parts = []
    stack = [block]
    while stack:
        current = stack.pop()
        value = getattr(current, "value", None)
        if isinstance(value, str):
            parts.append(value)
        stack.extend(getattr(current, "children", {}).values())
    return " ".join(parts)


def rows(workspace, record_id):
    from finagent.ui.maintenance_views import workflow_rows
    return {r.key: (r.status, r.label) for r in workflow_rows(workspace, m.get(workspace, record_id))}


# ---------- the mode cards ----------

def test_ai_automatic_is_selected_by_default_and_the_choice_survives_reruns(root):
    from tests.test_p7_maintenance import build_workspace
    build_workspace(root / "ws")
    app = p7()
    labels = [b.label for b in app.button if b.key in ("mw_pick_automatic", "mw_pick_manual")]
    assert labels == ["AI Automatic (selected)", "Manual (Step by step)"]
    assert "Let the agents analyse, implement, test, and release your change." in text(app)
    assert "Minimal intervention" in text(app) and "Phase approvals" in text(app)
    assert "authorizes the agents to implement, test and release" in text(app)
    app = click(app, "mw_pick_manual")
    app.text_area(key="comment_maint_request").set_value("Change the title colour").run()      # a form interaction
    app.selectbox(key="maint_priority").set_value("high").run()
    labels = [b.label for b in app.button if b.key in ("mw_pick_automatic", "mw_pick_manual")]
    assert labels == ["AI Automatic", "Manual (Step by step) (selected)"]
    assert app.session_state[mflow.MODE_KEY] == "manual"
    assert "you review and approve each phase" in text(app)


# ---------- AI Automatic through the P7 interface ----------

@needs_runner
def test_an_ai_automatic_request_runs_end_to_end_from_p7_and_leads_to_deployment(released, foreground):
    client = use_model(final(UI_PLAN), module_result("src/expense_app.py", BLUE))
    app = p7()
    app.text_area(key="comment_maint_request").set_value("Change the title colour to royal blue #4169E1").run()
    app = click(app, "maint_create_analyse")
    (record,) = m.requests(released)
    assert record.mode == "automatic" and record.status == "closed" and record.automation["status"] == "completed"
    card = card_text(app, "mw_auto_card")
    assert "Maintenance completed successfully" in card
    assert "src/expense_app.py" in card and "#10B981 → #4169E1" in card
    assert "requirements, design" in card and "release v2" in card and "passed" in card
    assert "6 of 6 steps completed" in card
    assert len(client.calls) == 2
    assert not [b for b in app.button if b.key in ("mw_approve", "mw_approve_proposal")]   # no manual approvals
    app = click(app, "mw_go_deploy")
    assert app.session_state["phase"] == "P6"
    manifest = released.load_manifest()
    assert all(manifest.state_of(a) == ArtifactState.APPROVED for a in manifest.artifacts)


def test_a_risky_change_stops_for_review_and_continues_in_manual_mode(root, foreground):
    from tests.test_p6_deployment import make_workspace
    workspace = make_workspace(root, app=STYLED, run=False)
    from finagent.artifacts.baseline import BaselineStore
    BaselineStore(workspace).commit_baseline("approve the application v1")
    use_model(final({**UI_PLAN, "affected": ["src/expense.py"],
                     "tasks": [{"agent": "developer", "instruction": "Round amounts", "refs": ["src/expense.py"]}]}))
    app = p7()
    app.text_area(key="comment_maint_request").set_value("Round every amount to whole francs").run()
    app = click(app, "maint_create_analyse")
    card = card_text(app, "mw_auto_card")
    assert "Your review is needed" in card and "outside the user interface" in card
    assert "AI Automatic did not change anything" in card
    app = click(app, "mw_auto_to_manual")
    (record,) = m.requests(workspace)
    assert record.mode == "manual" and record.status == "impact_review"
    manual = card_text(app, "mw_manual_card")
    assert "Maintenance workflow — Manual" in manual and "Change proposal — In review" in manual
    assert {b.key for b in app.button} >= {"mw_approve_proposal", "mw_reject_proposal", "mw_revise"}
    app = click(app, "mw_reject_proposal")                      # rejecting needs a reason
    assert "Write why the proposal is rejected" in text(app)
    assert m.get(workspace, record.id).status == "impact_review"


@needs_runner
def test_a_failed_automatic_run_offers_retry_manual_and_restore(released, foreground, monkeypatch):
    import finagent.orchestrator.test_run as test_run

    use_model(final(UI_PLAN), module_result("src/expense_app.py", BLUE))
    real = test_run.run_tests
    monkeypatch.setattr(test_run, "run_tests", lambda w, a=None, **k: real(w, a, **k).model_copy(
        update={"status": "failed"}))
    app = p7()
    app.text_area(key="comment_maint_request").set_value("Change the title colour to royal blue").run()
    app = click(app, "maint_create_analyse")
    card = card_text(app, "mw_auto_card")
    assert "AI Maintenance stopped" in card and "Running tests" in card and "release in use was not replaced" in card
    assert {b.key for b in app.button} >= {"mw_auto_retry", "mw_auto_manual", "mw_auto_discard"}
    monkeypatch.setattr(test_run, "run_tests", real)
    app = click(app, "mw_auto_retry")                          # resumes at the tests: no new AI call
    (record,) = m.requests(released)
    assert record.automation["status"] == "completed" and record.status == "closed"
    assert "Maintenance completed successfully" in card_text(app, "mw_auto_card")


# ---------- Manual: the whole walkthrough from the P7 card ----------

@needs_runner
def test_the_manual_workflow_is_completed_from_the_p7_card_with_inline_reviews(released):
    client = use_model(final(UI_PLAN))
    app = p7(mode="manual")
    app.text_area(key="comment_maint_request").set_value("Change the title colour to royal blue").run()
    app = click(app, "maint_create_analyse")
    (record,) = m.requests(released)
    assert record.mode == "manual" and record.status == "impact_review"
    assert rows(released, record.id) == {"proposal": ("current", "In review"),
                                         "requirements": ("not_required", "Not required"),
                                         "design": ("not_required", "Not required"),
                                         "code": ("waiting", "Planned"), "tests": ("waiting", "Planned"),
                                         "deployment": ("waiting", "Planned")}
    app = click(app, "mw_approve_proposal")
    assert "Proposal approved. Next: Code — Start implementation" in text(app)
    app = click(app, "mw_start")                                 # sends the module to the Developer (no AI call)
    assert rows(released, record.id)["code"] == ("current", "In progress")
    # one place to act: the header and the message name the card's step, not P4's Regenerate module
    alerts = [str(box.value) for box in [*app.success, *app.info]]
    assert not any("Continue the code in P4" in a or "accept each in P4" in a for a in alerts), alerts
    assert f"Next: Change request {record.id} in P7 Maintenance: Code — " in text(app)
    client.add(module_result("src/expense_app.py", BLUE))
    app = click(app, "mw_primary")                               # Continue: the Developer revises the module
    assert "The Developer revised" in card_text(app, "mw_manual_card") and "#4169E1" in card_text(app, "mw_manual_card")
    app = click(app, "mw_accept_module")
    app = click(app, "mw_primary")                               # Continue: the complete code goes to review
    assert rows(released, record.id)["code"] == ("current", "In review")
    assert "1 file(s) changed" in card_text(app, "mw_manual_card")
    app = click(app, "mw_approve")                               # P4 approval, from P7
    assert "Approved code v2" in text(app) and "Next: Testing — Run tests" in text(app)
    app = click(app, "mw_primary")                               # Run tests (sandbox)
    assert rows(released, record.id)["tests"] == ("current", "Tests passed")   # the row names Approve tests next
    app = click(app, "mw_primary")                               # Approve tests
    assert rows(released, record.id)["tests"] == ("done", "Approved")
    app = click(app, "mw_primary")                               # Prepare the release
    assert rows(released, record.id)["deployment"] == ("current", "In review")
    app = click(app, "mw_primary")                               # Smoke test (sandbox)
    app = click(app, "mw_approve")                               # Approve release
    assert "Approved deployment" in text(app)
    assert "Verify and close" in card_text(app, "mw_manual_card")
    app = click(app, "mw_close")
    assert "Maintenance completed" in text(app)
    assert m.get(released, record.id).status == "closed"
    assert m.get(released, record.id).release["deployment_version"] == 2
    manifest = released.load_manifest()
    assert all(manifest.state_of(a) == ArtifactState.APPROVED for a in manifest.artifacts)
    assert len(client.calls) == 2                                # Coordinator + Developer


@needs_runner
def test_rejecting_the_code_in_p7_sends_it_back_with_the_feedback_and_the_revision_comes_back(released):
    client = use_model(final(UI_PLAN))
    record = m.create_request(released, "Change the title colour to royal blue", mode="manual")
    app = p7(mode="manual")
    app = click(app, "mw_analyse")
    app = click(app, "mw_approve_proposal")
    app = click(app, "mw_start")
    client.add(module_result("src/expense_app.py", STYLED.replace("#10B981", "#0000FF")))
    app = click(app, "mw_primary")
    app = click(app, "mw_accept_module")
    app = click(app, "mw_primary")
    app = click(app, "mw_reject")                                # feedback is required
    assert "Write what should change" in text(app)
    app.text_area(key=mflow.FEEDBACK).set_value("Use royal blue #4169E1, not #0000FF").run()
    app = click(app, "mw_reject")
    assert "goes back to the Developer with your feedback" in text(app)
    assert rows(released, record.id)["code"] == ("current", "In progress")
    assert "Use royal blue #4169E1, not #0000FF" in card_text(app, "mw_current")   # the pending feedback is shown
    client.add(module_result("src/expense_app.py", BLUE))
    app = click(app, "mw_primary")
    assert "Use royal blue #4169E1, not #0000FF" in client.context_of(-1)      # the Developer got the feedback
    app = click(app, "mw_accept_module")
    app = click(app, "mw_primary")
    assert rows(released, record.id)["code"] == ("current", "In review")


# ---------- refresh and workspace switching ----------

def test_a_refresh_keeps_the_request_and_its_current_step_and_workspaces_never_mix(root):
    from tests.test_p7_maintenance import build_workspace
    first = build_workspace(root / "a_ws")
    second = build_workspace(root / "b_ws")
    record = m.create_request(first, "Change the title colour", mode="manual")
    use_model(final(UI_PLAN | {"affected": ["src/expense_app.py"],
                               "tasks": [{"agent": "developer", "instruction": "x",
                                          "refs": ["src/expense_app.py"]}]}))
    app = p7(mode="manual")
    app.selectbox(key="workspace").set_value("a_ws").run()
    app.radio(key="phase").set_value("P7").run()
    app = click(app, "mw_analyse")
    assert "Change proposal — In review" in card_text(app, "mw_manual_card")
    refreshed = p7()                                              # a new browser session (refresh)
    refreshed.selectbox(key="workspace").set_value("a_ws").run()
    refreshed.radio(key="phase").set_value("P7").run()
    assert "Change proposal — In review" in card_text(refreshed, "mw_manual_card")
    assert record.id in card_text(refreshed, "mw_manual_card")
    refreshed.selectbox(key="workspace").set_value("b_ws").run()
    refreshed.radio(key="phase").set_value("P7").run()
    with pytest.raises(KeyError):
        _find(refreshed, "mw_manual_card")                        # the other workspace has no request
    assert record.id not in text(refreshed)
    assert m.requests(second) == []


def test_the_phase_banner_leads_back_to_the_p7_workflow(root):
    from tests.test_p7_maintenance import BUDGET_PLAN, build_workspace
    workspace = build_workspace(root / "ws")
    record = m.create_request(workspace, "Add a monthly spending budget", mode="manual")
    use_model(final(BUDGET_PLAN))
    from tests.test_p7_maintenance import wired
    orchestrator, _, client = wired(workspace)
    client.add(final(BUDGET_PLAN))
    m.analyze(workspace, orchestrator, record.id)
    m.approve_proposal(workspace, record.id)
    m.start_implementation(workspace, record.id)
    app = p7(mode="manual")
    app.radio(key="phase").set_value("P1").run()
    assert "Maintenance request in progress" in text(app)
    app = click(app, "maintenance_banner_p7")
    assert app.session_state["phase"] == "P7"
    assert "Requirements — Ready" in card_text(app, "mw_manual_card")
    session.set_client_factory(None)
