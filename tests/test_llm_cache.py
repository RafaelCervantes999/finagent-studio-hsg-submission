"""Tests for the record/replay cache. No network calls are made."""
import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from finagent.llm.cache import CacheReadError, ResponseCache, request_key
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import CacheMissError, LLMGateway
from finagent.llm.types import ChatMessage, LLMResult, Usage

MODEL = "deepseek/deepseek-v4.1-flash-1017"
FAKE_KEY = "test-key-123-not-real"
HELLO = [ChatMessage(role="user", content="Reply with the single word: ok")]
HELLO_PAYLOAD = [{"role": "user", "content": "Reply with the single word: ok"}]


def make_response(text):
    choice = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")
    usage = SimpleNamespace(prompt_tokens=37, completion_tokens=13, total_tokens=50,
                            completion_tokens_details=SimpleNamespace(reasoning_tokens=11),
                            cost=6.72e-06)
    return SimpleNamespace(choices=[choice], model=MODEL, usage=usage)


class ScriptedClient:
    """Returns the next prepared reply on each call."""

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return make_response(self._replies.pop(0))


class ExplodingClient:
    """Fails the test if anything calls it: proves replay never uses the API."""

    def __init__(self):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        raise AssertionError("replay mode must never call the API")


def gateway_for(tmp_path, mode, client=None, api_key=FAKE_KEY):
    config = LLMConfig(api_key=api_key, mode=mode)
    return LLMGateway(config=config, client=client, cache_dir=tmp_path / "cache")


# ---------- fingerprint and cache file ----------

def test_request_key_is_stable_and_sensitive():
    key = request_key(MODEL, HELLO_PAYLOAD, 0.2, 6000)
    assert key == request_key(MODEL, HELLO_PAYLOAD, 0.2, 6000)
    assert len(key) == 64
    assert key != request_key("other/model", HELLO_PAYLOAD, 0.2, 6000)
    assert key != request_key(MODEL, [{"role": "user", "content": "hi"}], 0.2, 6000)
    assert key != request_key(MODEL, HELLO_PAYLOAD, 0.0, 6000)
    assert key != request_key(MODEL, HELLO_PAYLOAD, 0.2, 1000)


def test_cache_round_trip(tmp_path):
    cache = ResponseCache(tmp_path)
    result = LLMResult(text="ok", requested_model=MODEL, usage=Usage(total_tokens=50, cost_usd=6.72e-06))
    cache.save("abc", {"model": MODEL}, result)
    assert cache.load("abc") == result
    assert cache.load("never-recorded") is None
    assert cache.count() == 1


def test_unreadable_entry_raises(tmp_path):
    (tmp_path / "broken.json").write_text("{not valid json")
    with pytest.raises(CacheReadError, match="unreadable"):
        ResponseCache(tmp_path).load("broken")


# ---------- record mode ----------

def test_record_mode_calls_api_and_saves_the_answer(tmp_path):
    client = ScriptedClient(["ok"])
    gateway = gateway_for(tmp_path, "record", client)
    result = gateway.complete(HELLO)
    assert result.text == "ok" and result.from_cache is False
    assert len(client.calls) == 1
    assert gateway.cache.count() == 1
    entry = json.loads(next((tmp_path / "cache").glob("*.json")).read_text())
    assert entry["request"]["messages"] == HELLO_PAYLOAD
    assert entry["result"]["text"] == "ok"


def test_recorded_file_never_contains_the_key(tmp_path):
    gateway_for(tmp_path, "record", ScriptedClient(["ok"])).complete(HELLO)
    for path in (tmp_path / "cache").glob("*.json"):
        assert FAKE_KEY not in path.read_text()


def test_recording_again_overwrites_the_entry(tmp_path):
    gateway_for(tmp_path, "record", ScriptedClient(["first"])).complete(HELLO)
    gateway_for(tmp_path, "record", ScriptedClient(["second"])).complete(HELLO)
    replay = gateway_for(tmp_path, "replay", ExplodingClient())
    assert replay.cache.count() == 1
    assert replay.complete(HELLO).text == "second"


# ---------- replay mode ----------

def test_replay_returns_recorded_answer_without_calling_the_api(tmp_path):
    gateway_for(tmp_path, "record", ScriptedClient(["ok"])).complete(HELLO)
    result = gateway_for(tmp_path, "replay", ExplodingClient()).complete(HELLO)
    assert result.text == "ok"
    assert result.from_cache is True
    assert result.usage.cost_usd == pytest.approx(6.72e-06)


def test_replay_needs_no_api_key(tmp_path):
    gateway_for(tmp_path, "record", ScriptedClient(["ok"])).complete(HELLO)
    keyless = gateway_for(tmp_path, "replay", client=None, api_key=None)
    assert keyless.complete(HELLO).text == "ok"


def test_replay_miss_is_a_clear_error(tmp_path):
    gateway = gateway_for(tmp_path, "replay", ExplodingClient())
    with pytest.raises(CacheMissError, match="FINAGENT_LLM_MODE=record"):
        gateway.complete(HELLO)


def test_changed_request_is_a_miss_not_a_wrong_answer(tmp_path):
    gateway_for(tmp_path, "record", ScriptedClient(["ok"])).complete(HELLO)
    replay = gateway_for(tmp_path, "replay", ExplodingClient())
    with pytest.raises(CacheMissError):
        replay.complete(HELLO, temperature=0.0)


# ---------- live mode and structured calls ----------

def test_live_mode_never_touches_the_cache(tmp_path):
    gateway = gateway_for(tmp_path, "live", ScriptedClient(["ok"]))
    gateway.complete(HELLO)
    assert gateway.cache.count() == 0
    assert not (tmp_path / "cache").exists()


class Answer(BaseModel):
    category: str


def test_structured_call_with_repair_is_replayed_identically(tmp_path):
    recorder = gateway_for(tmp_path, "record", ScriptedClient(["not json", '{"category": "subscriptions"}']))
    recorded = recorder.complete_structured(HELLO, Answer)
    assert recorded.repaired is True
    assert recorder.cache.count() == 2  # first attempt and repair attempt

    replayed = gateway_for(tmp_path, "replay", ExplodingClient()).complete_structured(HELLO, Answer)
    assert replayed.value == recorded.value
    assert replayed.repaired is True
    assert all(attempt.from_cache for attempt in replayed.attempts)
    