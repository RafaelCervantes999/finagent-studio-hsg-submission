"""Test revision safeguards in the real app.py: Run phase paused during a revision, Cancel revision restores."""
import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.test_fixes import fix_records
from finagent.orchestrator.test_run import run_tests, runner_python
from tests.test_p5_test_revision import CATEGORIES, CATEGORY_TESTS, EXPENSES, EXPENSES_V1, EXPENSES_V2, revision_reply
from tests.test_p5_test_run import make_workspace, orchestrator, propose_tests
from tests.test_p5_test_run_app import buttons, click, markdown, open_p5, root, use_model  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


def approved_and_run(root):
    workspace = propose_tests(make_workspace(root), {EXPENSES: EXPENSES_V1, CATEGORIES: CATEGORY_TESTS})
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    run_tests(workspace)
    return workspace


def p5_state(workspace):
    return workspace.load_manifest().artifacts["tests"]


def test_run_phase_is_paused_during_a_revision_and_cancel_restores_everything(root):
    workspace = approved_and_run(root)
    client = use_model([revision_reply(EXPENSES_V2)])
    app = open_p5()
    assert not buttons(app)["run_phase"].disabled
    click(app, "revise_test_0")
    keys = buttons(app)
    assert keys["run_phase"].disabled and "cancel_test_revision" in keys
    assert "Run phase is paused: the test revision of test_two_expenses_are_listed" in " ".join(
        c.value for c in app.caption)
    # the header names the revision's next button, not the agent's questions and a paused Run phase
    assert any(box.value.startswith("Next: Continue tests: regenerate the test test_two_expenses_are_listed")
               and box.value.endswith("(Regenerate test)") for box in app.info)

    click(app, "regenerate_test")
    assert any(box.value.startswith("Next: Continue tests: compare the revised test_two_expenses_are_listed")
               and "(Submit revised test for review)" in box.value for box in app.info)
    assert buttons(app)["run_phase"].disabled
    click(app, "cancel_test_revision")
    assert any("Cancelled the test revision" in box.value and "APPROVED again" in box.value for box in app.info)
    record = p5_state(workspace)
    assert (record.state, record.version, record.approved_version) == (ArtifactState.APPROVED, 1, 1)
    assert workspace.staged_files() == [] and (workspace.root / EXPENSES).read_text() == EXPENSES_V1
    keys = buttons(app)
    assert "cancel_test_revision" not in keys and not keys["run_phase"].disabled
    assert "revise_test_0" in keys                                            # run-002 is current again
    assert "OUTDATED" not in markdown(app) and "CANCELLED" in markdown(app)
    assert [r.status for r in fix_records(workspace)] == ["cancelled"] and len(client.calls) == 1


def test_a_submitted_revision_can_be_cancelled_from_the_revision_card(root):
    workspace = approved_and_run(root)
    use_model([revision_reply(EXPENSES_V2)])
    app = click(open_p5(), "revise_test_0")
    click(app, "regenerate_test")
    click(app, "submit_test_revision")
    keys = buttons(app)
    assert {"approve", "reject", "cancel_test_revision"} <= set(keys) and keys["run_phase"].disabled
    assert "The revised test is in the review card" in markdown(app)
    click(app, "cancel_test_revision")
    assert p5_state(workspace).state == ArtifactState.APPROVED
    keys = buttons(app)
    assert "approve" not in keys and "cancel_test_revision" not in keys
    assert (workspace.root / "test_history/tests/test_expenses.py.r2").read_text() == EXPENSES_V2
