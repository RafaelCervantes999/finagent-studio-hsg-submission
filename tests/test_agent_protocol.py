"""Tests for the agent action protocol."""
import pytest
from pydantic import ValidationError

from finagent.agents.protocol import AgentAction


def test_the_three_blueprint_actions_are_valid():
    tool = AgentAction.model_validate({"action": "tool", "tool": "validate_design", "args": {"version": 3}})
    ask = AgentAction.model_validate({"action": "ask_user", "questions": ["Which base currency?"]})
    final = AgentAction.model_validate({"action": "final", "result": {"requirements": []}, "summary": "Done"})
    assert (tool.tool, ask.questions[0], final.summary) == ("validate_design", "Which base currency?", "Done")


def test_tool_action_needs_a_tool_name():
    with pytest.raises(ValidationError, match="requires the field 'tool'"):
        AgentAction.model_validate({"action": "tool", "args": {}})


def test_ask_user_needs_at_least_one_question():
    with pytest.raises(ValidationError, match="at least one question"):
        AgentAction.model_validate({"action": "ask_user", "questions": []})


def test_final_needs_a_result_and_unknown_actions_are_rejected():
    with pytest.raises(ValidationError, match="requires the field 'result'"):
        AgentAction.model_validate({"action": "final", "summary": "Done"})
    with pytest.raises(ValidationError):
        AgentAction.model_validate({"action": "dance"})
        