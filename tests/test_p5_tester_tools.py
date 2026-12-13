"""The Tester's read_trace and read_artifact tools: traceability and history, inside the Tester's information boundary.

Real workspace, manifest, orchestrator, runner, tool registry and runner environment; scripted model, no network."""
import os

import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.test_fixes import request_fix
from finagent.orchestrator.test_run import diagnose_failure, run_tests, runner_python
from finagent.orchestrator.agent_tools import (
    IMPLEMENTATION_REFUSED,
    READ_POLICIES,
    ArtifactReadError,
    read_artifact,
    read_trace,
    register_agent_tools,
    tagged_tests,
    visible_test_files,
)
from finagent.tools.registry import ToolRegistry
from finagent.ui import session
from tests.test_p5_agent_chat import DIAGNOSIS, FAILING_ID, tool_orchestrator
from tests.test_p5_test_run import TEST_PATH, TESTS, ScriptedClient, make_workspace, propose_tests, proposal_reply

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

PASSING_ID = f"{TEST_PATH}::test_an_added_expense_is_listed"
BODY = "self.expenses.append(expense)"          # an implementation body the Tester never sees through its tools


def call(tool, reason="I need it."):
    name, args = tool
    return {"action": "tool", "tool": name, "args": args, "why": reason}


def registry(workspace):
    return register_agent_tools(ToolRegistry(), workspace)


@pytest.fixture
def proposed(tmp_path):
    return propose_tests(make_workspace(tmp_path))


# ---------- read_trace ----------

def test_the_overview_links_every_requirement_to_design_and_tests(proposed):
    trace = read_trace(proposed)
    rows = {r["id"]: r for r in trace["requirements"]}
    assert rows["REQ-001"]["classes"] == ["CLS-ExpenseService", "CLS-Expense", "CLS-Category"]
    assert (rows["REQ-001"]["tests"], rows["REQ-002"]["tests"], rows["REQ-003"]["tests"]) == (1, 1, 0)
    assert trace["untested"] == ["REQ-003"] and trace["latest_run"] is None
    run_tests(proposed)
    trace = read_trace(proposed)
    assert [r["latest"] for r in trace["requirements"]] == ["passed", "failed", "untested"]
    assert trace["latest_run"] == {"run": "run-001", "current": True, "summary": "1 passed, 1 failed"}


def test_one_requirement_shows_design_tests_results_history_diagnosis_and_fixes(proposed):
    run = run_tests(proposed)
    orchestrator = tool_orchestrator(proposed, ScriptedClient([DIAGNOSIS]))
    diagnose_failure(proposed, orchestrator.runner, run.id, FAILING_ID, orchestrator.activity_log)
    trace = read_trace(proposed, "req-002")
    assert trace["requirement"]["title"] == "Refuse negative amounts"
    assert trace["design"]["classes"] == [{"class": "CLS-ExpenseService", "module": "src/expense_service.py",
                                           "methods": []}]
    assert trace["tests"] == [{"test": FAILING_ID, "from": "proposal"}]
    latest = trace["latest_run"]
    assert (latest["run"], latest["current"], latest["status"]) == ("run-001", True, "failed")
    assert latest["tests"] == [{"test": FAILING_ID, "outcome": "failed", "error": "Failed: DID NOT RAISE ValueError"}]
    assert latest["diagnoses"] == [{"test": FAILING_ID, "route": "developer",
                                    "diagnosis": "ExpenseService.add accepts negative amounts."}]
    assert trace["history"] == [{"run": "run-001", "status": "failed"}] and trace["fixes"] == []

    orchestrator.approve("tests")                                   # the fix loop needs approved tests
    run_tests(proposed)
    request_fix(proposed, "run-002", FAILING_ID, "src/expense_service.py", "refuse negative amounts")
    trace = read_trace(proposed, "REQ-002")
    assert trace["tests"] == [{"test": FAILING_ID, "from": "approved"}]
    assert trace["history"] == [{"run": "run-001", "status": "failed"}, {"run": "run-002", "status": "failed"}]
    assert trace["fixes"] == [{"test": FAILING_ID, "sent_to": "P4 code", "path": "src/expense_service.py",
                               "run": "run-002", "status": "in_progress"}]
    assert trace["latest_run"]["current"] is False                 # the module is being fixed: outdated
    assert read_trace(proposed, "REQ-001")["fixes"] == []


