"""P7 Maintenance in the real app.py: the dashboard, a new request analysed by the (scripted) Change Coordinator,
the proposal with its impact, the review decision, the implementation banner in P1, drift remediation C, the version
history and the P7 chat. No network: the model is a scripted client."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.orchestrator import maintenance as m
from finagent.orchestrator import trace_graph as t
from finagent.ui import session
from tests.test_change_requests import ScriptedClient, final
from tests.test_p7_maintenance import BUDGET_PLAN, NEW_REQUIREMENTS, SOURCES, build_workspace

APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    yield tmp_path / "workspaces"
    session.set_client_factory(None)


def use_model(*replies):
    client = ScriptedClient()
    client.add(*replies)
    session.set_client_factory(lambda: client)
    return client


def open_phase(code="P7", mode="manual"):
    """The app on one phase. These tests follow the step-by-step flow, so they choose Manual (step by step); AI
    Automatic, the default, has its own tests (test_p7_workflow_app.py)."""
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.session_state["maint_exec_mode"] = mode
    app.run()
    app.radio(key="phase").set_value(code).run()
    assert not app.exception, [e.value for e in app.exception]
    return app


def click(app, key):
    app.button(key=key).click().run()
    assert not app.exception, [e.value for e in app.exception]
    return app


def text(app):
    return " ".join([m.value for m in app.markdown] + [str(m.value) for m in app.success]
                    + [str(m.value) for m in app.error] + [str(c.value) for c in app.caption]
                    + [str(m.value) for m in app.info] + [str(m.value) for m in app.warning])


def test_create_analyse_review_and_start_a_request_through_the_interface(root):
    workspace = build_workspace(root / "ws")
    client = use_model(final(BUDGET_PLAN))
    app = open_phase()
    assert "P7 Maintenance" in text(app) and "The code matches the approved design" in text(app)
    assert "baseline-1" in text(app)                                         # the versions card
    app.text_area(key="comment_maint_request").set_value("Add a monthly spending budget with a warning").run()
    app = click(app, "maint_create_analyse")
    (record,) = m.requests(workspace)
    assert record.status == "impact_review" and "The Change Coordinator proposed" in text(app)
    assert "Add monthly budgets with a warning" in text(app) and "DEFINITE" in text(app)
    assert "CLS-Budget" in text(app) and "Solution:" in text(app)
    assert "## Maintenance" in client.context_of(0)
    app = click(app, "maint_refresh")
    assert "Impact computed again" in text(app)
    app.selectbox(key="comment_maint_edit_priority").set_value("high").run()
    app = click(app, "maint_details")
    assert m.get(workspace, record.id).priority == "high"
    app = click(app, "maint_approve")
    assert m.get(workspace, record.id).status == "approved" and "No phase was approved" in text(app)
    use_model(final(NEW_REQUIREMENTS))
    app = click(app, "maint_continue")
    assert m.get(workspace, record.id).status == "implementing"
    assert workspace.load_manifest().state_of("requirements").value == "IN_REVIEW"
    app.radio(key="phase").set_value("P1").run()
    assert "Maintenance request in progress" in text(app) and record.id in text(app)
    app = click(app, "approve")                                    # P1 approved: the design is STALE, P2 is next
    assert workspace.load_manifest().state_of("design").value == "STALE"
    # the header names the request, not "Update design: one of its inputs changed" (December 2026 browser run)
    assert f"Next: Update design in P2: update it for maintenance request {record.id} (Run phase here or Continue " \
           "in P7)" in [str(m.value) for m in app.info]


def test_reject_needs_a_reason_and_keeps_it(root):
    workspace = build_workspace(root / "ws")
    use_model(final(BUDGET_PLAN))
    app = open_phase()
    app.text_area(key="comment_maint_request").set_value("Add budgets").run()
    app = click(app, "maint_create_analyse")
    app = click(app, "maint_reject")
    assert "say why" in text(app)
    app.text_area(key="comment_maint_feedback").set_value("Not this quarter").run()
    app = click(app, "maint_reject")
    (record,) = m.requests(workspace)
    assert record.status == "rejected" and record.history[-1].note == "Not this quarter"
    assert "maint_reopen" in {b.key for b in app.button}


def test_drift_is_shown_and_an_exception_is_recorded_with_its_reason(root):
    workspace = build_workspace(root / "ws")
    (workspace.root / "src/category_catalog.py").write_text(
        SOURCES["src/category_catalog.py"] + "\n    def extra(self) -> int:\n        return 1\n")
    app = open_phase()
    assert "CategoryCatalog.extra" in text(app) and "Files edited outside FinAgent" in text(app)
    assert "Design/code drift: 1 difference(s)" in text(app)                 # the warning shown when it opens
    finding = next(f for f in t.drift_scan(workspace).findings if f.kind == "extra_method")
    app.multiselect(key="comment_maint_drift").set_value([finding.fingerprint]).run()
    app.text_input(key="comment_maint_drift_note").set_value("kept on purpose").run()
    app = click(app, "maint_drift_c")
    assert finding.fingerprint in [f.fingerprint for f in t.drift_scan(workspace).accepted]
    app = click(app, "maint_restore_file")
    assert t.drift_scan(workspace).clean


def test_the_p7_chat_answers_from_the_records(root):
    build_workspace(root / "ws")
    use_model()
    app = open_phase()
    app.chat_input(key=next(c.key for c in app.chat_input)).set_value("Show my pending maintenance requests").run()
    assert not app.exception
    assert "There are no pending maintenance requests" in text(app)


def test_versions_card_compares_baselines_and_restores_one(root):
    workspace = build_workspace(root / "ws")
    from finagent.artifacts.baseline import BaselineStore
    (workspace.root / "src/category_catalog.py").write_text(SOURCES["src/category_catalog.py"].replace("Food",
                                                                                                         "Meals"))
    manifest = workspace.load_manifest()
    for name in ("code",):
        manifest.start_draft(name)
        manifest.submit_for_review(name)
        manifest.approve(name)
    workspace.save_manifest(manifest)
    BaselineStore(workspace).commit_baseline("approve code v2")
    app = open_phase()
    assert "src/category_catalog.py" in text(app)                            # baseline-1 against baseline-2
    app.checkbox(key="comment_maint_restore_baseline_ack").check().run()
    app = click(app, "maint_restore_baseline")
    assert "restored as the new baseline-3" in text(app)
    assert "Food" in (workspace.root / "src/category_catalog.py").read_text()


def test_run_phase_in_p1_continues_the_request_after_its_proposal_was_rejected(root):
    """December 2026 browser journey: a P7 proposal rejected in P1 waited for a new run; P1's Run phase (which the
    header pointed at) sent only the first project idea and the comment, so the Analyst would lose the change.
    It now runs the request's step, as P7 Continue does."""
    workspace = build_workspace(root / "ws")
    use_model(final(BUDGET_PLAN))
    app = open_phase()
    app.text_area(key="comment_maint_request").set_value("Add a monthly spending budget with a warning").run()
    app = click(app, "maint_create_analyse")
    app = click(app, "maint_approve")
    use_model(final(NEW_REQUIREMENTS))
    app = click(app, "maint_continue")
    (record,) = m.requests(workspace)
    app.radio(key="phase").set_value("P1").run()
    app.text_area(key="comment_requirements").set_value("Name the budget period: one calendar month.").run()
    app = click(app, "reject")
    assert "Run phase continues maintenance request " + record.id in text(app)
    assert any(f"run it again for maintenance request {record.id}" in box.value for box in app.info)
    client = use_model(final(NEW_REQUIREMENTS))
    app = click(app, "run_phase")
    context = client.context_of(0)
    assert "Add a monthly spending budget with a warning" in context            # the request's brief
    assert "Name the budget period: one calendar month." in context             # the review comment
    assert workspace.load_manifest().state_of("requirements").value == "IN_REVIEW"
    assert f"Maintenance request {record.id}: requirements v2 proposed" in text(app)
    # in review, Re-run would drop the request: it is paused, and a rejection with a comment revises the proposal
    assert app.button(key="run_phase").disabled
    assert f"Re-run is paused: this proposal belongs to maintenance request {record.id}" in text(app)
    assert session.run_phase_action(workspace, "requirements").text.startswith("Re-run is paused")


