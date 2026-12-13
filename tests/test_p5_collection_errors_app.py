"""A test file pytest cannot collect, corrected end to end in the real app.py. Scripted model; the runner environment
runs the tests."""
import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.test_fixes import fix_records
from finagent.orchestrator.test_run import latest_run, run_tests, runner_python
from tests.test_p5_collection_errors import BROKEN, BUDGET, DROPS_A_TAG, FIXED, file_reply
from tests.test_p5_test_revision import CATEGORIES, CATEGORY_TESTS
from tests.test_p5_test_run import make_workspace, orchestrator, propose_tests
from tests.test_p5_test_run_app import buttons, click, markdown, open_p5, root, use_model  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


def test_correct_an_uncollectable_test_file_in_the_app(root):
    workspace = propose_tests(make_workspace(root), {BUDGET: BROKEN, CATEGORIES: CATEGORY_TESTS})
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    client = use_model([file_reply(DROPS_A_TAG), file_reply(FIXED)])
    app = click(open_p5(), "run_tests")

    # Shown clearly: which file, why, which requirements; the other file ran
    text = markdown(app)
    assert "NOT COLLECTED" in text and "1 passed, 0 failed, 1 file(s) not collected" in text
    assert f"pytest could not collect {BUDGET}, so none of its tests ran" in text
    assert "Error:</strong> ImportError: cannot import name &#x27;ExpenseServce&#x27;" in text
    assert f"NOT COLLECTED: {BUDGET}" in [e.label for e in app.expander]
    assert any("Requirements tagged in the file: REQ-001, REQ-003" in c.value for c in app.caption)
    assert any("ExpenseServce" in block.value for block in app.code)             # the full error details

    # Send the file back: no AI request; only this file is staged
    app.text_area(key="comment_rev_note_0").input("The class is ExpenseService.")
    click(app, "revise_test_0")
    assert any(f"Sent {BUDGET} from run-002 back to the Tester to correct its collection error" in box.value
               for box in app.success)
    assert workspace.staged_files() == [BUDGET] and client.calls == []
    assert f"{BUDGET} (collection error), round 1" in markdown(app)

    # Regenerate: the first reply drops a requirement tag and is corrected inside the same request
    click(app, "regenerate_test")
    assert len(client.calls) == 2
    assert "Changes to the file" in [e.label for e in app.expander]
    assert any("+from src.expense_service import ExpenseService" in block.value for block in app.code)

    # Check, submit, approve, rerun: verified, and the other file never changed
    click(app, "run_tests")
    assert latest_run(workspace).collection_errors == [] and latest_run(workspace).staged == [BUDGET]
    click(app, "submit_test_revision")
    click(app, "approve")
    assert workspace.load_manifest().artifacts["tests"].state == ArtifactState.APPROVED
    assert (workspace.root / BUDGET).read_text() == FIXED
    assert (workspace.root / CATEGORIES).read_text() == CATEGORY_TESTS
    click(app, "run_tests")
    run = latest_run(workspace)
    assert (run.source, run.status, run.summary()) == ("approved", "passed", "3 passed, 0 failed")
    assert f"pytest could not collect {BUDGET}" not in markdown(app) and "VERIFIED" in markdown(app)
    assert not any(e.label.startswith("NOT COLLECTED") for e in app.expander)   # the card is clean (the chat keeps
                                                                                 # the earlier run's digest)
    assert [(r.nodeid, r.status) for r in fix_records(workspace)] == [(BUDGET, "verified")]
