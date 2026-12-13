"""P7 maintenance replays from a recording (Blueprint: "every model call is replayable"; NFR-06).

A request recorded on one copy of a workspace must replay on another copy made from the same starting point: the
prompts may not contain anything that differs between copies, such as the random request ID. Real workspace and
git; the model is scripted while recording and absent while replaying."""
import shutil

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator import maintenance as m
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.agent_tools import register_agent_tools
from finagent.orchestrator.orchestrator import Orchestrator
from finagent.tools.registry import ToolRegistry
from tests.test_change_requests import ScriptedClient, final
from tests.test_p7_maintenance import BUDGET_PLAN, build_workspace, tool_call

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
REQUEST = "Add a monthly spending budget with a warning"


def orchestrator_for(workspace, mode, client=None):
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real", mode=mode), client=client,
                         cache_dir=workspace.cache_dir, event_log=EventLog(workspace.events_path))
    activity = ActivityLog(workspace.events_path)
    tools = register_agent_tools(ToolRegistry(), workspace, activity)
    return Orchestrator(workspace, AgentRunner(gateway, tools, activity), baselines=BaselineStore(workspace),
                        activity_log=activity)


def test_a_recorded_maintenance_analysis_replays_on_a_copy_of_the_workspace(tmp_path):
    build_workspace(tmp_path / "start")
    recorded, replayed = (Workspace.open(shutil.copytree(tmp_path / "start", tmp_path / name))
                          for name in ("recorded", "replayed"))
    client = ScriptedClient()
    client.add(tool_call("impact_query", {"refs": ["REQ-002", "CLS-ExpenseService"]}), final(BUDGET_PLAN))
    first = m.create_request(recorded, REQUEST)
    m.analyze(recorded, orchestrator_for(recorded, "record", client), first.id)
    shutil.copytree(recorded.cache_dir, replayed.cache_dir, dirs_exist_ok=True)

    second = m.create_request(replayed, REQUEST)
    assert second.id != first.id                                   # every copy gets its own random request ID
    record = m.analyze(replayed, orchestrator_for(replayed, "replay"), second.id)   # no client: cache only

    assert record.status == "impact_review", record.history[-1].note
    assert record.plan.summary == BUDGET_PLAN["summary"]
    assert m.brief(replayed, record, "design") == m.brief(recorded, m.get(recorded, first.id), "design")


def test_prompts_name_a_request_by_its_position_not_its_random_id(tmp_path):
    workspace = build_workspace(tmp_path / "ws")
    first, second = m.create_request(workspace, REQUEST), m.create_request(workspace, "Rename a category")
    assert (m.prompt_label(workspace, first), m.prompt_label(workspace, second)) == ("#1", "#2")
    assert first.id not in m.brief(workspace, first, "design") and "#1" in m.brief(workspace, first, "design")

