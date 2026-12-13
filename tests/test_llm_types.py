"""Tests for finagent.llm.types. No network calls are made."""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from finagent.llm.types import ChatMessage, LLMResult, Usage

# Shaped like the usage object from our real WP0 test call
REAL_CALL_USAGE = SimpleNamespace(
    prompt_tokens=37,
    completion_tokens=13,
    total_tokens=50,
    completion_tokens_details=SimpleNamespace(reasoning_tokens=13),
    cost=6.014e-06,
)


def test_usage_from_sdk_object_matches_real_call():
    usage = Usage.from_api(REAL_CALL_USAGE)
    assert usage.prompt_tokens == 37
    assert usage.completion_tokens == 13
    assert usage.reasoning_tokens == 13
    assert usage.total_tokens == 50
    assert usage.cost_usd == pytest.approx(6.014e-06)


def test_usage_from_dict_for_replay():
    raw = {
        "prompt_tokens": 10,
        "completion_tokens": 20,
        "total_tokens": 30,
        "completion_tokens_details": {"reasoning_tokens": 5},
        "cost": 0.0001,
    }
    usage = Usage.from_api(raw)
    assert usage.reasoning_tokens == 5
    assert usage.cost_usd == pytest.approx(0.0001)


def test_usage_from_none_is_zero():
    usage = Usage.from_api(None)
    assert usage.total_tokens == 0
    assert usage.cost_usd is None


def test_visible_output_tokens_never_negative():
    assert Usage(completion_tokens=13, reasoning_tokens=13).visible_output_tokens == 0
    assert Usage(completion_tokens=40, reasoning_tokens=10).visible_output_tokens == 30
    assert Usage(completion_tokens=5, reasoning_tokens=9).visible_output_tokens == 0


def test_adding_usage_sums_tokens_and_cost():
    total = Usage.from_api(REAL_CALL_USAGE) + Usage.from_api(REAL_CALL_USAGE)
    assert total.prompt_tokens == 74
    assert total.reasoning_tokens == 26
    assert total.cost_usd == pytest.approx(2 * 6.014e-06)


def test_adding_usage_keeps_cost_none_when_unknown():
    assert (Usage(prompt_tokens=1) + Usage(prompt_tokens=2)).cost_usd is None
    assert (Usage(cost_usd=0.5) + Usage()).cost_usd == pytest.approx(0.5)


def test_usage_total_of_several_calls():
    calls = [Usage(total_tokens=10, cost_usd=0.001) for _ in range(3)]
    total = Usage.total(calls)
    assert total.total_tokens == 30
    assert total.cost_usd == pytest.approx(0.003)
    assert Usage.total([]).total_tokens == 0


def test_negative_tokens_rejected():
    with pytest.raises(ValidationError):
        Usage(prompt_tokens=-1)


def test_result_flags_truncated_and_empty():
    cut = LLMResult(text="", requested_model="m", finish_reason="length")
    assert cut.truncated and cut.is_empty
    ok = LLMResult(text="ok", requested_model="m", finish_reason="stop")
    assert not ok.truncated and not ok.is_empty


def test_result_round_trips_through_json():
    original = LLMResult(
        text="ok",
        requested_model="deepseek/deepseek-v4.1-flash-1017",
        served_model="deepseek/deepseek-v4.1-flash-1017",
        finish_reason="stop",
        usage=Usage.from_api(REAL_CALL_USAGE),
        latency_seconds=1.2,
    )
    restored = LLMResult.model_validate_json(original.model_dump_json())
    assert restored == original


def test_chat_message_rejects_unknown_role():
    assert ChatMessage(role="user", content="hi").role == "user"
    with pytest.raises(ValidationError):
        ChatMessage(role="robot", content="hi")
        