"""Tests for chat handling and the P7 change-request cycle. Real workspace and git; fake model."""
import json
import shutil
from types import SimpleNamespace

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.manifest import ArtifactState, GateClosed
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.changes import ChangeLog
from finagent.orchestrator.orchestrator import Orchestrator, OrchestratorError
from finagent.tools.registry import ToolRegistry

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def requirements_result(statement="The system shall record an expense in CHF."):
    return {"project": "Personal Expense Tracker", "requirements": [{
        "id": "REQ-001", "title": "Record an expense", "statement": statement,
        "acceptance": [{"given": "no expenses", "when": "15.49 CHF is added", "then": "one expense is listed"}]}]}


DESIGN_RESULT = {
    "model": {
        "project": "Personal Expense Tracker",
        "use_cases": [{"id": "UC-01", "name": "Record expense", "traces": ["REQ-001"]}],
        "classes": [{"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"]}],
        "behavior": [{"id": "SEQ-UC-01", "kind": "sequence", "use_case": "UC-01",
                      "file": "design/behavior/seq_uc01.puml", "traces": ["REQ-001"]}],
    },
    "behavior_files": [{"path": "design/behavior/seq_uc01.puml",
                        "content": "@startuml\nparticipant \"Expense\" as CLS_Expense\n@enduml\n"}],
    "rationale": "One class records expenses.",
}

PLAN = {
    "origin": "requirement",
    "summary": "Accept EUR as well as CHF",
    "affected": ["REQ-001", "CLS-Expense"],
    "tasks": [
        {"agent": "requirements_analyst", "instruction": "Extend REQ-001 to EUR", "refs": ["REQ-001"]},
        {"agent": "designer", "instruction": "Update Expense for EUR", "refs": ["CLS-Expense"]},
    ],
    "risks": ["existing CHF expenses must stay unchanged"],
}


def final(result):
    return {"action": "final", "result": result, "summary": "done"}


class ScriptedClient:
    def __init__(self):
        self.replies = []
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def add(self, *replies):
        self.replies += [r if isinstance(r, str) else json.dumps(r) for r in replies]

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(message=SimpleNamespace(content=self.replies.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="m", usage=None)

    def context_of(self, call_index):
        return [m["content"] for m in self.calls[call_index]["messages"] if m["role"] == "user"][0]


@pytest.fixture
def setup(tmp_path):
    workspace = Workspace.create(tmp_path / "s1", "Personal Expense Tracker")
    client = ScriptedClient()
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir, event_log=EventLog(workspace.events_path))
    activity = ActivityLog(workspace.events_path)
    orchestrator = Orchestrator(workspace, AgentRunner(gateway, ToolRegistry(), activity),
                                baselines=BaselineStore(workspace), activity_log=activity)
    return orchestrator, workspace, client


def approve_requirements_and_design(orchestrator, client):
    client.add(final(requirements_result()))
    orchestrator.run_phase("requirements", "Idea: expense tracker in CHF")
    orchestrator.approve("requirements")
    client.add(final(DESIGN_RESULT))
    orchestrator.run_phase("design")
    orchestrator.approve("design")


# ---------- change requests ----------

def test_plan_change_stores_a_validated_plan(setup):
    orchestrator, workspace, client = setup
    approve_requirements_and_design(orchestrator, client)
    client.add(final(PLAN))
    outcome = orchestrator.plan_change("Accept EUR as well as CHF")
    assert outcome.status == "planned"
    assert [t.agent for t in outcome.plan.tasks] == ["requirements_analyst", "designer"]
    assert "## Change request\nAccept EUR as well as CHF" in client.context_of(-1)
    (record,) = ChangeLog(workspace.changes_path).all()
    assert (record.id, record.status) == (outcome.change_id, "planned")


def test_an_approved_plan_runs_task_by_task_through_the_gates(setup):
    orchestrator, _, client = setup
    approve_requirements_and_design(orchestrator, client)
    client.add(final(PLAN))
    change_id = orchestrator.plan_change("Accept EUR as well as CHF").change_id
    orchestrator.approve_change(change_id)

    client.add(final(requirements_result("The system shall record an expense in CHF or EUR.")))
    first = orchestrator.run_next_change_task(change_id)
    assert (first.artifact, first.status, first.version) == ("requirements", "in_review", 2)
    assert orchestrator.changes.get(change_id).next_task == 1

    with pytest.raises(GateClosed):  # the design task waits for the new requirements
        orchestrator.run_next_change_task(change_id)
    assert orchestrator.approve("requirements").made_stale == ["design"]

    client.add(final(DESIGN_RESULT))
    second = orchestrator.run_next_change_task(change_id)
    assert (second.artifact, second.status) == ("design", "in_review")
    assert client.context_of(-1).startswith("Update Expense for EUR")
    assert "## Developer comment\nAccept EUR as well as CHF" in client.context_of(-1)
    assert orchestrator.changes.get(change_id).status == "done"


