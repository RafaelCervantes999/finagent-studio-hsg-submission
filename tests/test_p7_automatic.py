"""P7 AI Automatic maintenance (finagent/orchestrator/auto_maintenance.py): the risk gate, the scope guard of a
revision, the end-to-end run through the real gates (code, sandboxed tests, smoke test, release, close), failure
and retry, rollback, duplicate-run prevention, interruption recovery and the audit trail. Real workspace, git and
sandbox; the model is scripted (no network)."""
import shutil

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import file_sha256
from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator import auto_maintenance as auto
from finagent.orchestrator import maintenance as m
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.agent_tools import register_agent_tools
from finagent.orchestrator.orchestrator import Orchestrator
from finagent.orchestrator.run_lock import run_lock
from finagent.orchestrator.test_run import runner_python
from finagent.tools.registry import ToolRegistry
from tests.test_change_requests import ScriptedClient, final
from tests.test_p6_deployment import APP

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
needs_runner = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

UI_PLAN = {"origin": "code", "summary": "Change the page title colour to royal blue",
           "affected": ["src/expense_app.py"], "complexity": "low",
           "tasks": [{"agent": "developer", "instruction": "Colour the title #4169E1", "refs": ["src/expense_app.py"]},
                     {"agent": "tester", "instruction": "Re-run the existing tests", "refs": []}]}
STYLED = APP.replace('st.title("Expense Tracker")', 'st.markdown("<h1 style=\'color:#10B981\'>Expense Tracker</h1>", '
                     'unsafe_allow_html=True)')
BLUE = STYLED.replace("#10B981", "#4169E1")


def wire(workspace, client):
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir, event_log=EventLog(workspace.events_path))
    activity = ActivityLog(workspace.events_path)
    return Orchestrator(workspace, AgentRunner(gateway, register_agent_tools(ToolRegistry(), workspace, activity),
                                               activity), baselines=BaselineStore(workspace), activity_log=activity)


def module_result(path, content):
    return final({"files": [{"path": path, "content": content}]})


@pytest.fixture
def released(tmp_path):
    """The P6 test application, released as v1 (baseline-1), with a styled title in its UI module."""
    if not runner_python().is_file():
        pytest.skip("the runner environment is not installed")
    from tests.test_p6_deployment import make_workspace
    from tests.test_p6_deployment_completeness import release

    workspace = make_workspace(tmp_path, app=STYLED)
    release(workspace)
    return workspace


@pytest.fixture
def plain(tmp_path):
    """The same application approved without running anything (no runner needed)."""
    from tests.test_p6_deployment import make_workspace

    workspace = make_workspace(tmp_path, app=STYLED, run=False)
    BaselineStore(workspace).commit_baseline("approve the application v1")
    return workspace


def automatic(workspace, client, text="Change the title colour to royal blue", plan=UI_PLAN, category=None):
    record = m.create_request(workspace, text, mode="automatic", category=category)
    client.add(final(plan))
    return record


def factory(client):
    return lambda workspace: wire(workspace, client)


# ---------- the risk gate ----------

def analysed(workspace, client, plan, category=None, text="Change the title colour to royal blue"):
    record = m.create_request(workspace, text, mode="automatic", category=category)
    client.add(final(plan))
    return m.analyze(workspace, wire(workspace, client), record.id)


def test_a_ui_only_plan_is_low_risk_and_names_its_module(plain):
    record = analysed(plain, ScriptedClient(), UI_PLAN)
    result = auto.assess(plain, record)
    assert result.eligible and result.reasons == []
    assert result.modules == ["src/expense_app.py"] and result.layers == {"src/expense_app.py": "ui"}
    assert result.not_required == ["requirements", "design"]


@pytest.mark.parametrize("change, expected", [
    ({"affected": ["src/expense.py"], "tasks": [{"agent": "developer", "instruction": "x", "refs": ["src/expense.py"]}]},
     "outside the user interface"),
    ({"tasks": [{"agent": "requirements_analyst", "instruction": "x", "refs": ["REQ-001"]},
                {"agent": "developer", "instruction": "x", "refs": ["src/expense_app.py"]}]}, "changes the requirements"),
    ({"tasks": [{"agent": "designer", "instruction": "x", "refs": ["CLS-ExpenseApp"]},
                {"agent": "developer", "instruction": "x", "refs": ["src/expense_app.py"]}]}, "changes the design"),
    ({"origin": "bug", "tasks": [{"agent": "tester", "instruction": "reproduce", "refs": ["REQ-001"]},
                                 {"agent": "developer", "instruction": "x", "refs": ["src/expense_app.py"]}]},
     "bug fix"),
    ({"complexity": "high", "risks": ["changes how totals are rounded"]}, "high complexity"),
])
def test_risky_or_structural_plans_need_the_users_review(plain, change, expected):
    record = analysed(plain, ScriptedClient(), {**UI_PLAN, **change})
    result = auto.assess(plain, record)
    assert not result.eligible and any(expected in reason for reason in result.reasons), result.reasons


def test_a_risky_category_needs_the_users_review(plain):
    record = analysed(plain, ScriptedClient(), UI_PLAN, category="security")
    assert not auto.assess(plain, record).eligible


