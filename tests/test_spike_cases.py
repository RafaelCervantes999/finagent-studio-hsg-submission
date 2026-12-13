"""Tests for the spike scenarios and the result-value check. No network calls."""
import json
from types import SimpleNamespace

from finagent.agents.protocol import AgentAction
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.llm.spike import SpikeBudget, compute_metrics, decision_is_correct, run_spike
from finagent.llm.spike_cases import SPIKE_CASES, cases_by_id

MODEL = "deepseek/deepseek-v4.1-flash-1017"


def ideal_reply(case):
    """The answer a perfect agent would give for this case."""
    if case.expected_action == "tool":
        return {"action": "tool", "tool": case.expected_tool, "args": {}, "why": "rule"}
    if case.expected_action == "ask_user":
        return {"action": "ask_user", "questions": ["Which currencies do your customers use?"]}
    result = {key: case.expected_result_values.get(key, ["placeholder"]) for key in case.required_result_keys}
    return {"action": "final", "result": result, "summary": "done"}


class ScriptedClient:
    def __init__(self, replies):
        self._replies = list(replies)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        choice = SimpleNamespace(message=SimpleNamespace(content=self._replies.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model=MODEL, usage=None)


def test_there_are_eight_cases_with_unique_ids():
    assert len(SPIKE_CASES) == 8
    assert len(cases_by_id()) == 8


def test_all_five_agents_are_covered():
    prefixes = {case.id.split("_")[0] for case in SPIKE_CASES}
    assert prefixes == {"ra", "designer", "developer", "tester", "coordinator"}


def test_all_three_actions_are_expected_somewhere():
    assert {case.expected_action for case in SPIKE_CASES} == {"tool", "ask_user", "final"}


def test_tool_cases_are_consistent_with_their_prompts():
    for case in SPIKE_CASES:
        if case.expected_action == "tool":
            assert case.expected_tool in case.allowed_tools, case.id
            assert f"- {case.expected_tool}:" in case.system, case.id


def test_every_prompt_explains_the_protocol():
    for case in SPIKE_CASES:
        assert "exactly one action" in case.system, case.id
        assert "'tool'" in case.system and "'ask_user'" in case.system and "'final'" in case.system


def test_a_perfect_agent_scores_100_percent(tmp_path):
    replies = [json.dumps(ideal_reply(case)) for case in SPIKE_CASES]
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"),
                         client=ScriptedClient(replies), cache_dir=tmp_path / "cache")
    report = run_spike(gateway, SPIKE_CASES, runs=1, budget=SpikeBudget())
    metrics = compute_metrics(report.outcomes)
    assert metrics.cases_run == 8
    assert metrics.schema_valid_first_rate == 1.0
    assert metrics.action_correct_rate == 1.0


def test_route_value_is_checked_ignoring_case_and_spaces():
    case = cases_by_id()["tester_route_code_bug"]
    wrong = AgentAction(action="final", result={"route": "rewrite_test", "diagnosis": "x"})
    right = AgentAction(action="final", result={"route": "  Developer ", "diagnosis": "x"})
    assert decision_is_correct(case, wrong) is False
    assert decision_is_correct(case, right) is True
    