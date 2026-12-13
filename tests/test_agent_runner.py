"""Tests for the agent loop with a scripted fake model. No network calls."""
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, Field

from finagent.agents.runner import AgentRunner, AgentSpec
from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.tools.registry import Tool, ToolRegistry

MODEL = "deepseek/deepseek-v4.1-flash-1017"


class AddDaysArgs(BaseModel):
    start: date
    days: int = Field(ge=0, le=3650)


class DueDate(BaseModel):
    due_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


CALLS = []


def add_days(args: AddDaysArgs) -> dict:
    CALLS.append(args)
    return {"due_date": (args.start + timedelta(days=args.days)).isoformat()}


TOOL_STEP = {"action": "tool", "tool": "add_days", "args": {"start": "2026-01-15", "days": 30},
             "why": "never compute dates by hand"}
FINAL_STEP = {"action": "final", "result": {"due_date": "2026-02-14"}, "summary": "Net 30 due date"}

SPEC = AgentSpec(
    name="requirements_analyst",
    system_prompt="You are the Requirements Analyst. Use add_days for dates.",
    tools=("add_days",),
    result_schema=DueDate,
    max_steps=8,
)


class ScriptedClient:
    def __init__(self, replies):
        self._replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(message=SimpleNamespace(content=self._replies.pop(0)), finish_reason="stop")
        usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120,
                                completion_tokens_details=SimpleNamespace(reasoning_tokens=5), cost=0.00001)
        return SimpleNamespace(choices=[choice], model=MODEL, usage=usage)


@pytest.fixture(autouse=True)
def clear_calls():
    CALLS.clear()


def make_runner(tmp_path, replies):
    log_path = tmp_path / "events.jsonl"
    client = ScriptedClient(replies)
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=tmp_path / "cache", event_log=EventLog(log_path))
    registry = ToolRegistry()
    registry.register(Tool("add_days", "add days to a date", AddDaysArgs, add_days))
    activity = ActivityLog(log_path, now=lambda: datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc))
    return AgentRunner(gateway, registry, activity), client, log_path


def test_dummy_agent_calls_a_tool_and_every_step_is_logged(tmp_path):
    runner, client, log_path = make_runner(tmp_path, [TOOL_STEP, FINAL_STEP])
    run = runner.run(SPEC, "Compute the due date for an invoice issued 2026-01-15 with Net 30.")
    assert run.status == "final"
    assert run.result == {"due_date": "2026-02-14"}
    assert [step.action.action for step in run.steps] == ["tool", "final"]
    assert run.steps[0].tool_ok is True and "2026-02-14" in run.steps[0].observation
    second_request = client.calls[1]["messages"]
    assert second_request[-1]["content"].startswith("Observation from add_days:")

    activity = ActivityLog(log_path).read(run_id=run.run_id)
    assert [(e.event, e.step) for e in activity] == [("agent_step", 1), ("agent_step", 2), ("agent_run", 2)]
    assert activity[0].tool == "add_days" and activity[0].why == "never compute dates by hand"
    assert activity[-1].status == "final"
    assert len(EventLog(log_path).read()) == 2  # the two LLM calls share the same file


def test_ask_user_pauses_the_run(tmp_path):
    runner, _, _ = make_runner(tmp_path, [{"action": "ask_user", "questions": ["Which currencies?"]}])
    run = runner.run(SPEC, "Track what customers owe us.")
    assert run.status == "ask_user"
    assert run.questions == ["Which currencies?"]
    assert len(run.steps) == 1


def test_tools_outside_the_agents_list_are_refused(tmp_path):
    forbidden = {"action": "tool", "tool": "delete_files", "args": {}}
    runner, _, _ = make_runner(tmp_path, [forbidden, FINAL_STEP])
    run = runner.run(SPEC, "Compute the due date.")
    assert run.status == "final"
    assert run.steps[0].tool_ok is False
    assert "not available to requirements_analyst" in run.steps[0].observation
    assert CALLS == []


def test_agent_corrects_invalid_tool_arguments(tmp_path):
    bad_args = {"action": "tool", "tool": "add_days", "args": {"start": "2026-01-15", "days": -30}}
    runner, _, _ = make_runner(tmp_path, [bad_args, TOOL_STEP, FINAL_STEP])
    run = runner.run(SPEC, "Compute the due date.")
    assert run.status == "final"
    assert run.steps[0].observation.startswith("ERROR: invalid arguments: days")
    assert len(CALLS) == 1


def test_invalid_final_result_gets_feedback_and_a_retry(tmp_path):
    wrong_final = {"action": "final", "result": {"due_date": "14 February 2026"}}
    runner, client, _ = make_runner(tmp_path, [wrong_final, FINAL_STEP])
    run = runner.run(SPEC, "Compute the due date.")
    assert run.status == "final" and run.result == {"due_date": "2026-02-14"}
    assert "final result is not valid" in client.calls[1]["messages"][-1]["content"]


def test_step_limit_ends_the_run_as_failed(tmp_path):
    spec = AgentSpec(name="requirements_analyst", system_prompt="x", tools=("add_days",), max_steps=3)
    runner, client, _ = make_runner(tmp_path, [TOOL_STEP] * 3)
    run = runner.run(spec, "Loop forever.")
    assert run.status == "failed"
    assert run.error == "no final answer after 3 steps"
    assert len(client.calls) == 3


def test_two_invalid_replies_end_the_run_as_failed(tmp_path):
    runner, _, _ = make_runner(tmp_path, ["not json", "still not json"])
    run = runner.run(SPEC, "Compute the due date.")
    assert run.status == "failed"
    assert run.error.startswith("step 1: No valid JSON")
    assert run.usage.total_tokens == 240  # the failed attempts still count


def test_context_is_added_to_the_first_message(tmp_path):
    runner, client, _ = make_runner(tmp_path, [FINAL_STEP])
    runner.run(SPEC, "Compute the due date.", context="REQ-009: Net 30 terms")
    first_user = [m for m in client.calls[0]["messages"] if m["role"] == "user"][0]["content"]
    assert first_user.endswith("Context:\nREQ-009: Net 30 terms")


def test_usage_is_summed_over_all_steps(tmp_path):
    runner, _, _ = make_runner(tmp_path, [TOOL_STEP, FINAL_STEP])
    run = runner.run(SPEC, "Compute the due date.")
    assert run.usage.total_tokens == 240
    assert run.usage.cost_usd == pytest.approx(0.00002)


def test_the_agent_is_told_when_its_steps_run_out():
    """Trial #2: the model cannot see the step limit; near it, every observation says how many replies remain."""
    from finagent.agents.runner import step_budget_note
    assert step_budget_note(1, 8) == ""
    assert "3 replies left" in step_budget_note(5, 8)
    assert "last one allowed" in step_budget_note(7, 8) and "'final'" in step_budget_note(7, 8)


def test_observations_near_the_limit_carry_the_step_reminder(tmp_path):
    spec = AgentSpec(name="requirements_analyst", system_prompt="x", tools=("add_days",), result_schema=DueDate,
                     max_steps=3)
    runner, client, _ = make_runner(tmp_path, [TOOL_STEP, TOOL_STEP, FINAL_STEP])
    run = runner.run(spec, "Compute the due date.")
    assert run.status == "final"
    assert "2 replies left" in client.calls[1]["messages"][-1]["content"]
    assert "last one allowed" in client.calls[2]["messages"][-1]["content"]
