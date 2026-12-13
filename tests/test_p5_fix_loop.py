"""The fix loop: a P5 test failure goes back to one P4 module, is fixed and re-approved, and P5 tests again.

Real workspace, manifest, generator, assembly, orchestrator and runner environment; scripted model, no network."""
import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import file_sha256
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.code_assembly import check_assembly, submit_code_proposal
from finagent.orchestrator.module_generation import (
    ModuleGenerationError,
    ModuleGenerator,
    accepted_paths,
    changes_requested,
)
from finagent.orchestrator.orchestrator import OrchestratorError
from finagent.orchestrator.test_fixes import fix_records, open_fix, request_fix, suggested_modules
from finagent.orchestrator.test_run import (
    TestRunError,
    diagnose_failure,
    latest_run,
    load_run,
    planned_tests,
    resubmit_stale_tests,
    run_freshness,
    run_tests,
    runner_python,
    stale_step,
)
from tests.test_p5_test_run import (
    MODULES,
    SERVICE,
    TEST_PATH,
    ScriptedClient,
    final,
    make_workspace,
    orchestrator,
    propose_tests,
    runner,
)

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

SERVICE_PATH = "src/expense_service.py"
SERVICE_V2 = ('from decimal import Decimal\n\nfrom src.expense import Expense\n\n\nclass ExpenseService:\n'
              '    """Records expenses with positive amounts (REQ-001, REQ-002)."""\n\n'
              '    def __init__(self) -> None:\n        self.expenses: list[Expense] = []\n\n'
              '    def add(self, expense: Expense) -> None:\n'
              '        if expense.amount < Decimal("0"):\n            raise ValueError("amount must not be negative")\n'
              '        self.expenses.append(expense)\n')
FAILING_ID = f"{TEST_PATH}::test_a_negative_amount_is_refused"
PASSING_ID = f"{TEST_PATH}::test_an_added_expense_is_listed"
NOTE = "Negative amounts must be refused."
DIAGNOSIS = {"action": "final", "summary": "diagnosis", "result": {
    "route": "developer", "diagnosis": "ExpenseService.add accepts negative amounts (REQ-002).",
    "refs": ["REQ-002", "CLS-ExpenseService"], "proposed_fix": "Raise ValueError for negative amounts."}}


def generator(workspace, client=None):
    return ModuleGenerator(workspace, runner(workspace, client), ActivityLog(workspace.events_path))


def code(workspace):
    return workspace.load_manifest().artifacts["code"]


def p5_state(workspace):
    return workspace.load_manifest().state_of("tests")


def approved_bytes(workspace):
    return {p: (workspace.root / p).read_bytes() for p in MODULES}


def fix_and_approve(workspace, content=SERVICE_V2):
    """The P4 half of the loop: regenerate, accept, submit, approve."""
    outcome = generator(workspace, ScriptedClient([final(SERVICE_PATH, content)])).regenerate_module(SERVICE_PATH)
    assert outcome.status == "staged"
    generator(workspace).accept_module(SERVICE_PATH)
    submit_code_proposal(workspace)
    return orchestrator(workspace).approve("code")


@pytest.fixture
def failed(tmp_path):
    """Approved code v1, proposed tests in review, and run-001 with one failure."""
    workspace = propose_tests(make_workspace(tmp_path))
    assert run_tests(workspace).status == "failed"
    return workspace


# ---------- sending a failure back ----------

