"""Tests for the tool registry. No network calls."""
from datetime import date, timedelta

import pytest
from pydantic import BaseModel, Field

from finagent.tools.registry import MAX_OBSERVATION_CHARS, Tool, ToolError, ToolRegistry, ToolResult


class AddDaysArgs(BaseModel):
    start: date
    days: int = Field(ge=0, le=3650)


def add_days(args: AddDaysArgs) -> dict:
    return {"due_date": (args.start + timedelta(days=args.days)).isoformat()}


ADD_DAYS = Tool("add_days", "add a number of days to a date", AddDaysArgs, add_days)


@pytest.fixture
def registry():
    registry = ToolRegistry()
    registry.register(ADD_DAYS)
    return registry


def test_register_get_and_describe(registry):
    assert registry.get("add_days") is ADD_DAYS
    assert registry.names() == ["add_days"]
    assert registry.describe() == {"add_days": "add a number of days to a date"}


def test_bad_names_and_duplicates_are_refused(registry):
    with pytest.raises(ToolError, match="already registered"):
        registry.register(ADD_DAYS)
    with pytest.raises(ToolError, match="snake_case"):
        registry.register(Tool("AddDays", "x", AddDaysArgs, add_days))
    with pytest.raises(ToolError, match="unknown tool"):
        registry.get("ghost")


def test_valid_call_returns_the_output(registry):
    result = registry.run("add_days", {"start": "2026-01-15", "days": 30})
    assert result.ok and result.output == {"due_date": "2026-02-14"}
    assert result.observation() == '{"due_date": "2026-02-14"}'


def test_invalid_arguments_become_an_error_result(registry):
    result = registry.run("add_days", {"start": "2026-01-15", "days": -5})
    assert not result.ok
    assert result.observation().startswith("ERROR: invalid arguments: days")


def test_unknown_tool_becomes_an_error_result(registry):
    result = registry.run("delete_everything", {})
    assert not result.ok and "unknown tool" in result.error


def test_a_crashing_tool_does_not_crash_the_caller():
    registry = ToolRegistry()
    registry.register(Tool("broken", "always fails", AddDaysArgs, lambda args: 1 / 0))
    result = registry.run("broken", {"start": "2026-01-15", "days": 1})
    assert not result.ok and result.error.startswith("ZeroDivisionError")


def test_long_output_is_truncated_in_the_observation():
    text = ToolResult(tool="t", ok=True, output="x" * (MAX_OBSERVATION_CHARS + 5000)).observation()
    assert text.endswith("... (truncated)")
    assert len(text) < MAX_OBSERVATION_CHARS + 50
    

def test_a_tool_can_have_one_version_per_agent(registry):
    later = Tool("add_days", "agent version", AddDaysArgs, lambda args: {"agent": "designer"})
    registry.register(later, agents=["designer"])
    assert registry.run("add_days", {"start": "2026-01-15", "days": 1}, agent="designer").output == {"agent": "designer"}
    shared = registry.run("add_days", {"start": "2026-01-15", "days": 1}, agent="tester")
    assert shared.output == {"due_date": "2026-01-16"}                 # no own version: the shared tool
    assert registry.get("add_days", agent="designer") is later and registry.names() == ["add_days"]
    with pytest.raises(ToolError, match="already registered"):
        registry.register(later, agents=["designer"])


def test_an_agent_only_tool_is_unknown_to_other_agents():
    registry = ToolRegistry()
    registry.register(ADD_DAYS, agents=["tester"])
    assert registry.run("add_days", {"start": "2026-01-15", "days": 1}, agent="tester").ok
    assert registry.run("add_days", {}, agent="designer").error == "unknown tool 'add_days' for designer"
    assert registry.run("add_days", {}).error == "unknown tool 'add_days'"
    assert registry.describe() == {"add_days": "add a number of days to a date"}
