"""Tests for truncation-aware repair in complete_structured. No network calls."""
from types import SimpleNamespace

import json
import pytest
from pydantic import BaseModel

from finagent.llm.config import LLMConfig
from finagent.llm.gateway import (
    CONTINUATION_ANCHOR_CHARS,
    MAX_TOKENS_CEILING,
    TRUNCATION_REPAIR,
    LLMGateway,
    continuation_request,
    join_continuation,
)
from finagent.llm.structured import StructuredOutputError
from finagent.llm.types import ChatMessage

MODEL = "deepseek/deepseek-v4.1-flash-1017"
FAKE_KEY = "test-key-123-not-real"
QUESTION = [ChatMessage(role="user", content="Write the requirements.")]

CUT_OFF = ('{"requirements": ["REQ-001: The system shall', "length")  # stopped at the limit
COMPLETE = ('{"requirements": ["REQ-001"]}', "stop")


class Requirements(BaseModel):
    requirements: list[str]


class ScriptedClient:
    """Each reply is (text, finish_reason)."""

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        text, finish_reason = self._replies.pop(0)
        choice = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish_reason)
        return SimpleNamespace(choices=[choice], model=MODEL, usage=None)


def make_gateway(replies):
    client = ScriptedClient(replies)
    return LLMGateway(config=LLMConfig(api_key=FAKE_KEY), client=client), client


def test_cut_off_reply_is_continued_with_twice_the_default_limit():
    gateway, client = make_gateway([CUT_OFF, COMPLETE])
    result = gateway.complete_structured(QUESTION, Requirements)
    assert result.repaired is True
    assert client.calls[0]["max_tokens"] == 131_072
    assert client.calls[1]["max_tokens"] == 262_144
    assert "cut off" in client.calls[1]["messages"][-1]["content"]


def test_cut_off_reply_doubles_an_explicit_limit():
    gateway, client = make_gateway([CUT_OFF, COMPLETE])
    gateway.complete_structured(QUESTION, Requirements, max_tokens=2048)
    assert [call["max_tokens"] for call in client.calls] == [2048, 4096]


def test_doubling_never_exceeds_the_providers_output_limit():
    gateway, client = make_gateway([CUT_OFF, COMPLETE])
    gateway.complete_structured(QUESTION, Requirements, max_tokens=300_000)
    assert client.calls[1]["max_tokens"] == MAX_TOKENS_CEILING == 384_000


def test_normal_invalid_reply_keeps_the_same_limit():
    gateway, client = make_gateway([("no json here", "stop"), COMPLETE])
    gateway.complete_structured(QUESTION, Requirements, max_tokens=2048)
    assert [call["max_tokens"] for call in client.calls] == [2048, 2048]
    assert "could not be used" in client.calls[1]["messages"][-1]["content"]


def test_valid_json_needs_no_repair_even_if_marked_length():
    gateway, client = make_gateway([('{"requirements": []}', "length")])
    result = gateway.complete_structured(QUESTION, Requirements)
    assert result.repaired is False
    assert len(client.calls) == 1


# ---------- continuation: the cut-off text is kept and completed, never accepted incomplete ----------

def test_the_continuation_completes_the_kept_text():
    gateway, client = make_gateway([('{"requirements": ["REQ-001: The system shall', "length"),
                                    (' record an expense", "REQ-002"]}', "stop")])
    result = gateway.complete_structured(QUESTION, Requirements, max_tokens=2048)
    assert result.value.requirements == ["REQ-001: The system shall record an expense", "REQ-002"]
    sent = client.calls[1]["messages"]
    assert sent[-2] == {"role": "assistant", "content": '{"requirements": ["REQ-001: The system shall'}
    assert sent[-1]["content"].startswith(TRUNCATION_REPAIR)
    # Live finding: the exact end of the kept text is quoted, so the next word keeps its space
    assert '<<<{"requirements": ["REQ-001: The system shall>>>' in sent[-1]["content"]
    assert "Start your reply by repeating exactly these last" in sent[-1]["content"]