def test_a_failure_is_sent_to_one_module_and_the_other_modules_stay_approved(failed):
    before = approved_bytes(failed)
    outcome = request_fix(failed, "run-001", FAILING_ID, SERVICE_PATH, NOTE)
    assert outcome.previous == "module_history/src/expense_service.py.r1"
    assert (failed.root / outcome.previous).read_text() == SERVICE
    record = code(failed)
    assert (record.state, record.version, record.approved_version) == (ArtifactState.DRAFT, 2, 1)
    assert approved_bytes(failed) == before                                   # nothing in the workspace changed
    assert (failed.staging_dir / SERVICE_PATH).read_text() == SERVICE         # the version under revision
    review = changes_requested(failed)[SERVICE_PATH]
    assert NOTE in review.feedback and FAILING_ID in review.feedback and "DID NOT RAISE" in review.feedback
    assert "def test_a_negative_amount_is_refused" in review.feedback         # the test itself, for the Developer
    plan = generator(failed).plan()
    assert generator(failed).approved_paths(plan) == {"src/category.py", "src/expense.py"}
    assert generator(failed).needs_changes_paths(plan) == [SERVICE_PATH]
    event = [e for e in ActivityLog(failed.events_path).read() if e.action == "module_changes_requested"][-1]
    assert event.status == "test_failure" and event.refs[2:] == ["run-001", FAILING_ID]
    assert [r.status for r in fix_records(failed)] == ["in_progress"] and open_fix(failed).path == SERVICE_PATH


def test_while_the_fix_is_open_the_old_results_are_outdated_and_tests_cannot_run(failed):
    request_fix(failed, "run-001", FAILING_ID, SERVICE_PATH, NOTE)
    assert "being revised in P4" in planned_tests(failed).blocked
    assert "being revised in P4" in run_freshness(failed, load_run(failed, "run-001"))
    with pytest.raises(TestRunError, match="being revised in P4"):
        run_tests(failed)
    with pytest.raises(TestRunError, match="outdated"):
        request_fix(failed, "run-001", FAILING_ID, "src/expense.py")           # one fix at a time
    with pytest.raises(TestRunError, match="outdated"):
        diagnose_failure(failed, runner(failed, ScriptedClient()), "run-001", FAILING_ID)
    with pytest.raises(OrchestratorError, match="tests cannot be approved yet: Code v2 is being revised in P4"):
        orchestrator(failed).approve("tests")                                  # tests cannot be approved meanwhile


@pytest.mark.parametrize("nodeid, path, message", [
    (PASSING_ID, SERVICE_PATH, "did not fail"),
    (FAILING_ID, "src/other.py", "not a module of the approved design"),
    (FAILING_ID, "../outside.py", "not a module of the approved design"),
])
def test_only_a_failed_test_can_be_sent_to_a_planned_module(failed, nodeid, path, message):
    with pytest.raises((TestRunError, ModuleGenerationError), match=message):
        request_fix(failed, "run-001", nodeid, path)
    assert code(failed).state == ArtifactState.APPROVED and changes_requested(failed) == {}
    assert failed.staged_files() == [TEST_PATH]


def test_the_diagnosis_suggests_the_module_and_travels_with_the_fix(failed):
    diagnose_failure(failed, runner(failed, ScriptedClient([DIAGNOSIS])), "run-001", FAILING_ID)
    run = latest_run(failed)
    assert suggested_modules(failed, run, FAILING_ID)[0] == SERVICE_PATH
    request_fix(failed, "run-001", FAILING_ID, SERVICE_PATH)
    assert "Tester diagnosis: ExpenseService.add accepts negative amounts" in changes_requested(failed)[SERVICE_PATH].feedback


# ---------- the full loop ----------

