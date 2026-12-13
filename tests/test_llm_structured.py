"""Tests for structured JSON outputs. No network calls are made."""
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, Field

from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.llm.structured import (
    StructuredOutputError,
    extract_json,
    require_complete_json,
    json_instruction,
    parse_structured,
)
from finagent.llm.types import ChatMessage

MODEL = "deepseek/deepseek-v4.1-flash-1017"
QUESTION = [ChatMessage(role="user", content="Classify: Netflix monthly plan, 15.49 CHF")]


class Answer(BaseModel):
    category: str
    confidence: float = Field(ge=0, le=1)


# ---------- extract_json and parse_structured ----------

def test_extract_plain_json():
    assert extract_json('{"category": "subscriptions", "confidence": 0.9}')["category"] == "subscriptions"


def test_extract_json_inside_code_fence():
    text = '```json\n{"category": "food", "confidence": 0.5}\n```'
    assert extract_json(text) == {"category": "food", "confidence": 0.5}


def test_extract_json_with_prose_around_it():
    text = 'Sure! Here it is: {"category": "transport", "confidence": 0.7} Hope this helps.'
    assert extract_json(text)["category"] == "transport"


def test_extract_prefers_object_over_earlier_brackets():
    text = 'See note [1] below. {"category": "housing", "confidence": 1}'
    assert extract_json(text) == {"category": "housing", "confidence": 1}


def test_extract_empty_reply_raises():
    with pytest.raises(StructuredOutputError, match="empty"):
        extract_json("   ")


def test_extract_without_json_raises():
    with pytest.raises(StructuredOutputError, match="No valid JSON"):
        extract_json("I think it is a subscription.")



# Found in End-to-End Trial #1: one invalid escape in generated code made extract_json return the "{}" of a dict
# literal inside the code, so the repair prompt said "action: Field required" instead of the real JSON problem.
CODE_REPLY = ('{"action": "final", "result": {"files": [{"path": "src/x.py", '
              '"content": "totals = {}\\nname = \'it\\\'s\'\\nnumber = \'\\d+\'\\n\tindented"}]}}')


def test_invalid_escapes_and_raw_control_characters_in_code_keep_the_source_as_written():
    value = extract_json(CODE_REPLY)
    assert value["action"] == "final"
    assert value["result"]["files"][0]["content"] == "totals = {}\nname = 'it\\'s'\nnumber = '\\d+'\n\tindented"


def test_a_valid_escaped_backslash_is_not_doubled_again():
    assert extract_json(r'{"a": "C:\\temp\\x", "b": "\'"}') == {"a": "C:\\temp\\x", "b": "\\'"}


def test_broken_json_reports_the_decoding_error_instead_of_an_inner_fragment():
    broken = '{"action": "final", "result": {"files": [{"content": "x = {}" "y"}]}}'
    with pytest.raises(StructuredOutputError, match=r"not valid JSON: Expecting ',' delimiter at line 1"):
        extract_json(broken)


def test_json_followed_by_prose_is_still_read():
    assert extract_json('{"category": "food", "confidence": 1} I hope this helps {}') == {
        "category": "food", "confidence": 1}


def test_a_complete_reply_with_an_invalid_escape_is_not_mistaken_for_a_cut_off_one():
    require_complete_json(CODE_REPLY)
    with pytest.raises(StructuredOutputError, match="cut off"):
        require_complete_json(CODE_REPLY[:-4])

def test_parse_structured_returns_validated_object():
    answer = parse_structured('{"category": "subscriptions", "confidence": 0.95}', Answer)
    assert isinstance(answer, Answer)
    assert answer.confidence == 0.95


def test_parse_structured_reports_the_bad_field():
    with pytest.raises(StructuredOutputError, match="confidence"):
        parse_structured('{"category": "food", "confidence": 7}', Answer)


def test_json_instruction_contains_the_schema_fields():
    text = json_instruction(Answer)
    assert "category" in text and "confidence" in text


# ---------- gateway.complete_structured with a scripted fake client ----------

def make_response(text):
    choice = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")
    usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120,
                            completion_tokens_details=SimpleNamespace(reasoning_tokens=5),
                            cost=0.00001)
    return SimpleNamespace(choices=[choice], model=MODEL, usage=usage)


class ScriptedClient:
    """Fake client that returns the next prepared reply on each call."""

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return make_response(self._replies.pop(0))


def make_gateway(replies):
    client = ScriptedClient(replies)
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client)
    return gateway, client


def test_valid_first_reply_needs_one_call():
    gateway, client = make_gateway(['{"category": "subscriptions", "confidence": 0.9}'])
    result = gateway.complete_structured(QUESTION, Answer)
    assert result.value.category == "subscriptions"
    assert result.repaired is False
    assert len(client.calls) == 1
    first_message = client.calls[0]["messages"][0]
    assert first_message["role"] == "system" and "JSON Schema" in first_message["content"]


def test_invalid_reply_is_repaired_once():
    gateway, client = make_gateway([
        "It is a subscription.",
        '{"category": "subscriptions", "confidence": 0.9}',
    ])
    result = gateway.complete_structured(QUESTION, Answer)
    assert result.value.category == "subscriptions"
    assert result.repaired is True
    assert len(client.calls) == 2
    second_request = client.calls[1]["messages"]
    assert second_request[-2] == {"role": "assistant", "content": "It is a subscription."}
    assert "could not be used" in second_request[-1]["content"]
    assert result.usage.cost_usd == pytest.approx(0.00002)


def test_two_invalid_replies_fail_after_exactly_two_calls():
    gateway, client = make_gateway(["no json here", '{"category": "food", "confidence": 5}'])
    with pytest.raises(StructuredOutputError, match="after 2 attempt") as info:
        gateway.complete_structured(QUESTION, Answer)
    assert len(client.calls) == 2
    assert len(info.value.attempts) == 2


def test_repair_can_be_switched_off():
    gateway, client = make_gateway(["no json here"])
    with pytest.raises(StructuredOutputError, match="after 1 attempt"):
        gateway.complete_structured(QUESTION, Answer, repair_attempts=0)
    assert len(client.calls) == 1
    