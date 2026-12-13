"""Adaptive reasoning: unproductive reasoning is detected while it streams, stopped, and recovered with a lower effort
and the same context; every call and recovery is logged. Fake clients and a fake clock; no network.

Regression for End-to-End Trial #1: the Tester's first call at effort "high" streamed 384,000 reasoning tokens for
809 s without an answer (finish "length"); re-runs of the same request answered after 18,000-31,000."""
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from finagent.agents.runner import AgentRunner, AgentSpec
from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog
from finagent.llm.gateway import REASONING_REPAIR, STALLED_REPAIR, LLMGateway
from finagent.llm.reasoning import (
    LOOP_MIN_SPAN_CHARS,
    NO_ANSWER_SECONDS,
    STOP_ALLOWANCE,
    STOP_LOOP,
    STOP_TIME,
    ReasoningWatchdog,
    estimate_tokens,
    lower_effort,
    loop_period,
    reasoning_allowance,
)
from finagent.llm.structured import StructuredOutputError
from finagent.llm.types import REASONING_STOPPED, ChatMessage, LLMResult
from finagent.tools.registry import Tool, ToolRegistry

MODEL = "deepseek/deepseek-v4.1-flash-1017"
QUESTION = [ChatMessage(role="user", content="Write the tests.")]
VALID = '{"files": ["tests/test_expense.py"]}'
LOOP = ("Potential issue: the fake repository may be called with a Path, not a str. We assert with endswith. "
        "Let's double-check the escaping of quotes in the JSON string. ")


def varied_reasoning(chars: int) -> str:
    """Productive-looking reasoning: no passage repeats."""
    text, i = [], 0
    while sum(map(len, text)) < chars:
        text.append(f"Step {i}: check requirement REQ-{i % 18:03d} against case {i * 7919 % 10007}. ")
        i += 1
    return "".join(text)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Stream:
    """Streamed reply: reasoning pieces, then answer pieces; each chunk advances the clock by `step` seconds.
    Records how many chunks were consumed and whether it was closed."""

    def __init__(self, clock, reasoning="", answer="", piece=400, step=0.5, finish="stop", usage=None,
                 provider="Wafer", gen_id="gen-1"):
        self.clock, self.step, self.closed, self.consumed = clock, step, False, 0
        self.chunks = [("r", reasoning[i:i + piece]) for i in range(0, len(reasoning), piece)]
        self.chunks += [("c", answer[i:i + piece]) for i in range(0, len(answer), piece)]
        self.finish, self.usage, self.provider, self.gen_id = finish, usage, provider, gen_id

    def __iter__(self):
        for index, (kind, text) in enumerate(self.chunks):
            self.clock.now += self.step
            self.consumed += 1
            last = index == len(self.chunks) - 1
            delta = SimpleNamespace(content=text if kind == "c" else None, reasoning=text if kind == "r" else None)
            yield SimpleNamespace(id=self.gen_id, model=MODEL, provider=self.provider, error=None,
                                  usage=self.usage if last else None,
                                  choices=[SimpleNamespace(delta=delta, finish_reason=self.finish if last else None)])

    def close(self):
        self.closed = True


class Client:
    def __init__(self, streams):
        self.streams, self.calls = list(streams), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.streams.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def make(streams_for, tmp_path, log=True):
    clock = Clock()
    client = Client(streams_for(clock))
    events = EventLog(tmp_path / "events.jsonl") if log else None
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real", model=MODEL, max_retries=2),
                         client=client, clock=clock, sleep=lambda s: None, cache_dir=tmp_path / "cache",
                         event_log=events)
    return gateway, client, events


def effort_of(call):
    return call.get("extra_body", {}).get("reasoning", {}).get("effort")


class Files(BaseModel):
    files: list[str]


class ArtifactName(BaseModel):
    name: str


# ---------- the detector ----------