def test_a_rejected_plan_cannot_run(setup):
    orchestrator, _, client = setup
    approve_requirements_and_design(orchestrator, client)
    client.add(final(PLAN))
    change_id = orchestrator.plan_change("Accept EUR").change_id
    assert orchestrator.reject_change(change_id, "not now").status == "rejected"
    with pytest.raises(OrchestratorError, match="only approved plans can run"):
        orchestrator.run_next_change_task(change_id)


def test_a_plan_must_be_approved_before_it_runs(setup):
    orchestrator, _, client = setup
    approve_requirements_and_design(orchestrator, client)
    client.add(final(PLAN))
    change_id = orchestrator.plan_change("Accept EUR").change_id
    with pytest.raises(OrchestratorError, match="planned; only approved plans can run"):
        orchestrator.run_next_change_task(change_id)
    with pytest.raises(OrchestratorError, match="unknown change"):
        orchestrator.approve_change("000000000000")


def test_coordinator_questions_are_recorded(setup):
    orchestrator, workspace, client = setup
    client.add({"action": "ask_user", "questions": ["Only new expenses, or also old ones?"]})
    outcome = orchestrator.plan_change("Accept EUR")
    assert outcome.status == "needs_input"
    assert ChangeLog(workspace.changes_path).get(outcome.change_id).status == "needs_input"


# ---------- chat handling ----------

def test_a_change_message_is_routed_to_the_coordinator(setup):
    orchestrator, workspace, client = setup
    approve_requirements_and_design(orchestrator, client)
    client.add(final(PLAN))
    outcome = orchestrator.handle_message("From now on expenses can be in EUR too")
    assert outcome.route.intent == "change_request"
    assert outcome.change.status == "planned"
    routes = [e for e in ActivityLog(workspace.events_path).read() if e.agent == "router"]
    assert routes[-1].action == "route:change_request" and routes[-1].recipient == "change_coordinator"


def test_an_answer_resumes_the_waiting_phase(setup):
    orchestrator, _, client = setup
    client.add({"action": "ask_user", "questions": ["Which currency?"]})
    orchestrator.run_phase("requirements", "Idea: expense tracker")
    client.add(final(requirements_result()))
    outcome = orchestrator.handle_message("CHF only", current_phase="requirements", awaiting_answers=True)
    assert outcome.route.intent == "answer_questions"
    assert outcome.phase.status == "in_review"
    assert "## Developer answers\n- CHF only" in client.context_of(-1)


def test_a_design_comment_refines_the_design(setup):
    orchestrator, _, client = setup
    client.add(final(requirements_result()))
    orchestrator.run_phase("requirements", "Idea")
    orchestrator.approve("requirements")
    client.add(final(DESIGN_RESULT))
    outcome = orchestrator.handle_message("Rename the Expense class to Purchase", current_phase="design")
    assert outcome.route.intent == "refine_design"
    assert outcome.phase.status == "in_review"
    assert "## Developer comment\nRename the Expense class to Purchase" in client.context_of(-1)


def test_explain_requests_are_answered_from_the_design_without_calling_the_model(setup):
    orchestrator, workspace, client = setup
    client.add(final(requirements_result()))
    orchestrator.run_phase("requirements", "Idea")
    orchestrator.approve("requirements")
    client.add(final(DESIGN_RESULT))
    orchestrator.run_phase("design")
    orchestrator.approve("design")
    calls = len(client.calls)
    outcome = orchestrator.handle_message("Why is Expense a separate class?", current_phase="design")
    assert outcome.route.intent == "explain_design"
    assert "later work package" not in outcome.note
    assert "Expense (CLS-Expense" in outcome.note and "Requirements served" in outcome.note
    assert len(client.calls) == calls                                   # no model call
    assert workspace.load_manifest().state_of("design") == ArtifactState.APPROVED   # nothing staged or changed
    