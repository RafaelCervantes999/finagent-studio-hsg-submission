"""Test execution from chat and from the Tester: requests only; the developer starts every run.

Real workspace, orchestrator, router, runner, tool registry and runner environment; scripted model, no network."""
import json

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.orchestrator import Orchestrator
from finagent.orchestrator.test_requests import (
    dismiss_test_run,
    pending_test_run,
    request_test_run,
    results_markdown,
    run_tests_tool,
)
from finagent.orchestrator.agent_tools import register_agent_tools
from finagent.orchestrator.router import IntentRouter
from finagent.orchestrator.test_run import (
    TestRunError,
    diagnose_failure,
    latest_run,
    list_runs,
    run_tests,
    runner_python,
)
from finagent.tools.registry import ToolRegistry
from finagent.ui import session
from tests.test_p5_test_run import TEST_PATH, TESTS, ScriptedClient, make_workspace, propose_tests

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

FAILING_ID = f"{TEST_PATH}::test_a_negative_amount_is_refused"
DIAGNOSIS = {"action": "final", "summary": "diagnosis", "result": {
    "route": "developer", "diagnosis": "ExpenseService.add accepts negative amounts.", "refs": ["REQ-002"]}}
CALL_RUN_TESTS = {"action": "tool", "tool": "run_tests", "args": {"reason": "Check the current results."},
                  "why": "I need the latest results."}


def tool_orchestrator(workspace, client=None, router=None):
    """The orchestrator as the interface builds it: the agents' own tools, as in the session."""
    activity = ActivityLog(workspace.events_path)
    tools = register_agent_tools(ToolRegistry(), workspace, activity)
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client or ScriptedClient(),
                         cache_dir=workspace.cache_dir)
    return Orchestrator(workspace, AgentRunner(gateway, tools, activity), activity_log=activity, router=router)


def requests(workspace):
    return [e for e in ActivityLog(workspace.events_path).read() if e.action == "test_run_requested"]


@pytest.fixture
def proposed(tmp_path):
    return propose_tests(make_workspace(tmp_path))


# ---------- chat ----------

@pytest.mark.parametrize("message", ["run the tests", "please re-run the tests", "Don't approve yet. Run the tests."])
def test_a_chat_request_never_executes_it_files_a_request(proposed, message):
    outcome = tool_orchestrator(proposed).handle_message(message, current_phase="tests")
    assert outcome.route.intent == "run_tests"
    assert outcome.note.startswith("Ready to run the proposed tests v1 (1 file(s)) against the approved code v1.")
    assert "only when you confirm" in outcome.note
    assert list_runs(proposed) == []                                          # nothing ran
    request = pending_test_run(proposed)
    assert (request.requested_by, request.reason) == ("developer", message)


@pytest.mark.parametrize("message", ["don't run the tests yet", "Do not re-run the tests", "no need to run the tests",
                                     "skip the tests for now", "please hold off on running the test suite"])
def test_a_negative_instruction_never_files_a_request(proposed, message):
    outcome = tool_orchestrator(proposed).handle_message(message, current_phase="tests")
    assert outcome.route.intent != "run_tests"
    assert outcome.note == ("Understood: no test run was requested. The tests run only when you click Run tests now.")
    assert pending_test_run(proposed) is None and requests(proposed) == [] and list_runs(proposed) == []


def test_a_negative_instruction_leaves_an_earlier_request_to_the_developer(proposed):
    request_test_run(proposed, "tester", "check the proposal")
    outcome = tool_orchestrator(proposed).handle_message("don't run the tests", current_phase="code")
    assert "A run requested earlier is still waiting; dismiss it" in outcome.note
    assert pending_test_run(proposed).requested_by == "tester" and len(requests(proposed)) == 1


def test_a_model_router_cannot_turn_a_negative_instruction_into_a_request(proposed):
    route = {"intent": "run_tests", "confidence": 0.97, "reason": "the message is about running tests"}
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=ScriptedClient([route]),
                         cache_dir=proposed.cache_dir)
    outcome = tool_orchestrator(proposed, router=IntentRouter(gateway)).handle_message(
        "please don't run the tests yet", current_phase="tests")
    assert outcome.route.intent == "other" and outcome.note.startswith("Understood: no test run was requested.")
    assert requests(proposed) == []
    # and the orchestrator's own guard holds even if a route says run_tests
    assert tool_orchestrator(proposed)._request_test_run("do not run the tests").startswith("Understood")
    assert requests(proposed) == []