def test_a_passage_repeated_word_for_word_is_a_loop_but_varied_reasoning_is_not():
    looping = varied_reasoning(20_000) + LOOP * 60
    assert loop_period(looping) == len(LOOP)
    assert loop_period(varied_reasoning(150_000)) is None
    # Rows of test data that differ only in their numbers are not a loop
    table = "".join(f'    ("2024-03-{d:02d}", "{d}.50", "Food"),\n' for d in range(1, 29)) * 3
    assert loop_period(varied_reasoning(5_000) + table) is None
    # A short repeat is not enough evidence: the loop must cover LOOP_MIN_SPAN_CHARS
    short = LOOP * (LOOP_MIN_SPAN_CHARS // len(LOOP) - 1)
    assert loop_period(varied_reasoning(5_000) + short) is None


def test_the_allowance_grows_with_the_effort_and_the_size_of_the_task():
    small, large = reasoning_allowance("high", 4_000), reasoning_allowance("high", 48_000)
    assert large > small > reasoning_allowance("medium", 4_000) > reasoning_allowance("low", 4_000)
    # The Tester's task in Trial #1 (prompt of about 12,000 tokens): about 3 times the 31,000 reasoning tokens of the
    # largest productive call, far below the 384,000 of the runaway
    assert 80_000 < large < 100_000


def test_the_effort_is_lowered_one_step_and_never_below_the_floor():
    assert [lower_effort(e, "none") for e in ("xhigh", "high", "medium", "low", "minimal", "none")] == [
        "high", "medium", "low", "minimal", "none", None]
    assert lower_effort("low", "low") is None and lower_effort("medium", "low") == "low"
    assert lower_effort(None, "low") == "low" and lower_effort(None, "none") == "low"


def test_the_watchdog_never_stops_once_the_answer_has_started():
    watchdog = ReasoningWatchdog.for_request("high", 4_000, start=0.0)
    watchdog.feed(LOOP * 100, None, 10.0)
    assert watchdog.stop_reason(10.0) == STOP_LOOP
    answering = ReasoningWatchdog.for_request("high", 4_000, start=0.0)
    answering.feed(None, '{"files": [', 1.0)
    answering.feed(LOOP * 1000, None, 5_000.0)
    assert answering.stop_reason(5_000.0) is None


def test_the_watchdog_stops_on_the_allowance_and_on_time():
    watchdog = ReasoningWatchdog.for_request("low", 0, start=0.0)
    watchdog.feed(varied_reasoning(4 * (watchdog.allowance_tokens + 100)), None, 30.0)
    assert watchdog.stop_reason(30.0) == STOP_ALLOWANCE
    slow = ReasoningWatchdog.for_request("high", 0, start=0.0)
    slow.feed("Thinking. ", None, 10.0)
    assert slow.stop_reason(NO_ANSWER_SECONDS["high"] - 1) is None
    assert slow.stop_reason(NO_ANSWER_SECONDS["high"] + 1) == STOP_TIME


# ---------- the gateway stops the stream ----------

def test_a_looping_stream_is_stopped_early_and_returned_as_stopped_never_as_an_answer(tmp_path):
    runaway = {}

    def streams(clock):
        runaway["s"] = Stream(clock, reasoning=varied_reasoning(10_000) + LOOP * 3_000)
        return [runaway["s"]]

    gateway, client, events = make(streams, tmp_path)
    result = gateway.complete(QUESTION, reasoning_effort="high", agent="tester")
    stream = runaway["s"]
    assert result.reasoning_stopped and result.reasoning_exhausted and result.finish_reason == REASONING_STOPPED
    assert result.text == "" and result.stop_reason.startswith(STOP_LOOP)
    assert stream.closed and stream.consumed < len(stream.chunks) / 10      # stopped long before the end
    assert result.usage_estimated and result.usage.reasoning_tokens == estimate_tokens(result.reasoning_chars)
    assert (result.provider, result.generation_id, result.reasoning_effort) == ("Wafer", "gen-1", "high")
    assert len(client.calls) == 1                                           # not retried as an empty reply
    [event] = events.read()
    assert (event.status, event.stop_reason, event.provider, event.reasoning_effort) == (
        "stopped", result.stop_reason, "Wafer", "high")
    assert events.summary().stopped == 1


def test_long_productive_reasoning_is_never_stopped_and_its_telemetry_is_recorded(tmp_path):
    # 31,000 reasoning tokens (the largest productive call of Trial #1) at 250 tokens per second
    usage = {"prompt_tokens": 12_000, "completion_tokens": 33_000, "total_tokens": 45_000,
             "completion_tokens_details": {"reasoning_tokens": 31_000}}
    gateway, _, events = make(lambda c: [Stream(c, reasoning=varied_reasoning(124_000), answer=VALID, step=0.4,
                                                usage=usage)], tmp_path)
    result = gateway.complete(QUESTION, reasoning_effort="high", agent="tester", purpose="answer")
    assert result.text == VALID and result.finish_reason == "stop" and not result.usage_estimated
    assert result.reasoning_chars >= 124_000 and result.first_answer_seconds == pytest.approx(124.4, abs=0.5)
    [event] = events.read()
    assert (event.status, event.purpose, event.reasoning_tokens, event.provider) == ("ok", "answer", 31_000, "Wafer")
    assert event.first_answer_seconds == pytest.approx(124.4, abs=0.5)


def test_retries_are_counted_in_the_telemetry(tmp_path):
    class Dropped(Exception):
        status_code = 502

    gateway, client, events = make(lambda c: [Dropped("bad gateway"), Stream(c, answer=VALID)], tmp_path)
    assert gateway.complete(QUESTION).retries == 1
    assert events.read()[0].retries == 1 and len(client.calls) == 2


# ---------- recovery in complete_structured ----------

def test_a_stopped_call_is_retried_with_the_same_context_and_one_step_lower_effort(tmp_path):
    gateway, client, events = make(lambda c: [Stream(c, reasoning=LOOP * 3_000),
                                              Stream(c, reasoning=varied_reasoning(2_000), answer=VALID)], tmp_path)
    result = gateway.complete_structured(QUESTION, Files, reasoning_effort="high", agent="tester",
                                         max_tokens=384_000)
    assert result.value.files == ["tests/test_expense.py"]
    assert [effort_of(c) for c in client.calls] == ["high", "medium"]
    assert [c["max_tokens"] for c in client.calls] == [384_000, 384_000]    # the output capacity is kept
    first, second = client.calls[0]["messages"], client.calls[1]["messages"]
    assert second[:len(first)] == first                                     # nothing of the context is lost
    assert second[-1]["content"] == STALLED_REPAIR
    assert [(e.status, e.purpose) for e in events.read()] == [("stopped", "answer"), ("ok", "reasoning_recovery")]
    [recovery] = events.recoveries()
    assert (recovery.agent, recovery.outcome, recovery.efforts, recovery.attempts) == (
        "tester", "recovered", ["high", "medium"], 2)
    assert recovery.steps == ["stopped (reasoning_loop) -> effort medium"]


def test_repeated_stalls_step_down_to_no_reasoning_then_fail_clearly_without_accepting_anything(tmp_path):
    gateway, client, events = make(lambda c: [Stream(c, reasoning=LOOP * 3_000) for _ in range(5)], tmp_path)
    with pytest.raises(StructuredOutputError) as raised:
        gateway.complete_structured(QUESTION, Files, reasoning_effort="high", agent="tester")
    assert [effort_of(c) for c in client.calls] == ["high", "medium", "low", "minimal", "none"]
    message = str(raised.value)
    assert message.startswith("No valid JSON after 5 attempt(s): the model kept reasoning without answering, also "
                              "at reasoning effort none (last attempt stopped: reasoning_loop")
    assert all(a.reasoning_stopped for a in raised.value.attempts)
    assert events.recoveries()[-1].outcome == "failed"


def test_an_exhausted_output_limit_at_high_effort_now_steps_down_to_medium(tmp_path):
    gateway, client, _ = make(lambda c: [Stream(c, reasoning=varied_reasoning(4_000), finish="length"),
                                         Stream(c, answer=VALID)], tmp_path)
    gateway.complete_structured(QUESTION, Files, reasoning_effort="high", max_tokens=8_000)
    assert [effort_of(c) for c in client.calls] == ["high", "medium"]
    assert client.calls[1]["messages"][-1]["content"] == REASONING_REPAIR


def test_an_agent_run_keeps_its_earlier_steps_when_a_later_step_is_recovered(tmp_path):
    tool_step = '{"action": "tool", "tool": "read_artifact", "args": {"name": "code"}}'
    final = '{"action": "final", "summary": "done", "result": {"files": ["tests/test_expense.py"]}}'
    gateway, client, _ = make(lambda c: [Stream(c, answer=tool_step), Stream(c, reasoning=LOOP * 3_000),
                                         Stream(c, answer=final)], tmp_path)
    registry = ToolRegistry()
    registry.register(Tool(name="read_artifact", description="read", args_model=ArtifactName,
                           function=lambda args: "class Expense: ..."))
    spec = AgentSpec(name="tester", system_prompt="You write tests.", tools=("read_artifact",),
                     result_schema=Files, reasoning_effort="high")
    run = AgentRunner(gateway, registry).run(spec, "Write the tests.")
    assert run.status == "final" and run.result == {"files": ["tests/test_expense.py"]}
    recovered = client.calls[2]["messages"]
    assert any("Observation from read_artifact: \"class Expense" in m["content"] for m in recovered)
    assert [effort_of(c) for c in client.calls] == ["high", "high", "medium"]


def test_a_stopped_result_is_never_valid_even_if_text_were_present():
    stopped = LLMResult(text="", requested_model="m", finish_reason=REASONING_STOPPED)
    assert stopped.reasoning_stopped and stopped.reasoning_exhausted and not stopped.truncated
