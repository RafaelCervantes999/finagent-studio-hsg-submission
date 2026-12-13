"""Revising one wrong test, even after approval: only that test changes, the rest stays approved.

Real workspace, manifest, orchestrator and runner environment; scripted model, no network."""
import json

import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.test_fixes import fix_records, request_fix
from finagent.orchestrator.test_revision import (
    open_test_revision,
    preservation_problem,
    regenerate_test,
    request_changes_again,
    request_test_revision,
    revision_step,
    submit_test_revision,
)
from finagent.orchestrator.test_run import (
    TestRunError,
    latest_run,
    load_run,
    planned_tests,
    run_freshness,
    run_tests,
    runner_python,
)
from tests.test_p5_test_run import HEADER, PASSING, ScriptedClient, make_workspace, orchestrator, propose_tests, runner

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

EXPENSES = "tests/test_expenses.py"
CATEGORIES = "tests/test_category.py"
WRONG = ('@pytest.mark.req("REQ-001")\ndef test_two_expenses_are_listed():\n    service = ExpenseService()\n'
         '    service.add(Expense(Decimal("1"), Category.FOOD))\n    service.add(Expense(Decimal("2"), Category.RENT))\n'
         '    assert len(service.expenses) == 3\n')
RIGHT = WRONG.replace("== 3", "== 2")
EXPENSES_V1 = HEADER + PASSING + WRONG
EXPENSES_V2 = HEADER + PASSING + RIGHT
CATEGORY_TESTS = ('import pytest\n\nfrom src.category import Category\n\n\n@pytest.mark.req("REQ-001")\n'
                  'def test_food_and_rent_exist():\n    assert {c.value for c in Category} == {"FOOD", "RENT"}\n')
WRONG_ID = f"{EXPENSES}::test_two_expenses_are_listed"
PASSING_ID = f"{EXPENSES}::test_an_added_expense_is_listed"
NOTE = "Two expenses were added, so two are listed."
DIAGNOSIS = {"action": "final", "summary": "diagnosis", "result": {
    "route": "rewrite_test", "diagnosis": "The test expects three expenses after adding two.",
    "refs": ["REQ-001"], "proposed_fix": "Expect two expenses."}}


def revision_reply(content, path=EXPENSES):
    return {"action": "final", "summary": "revised test",
            "result": {"files": [{"path": path, "content": content}], "covers": ["REQ-001"]}}


def state(workspace):
    return workspace.load_manifest().artifacts["tests"]


def root_tests(workspace):
    return {p: (workspace.root / p).read_bytes() for p in (EXPENSES, CATEGORIES)}


@pytest.fixture
def approved(tmp_path):
    """Approved code v1 and approved tests v1 (one wrong test), and run-002 with that one failure."""
    workspace = propose_tests(make_workspace(tmp_path), {EXPENSES: EXPENSES_V1, CATEGORIES: CATEGORY_TESTS})
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    run = run_tests(workspace)
    assert (run.source, run.status, [c.nodeid for c in run.failures]) == ("approved", "failed", [WRONG_ID])
    return workspace


# ---------- the preservation rule ----------

@pytest.mark.parametrize("revised, problem", [
    (EXPENSES_V2, None),
    ("import json\n" + EXPENSES_V2, None),                                              # adding an import is fine
    (EXPENSES_V2.replace("12.50", "99"), "also changed: test_an_added_expense_is_listed"),
    (EXPENSES_V2.replace("from decimal import Decimal\n", ""), "an import of the original file was removed"),
    (HEADER + PASSING, "must still define test_two_expenses_are_listed"),
    (EXPENSES_V2 + "\n\ndef helper():\n    return 1\n", "also changed: helper"),
    ("def (:\n", "not valid Python"),
])
def test_only_the_target_test_may_change(revised, problem):
    found = preservation_problem(EXPENSES_V1, revised, "test_two_expenses_are_listed")
    assert found is None if problem is None else problem in found


# ---------- sending a test back ----------

def test_an_approved_test_is_sent_back_and_everything_else_stays_approved(approved):
    before = root_tests(approved)
    revision = request_test_revision(approved, "run-002", WRONG_ID, NOTE)
    assert (revision.state, revision.target, revision.round, revision.version) == (
        "needs_regeneration", "test_two_expenses_are_listed", 1, 2)
    assert NOTE in revision.feedback and "assert 2 == 3" in revision.feedback
    record = state(approved)
    assert (record.state, record.version, record.approved_version) == (ArtifactState.DRAFT, 2, 1)
    assert approved.staged_files() == [EXPENSES]                              # only the affected file
    assert (approved.staging_dir / EXPENSES).read_text() == EXPENSES_V1
    assert (approved.root / "test_history/tests/test_expenses.py.r1").read_text() == EXPENSES_V1
    assert root_tests(approved) == before                                      # approved tests untouched
    assert approved.load_manifest().state_of("code") == ArtifactState.APPROVED
    plan = planned_tests(approved)
    assert (plan.source, plan.files, plan.staged) == ("proposal", [CATEGORIES, EXPENSES], [EXPENSES])
    assert [(r.artifact, r.status, r.path) for r in fix_records(approved)] == [("tests", "in_progress", EXPENSES)]


