"""Tests for finagent.llm.gateway using a fake client. No network calls are made."""
from types import SimpleNamespace

import pytest

from finagent.llm.config import DEFAULT_MODEL, ConfigError, LLMConfig
from finagent.llm.gateway import GatewayError, LLMGateway, result_from_response
from finagent.llm.types import ChatMessage

MODEL = "deepseek/deepseek-v4.1-flash-1017"
HELLO = [ChatMessage(role="user", content="Reply with the single word: ok")]

REAL_CALL_USAGE = SimpleNamespace(
    prompt_tokens=37,
    completion_tokens=13,
    total_tokens=50,
    completion_tokens_details=SimpleNamespace(reasoning_tokens=13),
    cost=6.014e-06,
)


def make_response(text="ok", finish_reason="stop", model=MODEL, usage=REAL_CALL_USAGE, choices=None):
    """Build an object shaped like an OpenRouter chat completion."""
    if choices is None:
        choices = [SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish_reason)]
    return SimpleNamespace(choices=choices, model=model, usage=usage)


class FakeCompletions:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


class FakeClient:
    """Stands in for the OpenAI client: records requests, returns a prepared response."""

    def __init__(self, response):
        self.chat = SimpleNamespace(completions=FakeCompletions(response))

    @property
    def calls(self):
        return self.chat.completions.calls


def make_gateway(response=None, **config_values):
    config = LLMConfig(api_key="test-key-123-not-real", **config_values)
    client = FakeClient(response if response is not None else make_response())
    return LLMGateway(config=config, client=client), client


def test_complete_returns_llm_result():
    gateway, _ = make_gateway(model=MODEL)
    result = gateway.complete(HELLO)
    assert result.text == "ok"
    assert result.finish_reason == "stop"
    assert result.served_model == MODEL
    assert result.requested_model == MODEL
    assert result.usage.reasoning_tokens == 13
    assert result.usage.cost_usd == pytest.approx(6.014e-06)
    assert result.from_cache is False


def test_request_uses_config_defaults():
    gateway, client = make_gateway()
    gateway.complete(HELLO)
    sent = client.calls[0]
    assert sent["model"] == DEFAULT_MODEL == "deepseek/deepseek-v4.1-flash-1017"
    assert sent["messages"] == [{"role": "user", "content": "Reply with the single word: ok"}]
    assert sent["max_tokens"] == 131_072
    assert sent["temperature"] == 0.2
    assert sent["timeout"] == 600.0                      # silence between streamed chunks, not the reply length
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}


def test_per_call_overrides():
    gateway, client = make_gateway()
    gateway.complete(HELLO, model="other/model", max_tokens=1000, temperature=0.0)
    sent = client.calls[0]
    assert sent["model"] == "other/model"
    assert sent["max_tokens"] == 1000
    assert sent["temperature"] == 0.0


def test_latency_is_measured_with_the_clock():
    config = LLMConfig(api_key="test-key-123-not-real")
    fake_clock = iter([10.0, 11.5]).__next__
    gateway = LLMGateway(config=config, client=FakeClient(make_response()), clock=fake_clock)
    assert gateway.complete(HELLO).latency_seconds == pytest.approx(1.5)


def test_empty_messages_rejected_without_calling_the_model():
    gateway, client = make_gateway()
    with pytest.raises(GatewayError, match="At least one message"):
        gateway.complete([])
    assert client.calls == []


def test_response_without_choices_raises():
    gateway, _ = make_gateway(response=make_response(choices=[]))
    with pytest.raises(GatewayError, match="no choices"):
        gateway.complete(HELLO)


def test_missing_content_and_truncation_are_reported():
    gateway, _ = make_gateway(
        response=make_response(choices=[SimpleNamespace(message=SimpleNamespace(content=None), finish_reason="length")])
    )
    result = gateway.complete(HELLO)
    assert result.text == ""
    assert result.is_empty
    assert result.truncated


def test_replay_mode_not_available_yet_and_no_call_made():
    gateway, client = make_gateway(mode="replay")
    with pytest.raises(GatewayError, match="replay"):
        gateway.complete(HELLO)
    assert client.calls == []


def test_missing_key_fails_only_when_a_live_call_is_made():
    gateway = LLMGateway(config=LLMConfig())  # no key, no client: creating it is fine
    with pytest.raises(ConfigError, match="OPENROUTER_API_KEY is missing"):
        gateway.complete(HELLO)


def test_result_from_dict_response_for_future_replay():
    raw = {
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        "model": MODEL,
        "usage": {"prompt_tokens": 37, "completion_tokens": 13, "total_tokens": 50,
                  "completion_tokens_details": {"reasoning_tokens": 13}, "cost": 6.014e-06},
    }
    result = result_from_response(raw, MODEL, 0.8)
    assert result.text == "ok"
    assert result.usage.total_tokens == 50
    