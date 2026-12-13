"""P5 -> P1 requirement correction end to end in the real app.py: send, correct, approve, then the downstream guide.

Scripted model; the runner environment runs the tests."""
import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.changes import ChangeLog
from finagent.orchestrator.test_run import diagnose_failure, run_tests, runner_python
from tests.test_p5_downstream_updates import EXPENSE_WITHOUT_CATEGORY, SERVICE_FIXED, SERVICE_PATH, design_reply
from tests.test_p5_requirement_fix import FAILING_ID, diagnosis, requirements_reply
from tests.test_p5_test_run import ScriptedClient, final, make_workspace, orchestrator, propose_tests, runner
from tests.test_p5_test_run_app import buttons, click, markdown, open_p5, root, use_model  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


def diagnosed_as(root, route):
    workspace = propose_tests(make_workspace(root))
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    run = run_tests(workspace)
    diagnose_failure(workspace, runner(workspace, ScriptedClient([diagnosis(route)])), run.id, FAILING_ID)
    return workspace


def states(workspace):
    manifest = workspace.load_manifest()
    return {a: manifest.state_of(a) for a in ("requirements", "design", "code", "tests")}


def test_correct_a_requirement_from_p5_and_update_downstream_in_order(root):
    workspace = diagnosed_as(root, "requirements_analyst")
    client = use_model([requirements_reply()])
    app = open_p5()
    assert "Correct the requirement in P1" in markdown(app)
    assert app.selectbox(key="comment_req_id_0").value == "REQ-002"
    app.text_area(key="comment_req_note_0").input("A refusal raises ValueError.")
    click(app, "request_requirement_fix_0")
    assert any("Sent REQ-002 back to the Requirements Analyst" in box.value for box in app.success)
    keys = buttons(app)
    assert "open_p1" in keys and "request_requirement_fix_0" not in keys and "revise_test_0" not in keys
    assert client.calls == []                                                      # no AI request yet

    # P1: Run phase is paused; regenerate only REQ-002, compare, submit, approve in the review card
    click(app, "open_p1")
    assert buttons(app)["run_phase"].disabled and "Requirement correction" in markdown(app)
    assert "REQ-002 from the failing test" in markdown(app) and "cancel_requirement_correction" in buttons(app)
    click(app, "regenerate_requirement")
    assert len(client.calls) == 1
    assert any("+  \"statement\": \"The system shall refuse a negative amount by raising ValueError.\"," in b.value
               for b in app.code)
    click(app, "submit_requirement_correction")
    click(app, "approve")
    assert states(workspace) == {"requirements": ArtifactState.APPROVED, "design": ArtifactState.STALE,
                                 "code": ArtifactState.STALE, "tests": ArtifactState.STALE}

    # The downstream guide: keep the design, keep the code, then the tests in P5
    assert "Requirement change: downstream updates" in markdown(app)
    assert "traces: CLS-ExpenseService" in markdown(app)
    assert buttons(app)["p1_keep_design"].disabled                                # reuse needs a confirmation
    app.checkbox(key="comment_p1_ack_design").check().run()
    click(app, "p1_keep_design")
    assert "p1_keep_code" in buttons(app) and states(workspace)["design"] == ArtifactState.APPROVED
    assert "REUSED" in markdown(app) and "reused unchanged by your decision (not regenerated)" in markdown(app)
    app.checkbox(key="comment_p1_ack_code").check().run()
    click(app, "p1_keep_code")
    assert states(workspace)["code"] == ArtifactState.APPROVED and "p1_open_p5" in buttons(app)
    click(app, "p1_open_p5")
    click(app, "run_tests")
    click(app, "resubmit_tests")
    click(app, "approve")
    assert set(states(workspace).values()) == {ArtifactState.APPROVED}
    assert "Requirement change: downstream updates" not in markdown(app)            # the change is done
    assert ChangeLog(workspace.changes_path).all()[-1].status == "done"
    assert "REQ-002" in markdown(app) and "STILL FAILING" in markdown(app)         # the code fix comes next