def test_markers_on_modules_classes_and_functions_are_traced():
    source = ('import pytest\nfrom pytest import mark\n\npytestmark = [pytest.mark.req("REQ-009")]\n\n\n'
              '@pytest.mark.req("REQ-001", "REQ-002")\ndef test_a():\n    pass\n\n\n'
              '@mark.req("REQ-003")\nclass TestGroup:\n    @pytest.mark.req("REQ-004")\n    def test_b(self):\n'
              '        pass\n\n    def helper(self):\n        pass\n\n\ndef helper():\n    pass\n')
    assert tagged_tests("tests/test_x.py", source) == {
        "tests/test_x.py::test_a": ["REQ-001", "REQ-002", "REQ-009"],
        "tests/test_x.py::TestGroup::test_b": ["REQ-003", "REQ-004", "REQ-009"]}


def test_unknown_requirements_are_reported(proposed):
    with pytest.raises(ArtifactReadError, match="unknown requirement 'REQ-404'; known: REQ-001, REQ-002, REQ-003"):
        read_trace(proposed, "REQ-404")
    (proposed.staging_dir / "tests/test_extra.py").write_text(
        'import pytest\n\n\n@pytest.mark.req("REQ-077")\ndef test_x():\n    pass\n', encoding="utf-8")
    assert read_trace(proposed)["unknown_requirement_tags"] == ["REQ-077"]


# ---------- read_artifact: what the Tester may read ----------

def test_requirements_use_cases_and_the_design_index(proposed):
    assert read_artifact(proposed, ref="REQ-002")["requirement"]["acceptance"] == [
        {"given": "no expenses", "when": "-1 CHF is added", "then": "it is refused"}]
    assert read_artifact(proposed, "requirements")["requirements"][0] == "REQ-001 [must] Record an expense"
    assert read_artifact(proposed, "design")["classes"][0] == "CLS-ExpenseService -> src/expense_service.py"
    index = read_artifact(proposed)
    assert index["requirements"] == ["REQ-001", "REQ-002", "REQ-003"] and index["test_files"] == [TEST_PATH]
    with pytest.raises(ArtifactReadError, match="unknown use case 'UC-09'; known: none"):
        read_artifact(proposed, ref="UC-09")


def test_a_class_shows_its_interface_never_its_method_bodies(proposed):
    interface = read_artifact(proposed, ref="CLS-ExpenseService")
    assert interface["signatures_from"] == "approved code, bodies hidden"
    assert "def add(self, expense: Expense) -> None:\n        ..." in interface["signatures"]
    assert BODY not in str(interface)
    assert read_artifact(proposed, "interface", "ExpenseService") == interface        # by name and alias
    assert read_artifact(proposed, "class", "src/expense_service.py") == interface    # by module path: still signatures
    assert read_artifact(proposed, ref="CLS-Category")["values"] == ["FOOD", "RENT"]


def test_staged_code_is_never_shown(proposed):
    staged = proposed.staging_dir / "src/expense_service.py"
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_text("class ExpenseService:\n    def add(self, expense, note):\n        print('draft')\n",
                      encoding="utf-8")
    signatures = read_artifact(proposed, ref="CLS-ExpenseService")["signatures"]
    assert "def add(self, expense: Expense) -> None" in signatures and "note" not in signatures


def test_one_test_or_a_whole_test_file(proposed):
    one = read_artifact(proposed, ref=FAILING_ID)
    assert (one["from"], one["test"]) == ("proposal", FAILING_ID)
    assert one["content"].startswith('@pytest.mark.req("REQ-002")\ndef test_a_negative_amount_is_refused():')
    assert "test_an_added_expense_is_listed" not in one["content"]
    assert read_artifact(proposed, "test", "test_expenses.py")["content"] == TESTS
    with pytest.raises(ArtifactReadError, match="defines no test_missing"):
        read_artifact(proposed, ref=f"{TEST_PATH}::test_missing")


# ---------- read_artifact: what it refuses ----------

@pytest.mark.parametrize("kind, ref, message", [
    (None, "src/expense_service.py", IMPLEMENTATION_REFUSED),
    ("code", "CLS-ExpenseService", IMPLEMENTATION_REFUSED),
    ("source", None, IMPLEMENTATION_REFUSED),
    ("test", "src/expense_service.py", IMPLEMENTATION_REFUSED),
    ("test", "staging/src/expense_service.py", IMPLEMENTATION_REFUSED),
    ("test", "staging/tests/test_expenses.py", "is not a test file"),
    ("test", "../s1/tests/test_expenses.py", "is not a test file"),
    ("test", "tests/../../s1/tests/test_expenses.py", "no test file"),            # only listed test files are read
    ("test", "/etc/passwd", "is not a test file"),
    ("test", "tests/test_other.py", "no test file tests/test_other.py"),
    ("behavior", "../../.env", "unknown behaviour diagram"),
    ("secrets", "x", "unknown kind 'secrets'"),
    (None, ".env", "cannot tell what '.env' is"),
])
def test_implementation_bodies_and_unsafe_paths_are_refused(proposed, kind, ref, message):
    with pytest.raises(ArtifactReadError) as refused:
        read_artifact(proposed, kind, ref)
    assert message in str(refused.value)
    assert BODY not in str(refused.value)


