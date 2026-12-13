"""Tests for the orchestrator phase workflow. Real workspace, git and agent specs; fake model."""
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
from finagent.orchestrator.orchestrator import Orchestrator, OrchestratorError
from finagent.tools.registry import ToolRegistry

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

S = ArtifactState


def requirements_result(statement="The system shall record an expense in CHF."):
    return {"project": "Personal Expense Tracker", "requirements": [{
        "id": "REQ-001", "title": "Record an expense", "statement": statement,
        "acceptance": [{"given": "no expenses", "when": "15.49 CHF is added", "then": "one expense is listed"}]}]}


DESIGN_RESULT = {
    "model": {
        "project": "Personal Expense Tracker",
        "use_cases": [{"id": "UC-01", "name": "Record expense", "traces": ["REQ-001"]}],
        "classes": [{"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"]},
                    {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service",
                     "methods": [{"name": "add", "returns": "Expense", "traces": ["REQ-001"]}]}],
        "behavior": [{"id": "SEQ-UC-01", "kind": "sequence", "use_case": "UC-01",
                      "file": "design/behavior/seq_uc01.puml", "traces": ["REQ-001"]}],
    },
    "behavior_files": [{"path": "design/behavior/seq_uc01.puml",
                        "content": "@startuml\nparticipant \"ExpenseService\" as CLS_ExpenseService\n@enduml\n"}],
    "rationale": "A service records expenses.",
}

CODE_RESULT = {"files": [
    {"path": "src/expense.py", "content": "class Expense:\n    pass\n"},
    {"path": "src/expense_service.py", "content": "class ExpenseService:\n    def add(self):\n        ...\n"},
]}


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
        users = [m["content"] for m in self.calls[call_index]["messages"] if m["role"] == "user"]
        return users[0]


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


def approve_requirements(orchestrator, client):
    client.add(final(requirements_result()))
    orchestrator.run_phase("requirements", "Idea: expense tracker in CHF")
    return orchestrator.approve("requirements")


def test_requirements_phase_proposes_then_approval_creates_baseline_1(setup):
    orchestrator, workspace, client = setup
    client.add(final(requirements_result()))
    outcome = orchestrator.run_phase("requirements", "Idea: expense tracker in CHF")
    assert outcome.status == "in_review" and outcome.version == 1
    assert outcome.staged == ["requirements.json", "requirements.md"]
    assert workspace.load_requirements() is None  # nothing written before approval
    assert orchestrator.status()["requirements"] == "IN_REVIEW"

    approval = orchestrator.approve("requirements")
    assert approval.baseline == 1 and approval.made_stale == []
    assert sorted(approval.applied) == ["requirements.json", "requirements.md"]
    assert workspace.load_requirements().ids() == ["REQ-001"]
    assert approval.handoff.recipient == "designer"
    assert approval.handoff.refs == ["requirements", "REQ-001"]

    events = ActivityLog(workspace.events_path).read()
    assert [e.action for e in events if e.event == "decision"] == ["submit_for_review", "approve"]
    (handoff,) = [e for e in events if e.event == "handoff"]
    assert (handoff.agent, handoff.recipient, handoff.baseline) == ("requirements_analyst", "designer", 1)


def test_questions_pause_the_phase_and_answers_resume_it(setup):
    orchestrator, workspace, client = setup
    client.add({"action": "ask_user", "questions": ["Which currency?"]})
    paused = orchestrator.run_phase("requirements", "Idea: expense tracker")
    assert paused.status == "needs_input" and paused.questions == ["Which currency?"]
    assert orchestrator.status()["requirements"] == "DRAFT"

    client.add(final(requirements_result()))
    resumed = orchestrator.run_phase("requirements", "Idea: expense tracker", answers=["CHF only"])
    assert resumed.status == "in_review" and resumed.version == 1
    assert "## Developer answers\n- CHF only" in client.context_of(1)


def test_failed_run_marks_the_artifact_failed_and_can_be_retried(setup):
    orchestrator, workspace, client = setup
    client.add("not json", "still not json")
    failed = orchestrator.run_phase("requirements", "Idea")
    assert failed.status == "failed" and "No valid JSON" in failed.error
    assert workspace.load_manifest().artifacts["requirements"].state == S.FAILED

    client.add(final(requirements_result()))
    assert orchestrator.run_phase("requirements", "Idea").status == "in_review"


def test_gate_blocks_design_before_requirements_are_approved(setup):
    orchestrator, workspace, client = setup
    with pytest.raises(GateClosed, match="requirements"):
        orchestrator.run_phase("design")
    assert client.calls == [] and workspace.staged_files() == []


