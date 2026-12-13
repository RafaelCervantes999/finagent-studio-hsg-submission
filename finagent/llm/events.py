"""Event log for the FinAgent Studio LLM gateway.

Every gateway call becomes one JSON line in events.jsonl: which agent called,
which model answered, tokens, cost and latency, or the error.
Replayed answers keep their original token counts and cost as metadata,
but their billed cost is zero because no API call was made.
A call the gateway stopped for unproductive reasoning has status "stopped" (tokens estimated, cost unknown: the
provider's dashboard and the key's budget show the real spend). A retried stalled or exhausted call adds one
llm_recovery event with its outcome.
This module makes no network calls.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class LLMEvent(BaseModel):
    """One gateway call, successful or failed."""

    model_config = ConfigDict(frozen=True)

    timestamp: str                            # ISO 8601, UTC
    event: Literal["llm_call"] = "llm_call"
    agent: str | None = None
    mode: str
    status: Literal["ok", "error", "stopped"]
    requested_model: str
    served_model: str | None = None
    request_key: str                          # first 12 characters of the cache fingerprint
    from_cache: bool = False
    finish_reason: str | None = None
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    recorded_cost_usd: float | None = None    # cost reported when the answer was produced
    billed_cost_usd: float | None = None      # cost spent by this call: 0.0 for replay
    latency_seconds: float | None = None      # live calls only
    error_type: str | None = None
    error_message: str | None = None
    # Adaptive reasoning telemetry (absent in events written before it)
    purpose: str | None = None                # answer, continuation, reasoning_recovery or repair
    reasoning_effort: str | None = None
    provider: str | None = None
    generation_id: str | None = None
    reasoning_chars: int = Field(default=0, ge=0)
    first_answer_seconds: float | None = None
    retries: int = Field(default=0, ge=0)
    stop_reason: str | None = None
    usage_estimated: bool = False


class RecoveryEvent(BaseModel):
    """A stalled or exhausted call that was retried with a lower effort or more room, and how it ended."""

    model_config = ConfigDict(frozen=True)

    timestamp: str
    event: Literal["llm_recovery"] = "llm_recovery"
    agent: str | None = None
    mode: str
    outcome: Literal["recovered", "failed"]
    steps: list[str] = Field(default_factory=list)       # e.g. "stopped (reasoning_allowance) -> effort medium"
    attempts: int = Field(default=0, ge=0)
    efforts: list[str | None] = Field(default_factory=list)
    reasoning_tokens: int = Field(default=0, ge=0)
    seconds: float = Field(default=0.0, ge=0)


class UsageSummary(BaseModel):
    """Totals over a set of events, e.g. one day or one showcase."""

    calls: int = 0
    live_calls: int = 0
    cache_hits: int = 0
    errors: int = 0
    stopped: int = 0                          # calls stopped for unproductive reasoning (also counted as live calls)
    retries: int = 0                          # provider calls repeated after a temporary error
    live_tokens: int = 0
    live_reasoning_tokens: int = 0
    replayed_tokens: int = 0
    billed_cost_usd: float = 0.0
    avoided_cost_usd: float = 0.0
    average_live_latency_seconds: float | None = None


def summarize(events: Iterable[LLMEvent], day: str | None = None) -> UsageSummary:
    """Add up events; day like '2026-11-08' keeps only that UTC day."""
    calls = live = hits = errors = stopped = retries = 0
    live_tokens = live_reasoning = replayed = 0
    billed = avoided = 0.0
    latencies: list[float] = []

    for event in events:
        if day is not None and not event.timestamp.startswith(day):
            continue
        calls += 1
        retries += event.retries
        if event.status == "error":
            errors += 1
            continue
        if event.from_cache:
            hits += 1
            replayed += event.total_tokens
            avoided += event.recorded_cost_usd or 0.0
        else:
            live += 1
            stopped += event.status == "stopped"
            live_tokens += event.total_tokens
            live_reasoning += event.reasoning_tokens
            billed += event.billed_cost_usd or 0.0
            if event.latency_seconds is not None:
                latencies.append(event.latency_seconds)

    return UsageSummary(
        calls=calls,
        live_calls=live,
        cache_hits=hits,
        errors=errors,
        stopped=stopped,
        retries=retries,
        live_tokens=live_tokens,
        live_reasoning_tokens=live_reasoning,
        replayed_tokens=replayed,
        billed_cost_usd=billed,
        avoided_cost_usd=avoided,
        average_live_latency_seconds=(sum(latencies) / len(latencies)) if latencies else None,
    )


class EventLog:
    """Append-only events.jsonl file: one JSON object per line."""

    def __init__(self, path: Path | str, now: Callable[[], datetime] | None = None) -> None:
        self.path = Path(path)
        self._now = now or (lambda: datetime.now(timezone.utc))  # tests inject a fixed clock

    def record(self, **fields) -> LLMEvent:
        """Validate one event, stamp it with the current UTC time, and append it."""
        event = LLMEvent(timestamp=self._now().isoformat(timespec="seconds"), **fields)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(event.model_dump_json() + "\n")
        return event

    def record_recovery(self, **fields) -> RecoveryEvent:
        event = RecoveryEvent(timestamp=self._now().isoformat(timespec="seconds"), **fields)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(event.model_dump_json() + "\n")
        return event

    def recoveries(self) -> list[RecoveryEvent]:
        """All llm_recovery events, oldest first."""
        if not self.path.exists():
            return []
        found = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if '"llm_recovery"' not in line:
                continue
            try:
                found.append(RecoveryEvent.model_validate_json(line))
            except ValidationError:
                continue
        return found

    def read(self) -> list[LLMEvent]:
        """All readable events; a damaged line (e.g. after a crash) is skipped."""
        if not self.path.exists():
            return []
        events = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                events.append(LLMEvent.model_validate_json(line))
            except ValidationError:
                continue
        return events

    def summary(self, day: str | None = None) -> UsageSummary:
        return summarize(self.read(), day=day)
    