def test_full_loop_fix_reapprove_rerun_verify_and_approve_the_tests(failed):
    other = {p: (failed.root / p).read_bytes() for p in ("src/category.py", "src/expense.py")}
    request_fix(failed, "run-001", FAILING_ID, SERVICE_PATH, NOTE)

    client = ScriptedClient([final(SERVICE_PATH, SERVICE_V2)])
    generator(failed, client).regenerate_module(SERVICE_PATH)
    prompt = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert FAILING_ID in prompt and "DID NOT RAISE" in prompt and "Previous implementation" in prompt
    generator(failed).accept_module(SERVICE_PATH)
    check = check_assembly(failed)
    assert check.ready and check.accepted == [SERVICE_PATH] and check.approved == ["src/category.py", "src/expense.py"]

    submit_code_proposal(failed)
    approval = orchestrator(failed).approve("code")
    assert approval.applied == [SERVICE_PATH] and approval.made_stale == ["tests"]
    assert (code(failed).state, code(failed).approved_version) == (ArtifactState.APPROVED, 2)
    assert (failed.root / SERVICE_PATH).read_text() == SERVICE_V2
    assert {p: (failed.root / p).read_bytes() for p in other} == other       # untouched approved modules
    assert failed.load_manifest().files[SERVICE_PATH].sha256 == file_sha256(failed.root / SERVICE_PATH)
    assert p5_state(failed) == ArtifactState.STALE                         # old approval no longer current
    assert [r.status for r in fix_records(failed)] == ["awaiting_rerun"]

    plan = planned_tests(failed)
    assert (plan.source, plan.code_version, plan.stale) == ("proposal", 2, True)
    assert "code v1" in run_freshness(failed, load_run(failed, "run-001"))   # run-001 is kept but outdated
    with pytest.raises(TestRunError, match="run the tests against the current code first"):
        resubmit_stale_tests(failed)

    second = run_tests(failed)
    assert (second.id, second.status, second.code_version) == ("run-002", "passed", 2)
    assert run_freshness(failed, second) is None
    assert load_run(failed, "run-001").status == "failed"                     # history unchanged
    record = fix_records(failed)[0]
    assert (record.status, record.verified_by, record.run_id) == ("verified", "run-002", "run-001")

    assert resubmit_stale_tests(failed) == 1 and p5_state(failed) == ArtifactState.IN_REVIEW
    orchestrator(failed).approve("tests")
    assert p5_state(failed) == ArtifactState.APPROVED
    assert (failed.root / TEST_PATH).is_file() and failed.staged_files() == []


def test_a_fix_that_does_not_work_is_reported_and_can_be_sent_back_again(failed):
    request_fix(failed, "run-001", FAILING_ID, SERVICE_PATH, NOTE)
    fix_and_approve(failed, SERVICE + "\n# no real change\n")
    second = run_tests(failed)
    assert second.status == "failed"
    assert fix_records(failed)[0].status == "still_failing"
    outcome = request_fix(failed, second.id, FAILING_ID, SERVICE_PATH, "Still accepts negatives.")
    assert outcome.previous == "module_history/src/expense_service.py.r2"
    assert (failed.root / "module_history/src/expense_service.py.r1").read_text() == SERVICE
    assert [r.status for r in fix_records(failed)] == ["still_failing", "in_progress"]
    assert code(failed).version == 3


def test_approved_tests_become_stale_and_are_rerun_after_the_fix(failed):
    orchestrator(failed).approve("tests")                                     # approved despite the failure
    approved_run = run_tests(failed)
    assert approved_run.source == "approved" and approved_run.status == "failed"
    request_fix(failed, approved_run.id, FAILING_ID, SERVICE_PATH, NOTE)
    fix_and_approve(failed)
    assert p5_state(failed) == ArtifactState.STALE
    plan = planned_tests(failed)
    assert (plan.source, plan.stale) == ("approved", True)
    assert run_tests(failed).status == "passed"
    resubmit_stale_tests(failed)
    orchestrator(failed).approve("tests")
    assert p5_state(failed) == ArtifactState.APPROVED


