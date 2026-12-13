"""P7 follows the P6 gate (found while recording the S1 showcase change, December 2026).

After a request's new tests were approved, the deployment step offered Continue ("prepare the release") although
P6 refuses to prepare without a passing run of the approved tests: every Continue failed with the same error. The
step must ask for that run instead, and offer the preparation once it passed."""
import pytest

from finagent.artifacts.baseline import BaselineStore
from finagent.agents.runner import AgentRunner
from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator import deployment as d
from finagent.orchestrator import maintenance as m
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.agent_tools import register_agent_tools
from finagent.orchestrator.module_generation import ModuleGenerator
from finagent.orchestrator.orchestrator import Orchestrator
from finagent.orchestrator.test_requests import pending_test_run
from finagent.orchestrator.test_run import resubmit_stale_tests, run_tests, runner_python
from finagent.tools.registry import ToolRegistry
from tests.test_change_requests import ScriptedClient, final
from tests.test_p7_maintenance import module_result

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


def ready_for_deployment(tmp_path, change=None):
    """A code change approved with its tests: the request waits for its release (P6). `change`: (path, new source)
    of the module the Developer revises (default: a docstring fix in src/expense.py)."""
    from tests.test_p6_deployment import EXPENSE, make_workspace
    from tests.test_p6_deployment_completeness import release

    workspace = make_workspace(tmp_path)
    release(workspace)
    client = ScriptedClient()
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir, event_log=EventLog(workspace.events_path))
    activity = ActivityLog(workspace.events_path)
    orchestrator = Orchestrator(workspace, AgentRunner(gateway, register_agent_tools(ToolRegistry(), workspace,
                                                                                     activity), activity),
                                baselines=BaselineStore(workspace), activity_log=activity)
    path, source = change or ("src/expense.py", EXPENSE.replace("(REQ-001).", "(REQ-001); amounts are Decimal."))
    plan = {"origin": "code", "summary": "Document that amounts are Decimal", "affected": [path],
            "tasks": [{"agent": "developer", "instruction": "Fix the docstring", "refs": [path]},
                      {"agent": "tester", "instruction": "The existing test covers it", "refs": []}]}
    record = m.create_request(workspace, "Fix the expense docstring bug")
    client.add(final(plan))
    record = m.approve_proposal(workspace, m.analyze(workspace, orchestrator, record.id).id)
    m.continue_request(workspace, orchestrator, record.id)
    client.add(module_result(path, source))
    m.continue_request(workspace, orchestrator, record.id)
    ModuleGenerator(workspace, orchestrator.runner, activity).accept_module(path)
    m.continue_request(workspace, orchestrator, record.id)
    orchestrator.approve("code")
    m.continue_request(workspace, orchestrator, record.id)
    assert run_tests(workspace).status == "passed"
    resubmit_stale_tests(workspace)
    orchestrator.approve("tests")
    m.sync(workspace)
    orchestrator.runner.gateway.client = client           # tests add later replies to the same scripted model
    return workspace, orchestrator, record


def test_the_deployment_step_asks_for_the_test_run_that_p6_requires(tmp_path, monkeypatch):
    workspace, orchestrator, record = ready_for_deployment(tmp_path)
    reason = "the last test run (run-009) is outdated: the tests to run are now the approved tests v2"
    monkeypatch.setattr(d, "tested_code_block", lambda ws: reason)       # as after new tests were approved
    step = m.current_step(m.progress(workspace, m.get(workspace, record.id)))
    assert (step.artifact, step.action) == ("deployment", "request_test_run") and reason in step.note
    message = m.continue_request(workspace, orchestrator, record.id)
    assert "Run tests now in P5" in message and "prepare the release" in message
    assert pending_test_run(workspace) is not None                         # P5 shows the Run tests now request

    monkeypatch.undo()                                                    # the run passed: preparation is offered
    step = m.current_step(m.progress(workspace, m.get(workspace, record.id)))
    assert step.action == "run_deployment"
    assert "prepared" in m.continue_request(workspace, orchestrator, record.id)


def test_failing_approved_tests_point_to_the_fix_loop_not_to_another_run(tmp_path, monkeypatch):
    """Found in the S1 recording: with 4 approved tests failing, the step kept asking for a run that changed nothing."""
    from types import SimpleNamespace
    from finagent.orchestrator import test_run
    workspace, orchestrator, record = ready_for_deployment(tmp_path)
    failed = SimpleNamespace(id="run-012", source="approved", status="failed", summary=lambda: "60 passed, 4 failed")
    monkeypatch.setattr(d, "tested_code_block", lambda ws: "the last test run (run-012) did not pass")
    monkeypatch.setattr(test_run, "latest_run", lambda ws: failed)
    monkeypatch.setattr(test_run, "run_freshness", lambda ws, run: None)
    step = m.current_step(m.progress(workspace, m.get(workspace, record.id)))
    assert (step.artifact, step.step, step.action) == ("deployment", "in_progress", None)
    assert "run-012: 60 passed, 4 failed" in step.note and "diagnose" in step.note
    assert m.continue_request(workspace, orchestrator, record.id).startswith("P6 deployment: the approved tests fail")
    assert pending_test_run(workspace) is None                 # no pointless run request