def test_an_anchored_continuation_keeps_spaces_and_quotes_exactly():
    # Live findings: a cold continuation glued "users to" + "set" and re-sent the quote of '{"' + '"id"'.
    # The model repeats the anchor (the last 30 characters); the join removes the repeat.
    kept = '{"requirements": ["REQ-001: The system shall allow users to'
    piece = kept[-CONTINUATION_ANCHOR_CHARS:] + ' set a display currency", "REQ-002"]}'
    assert join_continuation(kept, piece) == ('{"requirements": ["REQ-001: The system shall allow users to set a '
                                              'display currency", "REQ-002"]}')
    kept = '{"requirements": ["REQ-001: The system records an expense.", {"'
    piece = kept[-CONTINUATION_ANCHOR_CHARS:] + 'x": 1}]}'
    assert join_continuation(kept, piece).endswith('expense.", {"x": 1}]}')
    assert continuation_request(kept).count(f"<<<{kept[-CONTINUATION_ANCHOR_CHARS:]}>>>") == 1


def test_several_continuations_are_joined_and_a_repeated_overlap_is_removed():
    first = '{"requirements": ["REQ-001: The system shall record every expense in CHF'
    gateway, _ = make_gateway([(first, "length"),
                               ('shall record every expense in CHF with its date", "REQ-0', "length"),
                               ('02: The system shall total a month"]}', "stop")])
    result = gateway.complete_structured(QUESTION, Requirements, max_tokens=2048)
    assert result.value.requirements == ["REQ-001: The system shall record every expense in CHF with its date",
                                         "REQ-002: The system shall total a month"]
    assert len(result.attempts) == 3


def test_an_inner_object_of_a_cut_off_reply_is_never_accepted():
    class Item(BaseModel):
        name: str

    cut = ('{"items": [{"name": "first"}, {"name": "sec', "length")
    gateway, client = make_gateway([cut, *[('ond"}, {"name": "x', "length")] * 4])
    with pytest.raises(StructuredOutputError, match="still cut off .* after 4 continuation"):
        gateway.complete_structured(QUESTION, Item, max_tokens=1024)
    assert len(client.calls) == 5                         # 1 + 4 continuations, then a clear failure


def test_a_restarted_complete_reply_is_used():
    gateway, _ = make_gateway([CUT_OFF, COMPLETE])          # the model started over instead of continuing
    assert gateway.complete_structured(QUESTION, Requirements).value.requirements == ["REQ-001"]


def test_continuation_text_joining():
    assert join_continuation('{"a": "hello wor', 'ld"}') == '{"a": "hello wor' + 'ld"}'
    overlap = "x" * 25
    assert join_continuation('{"a": "' + overlap, overlap + '"}') == '{"a": "' + overlap + '"}'
    assert join_continuation('```json\n{"a": 1', '```json\n, "b": 2}') == '```json\n{"a": 1, "b": 2}'


# Found in End-to-End Trial #1: the reply was cut inside generated code; the model repeated the 30-character
# anchor with a real line break where the JSON had the escape \n, the repeat was appended as new text, and the
# module got a duplicated line: st.date_input('Start date', 'Start date', key=...).
CUT = '{"content": "x = st.date_input(\\n                \'Start date\',\\n               '


def test_a_repeat_written_with_a_real_line_break_is_still_recognised():
    joined = join_continuation(CUT, "'Start date',\n                key='k')\"}")
    assert json.loads(joined, strict=False)["content"] == (
        "x = st.date_input(\n                'Start date',\n                key='k')")


def test_a_repeat_with_other_indentation_keeps_the_continuations_spaces():
    joined = join_continuation(CUT, "'Start date',\\n                key='k')\"}")      # escaped, 16 spaces
    assert json.loads(joined)["content"].count("'Start date'") == 1
    joined = join_continuation(CUT, "'Start date',\\n    key='k')\"}")                  # 4 spaces: theirs win
    assert json.loads(joined)["content"] == "x = st.date_input(\n                'Start date',\n    key='k')"


def test_a_continuation_without_any_repeat_is_appended_unchanged():
    assert join_continuation(CUT, " key='k')\"}") == CUT + " key='k')\"}"