def test_update_the_design_and_revise_the_affected_module_through_the_phases(root):
    workspace = diagnosed_as(root, "requirements_analyst")
    client = use_model([requirements_reply(), design_reply(workspace), final(SERVICE_PATH, SERVICE_FIXED)])
    app = open_p5()
    click(app, "request_requirement_fix_0")
    click(app, "open_p1")
    click(app, "regenerate_requirement")
    click(app, "submit_requirement_correction")
    click(app, "approve")

    # P2: the Designer updates the design with the change brief; the guide waits for the P2 review
    click(app, "p1_update_design")
    assert len(client.calls) == 2 and states(workspace)["design"] == ArtifactState.IN_REVIEW
    assert "p1_keep_design" not in buttons(app)
    click(app, "p1_open_p2")
    click(app, "approve")
    assert states(workspace)["design"] == ArtifactState.APPROVED
    assert "updated and approved as v2" in markdown(app) and "REUSED" not in markdown(app)

    # P4: only the affected module goes back to the Developer; reuse is not offered silently
    assert app.multiselect(key="comment_p2_modules").value == [SERVICE_PATH]
    assert buttons(app)["p2_keep_code"].disabled
    click(app, "p2_revise_modules")
    assert any(f"Sent 1 module(s) back to the Developer for REQ-002: {SERVICE_PATH}" in box.value
               for box in app.success)
    assert len(client.calls) == 2 and states(workspace)["code"] == ArtifactState.DRAFT
    click(app, "p2_open_p4")
    click(app, "regenerate_module")
    click(app, "accept_module")
    click(app, "submit_code")
    click(app, "approve")
    assert states(workspace)["code"] == ArtifactState.APPROVED and states(workspace)["tests"] == ArtifactState.STALE

    # P5: a current run, re-submit, approve: the corrected requirement is now verified
    click(app, "p4_open_p5")
    click(app, "run_tests")
    click(app, "resubmit_tests")
    click(app, "approve")
    assert set(states(workspace).values()) == {ArtifactState.APPROVED}
    assert ChangeLog(workspace.changes_path).all()[-1].status == "done"
    assert "VERIFIED" in markdown(app) and (workspace.root / SERVICE_PATH).read_text() == SERVICE_FIXED


def corrected_in_app(workspace, replies):
    client = use_model([requirements_reply(), *replies])
    app = open_p5()
    click(app, "request_requirement_fix_0")
    click(app, "open_p1")
    click(app, "regenerate_requirement")
    click(app, "submit_requirement_correction")
    click(app, "approve")
    click(app, "p1_update_design")
    click(app, "p1_open_p2")
    return app, client


def test_out_of_scope_design_changes_need_a_confirmation_and_indirect_users_are_offered(root):
    workspace = diagnosed_as(root, "requirements_analyst")
    app, _ = corrected_in_app(workspace, [design_reply(workspace, ["FOOD", "RENT", "TRAVEL"])])
    assert any("also changes elements that do not trace it: Category (modified)" in w.value for w in app.warning)
    assert buttons(app)["approve"].disabled
    app.checkbox(key="comment_design_scope_ack").check().run()
    click(app, "approve")
    assert states(workspace)["design"] == ArtifactState.APPROVED
    assert "indirect: imports src/category.py" in markdown(app)
    assert app.multiselect(key="comment_p2_modules").value == ["src/category.py", "src/expense.py", SERVICE_PATH]


def test_a_removed_class_is_retired_through_p4_and_removed_at_approval(root):
    workspace = diagnosed_as(root, "requirements_analyst")
    app, client = corrected_in_app(workspace, [design_reply(workspace, drop_category=True),
                                               final("src/expense.py", EXPENSE_WITHOUT_CATEGORY)])
    app.checkbox(key="comment_design_scope_ack").check().run()
    click(app, "approve")
    assert "The updated design no longer has a class for src/category.py" in markdown(app)
    assert "p2_keep_code" not in buttons(app)                                  # reuse would leave it behind
    app.multiselect(key="comment_p2_modules").set_value(["src/expense.py"]).run()
    click(app, "p2_revise_modules")
    assert any("Retiring src/category.py" in box.value for box in app.success)
    click(app, "p2_open_p4")
    assert "fa-ms-retiring\">" in markdown(app) and (workspace.root / "src/category.py").is_file()
    click(app, "regenerate_module")
    click(app, "accept_module")
    click(app, "submit_code")
    assert any("Approving also retires src/category.py" in c.value for c in app.caption) or \
        "Approving also retires src/category.py" in markdown(app)
    click(app, "approve")
    assert not (workspace.root / "src/category.py").exists()
    assert (workspace.root / "module_history/src/category.py.r1").is_file()
    assert states(workspace)["code"] == ArtifactState.APPROVED and len(client.calls) == 3


def test_the_p4_card_retires_an_obsolete_module(root):
    workspace = diagnosed_as(root, "requirements_analyst")
    app, _ = corrected_in_app(workspace, [design_reply(workspace, drop_category=True)])
    app.checkbox(key="comment_design_scope_ack").check().run()
    click(app, "approve")
    click(app, "p2_open_p4")
    assert "fa-ms-obsolete\">" in markdown(app) and "submit_code" not in buttons(app)
    click(app, "retire_modules")
    assert any("Retiring src/category.py" in box.value for box in app.success)
    assert "fa-ms-retiring\">" in markdown(app) and states(workspace)["code"] == ArtifactState.DRAFT


def test_an_environment_diagnosis_offers_no_route_to_p1(root):
    diagnosed_as(root, "environment")
    use_model()
    app = open_p5()
    assert "It is not a requirements defect and is not sent to P1." in markdown(app)
    assert "request_requirement_fix_0" not in buttons(app)