def test_drift_left_by_the_request_is_resolved_inside_it_and_the_request_closes(tmp_path):
    """Found while recording the S2 requirement change (December 2026): the Developer wrote a signature the approved
    design does not have, so the released request could not close (drift error), and the A/B remediation requests
    could not start while it was open (one change at a time): only an exception or cancelling was left."""
    from finagent.orchestrator import trace_graph as t
    from finagent.ui import maintenance_views as mv
    from tests.test_p6_deployment import APP
    drifting = APP.replace("def run(self) -> None:", "def run(self, title: str = 'Expenses') -> None:")
    workspace, orchestrator, record = ready_for_deployment(tmp_path, ("src/expense_app.py", drifting))
    client = orchestrator.runner.gateway.client
    assert run_tests(workspace).status == "passed"
    m.continue_request(workspace, orchestrator, record.id)               # prepare the release
    assert d.smoke_test(workspace).status == "passed"                                 # P6 Smoke test
    orchestrator.approve("deployment")
    m.sync(workspace)
    record = m.get(workspace, record.id)
    verification = m.verify(workspace, record)
    assert record.status in ("deployed", "ready_for_deployment") and not verification.ok
    assert "ExpenseApp.run signature differs" in str(verification.checks)
    errors = [f.fingerprint for f in t.drift_scan(workspace).findings if f.severity == "error"]

    # before: a separate request for A was created but could never start while this one was open
    result = mv.drift_request_action(workspace, errors, "A", "the design has run() without parameters")
    assert result.level == "success" and "inside request" in result.text
    assert m.active_request(workspace).id == record.id and len(m.requests(workspace)) == 1
    record = m.get(workspace, record.id)
    assert record.status == "implementing" and "drift_remediation_started" in [h.action for h in record.history]
    assert mv.drift_request_action(workspace, errors, "B").level == "error"     # B waits until it is closed

    client.add(module_result("src/expense_app.py", APP))
    m.continue_request(workspace, orchestrator, record.id)
    ModuleGenerator(workspace, orchestrator.runner, orchestrator.activity_log).accept_module("src/expense_app.py")
    m.continue_request(workspace, orchestrator, record.id)
    orchestrator.approve("code")
    assert t.drift_scan(workspace).clean
    m.continue_request(workspace, orchestrator, record.id)
    assert run_tests(workspace).status == "passed"
    resubmit_stale_tests(workspace)
    orchestrator.approve("tests")
    assert run_tests(workspace).status == "passed"
    m.continue_request(workspace, orchestrator, record.id)
    assert d.smoke_test(workspace).status == "passed"
    orchestrator.approve("deployment")
    closed = m.close(workspace, record.id)
    assert closed.status == "closed" and "code matches the approved design" in closed.history[-1].note


def test_a_long_request_still_reaches_the_developer(tmp_path):
    """S1 recording, December 2026: the module feedback is the request's brief plus the module's reason, limited to
    4000 characters. A large change went over it and every Continue failed ("feedback is limited to 4000
    characters"): the request could never reach P4. The brief is shortened instead; the module's reason is kept."""
    from tests.test_p6_deployment import make_workspace
    from tests.test_p6_deployment_completeness import release
    from finagent.orchestrator.module_generation import MAX_FEEDBACK_CHARS, changes_requested
    workspace = make_workspace(tmp_path)
    release(workspace)
    client = ScriptedClient()
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir, event_log=EventLog(workspace.events_path))
    activity = ActivityLog(workspace.events_path)
    orchestrator = Orchestrator(workspace, AgentRunner(gateway, register_agent_tools(ToolRegistry(), workspace,
                                                                                     activity), activity),
                                baselines=BaselineStore(workspace), activity_log=activity)
    long_request = "Fix the expense docstring bug. " + "Every amount is a Decimal in CHF with two decimals. " * 72
    plan = {"origin": "code", "summary": "Document that amounts are Decimal", "affected": ["src/expense.py"],
            "tasks": [{"agent": "developer", "instruction": "Fix the docstring", "refs": ["src/expense.py"]},
                      {"agent": "tester", "instruction": "The existing test covers it", "refs": []}]}
    record = m.create_request(workspace, long_request)
    assert len(record.request) < MAX_FEEDBACK_CHARS < len(m.brief(workspace, record, "code")) + 250
    client.add(final(plan))
    record = m.approve_proposal(workspace, m.analyze(workspace, orchestrator, record.id).id)
    message = m.continue_request(workspace, orchestrator, record.id)
    assert message.startswith("Sent 1 module(s) back to the Developer: src/expense.py"), message
    assert "src/expense.py" in changes_requested(workspace)
    sent = [e for e in ActivityLog(workspace.events_path).read() if "src/expense.py" in (e.refs or [])
            and "Why this module" in (e.message or e.observation or "")]
    assert sent and "(brief shortened" in (sent[-1].message or sent[-1].observation)


def test_a_release_that_p6_refuses_is_reported_as_an_error(tmp_path, monkeypatch):
    """S3 Treasury run (2026-12-07): the fixed code imported pandas; Continue in P7 prepared the release, P6 refused
    it (deploy_check: not an allowed package), and P7 said "Deployment v7 prepared for review (failed)" as if it had
    worked, so the request looped on Continue. The refusal and its reason are an error."""
    workspace, orchestrator, record = ready_for_deployment(tmp_path)
    reason = "deploy_check failed: the code imports pandas, which is not an allowed package"
    monkeypatch.setattr(d, "prepare_deployment",
                        lambda ws, log=None: d.PrepareOutcome(status="failed", version=7, error=reason))
    assert m.current_step(m.progress(workspace, m.get(workspace, record.id))).action == "run_deployment"
    with pytest.raises(m.MaintenanceError, match="not an allowed package"):
        m.continue_request(workspace, orchestrator, record.id)