def test_a_passing_reproducing_test_needs_an_explicit_confirmation_in_p5(root):
    """December 2026 browser run: reproducing tests that passed on the buggy code were approved with one click."""
    from finagent.orchestrator.test_run import run_tests, runner_python
    from tests.test_p7_maintenance import REPRO_TEST, analysed, wired
    if not runner_python().is_file():
        pytest.skip("the runner environment is not installed")
    orchestrator, workspace, client = wired(build_workspace(root / "ws"))
    plan = {"origin": "bug", "summary": "Totals are wrong", "affected": ["REQ-002", "src/expense_service.py"],
            "tasks": [{"agent": "tester", "instruction": "Reproduce the wrong total", "refs": ["REQ-002"]},
                      {"agent": "developer", "instruction": "Fix total()", "refs": ["src/expense_service.py"]}]}
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, "Fix the totals bug", plan).id)
    client.add(final({"files": [{"path": "tests/test_total_bug.py", "content": REPRO_TEST}], "covers": ["REQ-002"]}))
    m.continue_request(workspace, orchestrator, record.id)
    run_tests(workspace)                                                      # 1 passed: the bug is not shown
    app = open_phase("P5")
    assert any(str(w.value).startswith("Not reproduced: the reproducing tests of change request") for w in app.warning)
    assert app.button(key="approve").disabled
    assert any("so they do not show the bug" in str(m.value) and str(m.value).startswith("Next: In P5:")
               for m in app.info)
    app.checkbox(key="comment_repro_ack").check().run()
    assert not app.button(key="approve").disabled
    app = click(app, "approve")
    assert workspace.load_manifest().state_of("tests").value == "APPROVED"


