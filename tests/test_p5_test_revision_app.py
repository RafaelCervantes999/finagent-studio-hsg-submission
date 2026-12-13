"""Revising one wrong, already approved test in the real app.py. Scripted model; the runner environment runs the tests."""
import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.test_fixes import fix_records
from finagent.orchestrator.test_run import latest_run, run_tests, runner_python
from tests.test_p5_test_revision import (
    CATEGORIES,
    CATEGORY_TESTS,
    DIAGNOSIS,
    EXPENSES,
    EXPENSES_V1,
    EXPENSES_V2,
    WRONG_ID,
    revision_reply,
)
from tests.test_p5_test_run import make_workspace, orchestrator, propose_tests
from tests.test_p5_test_run_app import buttons, click, markdown, open_p5, root, use_model  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


def approved_with_a_wrong_test(root):
    workspace = propose_tests(make_workspace(root), {EXPENSES: EXPENSES_V1, CATEGORIES: CATEGORY_TESTS})
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    return workspace


def p5_record(workspace):
    return workspace.load_manifest().artifacts["tests"]


def test_full_cycle_revise_an_approved_test_in_the_app(root):
    workspace = approved_with_a_wrong_test(root)
    client = use_model([DIAGNOSIS, revision_reply(EXPENSES_V1.replace("== 3", "== 4")), revision_reply(EXPENSES_V2)])
    app = click(open_p5(), "run_tests")
    click(app, "diagnose_0")
    assert "the Tester's diagnosis says the test is wrong" in markdown(app)

    # Send the approved test back: no AI request, only its file is staged
    app.text_area(key="comment_rev_note_0").input("Two were added.")
    click(app, "revise_test_0")
    assert any(f"Sent {WRONG_ID} from run-002 back to the Tester" in box.value for box in app.success)
    assert len(client.calls) == 1 and workspace.staged_files() == [EXPENSES]
    keys = buttons(app)
    assert "regenerate_test" in keys and "revise_test_0" not in keys and "send_failures" not in keys
    assert p5_record(workspace).state == ArtifactState.DRAFT

    # First revision is still wrong: request changes again, regenerate a second time
    click(app, "regenerate_test")
    assert len(client.calls) == 2 and "submit_test_revision" in buttons(app)
    assert any("+    assert len(service.expenses) == 4" in block.value for block in app.code)
    app.text_area(key="comment_test_revision_feedback").input("Exactly two were added.")
    click(app, "test_changes_again")
    click(app, "regenerate_test")
    assert len(client.calls) == 3
    assert any("+    assert len(service.expenses) == 2" in block.value for block in app.code)

    # Check the revision, submit it, approve it, run the approved tests again
    click(app, "run_tests")
    assert latest_run(workspace).status == "passed" and latest_run(workspace).staged == [EXPENSES]
    click(app, "submit_test_revision")
    assert p5_record(workspace).state == ArtifactState.IN_REVIEW and "regenerate_test" not in buttons(app)
    click(app, "approve")
    record = p5_record(workspace)
    assert (record.state, record.approved_version) == (ArtifactState.APPROVED, 2)
    assert (workspace.root / EXPENSES).read_text() == EXPENSES_V2
    assert (workspace.root / CATEGORIES).read_text() == CATEGORY_TESTS
    click(app, "run_tests")
    assert (latest_run(workspace).source, latest_run(workspace).status) == ("approved", "passed")
    assert "VERIFIED" in markdown(app)
    assert [(r.artifact, r.status) for r in fix_records(workspace)] == [("tests", "verified")]
    assert (workspace.root / "test_history/tests/test_expenses.py.r1").read_text() == EXPENSES_V1


def test_outdated_results_offer_no_revision(root):
    workspace = approved_with_a_wrong_test(root)
    run_tests(workspace)
    (workspace.root / "src" / "expense_service.py").write_text("# hand edit\n", encoding="utf-8")  # code changed
    use_model()
    app = open_p5()
    keys = buttons(app)
    assert "OUTDATED" in markdown(app) and "revise_test_0" not in keys and "request_fix_0" not in keys