@pytest.mark.parametrize("nodeid, message", [
    (PASSING_ID, "did not fail"),
    (EXPENSES, "did not fail"),
])
def test_only_a_failed_single_test_can_be_sent_back(approved, nodeid, message):
    with pytest.raises(TestRunError, match=message):
        request_test_revision(approved, "run-002", nodeid)
    assert state(approved).state == ArtifactState.APPROVED and approved.staged_files() == []


def test_one_revision_at_a_time_and_never_from_an_outdated_run(approved):
    request_test_revision(approved, "run-002", WRONG_ID)
    with pytest.raises(TestRunError, match="already active"):
        request_test_revision(approved, "run-002", WRONG_ID)


def test_a_test_cannot_be_revised_while_the_code_is_being_fixed(approved):
    request_fix(approved, "run-002", WRONG_ID, "src/expense_service.py", "Count differently.")
    with pytest.raises(TestRunError, match="outdated"):
        request_test_revision(approved, "run-002", WRONG_ID)
    assert approved.staged_files() == ["src/expense_service.py"]


def test_a_collection_error_opens_a_whole_file_revision(tmp_path):
    broken = 'import pytest\n\nfrom src.missing import Nothing\n\n\n@pytest.mark.req("REQ-001")\ndef test_x():\n    pass\n'
    workspace = propose_tests(make_workspace(tmp_path), {"tests/test_broken.py": broken})
    run = run_tests(workspace)
    revision = request_test_revision(workspace, run.id, "tests/test_broken.py")
    assert revision.whole_file and revision.label == "tests/test_broken.py (collection error)"


# ---------- regeneration, review, approval, rerun ----------

def test_full_cycle_regenerate_only_that_test_approve_and_verify(approved):
    category_record = approved.load_manifest().files[CATEGORIES]
    run = latest_run(approved)
    from finagent.orchestrator.test_run import diagnose_failure
    diagnose_failure(approved, runner(approved, ScriptedClient([DIAGNOSIS])), run.id, WRONG_ID)
    request_test_revision(approved, "run-002", WRONG_ID, NOTE)

    # The first reply also changes another test: refused by the schema, the model corrects it
    client = ScriptedClient([revision_reply(EXPENSES_V2.replace("12.50", "99")), revision_reply(EXPENSES_V2)])
    outcome = regenerate_test(approved, runner(approved, client))
    assert outcome.status == "staged" and len(client.calls) == 2
    prompt = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert "## Test to revise\ntest_two_expenses_are_listed" in prompt and EXPENSES_V1 in prompt
    assert "Tester diagnosis (rewrite_test): The test expects three expenses" in prompt and NOTE in prompt
    assert "self.expenses.append" not in prompt                                # never the implementation
    assert (approved.staging_dir / EXPENSES).read_text() == EXPENSES_V2
    revision = open_test_revision(approved)
    assert revision.state == "in_review" and revision.previous_source == EXPENSES_V1
    assert revision_step(approved).startswith(f"compare the revised {revision.label} with its previous version")
    assert revision.current_source == EXPENSES_V2

    check = run_tests(approved)                                                # the revision before submitting
    assert (check.source, check.status, check.staged) == ("proposal", "passed", [EXPENSES])
    assert submit_test_revision(approved) == 2 and state(approved).state == ArtifactState.IN_REVIEW
    assert open_test_revision(approved) is None
    assert run_freshness(approved, check) is None                              # still the same files and code
    applied = orchestrator(approved).approve("tests").applied
    assert applied == [EXPENSES]                                               # only the revised file
    record = state(approved)
    assert (record.state, record.approved_version) == (ArtifactState.APPROVED, 2)
    assert (approved.root / EXPENSES).read_text() == EXPENSES_V2
    assert (approved.root / CATEGORIES).read_text() == CATEGORY_TESTS
    assert approved.load_manifest().files[CATEGORIES] == category_record       # not re-approved
    assert fix_records(approved)[0].status == "awaiting_rerun"

    final = run_tests(approved)
    assert (final.source, final.status, final.tests_version) == ("approved", "passed", 2)
    assert "tests v" in run_freshness(approved, load_run(approved, "run-002"))
    assert load_run(approved, "run-002").status == "failed"                    # kept for the record
    fix = fix_records(approved)[0]
    assert (fix.artifact, fix.status, fix.verified_by, fix.version) == ("tests", "verified", final.id, 2)
    events = [e.action for e in ActivityLog(approved.events_path).read() if e.artifact == "tests"
              and e.action and e.action.startswith("test_revision")]
    assert events == ["test_revision_requested", "test_revision_staged", "test_revision_submitted"]


