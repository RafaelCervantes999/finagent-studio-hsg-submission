"""A test file pytest cannot collect: shown clearly, sent back to the Tester as a whole file, corrected, reviewed,
approved and verified, while every other test file stays approved and keeps running.

Real workspace, manifest, orchestrator and runner environment; scripted model, no network."""
import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.agent_tools import read_trace
from finagent.orchestrator.test_fixes import fix_records
from finagent.orchestrator.test_requests import results_markdown
from finagent.orchestrator.test_revision import (
    cancel_test_revision,
    file_preservation_problem,
    open_test_revision,
    regenerate_test,
    request_test_revision,
    run_phase_block,
    submit_test_revision,
)
from finagent.orchestrator.test_run import (
    TestRunError,
    failure_line,
    file_requirements,
    run_freshness,
    run_tests,
    runner_python,
)
from tests.test_p5_test_revision import CATEGORIES, CATEGORY_TESTS
from tests.test_p5_test_run import ScriptedClient, make_workspace, orchestrator, propose_tests, runner

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

BUDGET = "tests/test_budget.py"
BROKEN = ('from decimal import Decimal\n\nimport pytest\n\nfrom src.category import Category\n'
          'from src.expense import Expense\nfrom src.expense_service import ExpenseServce\n\n\n'
          '@pytest.fixture\ndef service():\n    return ExpenseServce()\n\n\n'
          'def food(amount):\n    return Expense(Decimal(amount), Category.FOOD)\n\n\n'
          '@pytest.mark.req("REQ-001")\ndef test_an_expense_is_kept(service):\n    service.add(food("3"))\n'
          '    assert len(service.expenses) == 1\n\n\n'
          '@pytest.mark.req("REQ-003")\ndef test_two_expenses_are_kept(service):\n    service.add(food("1"))\n'
          '    service.add(food("2"))\n    assert len(service.expenses) == 2\n')
FIXED = BROKEN.replace("ExpenseServce", "ExpenseService")                 # an import and a fixture change
DROPS_A_TEST = FIXED[:FIXED.index('@pytest.mark.req("REQ-003")')]
DROPS_A_TAG = FIXED.replace('@pytest.mark.req("REQ-003")\n', "")
NOTE = "The service class is ExpenseService."


def file_reply(content, path=BUDGET):
    return {"action": "final", "summary": "corrected file",
            "result": {"files": [{"path": path, "content": content}], "covers": ["REQ-001", "REQ-003"]}}


def p5_state(workspace):
    return workspace.load_manifest().artifacts["tests"]


@pytest.fixture
def approved(tmp_path):
    """Approved tests: one file pytest cannot collect and one good file; one run."""
    workspace = propose_tests(make_workspace(tmp_path), {BUDGET: BROKEN, CATEGORIES: CATEGORY_TESTS})
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    run_tests(workspace)
    return workspace


# ---------- detection and display ----------

def test_a_collection_error_is_reported_per_file_and_the_other_files_still_run(approved):
    run = run_tests(approved)
    case = run.case(BUDGET)
    assert case.collection_error and run.collection_errors == [case]
    assert case.requirements == ["REQ-001", "REQ-003"]                   # read from the file without importing it
    assert failure_line(case) == "ImportError: cannot import name 'ExpenseServce' from 'src.expense_service' " \
                                 "(src/expense_service.py). Did you mean: 'expense_service'?"   # no run folder
    assert "ExpenseServce" in case.message                               # the full error details are kept
    assert run.case(f"{CATEGORIES}::test_food_and_rent_exist").outcome == "passed"
    assert run.summary() == "1 passed, 0 failed, 1 file(s) not collected"
    assert {r.id: r.status for r in run.requirements} == {"REQ-001": "failed", "REQ-002": "untested",
                                                          "REQ-003": "failed"}
    text = results_markdown(approved, run)
    assert f"- NOT COLLECTED `{BUDGET}` [REQ-001, REQ-003] (none of its tests ran): ImportError" in text


def test_a_syntax_error_is_a_collection_error_and_its_requirements_are_still_found(tmp_path):
    broken = '"""x"""\nimport pytest\n\n\n@pytest.mark.req("REQ-002")\ndef test_x(:\n    pass\n'
    workspace = propose_tests(make_workspace(tmp_path), {BUDGET: broken})
    case = run_tests(workspace).case(BUDGET)
    assert case.collection_error and case.requirements == ["REQ-002"] and "SyntaxError" in case.message
    assert file_requirements(broken) == ["REQ-002"]


def test_the_tester_sees_the_collection_error_in_its_trace(approved):
    trace = read_trace(approved, "REQ-003")
    assert trace["latest_run"]["tests"][0]["test"] == BUDGET
    assert trace["latest_run"]["tests"][0]["outcome"] == "not collected"
    assert read_trace(approved)["latest_run"]["not_collected"] == [BUDGET]


# ---------- what a correction may change ----------