def test_a_review_needed_stops_before_any_change_and_keeps_the_proposal(plain):
    client = ScriptedClient()
    before = {p: file_sha256(plain.root / p) for p in plain.load_manifest().files}
    baseline = plain.load_manifest().baseline
    record = automatic(plain, client, plan={**UI_PLAN, "affected": ["src/expense.py"],
                                            "tasks": [{"agent": "developer", "instruction": "x",
                                                       "refs": ["src/expense.py"]}]})
    record = auto.start(plain, record.id, factory(client), background=False)
    assert record.automation["status"] == "needs_review" and record.status == "impact_review"
    assert auto.step_status(record.automation, "identify") == "attention"
    assert auto.step_status(record.automation, "update") == "waiting"
    assert {p: file_sha256(plain.root / p) for p in plain.load_manifest().files} == before
    assert plain.load_manifest().baseline == baseline
    assert not [h for h in record.history if h.action == "proposal_approved"]
    m.set_mode(plain, record.id, "manual", "review the proposal step by step")      # the way on: Manual mode
    assert m.get(plain, record.id).mode == "manual" and m.get(plain, record.id).status == "impact_review"


# ---------- the coordinator is told to plan the minimum ----------

def test_the_coordinator_is_told_to_plan_the_minimum_phases_and_about_automatic_mode(plain):
    client = ScriptedClient()
    analysed(plain, client, UI_PLAN)
    context = client.context_of(0)
    assert "Plan the minimum phases" in context and "AI Automatic mode" in context
    manual = m.create_request(plain, "Change the title colour", mode="manual")
    client.add(final(UI_PLAN))
    m.analyze(plain, wire(plain, client), manual.id)
    assert "Plan the minimum phases" in client.context_of(-1) and "AI Automatic mode" not in client.context_of(-1)


# ---------- the scope guard of a revision ----------

def test_a_values_only_revision_is_described_with_its_replacements():
    change = auto.describe_change("src/expense_app.py", STYLED, BLUE)
    assert change.literal_only and change.changed_lines == 1  # one replaced line counts once
    assert change.replacements == [("#10B981", "#4169E1", 1)]
    assert auto.revision_problem("src/expense_app.py", STYLED, BLUE) is None


def test_a_revision_that_removes_code_or_rewrites_the_module_is_refused():
    removed = STYLED.replace('\n\ndef main() -> None:\n    ExpenseApp().run()\n', "\n")
    assert "removed main" in auto.revision_problem("src/expense_app.py", STYLED, removed)
    big = "\n".join(f"VALUE_{i} = {i}" for i in range(200)) + "\n"
    rewritten = "\n".join(f"VALUE_{i} = {i + 1}" for i in range(200)) + "\n"
    assert "rewrote 200 lines of 201" in auto.revision_problem("src/values.py", big, rewritten)
    assert not auto.describe_change("src/expense_app.py", STYLED, STYLED.replace("st.write(", "print(")).literal_only


# ---------- the whole run through the real gates ----------

@needs_runner
def test_automatic_maintenance_implements_tests_and_releases_a_ui_change_end_to_end(released):
    client = ScriptedClient()
    before = {p: file_sha256(released.root / p) for p in ("src/expense.py", "tests/test_expense.py")}
    versions = {a: r.approved_version for a, r in released.load_manifest().artifacts.items()}
    record = automatic(released, client)
    client.add(module_result("src/expense_app.py", BLUE))                    # the Developer's revision
    record = auto.start(released, record.id, factory(client), background=False)

    state = record.automation
    assert state["status"] == "completed", state
    assert [s["status"] for s in state["steps"]] == ["completed"] * 6
    assert record.status == "closed" and record.release["deployment_version"] == 2
    assert len(client.calls) == 2                                            # Coordinator + Developer, nothing else
    manifest = released.load_manifest()
    assert all(manifest.state_of(a) == ArtifactState.APPROVED for a in manifest.artifacts)
    assert manifest.artifacts["requirements"].approved_version == versions["requirements"]   # not regenerated
    assert manifest.artifacts["design"].approved_version == versions["design"]
    assert manifest.artifacts["code"].approved_version == versions["code"] + 1
    assert "#4169E1" in (released.root / "src/expense_app.py").read_text()
    assert {p: file_sha256(released.root / p) for p in before} == before    # unrelated files untouched
    summary = state["summary"]
    assert summary["changes"][0]["replacements"] == [["#10B981", "#4169E1", 1]]
    assert "1 passed" in summary["tests"] and summary["release"]["deployment_version"] == 2
    assert summary["not_required"] == ["requirements", "design"]
    actors = {h.actor for h in record.history}
    assert "ai_automatic" in actors
    approvals = [e for e in ActivityLog(released.events_path).read() if e.action == "automatic_approval"]
    assert {e.artifact for e in approvals} == {"code", "tests", "deployment"}
    assert all(record.id in (e.refs or []) and "AI Automatic authorization" in (e.why or "") for e in approvals)
    from finagent.orchestrator import deployment as d
    v2, v1 = d.releases(released)
    assert (v2.version, v2.current, v1.version) == (2, True, 1)               # the previous release is recoverable
    with pytest.raises(auto.AutomaticError, match="already completed"):     # never run twice
        auto.start(released, record.id, factory(client), background=False)