def test_a_chat_request_when_nothing_can_run_explains_why(tmp_path):
    workspace = Workspace.create(tmp_path / "early", "Early")
    outcome = tool_orchestrator(workspace).handle_message("run the tests", current_phase="tests")
    assert outcome.note == "The tests cannot run now: The code must be approved in P4 before its tests can run."
    assert pending_test_run(workspace) is None and requests(workspace) == []


def test_one_request_is_pending_at_a_time_and_a_run_or_dismiss_settles_it(proposed):
    request_test_run(proposed, "developer", "first")
    assert request_test_run(proposed, "tester", "second").reason == "first" and len(requests(proposed)) == 1
    run_tests(proposed)
    assert pending_test_run(proposed) is None                                 # fulfilled by the run
    request_test_run(proposed, "developer", "again")
    dismiss_test_run(proposed)
    assert pending_test_run(proposed) is None and list_runs(proposed) == ["run-001"]
    with pytest.raises(TestRunError, match="no test run request"):
        dismiss_test_run(proposed)


# ---------- the Tester's run_tests tool ----------

def test_the_tool_never_runs_and_files_a_request_when_there_are_no_current_results(proposed):
    output = run_tests_tool(proposed).function(run_tests_tool(proposed).args_model(reason="Need results."))
    assert output["executed"] is False and output["latest_run"] is None
    assert "only when the developer starts it" in output["note"]
    assert list_runs(proposed) == [] and pending_test_run(proposed).requested_by == "tester"


def test_the_tester_sees_current_results_through_the_tool_during_a_diagnosis(proposed):
    run = run_tests(proposed)
    client = ScriptedClient([CALL_RUN_TESTS, DIAGNOSIS])
    orchestrator = tool_orchestrator(proposed, client)
    diagnose_failure(proposed, orchestrator.runner, run.id, FAILING_ID, orchestrator.activity_log)
    observation = "\n".join(m["content"] for m in client.calls[1]["messages"])
    assert '"executed": false' in observation and '"current": true' in observation
    assert FAILING_ID in observation and '"REQ-003": "untested"' in observation
    assert list_runs(proposed) == ["run-001"] and pending_test_run(proposed) is None   # no new run, no request
    step = [e for e in ActivityLog(proposed.events_path).read() if e.event == "agent_step" and e.tool == "run_tests"]
    assert step and step[0].ok


def test_outdated_results_make_the_tool_request_a_run(proposed):
    run_tests(proposed)
    (proposed.staging_dir / TEST_PATH).write_text(TESTS + "\n# changed\n", encoding="utf-8")
    tool = run_tests_tool(proposed)
    output = tool.function(tool.args_model())
    assert output["latest_run"]["current"] is False and pending_test_run(proposed) is not None
    assert list_runs(proposed) == ["run-001"]


# ---------- the Tester's proposal asks for a run ----------

def test_a_tester_proposal_files_a_request_for_the_developer(tmp_path, monkeypatch):
    workspace = make_workspace(tmp_path)
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    reply = {"action": "final", "summary": "tests", "result": {
        "files": [{"path": TEST_PATH, "content": TESTS}], "covers": ["REQ-001", "REQ-002"]}}
    client = ScriptedClient([reply])
    session.set_client_factory(lambda: client)
    try:
        result = session.run_phase_action(workspace, "tests")
    finally:
        session.set_client_factory(None)
    assert result.level == "success" and "Run them first: click Run tests now" in result.text
    assert pending_test_run(workspace).requested_by == "tester" and list_runs(workspace) == []


# ---------- results for the chat ----------

def test_results_markdown_has_failures_and_requirement_coverage(proposed):
    run = run_tests(proposed)
    text = results_markdown(proposed, run)
    assert text.startswith("**run-001** (proposal tests v1, code v1): 1 passed, 1 failed")
    assert f"- FAILED `{FAILING_ID}` [REQ-002]: Failed: DID NOT RAISE" in text
    assert "Requirements: 1 passed, 1 failed, 1 without a test (REQ-003)." in text
    assert "outdated" not in text
    (proposed.staging_dir / TEST_PATH).write_text(TESTS + "\n# changed\n", encoding="utf-8")
    assert "These results are outdated: the code or test files changed since this run." in results_markdown(proposed, run)


def test_requests_never_cross_workspaces(tmp_path, proposed):
    other = propose_tests(make_workspace(tmp_path, "other"))
    request_test_run(proposed, "developer", "only here")
    assert pending_test_run(other) is None and json.loads(json.dumps(list_runs(other))) == []
    assert latest_run(other) is None
