"""Reasoning effort control and reasoning-exhaustion recovery in the gateway. Fake client; no network.

Regression for the real P4 failure: completion 16,000 = reasoning 16,000, finish_reason "length",
empty content. Resending the same request (only with a larger limit) fails the same way, so the
repair attempt now lowers the reasoning effort instead."""
from types import SimpleNamespace

import pytest

from finagent.agents.protocol import AgentAction
from finagent.llm.cache import request_key
from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog
from finagent.llm.gateway import (
    MAX_TOKENS_CEILING,
    REASONING_REPAIR,
    RECOVERY_EFFORT,
    TRUNCATION_REPAIR,
    LLMGateway,
)
from finagent.llm.structured import StructuredOutputError
from finagent.llm.types import ChatMessage, LLMResult
from pydantic import BaseModel

QUESTION = [ChatMessage(role="user", content="Generate the module.")]
EXHAUSTED = ("", "length", {"prompt_tokens": 100, "completion_tokens": 4000, "total_tokens": 4100,
                            "completion_tokens_details": {"reasoning_tokens": 4000}})
VALID = ('{"files": ["src/expense.py"]}', "stop", {"prompt_tokens": 120, "completion_tokens": 300,
                                                   "total_tokens": 420,
                                                   "completion_tokens_details": {"reasoning_tokens": 200}})
CUT_OFF = ('{"files": ["src/exp', "length", None)


class Files(BaseModel):
    files: list[str]


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        content, finish, usage = self.replies.pop(0)
        choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish)
        return SimpleNamespace(choices=[choice], model="m", usage=usage)


def make_gateway(replies, tmp_path, mode="live", event_log=None):
    client = FakeClient(replies)
    config = LLMConfig(api_key="test-key-123-not-real", mode=mode)
    return LLMGateway(config=config, client=client, cache_dir=tmp_path / "cache", event_log=event_log), client


def effort_of(call):
    return call.get("extra_body", {}).get("reasoning", {}).get("effort")


# ---------- the request ----------

def test_without_an_effort_the_request_and_cache_key_are_unchanged(tmp_path):
    gateway, client = make_gateway([VALID], tmp_path)
    gateway.complete(QUESTION, max_tokens=8000)
    assert "extra_body" not in client.calls[0]
    payload = [m.model_dump() for m in QUESTION]
    assert request_key("m", payload, 0.2, 8000) == request_key("m", payload, 0.2, 8000, None)


def test_an_effort_is_sent_as_openrouter_reasoning_and_is_part_of_the_cache_key(tmp_path):
    gateway, client = make_gateway([VALID], tmp_path)
    gateway.complete(QUESTION, max_tokens=8000, reasoning_effort="high")
    assert client.calls[0]["extra_body"] == {"reasoning": {"effort": "high"}}
    payload = [m.model_dump() for m in QUESTION]
    assert request_key("m", payload, 0.2, 8000, "high") != request_key("m", payload, 0.2, 8000)
    assert request_key("m", payload, 0.2, 8000, "high") != request_key("m", payload, 0.2, 8000, "low")


def test_recorded_answers_are_replayed_only_for_the_same_effort(tmp_path):
    recorder, _ = make_gateway([VALID], tmp_path, mode="record")
    recorder.complete(QUESTION, model="m", max_tokens=8000, reasoning_effort="low")
    replayer, client = make_gateway([], tmp_path, mode="replay")
    assert replayer.complete(QUESTION, model="m", max_tokens=8000, reasoning_effort="low").from_cache
    with pytest.raises(Exception, match="No recorded answer in replay mode"):
        replayer.complete(QUESTION, model="m", max_tokens=8000)
    assert client.calls == []


def test_reasoning_exhaustion_is_told_apart_from_a_cut_off_answer():
    exhausted = LLMResult(text="", requested_model="m", finish_reason="length")
    cut_off = LLMResult(text='{"files": ["src/exp', requested_model="m", finish_reason="length")
    empty_but_finished = LLMResult(text="", requested_model="m", finish_reason="stop")
    assert exhausted.reasoning_exhausted
    assert not cut_off.reasoning_exhausted and cut_off.truncated
    assert not empty_but_finished.reasoning_exhausted


# ---------- recovery in complete_structured ----------

def test_exhausted_reasoning_is_retried_with_a_lower_effort_not_an_identical_request(tmp_path):
    gateway, client = make_gateway([EXHAUSTED, VALID], tmp_path)
    result = gateway.complete_structured(QUESTION, Files, max_tokens=8000)
    assert result.value.files == ["src/expense.py"] and result.repaired
    assert [effort_of(call) for call in client.calls] == [None, RECOVERY_EFFORT] == [None, "low"]
    assert [call["max_tokens"] for call in client.calls] == [8000, 8000]
    assert client.calls[1]["messages"][-1]["content"] == REASONING_REPAIR