@needs_runner
def test_failing_tests_stop_before_the_release_and_retry_resumes_without_new_ai_calls(released, monkeypatch):
    import finagent.orchestrator.test_run as test_run
    from finagent.orchestrator import deployment as d

    client = ScriptedClient()
    record = automatic(released, client)
    client.add(module_result("src/expense_app.py", BLUE))
    real = test_run.run_tests

    def failing(workspace, activity_log=None, **kwargs):
        run = real(workspace, activity_log, **kwargs)
        return run.model_copy(update={"status": "failed"})
    monkeypatch.setattr(test_run, "run_tests", failing)
    record = auto.start(released, record.id, factory(client), background=False)
    state = record.automation
    assert state["status"] == "failed" and state["failed_step"] == "test", state
    assert "did not pass" in state["error"] and "previous release stays in use" in state["error"]
    assert auto.step_status(state, "update") == "completed" and auto.step_status(state, "validate") == "waiting"
    assert [r.version for r in d.releases(released) if r.current] == []        # release v1 not replaced by v2
    assert max(r.version for r in d.releases(released)) == 1
    assert released.load_manifest().state_of("deployment") == ArtifactState.STALE

    monkeypatch.setattr(test_run, "run_tests", real)
    calls = len(client.calls)
    record = auto.start(released, record.id, factory(client), retry=True, background=False)
    assert record.automation["status"] == "completed" and record.status == "closed"
    assert len(client.calls) == calls                                         # resumed at the tests: no AI call
    assert record.automation["attempts"] == 2
    assert [h.action for h in record.history].count("automatic_retry") == 1


def test_a_revision_outside_the_request_is_corrected_once_then_fails_safely_and_can_be_discarded(plain):
    client = ScriptedClient()
    record = automatic(plain, client)
    broken = BLUE.replace('\n\ndef main() -> None:\n    ExpenseApp().run()\n', "\n")
    client.add(module_result("src/expense_app.py", broken), module_result("src/expense_app.py", broken))
    baseline = plain.load_manifest().baseline
    record = auto.start(plain, record.id, factory(client), background=False)
    state = record.automation
    assert state["status"] == "failed" and state["failed_step"] == "update"
    assert "removed main" in state["error"] and len(client.calls) == 3          # one correction round, then stop
    assert "Previous revision was refused" not in client.context_of(2)
    assert "was refused" in client.context_of(2)                                # the Developer got the reason
    assert plain.load_manifest().baseline == baseline                         # nothing approved
    assert (plain.root / "src/expense_app.py").read_text() == STYLED          # the approved file is unchanged
    note = auto.discard(plain, wire(plain, client), record.id)
    assert "previous version is back" in note
    manifest = plain.load_manifest()
    assert all(manifest.state_of(a) == ArtifactState.APPROVED for a in manifest.artifacts)
    assert m.get(plain, record.id).status == "cancelled"
    assert (plain.root / "src/expense_app.py").read_text() == STYLED


# ---------- one run at a time, refresh-safe ----------

def test_a_second_start_is_refused_while_a_run_holds_the_lock(plain):
    client = ScriptedClient()
    record = automatic(plain, client)
    with run_lock(plain.root, auto.LOCK):
        assert auto.is_running(plain)
        with pytest.raises(auto.AutomaticError, match="already running"):
            auto.start(plain, record.id, factory(client), background=False)
        assert auto.recover(plain) == []                                      # a live run is never "interrupted"
    assert m.get(plain, record.id).automation is None                         # nothing was started


def test_a_manual_request_cannot_run_automatically(plain):
    record = m.create_request(plain, "Change the title colour", mode="manual")
    with pytest.raises(auto.AutomaticError, match="Manual mode"):
        auto.start(plain, record.id, factory(ScriptedClient()), background=False)


def test_a_run_stopped_by_a_restart_is_marked_interrupted_and_sync_leaves_running_requests_alone(plain):
    record = m.create_request(plain, "Change the title colour", mode="automatic")
    state = auto._fresh_state()
    state["steps"][0]["status"] = "running"
    auto._write(plain, record.id, replace=state)
    assert m.automation_running(m.get(plain, record.id))
    assert auto.recover(plain) == [record.id]
    latest = m.get(plain, record.id)
    assert latest.automation["status"] == "interrupted" and latest.automation["failed_step"] == "analyse"
    assert auto.step_status(latest.automation, "analyse") == "failed"
    assert [h.action for h in latest.history][-1] == "automatic_interrupted"


def test_the_mode_is_recorded_and_can_be_switched_with_a_history_line(plain):
    record = m.create_request(plain, "Change the title colour", mode="automatic")
    assert record.mode == "automatic" and "AI Automatic" in record.history[0].note
    switched = m.set_mode(plain, record.id, "manual")
    assert switched.mode == "manual" and switched.history[-1].action == "mode_changed"
    with pytest.raises(m.MaintenanceError):
        m.set_mode(plain, record.id, "turbo")