def test_the_revision_can_be_sent_back_again_with_both_versions_kept(approved):
    request_test_revision(approved, "run-002", WRONG_ID)
    regenerate_test(approved, runner(approved, ScriptedClient([revision_reply(EXPENSES_V1.replace("== 3", "== 4"))])))
    revision = request_changes_again(approved, "Still wrong: two were added.")
    assert (revision.state, revision.round) == ("needs_regeneration", 2)
    assert revision.feedback.startswith("Developer feedback on the revised test: Still wrong")
    assert (approved.root / "test_history/tests/test_expenses.py.r1").read_text() == EXPENSES_V1
    assert "== 4" in (approved.root / "test_history/tests/test_expenses.py.r2").read_text()
    regenerate_test(approved, runner(approved, ScriptedClient([revision_reply(EXPENSES_V2)])))
    assert open_test_revision(approved).current_source == EXPENSES_V2
    assert len(fix_records(approved)) == 1                                      # one revision, two rounds


def test_feedback_is_required_for_another_round(approved):
    request_test_revision(approved, "run-002", WRONG_ID)
    with pytest.raises(TestRunError, match="no revised test"):
        request_changes_again(approved, "x")
    regenerate_test(approved, runner(approved, ScriptedClient([revision_reply(EXPENSES_V2)])))
    with pytest.raises(TestRunError, match="describe the changes"):
        request_changes_again(approved, "  ")


def test_a_failed_regeneration_keeps_the_test_and_can_be_retried(approved):
    request_test_revision(approved, "run-002", WRONG_ID)
    outcome = regenerate_test(approved, runner(approved, ScriptedClient(["not json"] * 3)))
    assert outcome.status == "failed"
    revision = open_test_revision(approved)
    assert revision.state == "needs_regeneration" and revision.error
    assert revision_step(approved) == (f"regenerate the test {revision.label} (Regenerate test); the last attempt "
                                       f"failed: {revision.error}")
    assert (approved.staging_dir / EXPENSES).read_text() == EXPENSES_V1
    assert regenerate_test(approved, runner(approved, ScriptedClient([revision_reply(EXPENSES_V2)]))).status == "staged"


def test_rejecting_the_revision_restores_the_approved_tests_and_their_results(approved):
    request_test_revision(approved, "run-002", WRONG_ID)
    regenerate_test(approved, runner(approved, ScriptedClient([revision_reply(EXPENSES_V2)])))
    submit_test_revision(approved)
    orchestrator(approved).reject("tests", "Not like this.")
    assert approved.staged_files() == [] and (approved.root / EXPENSES).read_text() == EXPENSES_V1
    assert fix_records(approved)[0].status == "withdrawn"
    assert planned_tests(approved).source == "approved"
    assert run_freshness(approved, load_run(approved, "run-002")) is None      # same files, same code again
    request_test_revision(approved, "run-002", WRONG_ID, "Second attempt.")      # can start over
    assert open_test_revision(approved).round == 2


def test_a_test_of_a_proposal_in_review_can_be_revised_too(tmp_path):
    workspace = propose_tests(make_workspace(tmp_path), {EXPENSES: EXPENSES_V1, CATEGORIES: CATEGORY_TESTS})
    run = run_tests(workspace)
    request_test_revision(workspace, run.id, WRONG_ID)
    record = state(workspace)
    assert (record.state, record.version, record.approved_version) == (ArtifactState.DRAFT, 1, None)
    assert workspace.staged_files() == [CATEGORIES, EXPENSES]                 # the rest of the proposal stays
    regenerate_test(workspace, runner(workspace, ScriptedClient([revision_reply(EXPENSES_V2)])))
    submit_test_revision(workspace)
    assert run_tests(workspace).status == "passed"
    orchestrator(workspace).approve("tests")
    assert (workspace.root / EXPENSES).read_text() == EXPENSES_V2
    assert (workspace.root / CATEGORIES).read_text() == CATEGORY_TESTS


def test_revisions_never_cross_workspaces(tmp_path, approved):
    other = propose_tests(make_workspace(tmp_path, "other"), {EXPENSES: EXPENSES_V1})
    request_test_revision(approved, "run-002", WRONG_ID)
    assert open_test_revision(other) is None and fix_records(other) == []
    assert json.loads(json.dumps(other.staged_files())) == [EXPENSES]
