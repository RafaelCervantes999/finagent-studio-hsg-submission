"""Tests for the event log and its integration with the gateway. No network calls."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog, LLMEvent, summarize
from finagent.llm.gateway import CacheMissError, LLMCallError, LLMGateway
from finagent.llm.types import ChatMessage

MODEL = "deepseek/deepseek-v4.1-flash-1017"
FAKE_KEY = "test-key-123-not-real"
HELLO = [ChatMessage(role="user", content="Reply with the single word: ok")]


def fixed_now():
    return datetime(2026, 11, 8, 12, 0, 0, tzinfo=timezone.utc)


def make_event(**overrides):
    values = dict(
        timestamp="2026-11-08T12:00:00+00:00", mode="live", status="ok",
        requested_model=MODEL, request_key="abc123def456", total_tokens=50,
        reasoning_tokens=11, recorded_cost_usd=0.00001, billed_cost_usd=0.00001,
        latency_seconds=1.0,
    )
    values.update(overrides)
    return LLMEvent(**values)


def make_response(text):
    choice = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")
    usage = SimpleNamespace(prompt_tokens=37, completion_tokens=13, total_tokens=50,
                            completion_tokens_details=SimpleNamespace(reasoning_tokens=11),
                            cost=6.72e-06)
    return SimpleNamespace(choices=[choice], model=MODEL, usage=usage)


class ScriptedClient:
    def __init__(self, replies):
        self._replies = list(replies)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        return make_response(self._replies.pop(0))


class ExplodingClient:
    def __init__(self):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        raise AssertionError("replay mode must never call the API")


class FakeAPIError(Exception):
    def __init__(self, status_code):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


class FailingClient:
    def __init__(self, status_code):
        self.status_code = status_code
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        raise FakeAPIError(self.status_code)


def gateway_for(tmp_path, mode, client, api_key=FAKE_KEY):
    log = EventLog(tmp_path / "events.jsonl", now=fixed_now)
    config = LLMConfig(api_key=api_key, mode=mode)
    gateway = LLMGateway(config=config, client=client, cache_dir=tmp_path / "cache", event_log=log)
    return gateway, log


# ---------- EventLog file handling ----------

def test_record_appends_one_json_line(tmp_path):
    log = EventLog(tmp_path / "logs" / "events.jsonl", now=fixed_now)
    event = log.record(mode="live", status="ok", requested_model=MODEL, request_key="abc123def456")
    lines = log.path.read_text().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["timestamp"] == "2026-11-08T12:00:00+00:00"
    assert log.read() == [event]


def test_read_skips_blank_and_damaged_lines(tmp_path):
    log = EventLog(tmp_path / "events.jsonl", now=fixed_now)
    good = log.record(mode="live", status="ok", requested_model=MODEL, request_key="abc123def456")
    with log.path.open("a") as handle:
        handle.write("\n{damaged line after a crash\n")
    assert log.read() == [good]


def test_read_missing_file_returns_empty_list(tmp_path):
    assert EventLog(tmp_path / "nothing.jsonl").read() == []


# ---------- summaries ----------

def test_summary_separates_billed_and_avoided_cost():
    events = [
        make_event(latency_seconds=1.0),
        make_event(latency_seconds=3.0),
        make_event(from_cache=True, billed_cost_usd=0.0, latency_seconds=None),
        make_event(status="error", total_tokens=0, error_type="LLMCallError"),
    ]
    summary = summarize(events)
    assert (summary.calls, summary.live_calls, summary.cache_hits, summary.errors) == (4, 2, 1, 1)
    assert summary.live_tokens == 100
    assert summary.live_reasoning_tokens == 22
    assert summary.replayed_tokens == 50
    assert summary.billed_cost_usd == pytest.approx(0.00002)
    assert summary.avoided_cost_usd == pytest.approx(0.00001)
    assert summary.average_live_latency_seconds == pytest.approx(2.0)


def test_summary_can_be_limited_to_one_day():
    events = [
        make_event(timestamp="2026-11-07T23:59:00+00:00"),
        make_event(timestamp="2026-11-08T08:00:00+00:00"),
    ]
    assert summarize(events, day="2026-11-08").calls == 1
    assert summarize(events).calls == 2


# ---------- gateway integration ----------

def test_live_call_is_logged_with_real_cost(tmp_path):
    gateway, log = gateway_for(tmp_path, "live", ScriptedClient(["ok"]))
    gateway.complete(HELLO, agent="requirements_analyst")
    (event,) = log.read()
    assert event.status == "ok" and event.agent == "requirements_analyst"
    assert event.from_cache is False
    assert event.total_tokens == 50 and event.reasoning_tokens == 11
    assert event.billed_cost_usd == pytest.approx(6.72e-06)
    assert event.recorded_cost_usd == pytest.approx(6.72e-06)
    assert event.latency_seconds is not None
    assert len(event.request_key) == 12


def test_replay_is_billed_at_zero_but_keeps_original_metadata(tmp_path):
    recorder, log = gateway_for(tmp_path, "record", ScriptedClient(["ok"]))
    recorder.complete(HELLO)
    replayer, _ = gateway_for(tmp_path, "replay", ExplodingClient())
    replayer.complete(HELLO)
    recorded, replayed = log.read()
    assert recorded.billed_cost_usd == pytest.approx(6.72e-06)
    assert replayed.from_cache is True
    assert replayed.billed_cost_usd == 0.0
    assert replayed.recorded_cost_usd == pytest.approx(6.72e-06)
    assert replayed.total_tokens == 50 and replayed.reasoning_tokens == 11
    assert replayed.latency_seconds is None


def test_record_then_replay_summary(tmp_path):
    recorder, log = gateway_for(tmp_path, "record", ScriptedClient(["ok"]))
    recorder.complete(HELLO)
    replayer, _ = gateway_for(tmp_path, "replay", ExplodingClient())
    replayer.complete(HELLO)
    summary = log.summary(day="2026-11-08")
    assert summary.live_calls == 1 and summary.cache_hits == 1
    assert summary.billed_cost_usd == pytest.approx(6.72e-06)
    assert summary.avoided_cost_usd == pytest.approx(6.72e-06)


def test_replay_miss_is_logged_as_error(tmp_path):
    gateway, log = gateway_for(tmp_path, "replay", ExplodingClient())
    with pytest.raises(CacheMissError):
        gateway.complete(HELLO)
    (event,) = log.read()
    assert event.status == "error" and event.error_type == "CacheMissError"
    assert event.mode == "replay"


def test_provider_error_is_logged_without_the_key(tmp_path):
    gateway, log = gateway_for(tmp_path, "live", FailingClient(401))
    with pytest.raises(LLMCallError):
        gateway.complete(HELLO)
    (event,) = log.read()
    assert event.status == "error" and event.error_type == "LLMCallError"
    assert "OPENROUTER_API_KEY" in event.error_message
    assert FAKE_KEY not in log.path.read_text()


class Answer(BaseModel):
    category: str


def test_structured_call_logs_every_attempt_with_the_agent(tmp_path):
    gateway, log = gateway_for(tmp_path, "live", ScriptedClient(["not json", '{"category": "food"}']))
    gateway.complete_structured(HELLO, Answer, agent="designer")
    events = log.read()
    assert len(events) == 2
    assert all(e.agent == "designer" and e.status == "ok" for e in events)


def test_no_event_log_means_no_file(tmp_path):
    config = LLMConfig(api_key=FAKE_KEY)
    gateway = LLMGateway(config=config, client=ScriptedClient(["ok"]), cache_dir=tmp_path / "cache")
    assert gateway.event_log is None
    assert gateway.complete(HELLO).text == "ok"
    assert list(tmp_path.glob("**/*.jsonl")) == []
    