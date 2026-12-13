"""Tests for the model spike engine using scripted fake clients. No network calls."""
from types import SimpleNamespace

import pytest

from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.llm.spike import (
    CaseOutcome,
    SpikeBudget,
    SpikeCase,
    compute_metrics,
    recommend_max_tokens,
    run_case,
    run_spike,
)

MODEL = "deepseek/deepseek-v4.1-flash-1017"
FAKE_KEY = "test-key-123-not-real"

DUE_DATE_CASE = SpikeCase(
    id="due_date",
    purpose="Uses date_calc instead of guessing a due date",
    system="You are the Requirements Analyst. Tools: date_calc, decimal_calc.",
    user="Invoice issued 2026-01-15 with Net 30 terms. What is the due date?",
    expected_action="tool",
    allowed_tools=["date_calc", "decimal_calc"],
    expected_tool="date_calc",
)

TOOL_REPLY = '{"action": "tool", "tool": "date_calc", "args": {"start": "2026-01-15", "days": 30}}'
FINAL_REPLY = '{"action": "final", "result": {"due_date": "2026-02-14"}}'


def make_response(text, completion_tokens=40):
    choice = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")
    usage = SimpleNamespace(prompt_tokens=300, completion_tokens=completion_tokens,
                            total_tokens=300 + completion_tokens,
                            completion_tokens_details=SimpleNamespace(reasoning_tokens=25),
                            cost=0.00001)
    return SimpleNamespace(choices=[choice], model=MODEL, usage=usage)


class ScriptedClient:
    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return make_response(self._replies.pop(0))


class FakeAPIError(Exception):
    def __init__(self, status_code):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


class FailingClient:
    def __init__(self):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        raise FakeAPIError(401)


def gateway_with(client, tmp_path, mode="live"):
    config = LLMConfig(api_key=FAKE_KEY, mode=mode)
    return LLMGateway(config=config, client=client, cache_dir=tmp_path / "cache")


# ---------- run_case ----------

def test_correct_tool_choice_is_fully_measured(tmp_path):
    outcome = run_case(gateway_with(ScriptedClient([TOOL_REPLY]), tmp_path), DUE_DATE_CASE)
    assert outcome.json_valid_first and outcome.schema_valid_first and outcome.schema_valid_final
    assert outcome.action_correct
    assert (outcome.actual_action, outcome.actual_tool) == ("tool", "date_calc")
    assert outcome.attempts == 1 and not outcome.repaired
    assert outcome.total_tokens == 340 and outcome.reasoning_tokens == 25
    assert outcome.billed_cost_usd == pytest.approx(0.00001)
    assert outcome.error is None


def test_valid_json_with_the_wrong_decision(tmp_path):
    outcome = run_case(gateway_with(ScriptedClient([FINAL_REPLY]), tmp_path), DUE_DATE_CASE)
    assert outcome.schema_valid_final is True
    assert outcome.action_correct is False  # guessed the date instead of using date_calc


def test_disallowed_tool_counts_as_wrong(tmp_path):
    reply = '{"action": "tool", "tool": "delete_files", "args": {}}'
    outcome = run_case(gateway_with(ScriptedClient([reply]), tmp_path), DUE_DATE_CASE)
    assert outcome.schema_valid_final is True
    assert outcome.action_correct is False


def test_repaired_reply_is_counted_separately(tmp_path):
    client = ScriptedClient(['{"action": "tool"}', TOOL_REPLY])  # first reply misses "tool"
    outcome = run_case(gateway_with(client, tmp_path), DUE_DATE_CASE)
    assert outcome.json_valid_first is True
    assert outcome.schema_valid_first is False
    assert outcome.schema_valid_final is True and outcome.repaired is True
    assert outcome.attempts == 2
    assert outcome.billed_cost_usd == pytest.approx(0.00002)


def test_two_bad_replies_are_recorded_as_an_error(tmp_path):
    outcome = run_case(gateway_with(ScriptedClient(["no json", "still none"]), tmp_path), DUE_DATE_CASE)
    assert outcome.json_valid_first is False
    assert outcome.schema_valid_final is False and outcome.action_correct is False
    assert outcome.attempts == 2
    assert "No valid JSON" in outcome.error


def test_provider_error_is_recorded_not_raised(tmp_path):
    outcome = run_case(gateway_with(FailingClient(), tmp_path), DUE_DATE_CASE)
    assert outcome.attempts == 0
    assert "OPENROUTER_API_KEY" in outcome.error


def test_each_run_is_a_separate_cache_entry(tmp_path):
    gateway = gateway_with(ScriptedClient([TOOL_REPLY, TOOL_REPLY]), tmp_path, mode="record")
    run_case(gateway, DUE_DATE_CASE, run=1)
    run_case(gateway, DUE_DATE_CASE, run=2)
    assert gateway.cache.count() == 2


# ---------- run_spike budget ----------

def test_spike_stops_before_the_call_limit(tmp_path):
    cases = [DUE_DATE_CASE.model_copy(update={"id": f"case_{i}"}) for i in range(3)]
    gateway = gateway_with(ScriptedClient([TOOL_REPLY] * 6), tmp_path)
    report = run_spike(gateway, cases, runs=2, budget=SpikeBudget(max_calls=5, max_cost_usd=1.0))
    assert len(report.outcomes) == 4  # 4 calls used; a 5th case could need 2 more
    assert "call limit" in report.stopped_early
    assert report.planned_cases == 6


def test_spike_stops_at_the_cost_limit(tmp_path):
    cases = [DUE_DATE_CASE.model_copy(update={"id": f"case_{i}"}) for i in range(5)]
    gateway = gateway_with(ScriptedClient([TOOL_REPLY] * 5), tmp_path)
    report = run_spike(gateway, cases, runs=1, budget=SpikeBudget(max_calls=100, max_cost_usd=0.00002))
    assert len(report.outcomes) == 2
    assert "cost limit" in report.stopped_early


# ---------- metrics ----------

def test_metrics_rates_and_latency_percentile():
    outcomes = [
        CaseOutcome(case_id="a", run=1, json_valid_first=True, schema_valid_first=True,
                    schema_valid_final=True, action_correct=True, attempts=1,
                    total_tokens=300, reasoning_tokens=20, max_call_completion_tokens=100,
                    billed_cost_usd=0.00001, latency_seconds=float(i))
        for i in range(1, 20)
    ]
    outcomes.append(CaseOutcome(case_id="b", run=1, attempts=2, repaired=False,
                                error="No valid JSON", latency_seconds=20.0,
                                max_call_completion_tokens=700))
    metrics = compute_metrics(outcomes)
    assert metrics.cases_run == 20 and metrics.calls_made == 21
    assert metrics.schema_valid_first_rate == pytest.approx(0.95)
    assert metrics.error_rate == pytest.approx(0.05)
    assert metrics.p95_latency_seconds == 19.0
    assert metrics.max_call_completion_tokens == 700
    assert metrics.recommended_max_tokens == 1536


def test_recommended_max_tokens_has_a_floor_and_rounds_up():
    assert recommend_max_tokens(100) == 1024
    assert recommend_max_tokens(900) == 2048
    assert compute_metrics([]).cases_run == 0
    