def test_a_symbolic_link_posing_as_a_test_is_refused(proposed):
    link = proposed.staging_dir / "tests/test_link.py"
    os.symlink(proposed.root / "src/expense_service.py", link)
    assert "tests/test_link.py" in visible_test_files(proposed)
    with pytest.raises(ArtifactReadError, match="symbolic links are not reviewed"):
        read_artifact(proposed, ref="tests/test_link.py")
    assert read_trace(proposed)["unreadable_test_files"] == ["tests/test_link.py"]


def test_drafts_of_requirements_or_design_are_refused(proposed):
    manifest = proposed.load_manifest()
    manifest.start_draft("design")
    proposed.save_manifest(manifest)
    assert read_artifact(proposed, ref="REQ-001")["requirement"]["id"] == "REQ-001"
    with pytest.raises(ArtifactReadError, match="the design is not approved \\(state: DRAFT\\); the Tester reads the approved design only"):
        read_artifact(proposed, ref="CLS-Expense")
    with pytest.raises(ArtifactReadError, match="not approved"):
        read_trace(proposed)


def test_tools_are_bound_to_their_workspace(tmp_path, proposed):
    other = propose_tests(make_workspace(tmp_path, "other"), {"tests/test_other.py": TESTS})
    assert read_artifact(other, "test")["test_files"] == ["tests/test_other.py (proposal)"]
    tools = registry(proposed)
    result = tools.run("read_artifact", {"path": "tests/test_other.py"}, agent="tester")
    assert not result.ok and "no test file tests/test_other.py; test files: tests/test_expenses.py" in result.error
    assert tools.run("read_artifact", {"id": "../other/tests/test_other.py"}, agent="tester").ok is False
    assert tools.run("read_trace", {"id": "REQ-001"}, agent="tester").output["tests"] == [{"test": PASSING_ID, "from": "proposal"}]


# ---------- inside real Tester runs ----------

def test_the_tester_uses_the_tools_while_diagnosing(proposed):
    run = run_tests(proposed)
    client = ScriptedClient([call(("read_trace", {"requirement": "REQ-002"})),
                             call(("read_artifact", {"id": "CLS-ExpenseService"})),
                             call(("read_artifact", {"path": "src/expense_service.py"})), DIAGNOSIS])
    orchestrator = tool_orchestrator(proposed, client)
    diagnosis = diagnose_failure(proposed, orchestrator.runner, run.id, FAILING_ID, orchestrator.activity_log)
    assert diagnosis.route == "developer"
    after = [m["content"] for m in client.calls[3]["messages"]]
    observations = "\n".join(after[-6:])
    assert '"status": "failed"' in observations and '"class": "CLS-ExpenseService"' in observations
    assert "def add(self, expense: Expense) -> None" in observations
    assert f"ERROR: ArtifactReadError: {IMPLEMENTATION_REFUSED}" in observations
    steps = [(e.tool, e.ok) for e in ActivityLog(proposed.events_path).read() if e.event == "agent_step" and e.tool]
    assert steps == [("read_trace", True), ("read_artifact", True), ("read_artifact", False)]


def test_the_tester_generating_tests_never_sees_a_method_body(tmp_path):
    workspace = make_workspace(tmp_path)
    client = ScriptedClient([call(("read_artifact", {"id": "src/expense_service.py"})),
                             call(("read_artifact", {"id": "CLS-ExpenseService"})),
                             call(("read_trace", {})),
                             proposal_reply({TEST_PATH: TESTS})])
    outcome = tool_orchestrator(workspace, client).run_phase("tests")
    assert outcome.status == "in_review"
    every_prompt = "\n".join(m["content"] for c in client.calls for m in c["messages"])
    assert BODY not in every_prompt and IMPLEMENTATION_REFUSED in every_prompt
    assert '"untested": ["REQ-001", "REQ-002", "REQ-003"]' in every_prompt   # nothing tested yet


def test_the_interface_registers_the_testers_three_tools(proposed, monkeypatch):
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    tools = session.build_orchestrator(proposed).runner.registry
    assert {"read_artifact", "read_trace", "run_tests"} <= set(tools.names())
    assert set(tools.names()) == {"read_artifact", "read_trace", "run_tests", "date_calc", "decimal_calc",
                                  "validate_design", "coverage_check",   # the Analyst's and Designer's too
                                  "deploy_check",                        # and the Developer's (P6)
                                  "impact_query", "drift_scan", "git_diff"}  # and the Change Coordinator's (P7)
    assert tools.run("read_trace", {"requirement": "REQ-003"}, agent="tester").output["tests"] == []
    assert proposed.load_manifest().state_of("tests") == ArtifactState.IN_REVIEW
