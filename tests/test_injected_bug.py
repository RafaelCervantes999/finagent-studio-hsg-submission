"""Professor criterion C7 / Blueprint M2 gate: "a generated test failing on an injected bug and passing after the fix".
The approved tests run (P5) against the code on disk, so a bug injected by hand in src/ makes the REQ-tagged test
fail, P7's drift scan reports the hand edit, and restoring the code makes the run pass again. The approved
artifacts and their versions are never changed by the runs. (Also exercised on a copy of the real S1 app during the
December 2026 audit: an off-by-one in total_spending failed 4 REQ-009/REQ-013 tests; 45 of 45 passed after the fix.)"""
import pytest

from finagent.orchestrator.test_run import run_tests, runner_python
from finagent.orchestrator.trace_graph import drift_scan
from tests.test_p5_test_run import HEADER, PASSING, TEST_PATH, make_workspace, orchestrator, propose_tests

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


def test_an_injected_bug_fails_the_approved_test_and_the_fix_makes_it_pass(tmp_path):
    workspace = propose_tests(make_workspace(tmp_path), {TEST_PATH: HEADER + PASSING})
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    manifest_before = workspace.manifest_path.read_text()
    service = workspace.root / "src" / "expense_service.py"
    correct = service.read_text()

    assert run_tests(workspace).status == "passed"

    service.write_text(correct.replace("self.expenses.append(expense)", "pass  # injected bug: the expense is lost"))
    injected = run_tests(workspace)
    assert injected.status == "failed" and injected.source == "approved"
    failure = injected.case(f"{TEST_PATH}::test_an_added_expense_is_listed")
    assert failure.outcome == "failed" and failure.requirements == ["REQ-001"]
    assert any(f.path == "src/expense_service.py" for f in drift_scan(workspace).findings)  # P7 sees the hand edit

    service.write_text(correct)
    fixed = run_tests(workspace)
    assert fixed.status == "passed" and fixed.failures == []
    assert workspace.manifest_path.read_text() == manifest_before          # approvals and versions untouched