def test_design_reject_with_comment_then_approve(setup):
    orchestrator, workspace, client = setup
    approve_requirements(orchestrator, client)

    client.add(final(DESIGN_RESULT))
    proposal = orchestrator.run_phase("design")
    assert proposal.staged == ["design/model.json", "design/behavior/seq_uc01.puml", "design/rationale.md"]

    rejected = orchestrator.reject("design", comment="Add a Category class")
    assert rejected.status == "draft" and workspace.staged_files() == []

    client.add(final(DESIGN_RESULT))
    orchestrator.run_phase("design", comment="Add a Category class")
    assert "## Developer comment\nAdd a Category class" in client.context_of(-1)

    approval = orchestrator.approve("design")
    assert approval.baseline == 2
    assert approval.handoff.recipient == "developer"
    assert "CLS-ExpenseService" in approval.handoff.refs
    assert (workspace.root / "design" / "behavior" / "seq_uc01.puml").exists()
    assert "A service records expenses." in (workspace.root / "design" / "rationale.md").read_text()
    assert workspace.load_design().version == 1


def test_code_phase_stages_files_and_approval_records_hashes(setup):
    orchestrator, workspace, client = setup
    approve_requirements(orchestrator, client)
    client.add(final(DESIGN_RESULT))
    orchestrator.run_phase("design")
    orchestrator.approve("design")

    client.add(final(CODE_RESULT))
    outcome = orchestrator.run_phase("code")
    assert outcome.staged == ["src/expense.py", "src/expense_service.py"]
    approval = orchestrator.approve("code")
    assert approval.baseline == 3
    assert approval.handoff.recipient == "tester"
    # The manifest keeps every tracked file (requirements and design too), so check a subset
    assert {"src/expense.py", "src/expense_service.py"}.issubset(set(workspace.load_manifest().files))


def test_new_requirements_version_marks_the_design_stale(setup):
    orchestrator, workspace, client = setup
    approve_requirements(orchestrator, client)
    client.add(final(DESIGN_RESULT))
    orchestrator.run_phase("design")
    orchestrator.approve("design")

    client.add(final(requirements_result("The system shall record an expense in CHF or EUR.")))
    outcome = orchestrator.run_phase("requirements", "Add EUR", answers=["EUR is also needed"])
    assert outcome.version == 2
    approval = orchestrator.approve("requirements")
    assert approval.made_stale == ["design"]
    assert approval.baseline == 3
    assert workspace.load_requirements().version == 2
    assert orchestrator.status()["design"] == "STALE"


def test_approve_and_reject_need_a_proposal_in_review(setup):
    orchestrator, _, _ = setup
    with pytest.raises(OrchestratorError, match="not waiting for review"):
        orchestrator.approve("requirements")
    with pytest.raises(OrchestratorError, match="not waiting for review"):
        orchestrator.reject("requirements")


def test_unsupported_phase_is_a_clear_error(setup):
    orchestrator, _, _ = setup
    with pytest.raises(OrchestratorError, match="not supported yet"):
        orchestrator.run_phase("deployment")


def test_a_proposal_whose_staged_files_vanished_is_never_approved(setup):
    """Audit, December 2026 (interrupted run): requirements IN_REVIEW with an emptied staging/ were approved and
    reported as approved although requirements.json did not exist."""
    orchestrator, workspace, client = setup
    client.add(final(requirements_result()))
    orchestrator.run_phase("requirements", "Idea: expense tracker in CHF")
    for path in workspace.staging_dir.iterdir():
        path.unlink()
    manifest_before = workspace.manifest_path.read_text()
    with pytest.raises(OrchestratorError, match="has no requirements.json.*Nothing was approved; reject it"):
        orchestrator.approve("requirements")
    assert workspace.manifest_path.read_text() == manifest_before
    assert BaselineStore(workspace).history() == []
    orchestrator.reject("requirements", "the proposal was lost")          # the way back
    client.add(final(requirements_result()))
    orchestrator.run_phase("requirements", "Idea: expense tracker in CHF")
    assert orchestrator.approve("requirements").baseline == 1


def test_a_version_kept_unchanged_is_approved_from_the_files_in_place(setup):
    """Approval without staged files stays possible when the approved content is already in place (kept unchanged)."""
    orchestrator, workspace, client = setup
    approve_requirements(orchestrator, client)
    client.add(final(DESIGN_RESULT))
    orchestrator.run_phase("design")
    orchestrator.approve("design")
    client.add(final(CODE_RESULT))
    orchestrator.run_phase("code")
    orchestrator.approve("code")
    assert orchestrator.missing_content("code") is None and orchestrator.missing_content("tests") == "tests/"