def test_stale_tests_name_their_next_step_run_fix_or_resubmit(failed):
    """December 2026 browser run: after each P4 fix the header only said "Update tests: one of its inputs changed",
    whether the tests still had to run, still failed, or only waited for Re-submit."""
    orchestrator(failed).approve("tests")
    assert stale_step(failed) is None                                          # approved, not stale
    request_fix(failed, run_tests(failed).id, FAILING_ID, SERVICE_PATH, NOTE)
    fix_and_approve(failed, SERVICE + "\n# no real change\n")
    assert stale_step(failed) == ("run the tests against code v2 (Run tests), then re-submit them for review or "
                                  "run the Tester again")
    still = run_tests(failed)
    assert stale_step(failed) == (f"the last test run ({still.id}) did not pass ({still.summary()}): open each "
                                  "failure and fix the code in P4 or revise the test, or re-submit the tests for "
                                  "review as they are")
    request_fix(failed, still.id, FAILING_ID, SERVICE_PATH, NOTE)
    fix_and_approve(failed)
    passed = run_tests(failed)
    assert passed.status == "passed"
    assert stale_step(failed) == f"the tests passed against code v3 ({passed.id}): re-submit them for review"


def test_a_rejected_fix_keeps_the_module_and_can_be_revised_again(failed):
    request_fix(failed, "run-001", FAILING_ID, SERVICE_PATH, NOTE)
    generator(failed, ScriptedClient([final(SERVICE_PATH, SERVICE_V2)])).regenerate_module(SERVICE_PATH)
    generator(failed).accept_module(SERVICE_PATH)
    submit_code_proposal(failed)
    orchestrator(failed).reject("code", "Use a clearer message.")             # the safe final rejection (C-2)
    assert accepted_paths(failed) == {SERVICE_PATH}
    generator(failed).reopen_module(SERVICE_PATH, "Say 'amount must not be negative'.")   # C-2b still works
    assert open_fix(failed).path == SERVICE_PATH
    assert (failed.root / SERVICE_PATH).read_text() == SERVICE                # still the approved v1 code


def test_sending_back_needs_approved_code(tmp_path):
    workspace = make_workspace(tmp_path)
    workspace_generator = generator(workspace)
    with pytest.raises(ModuleGenerationError, match="feedback|describe"):
        workspace_generator.send_back_approved(SERVICE_PATH, "  ")
    manifest = workspace.load_manifest()
    manifest.start_draft("code")
    workspace.save_manifest(manifest)
    with pytest.raises(ModuleGenerationError, match="can only start from approved code"):
        workspace_generator.send_back_approved(SERVICE_PATH, NOTE)


def test_after_rejecting_a_fix_revision_an_approved_module_outside_it_can_be_reopened(failed):
    # Found in End-to-End Trial #1: the final review of code v2 (one fixed module) found a problem in another,
    # approved module, but only the module under revision could be reopened.
    other = "src/expense.py"
    request_fix(failed, "run-001", FAILING_ID, SERVICE_PATH, NOTE)
    generator(failed, ScriptedClient([final(SERVICE_PATH, SERVICE_V2)])).regenerate_module(SERVICE_PATH)
    generator(failed).accept_module(SERVICE_PATH)
    submit_code_proposal(failed)
    orchestrator(failed).reject("code", "Also document the currency on Expense.")
    category_before = (failed.root / "src/category.py").read_bytes()

    outcome = generator(failed).reopen_module(other, "Say in the docstring that amounts are in CHF.")
    assert outcome.previous == "module_history/src/expense.py.r1"
    assert (failed.root / outcome.previous).read_text() == MODULES[other]       # the approved version is kept
    assert (failed.root / other).read_text() == MODULES[other]                  # still approved until approval
    revised = MODULES[other].replace("An expense in CHF", "An expense; amounts are in CHF")
    assert generator(failed, ScriptedClient([final(other, revised)])).regenerate_module(other).status == "staged"
    generator(failed).accept_module(other)
    assert set(submit_code_proposal(failed).files) == {SERVICE_PATH, other}
    orchestrator(failed).approve("code")
    assert (failed.root / other).read_text() == revised
    assert (failed.root / SERVICE_PATH).read_text() == SERVICE_V2
    assert (failed.root / "src/category.py").read_bytes() == category_before   # unaffected module untouched