def test_a_correction_may_change_anything_in_the_file_but_must_keep_its_tests_and_tags():
    assert file_preservation_problem(BROKEN, FIXED) is None
    assert file_preservation_problem(BROKEN, FIXED + '\n\n@pytest.mark.req("REQ-002")\ndef test_more():\n    pass\n') is None
    assert file_preservation_problem(BROKEN, DROPS_A_TEST) == "every test of the file must stay; missing: " \
                                                              "test_two_expenses_are_kept"
    assert file_preservation_problem(BROKEN, DROPS_A_TAG) == ("every requirement the file verified must stay tagged; "
                                                              "missing: REQ-003")
    assert file_preservation_problem(BROKEN, "import pytest\n").startswith("the corrected file must still define")
    assert file_preservation_problem(BROKEN, "def test_x(:\n").startswith("not valid Python")
    unparsable = BROKEN.replace("def food(amount):", "def food(amount:")    # the original need not parse
    assert file_preservation_problem(unparsable, FIXED) is None
    assert "test_an_expense_is_kept" in file_preservation_problem(unparsable, DROPS_A_TEST.replace(
        "def test_an_expense_is_kept", "def test_renamed"))


def test_only_a_failing_file_or_test_can_be_sent_back(approved):
    run_id = "run-002"
    with pytest.raises(TestRunError, match="did not fail"):
        request_test_revision(approved, run_id, CATEGORIES)
    with pytest.raises(TestRunError, match="did not fail"):
        request_test_revision(approved, run_id, "src/expense_service.py")


# ---------- the whole cycle ----------

def test_send_back_correct_review_approve_and_verify_the_file(approved):
    first = run_tests(approved)
    category_before = (approved.root / CATEGORIES).read_bytes()
    category_hash = approved.load_manifest().files[CATEGORIES]

    revision = request_test_revision(approved, first.id, BUDGET, NOTE)
    assert (revision.whole_file, revision.label, revision.version) == (True, f"{BUDGET} (collection error)", 2)
    assert p5_state(approved).state == ArtifactState.DRAFT
    assert approved.staged_files() == [BUDGET]                            # only this file is under revision
    assert (approved.root / "test_history/tests/test_budget.py.r1").read_text() == BROKEN
    assert "Collection error in tests/test_budget.py in run-003" in revision.feedback and NOTE in revision.feedback
    assert "none of its tests ran (requirements tagged: REQ-001, REQ-003)" in revision.feedback
    assert run_phase_block(approved).startswith(f"the test revision of {BUDGET} (collection error) is open")

    # Two replies break the rules (a test dropped, a tag dropped); the schema refuses them, the model corrects
    client = ScriptedClient([file_reply(DROPS_A_TEST), file_reply(DROPS_A_TAG), file_reply(FIXED)])
    outcome = regenerate_test(approved, runner(approved, client))
    assert outcome.status == "staged"
    request = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert "correct one test file that pytest could not collect" in request
    assert "Keep every test of the file (same names)" in request
    assert f"## File to correct\n{BUDGET}: pytest could not collect it" in request
    assert "def add(self, expense: Expense) -> None" in request and "self.expenses.append" not in request
    repairs = "\n".join(m["content"] for m in client.calls[2]["messages"])
    assert "missing: test_two_expenses_are_kept" in repairs and "missing: REQ-003" in repairs
    assert open_test_revision(approved).current_source == FIXED

    check = run_tests(approved)                                           # the proposal: collected now
    assert check.source == "proposal" and check.collection_errors == [] and check.status == "passed"
    submit_test_revision(approved)
    orchestrator(approved).approve("tests")
    record = p5_state(approved)
    assert (record.state, record.version, record.approved_version) == (ArtifactState.APPROVED, 2, 2)
    assert (approved.root / BUDGET).read_text() == FIXED and approved.staged_files() == []
    assert (approved.root / CATEGORIES).read_bytes() == category_before   # the other file was never touched
    assert approved.load_manifest().files[CATEGORIES] == category_hash

    final = run_tests(approved)
    assert final.status == "passed" and final.summary() == "3 passed, 0 failed"
    assert final.fingerprint != first.fingerprint and run_freshness(approved, first) is not None
    fix = fix_records(approved)[-1]
    assert (fix.artifact, fix.nodeid, fix.status, fix.verified_by) == ("tests", BUDGET, "verified", final.id)
    assert read_trace(approved, "REQ-003")["fixes"] == [
        {"test": BUDGET, "sent_to": "Tester", "path": BUDGET, "run": first.id, "status": "verified"}]


def test_a_file_correction_that_still_does_not_collect_is_still_failing(approved):
    first = run_tests(approved)
    request_test_revision(approved, first.id, BUDGET)
    still_broken = FIXED.replace("from src.expense import Expense\n", "from src.expenses import Expense\n")
    regenerate_test(approved, runner(approved, ScriptedClient([file_reply(still_broken)])))
    submit_test_revision(approved)
    run_tests(approved)                  # Approve needs a run of exactly the tests in review
    orchestrator(approved).approve("tests")
    run = run_tests(approved)
    assert run.case(BUDGET).collection_error and "src.expenses" in run.case(BUDGET).message
    assert fix_records(approved)[-1].status == "still_failing"


def test_cancelling_a_file_correction_restores_the_approved_file_and_state(approved):
    first = run_tests(approved)
    request_test_revision(approved, first.id, BUDGET)
    regenerate_test(approved, runner(approved, ScriptedClient([file_reply(FIXED)])))
    assert cancel_test_revision(approved) == ArtifactState.APPROVED
    record = p5_state(approved)
    assert (record.version, record.approved_version) == (1, 1)
    assert (approved.root / BUDGET).read_text() == BROKEN and approved.staged_files() == []
    assert (approved.root / "test_history/tests/test_budget.py.r2").read_text() == FIXED   # never lost
    assert run_freshness(approved, first) is None and fix_records(approved)[-1].status == "cancelled"