def test_an_already_low_effort_gets_a_larger_limit_instead(tmp_path):
    gateway, client = make_gateway([EXHAUSTED, VALID], tmp_path)
    gateway.complete_structured(QUESTION, Files, max_tokens=20000, reasoning_effort="low")
    assert [effort_of(call) for call in client.calls] == ["low", "low"]
    assert [call["max_tokens"] for call in client.calls] == [20000, 40000]


def test_repeated_exhaustion_escalates_the_limit_then_stops_with_a_clear_message(tmp_path):
    # Live finding (December 2026): DeepSeek V4.1 Flash spent 3,000 tokens reasoning at low effort; one doubling
    # was not enough. Exhaustion is a token problem: lower the effort, then double the limit each time.
    gateway, client = make_gateway([EXHAUSTED] * 5, tmp_path)
    with pytest.raises(StructuredOutputError) as raised:
        gateway.complete_structured(QUESTION, Files, max_tokens=8000)
    assert str(raised.value) == ("No valid JSON after 5 attempt(s): the model used its whole output budget "
                                 "(64000 tokens) for reasoning and returned no answer.")
    assert [effort_of(call) for call in client.calls] == [None] + [RECOVERY_EFFORT] * 4
    assert [call["max_tokens"] for call in client.calls] == [8000, 8000, 16000, 32000, 64000]
    assert len(raised.value.attempts) == 5


def test_exhaustion_at_the_providers_limit_with_low_effort_stops_instead_of_repeating(tmp_path):
    gateway, client = make_gateway([EXHAUSTED], tmp_path)
    with pytest.raises(StructuredOutputError, match="whole output budget"):
        gateway.complete_structured(QUESTION, Files, max_tokens=MAX_TOKENS_CEILING, reasoning_effort="low")
    assert len(client.calls) == 1                          # nothing left to change: no identical request


def test_a_cut_off_answer_keeps_the_truncation_repair(tmp_path):
    gateway, client = make_gateway([CUT_OFF, VALID], tmp_path)
    gateway.complete_structured(QUESTION, Files, max_tokens=4000, reasoning_effort="high")
    assert [call["max_tokens"] for call in client.calls] == [4000, 8000]
    assert [effort_of(call) for call in client.calls] == ["high", "high"]
    assert client.calls[1]["messages"][-1]["content"].startswith(TRUNCATION_REPAIR)


# Regression for the real P2 failure: the Designer's first reply spent all 8,000 tokens on reasoning;
# the repair (low effort, same limit) was cut off mid-JSON. The extractor then found a complete inner
# object ({"name": "amount", "type": "Money"}) and the run failed with "action: Field required".
DESIGN_EXHAUSTED = ("", "length", {"prompt_tokens": 6756, "completion_tokens": 8000, "total_tokens": 14756,
                                   "completion_tokens_details": {"reasoning_tokens": 8000}})
DESIGN_CUT_OFF = (
    '{"action": "final", "result": {"model": {"project": "Expense Tracker", "classes": '
    '[{"id": "CLS-Expense", "name": "Expense", "attributes": [{"name": "amount", "type": "Money"}, '
    '{"name": "da',
    "length",
    {"prompt_tokens": 6791, "completion_tokens": 8000, "total_tokens": 14791,
     "completion_tokens_details": {"reasoning_tokens": 6900}},
)


def test_a_reply_cut_off_after_the_reasoning_repair_is_continued_and_never_accepted_cut_off(tmp_path):
    still_cut = ('{"name": "x", "type": "Money"}, ', "length", None)
    gateway, client = make_gateway([DESIGN_EXHAUSTED, DESIGN_CUT_OFF, *[still_cut] * 3], tmp_path)
    with pytest.raises(StructuredOutputError) as raised:
        gateway.complete_structured(QUESTION, AgentAction, max_tokens=8000)
    message = str(raised.value)
    assert message == ("No valid JSON after 5 attempt(s): the reply was still cut off at the 64000-token limit "
                       "after 4 continuation(s), so it was not used.")
    assert "action: Field required" not in message                  # the inner object never counts
    # One repair (lower effort, same limit), then continuations of the kept text with twice the limit each
    assert [effort_of(call) for call in client.calls] == [None] + [RECOVERY_EFFORT] * 4
    assert [call["max_tokens"] for call in client.calls] == [8000, 8000, 16000, 32000, 64000]
    assert client.calls[2]["messages"][-2]["content"] == DESIGN_CUT_OFF[0]   # the cut-off text is kept
    assert client.calls[2]["messages"][-1]["content"].startswith(TRUNCATION_REPAIR)


def test_the_event_log_records_reasoning_and_finish_reason_of_every_attempt(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    gateway, _ = make_gateway([EXHAUSTED, VALID], tmp_path, event_log=log)
    gateway.complete_structured(QUESTION, Files, max_tokens=8000, agent="developer")
    events = log.read()
    assert [(e.agent, e.finish_reason, e.completion_tokens, e.reasoning_tokens) for e in events] == [
        ("developer", "length", 4000, 4000), ("developer", "stop", 300, 200)]
    