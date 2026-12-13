"""Tests for retries, error messages, fallback and the repair cap. No network calls."""
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMCallError, LLMGateway
from finagent.llm.retry import backoff_delays, describe_error, is_retryable
from finagent.llm.structured import StructuredOutputError
from finagent.llm.types import ChatMessage

MODEL = "deepseek/deepseek-v4.1-flash-1017"
FAKE_KEY = "test-key-123-not-real"
HELLO = [ChatMessage(role="user", content="Reply with the single word: ok")]


class FakeAPIError(Exception):
    """Stands in for an OpenRouter HTTP error with a status code."""

    def __init__(self, status_code):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


def make_response(text):
    choice = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")
    return SimpleNamespace(choices=[choice], model=MODEL, usage=None)


class FlakyClient:
    """Fake client: each outcome is either an exception to raise or a reply text."""

    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return make_response(outcome)


def make_gateway(outcomes, **config_values):
    sleeps = []
    client = FlakyClient(outcomes)
    # The mechanism under test, independent of the shipped defaults (5 retries, a fallback model)
    config_values = {"model": MODEL, "max_retries": 3, "fallback_model": None, **config_values}
    config = LLMConfig(api_key=FAKE_KEY, **config_values)
    gateway = LLMGateway(config=config, client=client, sleep=sleeps.append)
    return gateway, client, sleeps


# ---------- retry policy helpers ----------

def test_temporary_and_permanent_errors_are_classified():
    for exc in [FakeAPIError(429), FakeAPIError(500), FakeAPIError(503), TimeoutError(), ConnectionError()]:
        assert is_retryable(exc), exc
    for exc in [FakeAPIError(400), FakeAPIError(401), FakeAPIError(402), FakeAPIError(404), ValueError()]:
        assert not is_retryable(exc), exc


def test_error_descriptions_are_readable():
    assert "OPENROUTER_API_KEY" in describe_error(FakeAPIError(401))
    assert "budget" in describe_error(FakeAPIError(402))
    assert "rate limit" in describe_error(FakeAPIError(429))
    assert "timed out" in describe_error(TimeoutError())
    assert "ValueError" in describe_error(ValueError())


def test_backoff_delays_follow_the_blueprint():
    assert backoff_delays(3) == [2.0, 4.0, 8.0]
    assert backoff_delays(0) == []
    assert max(backoff_delays(7)) == 60.0                            # capped at a minute


# ---------- retries inside the gateway ----------

def test_succeeds_after_two_temporary_failures():
    gateway, client, sleeps = make_gateway([FakeAPIError(429), FakeAPIError(503), "ok"])
    result = gateway.complete(HELLO)
    assert result.text == "ok"
    assert len(client.calls) == 3
    assert sleeps == [2.0, 4.0]


def test_gives_up_after_max_retries():
    gateway, client, sleeps = make_gateway([FakeAPIError(429)] * 4)
    with pytest.raises(LLMCallError, match="gave up after 4 attempts") as info:
        gateway.complete(HELLO)
    assert len(client.calls) == 4
    assert sleeps == [2.0, 4.0, 8.0]
    assert info.value.retryable is True
    # the interface puts the error inside a sentence: no own final period ("gave up after 6 attempts..")
    assert not str(info.value).endswith(".")


def test_wrong_key_is_not_retried():
    gateway, client, sleeps = make_gateway([FakeAPIError(401)])
    with pytest.raises(LLMCallError, match="OPENROUTER_API_KEY") as info:
        gateway.complete(HELLO)
    assert len(client.calls) == 1
    assert sleeps == []
    assert info.value.retryable is False


def test_exhausted_budget_is_not_retried():
    gateway, client, _ = make_gateway([FakeAPIError(402)])
    with pytest.raises(LLMCallError, match="budget"):
        gateway.complete(HELLO)
    assert len(client.calls) == 1


def test_zero_retries_means_a_single_attempt():
    gateway, client, sleeps = make_gateway([FakeAPIError(503)], max_retries=0)
    with pytest.raises(LLMCallError, match="gave up after 1 attempts"):
        gateway.complete(HELLO)
    assert len(client.calls) == 1
    assert sleeps == []


def test_error_message_never_contains_the_key():
    gateway, _, _ = make_gateway([FakeAPIError(401)])
    with pytest.raises(LLMCallError) as info:
        gateway.complete(HELLO)
    assert FAKE_KEY not in str(info.value)


# ---------- fallback model ----------

def test_fallback_model_used_after_primary_keeps_failing():
    gateway, client, _ = make_gateway(
        [FakeAPIError(429), FakeAPIError(429), "ok"],
        max_retries=1,
        fallback_model="backup/model",
    )
    result = gateway.complete(HELLO)
    assert [call["model"] for call in client.calls] == [MODEL, MODEL, "backup/model"]
    assert result.requested_model == "backup/model"


def test_no_fallback_for_permanent_errors():
    gateway, client, _ = make_gateway([FakeAPIError(401)], fallback_model="backup/model")
    with pytest.raises(LLMCallError):
        gateway.complete(HELLO)
    assert len(client.calls) == 1


# ---------- structured repair cap (blueprint: at most one repair) ----------

class Answer(BaseModel):
    category: str


def test_repair_attempts_are_capped_at_one():
    gateway, client, _ = make_gateway(["bad", "still bad", "bad again", "nope"])
    with pytest.raises(StructuredOutputError, match="after 2 attempt"):
        gateway.complete_structured(HELLO, Answer, repair_attempts=5)
    assert len(client.calls) == 2


def test_negative_repair_attempts_mean_no_repair():
    gateway, client, _ = make_gateway(["bad"])
    with pytest.raises(StructuredOutputError, match="after 1 attempt"):
        gateway.complete_structured(HELLO, Answer, repair_attempts=-3)
    assert len(client.calls) == 1
