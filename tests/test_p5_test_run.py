"""P5 test execution: the Tester's tests run against the approved P4 code in the isolated runner environment.

Real workspace, manifest, orchestrator and runner interpreter (.runner-venv); scripted model, no network."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, WorkspaceError
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.code_assembly import submit_code_proposal
from finagent.orchestrator.module_generation import ModuleGenerator
from finagent.orchestrator.orchestrator import Orchestrator, OrchestratorError
from finagent.orchestrator.test_run import (
    TestRunError,
    approval_block,
    diagnose_failure,
    failure_feedback,
    latest_run,
    list_runs,
    planned_tests,
    run_tests,
    runner_python,
)
from finagent.tools.registry import ToolRegistry

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

CATEGORY = 'from enum import Enum\n\n\nclass Category(Enum):\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
EXPENSE = ('from decimal import Decimal\n\nfrom src.category import Category\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def __init__(self, amount: Decimal, category: Category) -> None:\n'
           '        self.amount = amount\n        self.category = category\n')
SERVICE = ('from src.expense import Expense\n\n\nclass ExpenseService:\n    """Records expenses (REQ-001)."""\n\n'
           '    def __init__(self) -> None:\n        self.expenses: list[Expense] = []\n\n'
           '    def add(self, expense: Expense) -> None:\n        self.expenses.append(expense)\n')
MODULES = {"src/category.py": CATEGORY, "src/expense.py": EXPENSE, "src/expense_service.py": SERVICE}
HEADER = ('from decimal import Decimal\n\nimport pytest\n\nfrom src.category import Category\n'
          'from src.expense import Expense\nfrom src.expense_service import ExpenseService\n\n\n')
PASSING = ('@pytest.mark.req("REQ-001")\ndef test_an_added_expense_is_listed():\n    service = ExpenseService()\n'
           '    expense = Expense(Decimal("12.50"), Category.FOOD)\n    service.add(expense)\n'
           '    assert service.expenses == [expense]\n\n\n')
FAILING = ('@pytest.mark.req("REQ-002")\ndef test_a_negative_amount_is_refused():\n    service = ExpenseService()\n'
           '    with pytest.raises(ValueError):\n        service.add(Expense(Decimal("-1"), Category.FOOD))\n')
TESTS = HEADER + PASSING + FAILING
TEST_PATH = "tests/test_expenses.py"


def final(path, content):
    return {"action": "final", "summary": "module", "result": {"files": [{"path": path, "content": content}]}}


def proposal_reply(files, covers=("REQ-001", "REQ-002")):
    return {"action": "final", "summary": "tests",
            "result": {"files": [{"path": p, "content": c} for p, c in files.items()], "covers": list(covers)}}


class ScriptedClient:
    def __init__(self, replies=()):
        self.replies = [json.dumps(r) if isinstance(r, dict) else r for r in replies]
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(message=SimpleNamespace(content=self.replies.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="m", usage=None)


def approve(manifest, name):
    manifest.start_draft(name)
    manifest.submit_for_review(name)
    manifest.approve(name)


def runner(workspace, client=None):
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client or ScriptedClient(),
                         cache_dir=workspace.cache_dir)
    return AgentRunner(gateway, ToolRegistry(), ActivityLog(workspace.events_path))


def orchestrator(workspace, client=None):
    return Orchestrator(workspace, runner(workspace, client), activity_log=ActivityLog(workspace.events_path))


def make_workspace(root, slug="s1", project="Personal Expense Tracker"):
    """Requirements and design approved; every module generated, accepted, submitted and approved (P4)."""
    workspace = Workspace.create(root / slug, project)
    workspace.save_requirements(RequirementsDocument.model_validate({"project": "P", "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
         "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]},
        {"id": "REQ-002", "title": "Refuse negative amounts", "statement": "The system shall refuse negative amounts.",
         "acceptance": [{"given": "no expenses", "when": "-1 CHF is added", "then": "it is refused"}]},
        {"id": "REQ-003", "title": "Monthly total", "statement": "The system shall total a month's expenses.",
         "acceptance": [{"given": "two expenses", "when": "the total is asked", "then": "it is their sum"}]}]}))
    workspace.save_design(DesignModel.model_validate({"project": "P", "classes": [
        {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": ["REQ-001", "REQ-002"],
         "methods": [{"name": "add", "params": [{"name": "expense", "type": "Expense"}], "returns": "None"}]},
        {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
         "attributes": [{"name": "amount", "type": "Decimal"}, {"name": "category", "type": "Category"}]},
        {"id": "CLS-Category", "name": "Category", "kind": "enum", "values": ["FOOD", "RENT"], "traces": ["REQ-001"]},
    ]}))
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    workspace.save_manifest(manifest)
    activity = ActivityLog(workspace.events_path)
    for path, content in MODULES.items():
        generator = ModuleGenerator(workspace, runner(workspace, ScriptedClient([final(path, content)])), activity)
        generator.generate_next()
        generator.accept_module(path)
    submit_code_proposal(workspace)
    orchestrator(workspace).approve("code")
    return workspace


def propose_tests(workspace, files=None):
    outcome = orchestrator(workspace, ScriptedClient([proposal_reply(files or {TEST_PATH: TESTS})])).run_phase("tests")
    assert outcome.status == "in_review"
    return workspace


@pytest.fixture
def workspace(tmp_path):
    return propose_tests(make_workspace(tmp_path))


def tree(workspace):
    """Every file of the workspace except the logs and results that a run is allowed to add."""
    return {p.relative_to(workspace.root).as_posix(): p.read_bytes() for p in workspace.root.rglob("*")
            if p.is_file() and p.name != "events.jsonl" and "test_runs" not in p.parts and ".git" not in p.parts}


# ---------- what runs ----------

def test_tests_cannot_run_before_the_code_is_approved(tmp_path):
    workspace = Workspace.create(tmp_path / "early", "Early")
    assert "code must be approved" in planned_tests(workspace).blocked
    with pytest.raises(TestRunError, match="code must be approved"):
        run_tests(workspace)


def test_without_tests_the_run_asks_for_the_tester_first(tmp_path):
    workspace = make_workspace(tmp_path)
    assert planned_tests(workspace).blocked == "There are no tests yet: run the Tester first."


def test_the_proposal_in_review_is_what_runs(workspace):
    plan = planned_tests(workspace)
    assert (plan.source, plan.files, plan.tests_version, plan.blocked) == ("proposal", [TEST_PATH], 1, None)


# ---------- execution and results ----------

def test_a_run_reports_every_test_and_every_requirement(workspace):
    before = tree(workspace)
    run = run_tests(workspace)
    assert (run.id, run.source, run.status, run.exit_code) == ("run-001", "proposal", "failed", 1)
    assert run.summary() == "1 passed, 1 failed"
    passed = run.case(f"{TEST_PATH}::test_an_added_expense_is_listed")
    failed = run.case(f"{TEST_PATH}::test_a_negative_amount_is_refused")
    assert passed.outcome == "passed" and passed.requirements == ["REQ-001"] and passed.message is None
    assert failed.outcome == "failed" and failed.requirements == ["REQ-002"] and "DID NOT RAISE" in failed.message
    by_id = {r.id: r for r in run.requirements}
    assert (by_id["REQ-001"].status, by_id["REQ-002"].status, by_id["REQ-003"].status) == ("passed", "failed", "untested")
    assert by_id["REQ-002"].title == "Refuse negative amounts"
    assert tree(workspace) == before                                          # the workspace never changes
    assert workspace.load_manifest().state_of("tests") == ArtifactState.IN_REVIEW
    event = [e for e in ActivityLog(workspace.events_path).read() if e.action == "tests_run"][-1]
    assert (event.refs, event.status, event.observation) == (["run-001"], "failed", "1 passed, 1 failed")


def test_runs_are_stored_numbered_and_reloadable(workspace):
    run_tests(workspace)
    second = run_tests(Workspace.open(workspace.root))
    assert second.id == "run-002" and list_runs(workspace) == ["run-001", "run-002"]
    assert latest_run(workspace) == second


def test_all_passing_tests_give_a_passed_run(tmp_path):
    workspace = propose_tests(make_workspace(tmp_path), {TEST_PATH: HEADER + PASSING})
    run = run_tests(workspace)
    assert run.status == "passed" and run.summary() == "1 passed, 0 failed" and run.failures == []


def test_approved_tests_run_after_approval(workspace):
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    plan = planned_tests(workspace)
    assert (plan.source, plan.files) == ("approved", [TEST_PATH])
    assert run_tests(workspace).source == "approved"


def test_the_run_has_no_secrets_and_cannot_write_into_the_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-" + "secret-should-never-leak")
    probe = ('import os\nfrom pathlib import Path\n\nimport pytest\n\n\n@pytest.mark.req("REQ-001")\n'
             'def test_environment_is_clean():\n'
             '    assert not any("KEY" in k or "TOKEN" in k or "SECRET" in k for k in os.environ)\n'
             '    Path("src/injected.py").write_text("x = 1\\n")\n'
             '    Path("tests/test_injected.py").write_text("")\n')
    workspace = propose_tests(make_workspace(tmp_path), {"tests/test_probe.py": probe})
    before = tree(workspace)
    run = run_tests(workspace)
    assert run.status == "passed", run.output
    assert tree(workspace) == before and not (workspace.root / "src/injected.py").exists()


def test_a_hanging_test_is_stopped_by_the_per_test_timeout(tmp_path):
    hang = ('import time\n\nimport pytest\n\n\n@pytest.mark.req("REQ-001")\ndef test_hangs():\n'
            '    while True:\n        time.sleep(0.05)\n')
    workspace = propose_tests(make_workspace(tmp_path), {"tests/test_hang.py": hang})
    run = run_tests(workspace, test_timeout=1)
    assert run.status == "failed" and "Timeout" in run.case("tests/test_hang.py::test_hangs").message


def test_a_run_that_exceeds_the_overall_limit_is_reported_as_an_error(tmp_path):
    slow = ('import time\n\nimport pytest\n\n\n@pytest.mark.req("REQ-001")\ndef test_slow():\n    time.sleep(5)\n')
    workspace = propose_tests(make_workspace(tmp_path), {"tests/test_slow.py": slow})
    run = run_tests(workspace, run_timeout=1)
    assert run.status == "error" and "longer than 1 seconds" in run.error
    assert "could not run" in run.summary()


def test_an_import_error_is_reported_as_a_collection_error(tmp_path):
    broken = 'import pytest\n\nfrom src.missing import Nothing\n\n\n@pytest.mark.req("REQ-001")\ndef test_x():\n    pass\n'
    workspace = propose_tests(make_workspace(tmp_path), {"tests/test_broken.py": broken})
    run = run_tests(workspace)
    assert run.status == "failed" or run.status == "error"
    case = run.case("tests/test_broken.py")
    assert case is not None and case.outcome == "error" and "src.missing" in case.message


def test_a_missing_runner_environment_is_a_clear_error(workspace, tmp_path):
    with pytest.raises(TestRunError, match="runner environment is missing"):
        run_tests(workspace, python=tmp_path / "nope" / "python")
    assert list_runs(workspace) == []


def test_agents_can_never_stage_into_the_results_folder(workspace):
    with pytest.raises(WorkspaceError, match="protected"):
        workspace.stage("test_runs/run-999.json", "{}")


# ---------- diagnosis and feedback ----------

def diagnosis_reply(route="developer"):
    return {"action": "final", "summary": "diagnosis", "result": {
        "route": route, "diagnosis": "ExpenseService.add does not refuse negative amounts (REQ-002).",
        "refs": ["REQ-002", "CLS-ExpenseService"], "proposed_fix": "Raise ValueError when amount <= 0."}}


def test_the_tester_diagnoses_a_failure_and_the_diagnosis_is_stored(workspace):
    run = run_tests(workspace)
    nodeid = f"{TEST_PATH}::test_a_negative_amount_is_refused"
    client = ScriptedClient([diagnosis_reply()])
    diagnosis = diagnose_failure(workspace, runner(workspace, client), run.id, nodeid)
    assert diagnosis.route == "developer" and len(client.calls) == 1
    prompt = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert "DID NOT RAISE" in prompt and "def test_a_negative_amount_is_refused" in prompt
    assert "Implementation src/expense_service.py" in prompt                  # imported module, with its body
    assert latest_run(workspace).diagnoses[nodeid] == diagnosis
    event = [e for e in ActivityLog(workspace.events_path).read() if e.action == "failure_diagnosed"][-1]
    assert event.status == "developer" and event.refs == [run.id, nodeid]


def test_only_a_failed_test_of_a_stored_run_can_be_diagnosed(workspace):
    run = run_tests(workspace)
    idle = ScriptedClient()
    with pytest.raises(TestRunError, match="did not fail"):
        diagnose_failure(workspace, runner(workspace, idle), run.id, f"{TEST_PATH}::test_an_added_expense_is_listed")
    with pytest.raises(TestRunError, match="does not exist"):
        diagnose_failure(workspace, runner(workspace, idle), "run-999", "x")
    assert idle.calls == []


def test_failure_feedback_names_each_failure_and_its_diagnosis(workspace):
    run = run_tests(workspace)
    nodeid = f"{TEST_PATH}::test_a_negative_amount_is_refused"
    diagnose_failure(workspace, runner(workspace, ScriptedClient([diagnosis_reply("rewrite_test")])), run.id, nodeid)
    text = failure_feedback(latest_run(workspace), "Please fix the failing test.")
    assert text.startswith("Please fix the failing test.\nTest run run-001 of the proposed tests: 1 passed, 1 failed.")
    assert f"- {nodeid} failed: " in text and "DID NOT RAISE" in text
    assert "Diagnosis (rewrite_test): ExpenseService.add does not refuse negative amounts" in text


def test_runs_never_cross_workspaces(tmp_path, workspace):
    other = propose_tests(make_workspace(tmp_path, "other"), {TEST_PATH: HEADER + PASSING})
    run_tests(workspace)
    assert list_runs(other) == [] and latest_run(other) is None


def test_failure_feedback_tells_the_tester_to_replace_failing_approved_files_outside_its_proposal(workspace):
    """S1 recording, December 2026: failures in approved test files that the proposal did not include came back for
    15 rounds, because the Tester only added new files. The feedback must say that such a file has to be replaced."""
    run = run_tests(workspace)
    outside = run.model_copy(update={"staged": []})                     # the failing file is an approved one
    text = failure_feedback(outside)
    assert f"Approved test files outside your proposal fail: {TEST_PATH}." in text
    assert "corrected complete version of that file" in text
    inside = run.model_copy(update={"staged": [TEST_PATH]})              # the proposal has the file: nothing added
    assert "outside your proposal" not in failure_feedback(inside)


def test_failure_messages_are_the_same_in_every_run(tmp_path):
    """Replaying the P1-P7 recording (December 2026): a failure that printed '<SavingsService object at 0x103514f50>'
    gave the Tester a different diagnosis request in every run, so the recorded answer was never found."""
    from finagent.orchestrator.test_run import stable_message
    run = tmp_path / "finagent-tests-abc"
    first = (f"goal_service = <src.savings_service.SavingsService object at 0x103514f50>\n"
             f"{run}/project/tests/test_history.py:44: TypeError")
    second = first.replace("0x103514f50", "0x1047a2d10").replace("abc", "xyz")
    assert stable_message(first, run) == stable_message(second, tmp_path / "finagent-tests-xyz") == (
        "goal_service = <src.savings_service.SavingsService object at 0x…>\ntests/test_history.py:44: TypeError")
    assert stable_message(None) is None and stable_message("Decimal('12.50') != 12.5") == "Decimal('12.50') != 12.5"


def test_failure_messages_drop_the_run_folder_whichever_form_it_has(monkeypatch):
    """Full suite, December 2026: on macOS the run folder /var/folders/... is /private/var/folders/... once resolved,
    and the message names the resolved form. Both forms were replaced in set order, so in some processes the short
    form went first and left "(/privatesrc/expense_service.py)": the message, and the model request built from it,
    changed between runs."""
    from finagent.orchestrator import test_run
    monkeypatch.setattr(test_run.os.path, "realpath", lambda path: "/private" + str(path))
    message = "ImportError: cannot import name 'X' from 'src.a' (/private/var/f/finagent-tests-1/project/src/a.py)"
    for _ in range(20):
        assert test_run.stable_message(message, Path("/var/f/finagent-tests-1")) == \
            "ImportError: cannot import name 'X' from 'src.a' (src/a.py)"


def test_approving_tests_needs_a_run_of_exactly_the_files_in_review_not_of_their_version(workspace):
    """December 2026 browser journey: run-009 passed for a 1-file tests v3; Re-run replaced it with 10 new files,
    still tests v3, and Approve stayed enabled on run-009's results. A run is matched by its files, not the version."""
    with pytest.raises(OrchestratorError, match=r"run the tests in review first"):
        orchestrator(workspace).approve("tests")
    first = run_tests(workspace)
    assert first.status == "failed" and approval_block(workspace) is None     # failures can be approved (P4 fixes)
    version = workspace.load_manifest().artifacts["tests"].version

    propose_tests(workspace, {TEST_PATH: HEADER + PASSING})                    # Re-run: replaced, same version
    assert workspace.load_manifest().artifacts["tests"].version == version
    assert approval_block(workspace) == (f"the last test run ({first.id}) did not test these files (the code or test "
                                         "files changed since this run): run the tests again")
    with pytest.raises(OrchestratorError, match=r"tests cannot be approved yet: the last test run \(run-001\)"):
        orchestrator(workspace).approve("tests")
    assert workspace.load_manifest().state_of("tests") == ArtifactState.IN_REVIEW
    assert not (workspace.root / TEST_PATH).exists()                           # nothing was applied

    assert run_tests(workspace).status == "passed" and approval_block(workspace) is None
    workspace.stage(TEST_PATH, HEADER + PASSING + "\n# one more line\n")      # any change to the files counts
    assert "did not test these files" in approval_block(workspace)
    run_tests(workspace)
    orchestrator(workspace).approve("tests")
    assert (workspace.root / TEST_PATH).read_text() == HEADER + PASSING + "\n# one more line\n"