def test_a_stale_code_step_of_a_request_points_at_continue_in_p7(root, monkeypatch):
    """P4 has no Run phase: during a request its modules are sent to the Developer from P7 (Continue)."""
    workspace = build_workspace(root / "ws")
    manifest = workspace.load_manifest()
    for step in (manifest.start_draft, manifest.submit_for_review, manifest.approve):
        step("design")                                             # a new design makes the code STALE
    workspace.save_manifest(manifest)
    assert manifest.state_of("code").value == "STALE"
    monkeypatch.setattr(session, "maintenance_run", lambda ws, artifact: "abc123" if artifact == "code" else None)
    app = open_phase("P4")
    assert "Next: Update code in P4: update it for maintenance request abc123 (Continue in P7)" in [
        str(m.value) for m in app.info]


def test_a_stale_deployment_step_of_a_request_points_at_prepare_package(root, monkeypatch):
    """P6 has no Run phase either: its button is Prepare package (December 2026 browser run, after a passing run of
    the approved tests the header said "(Run phase here or Continue in P7)")."""
    from finagent.orchestrator import deployment
    workspace = build_workspace(root / "ws")
    manifest = workspace.load_manifest()
    for name in ("deployment", "tests"):                           # new tests make the deployment STALE
        for step in (manifest.start_draft, manifest.submit_for_review, manifest.approve):
            step(name)
    workspace.save_manifest(manifest)
    assert manifest.state_of("deployment").value == "STALE"
    monkeypatch.setattr(deployment, "tested_code_block", lambda ws: None)      # the approved tests passed
    monkeypatch.setattr(session, "maintenance_run", lambda ws, artifact: "abc123" if artifact == "deployment" else None)
    app = open_phase("P6")
    assert ("Next: Update deployment in P6: update it for maintenance request abc123 (Prepare package here or "
            "Continue in P7)") in [str(m.value) for m in app.info]


def test_a_cancelled_request_names_its_waiting_proposal_and_restore_discards_it(root):
    """December 2026 browser run: after cancelling a bug request that was not a bug, the header said "Review and
    approve tests v6" (that request's reproducing tests) and Restore start version failed with "choose an earlier
    baseline than the current baseline-17", because the request had approved nothing yet."""
    from tests.test_p7_maintenance import REPRO_TEST, analysed, wired
    orchestrator, workspace, client = wired(build_workspace(root / "ws"))
    plan = {"origin": "bug", "summary": "Totals are wrong", "affected": ["REQ-002", "src/expense_service.py"],
            "tasks": [{"agent": "tester", "instruction": "Reproduce the wrong total", "refs": ["REQ-002"]},
                      {"agent": "developer", "instruction": "Fix total()", "refs": ["src/expense_service.py"]}]}
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, "Fix the totals bug", plan).id)
    client.add(final({"files": [{"path": "tests/test_total_bug.py", "content": REPRO_TEST}], "covers": ["REQ-002"]}))
    m.continue_request(workspace, orchestrator, record.id)
    version = workspace.load_manifest().artifacts["tests"].version
    app = open_phase("P7")
    app.text_input(key="comment_maint_feedback").set_value("Not a bug after all").run()
    app = click(app, "maint_cancel")
    assert (f"Request {record.id} cancelled. Its proposal still waits in P5 tests: Restore start version discards "
            "it.") in [str(i.value) for i in app.info]                 # nothing approved changed: no "kept" note
    left = f"tests v{version} was proposed for change request {record.id}, which is cancelled"
    assert f"Next: In P5: {left}: discard it with Restore start version in P7, or check it, then approve tests " \
           f"v{version}" in [str(i.value) for i in app.info]
    app.radio(key="phase").set_value("P5").run()
    assert f"T{left[1:]}. Restore start version in P7 discards it; approve it only if you still want it." in [
        str(i.value) for i in app.info]
    app.radio(key="phase").set_value("P7").run()
    app.checkbox(key="comment_maint_restore_ack").check().run()
    app = click(app, "maint_restore")
    assert not [e.value for e in app.error], [e.value for e in app.error]
    assert workspace.load_manifest().state_of("tests").value == "APPROVED"
    assert not (workspace.root / "tests/test_total_bug.py").exists()
    assert not [b for b in app.button if b.key == "maint_restore"]         # nothing left to restore
    assert "comment_maint_restore_ack" not in app.session_state
