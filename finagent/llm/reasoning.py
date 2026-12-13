"""Adaptive reasoning: how much a model may think before it must answer, and how a stalled call recovers.

Live finding (End-to-End Trial #1, December 2026): the Tester's first call at effort "high" (DeepSeek V4.1 Flash via
OpenRouter) streamed 384,000 reasoning tokens for 809 s and no answer; three re-runs of the same request answered after
18,000-31,000 reasoning tokens (52-123 s). Across the trial, every productive call reasoned at most 31,000 tokens.
OpenRouter's reasoning.max_tokens is only a hint for this model (a limit of 1,000 gave 2,296 reasoning tokens), so
the only reliable control is on our side: the reasoning is streamed, and the gateway watches it.

The watchdog never limits the answer itself: max_tokens stays at the provider's full output capacity. It stops a call
only while no answer has started and the reasoning is clearly unproductive:
  - a loop: the reasoning repeats the same passage word for word (spacing aside) at least 3 times, over at least
    LOOP_MIN_SPAN_CHARS characters (a table of test data whose rows differ only in their numbers is not a loop);
  - an allowance: the reasoning exceeds what the effort and the size of the task justify (several times the most a
    productive call needed), or runs for too long without any answer.
The caller then retries with the same context and a lower effort (high -> medium -> low ...); nothing is lost.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from finagent.llm.types import ReasoningEffort

EFFORT_ORDER: tuple[ReasoningEffort, ...] = ("max", "xhigh", "high", "medium", "low", "minimal", "none")

# Reasoning tokens allowed before the answer starts, per effort, plus PROMPT_FACTOR tokens per prompt token (a bigger
# task may need more thinking). High: 64,000 + 2 x 12,000 = 88,000 for the Tester's task, about 3 times the most any
# productive call used in Trial #1.
REASONING_ALLOWANCE: dict[ReasoningEffort | None, int] = {
    "max": 160_000, "xhigh": 128_000, "high": 64_000, "medium": 32_000, "low": 16_000, "minimal": 8_000,
    "none": 8_000, None: 64_000,                         # None: the provider's default effort
}
PROMPT_FACTOR = 2
# Seconds without any answer; the token allowance usually stops a loop much earlier (providers stream 240-480
# reasoning tokens per second). This one covers slow providers and reasoning that is not streamed.
NO_ANSWER_SECONDS: dict[ReasoningEffort | None, float] = {
    "max": 1500.0, "xhigh": 1200.0, "high": 900.0, "medium": 600.0, "low": 420.0, "minimal": 300.0, "none": 300.0,
    None: 900.0,
}
CHARS_PER_TOKEN = 4.0              # measured 3.6-5.1 on streamed DeepSeek reasoning; an estimate only
LOOP_PROBE_CHARS = 200             # the end of the reasoning that is searched for earlier
LOOP_MIN_SPAN_CHARS = 6_000        # a loop must cover at least this much text ...
LOOP_MIN_REPEATS = 3               # ... and repeat at least this often
LOOP_CHECK_EVERY_CHARS = 4_000     # how often (in new reasoning characters) the loop check runs
LOOP_WINDOW_CHARS = 96_000         # normalised reasoning kept for the check

STOP_LOOP = "reasoning_loop"
STOP_ALLOWANCE = "reasoning_allowance"
STOP_TIME = "no_answer_time"


def estimate_tokens(chars: int) -> int:
    return math.ceil(chars / CHARS_PER_TOKEN)


def reasoning_allowance(effort: ReasoningEffort | None, prompt_chars: int) -> int:
    """Reasoning tokens allowed before the answer starts, for this effort and this size of task."""
    return REASONING_ALLOWANCE.get(effort, REASONING_ALLOWANCE[None]) + PROMPT_FACTOR * estimate_tokens(prompt_chars)


def lower_effort(effort: ReasoningEffort | None, floor: ReasoningEffort) -> ReasoningEffort | None:
    """The next lower effort, never below floor; None when effort is already at or below the floor.
    The provider's default (None) is treated as unknown and lowered straight to "low" (or the floor if lower)."""
    if effort is None:
        return "low" if EFFORT_ORDER.index("low") <= EFFORT_ORDER.index(floor) else floor
    index = EFFORT_ORDER.index(effort)
    if index >= EFFORT_ORDER.index(floor):
        return None
    return EFFORT_ORDER[index + 1]


_SPACE = re.compile(r"\s+")


def normalise(text: str) -> str:
    """Spacing does not make a repeated passage new."""
    return _SPACE.sub(" ", text)


def loop_period(text: str) -> int | None:
    """The period of a loop at the end of text, or None: the last p characters repeat at least
    max(LOOP_MIN_REPEATS, LOOP_MIN_SPAN_CHARS / p) times in a row."""
    if len(text) < max(LOOP_MIN_SPAN_CHARS, LOOP_PROBE_CHARS * LOOP_MIN_REPEATS):
        return None
    probe = text[-LOOP_PROBE_CHARS:]
    position = text.rfind(probe, 0, len(text) - 1)
    while position != -1:
        period = len(text) - LOOP_PROBE_CHARS - position
        repeats = max(LOOP_MIN_REPEATS, math.ceil(LOOP_MIN_SPAN_CHARS / period))
        span = period * repeats
        if span <= len(text):
            tail = text[-span:]
            if tail[:-period] == tail[period:]:
                return period
        position = text.rfind(probe, 0, position + LOOP_PROBE_CHARS - 1)
    return None


@dataclass
class ReasoningWatchdog:
    """Watches one streamed reply. feed() the reasoning and answer deltas; stop_reason() says when to stop."""

    allowance_tokens: int
    allowance_seconds: float
    start: float
    reasoning_chars: int = 0
    answer_started_at: float | None = None
    loop_period: int | None = None
    _window: str = field(default="", repr=False)
    _next_check: int = field(default=LOOP_CHECK_EVERY_CHARS, repr=False)

    @classmethod
    def for_request(cls, effort: ReasoningEffort | None, prompt_chars: int, start: float) -> "ReasoningWatchdog":
        return cls(allowance_tokens=reasoning_allowance(effort, prompt_chars),
                   allowance_seconds=NO_ANSWER_SECONDS.get(effort, NO_ANSWER_SECONDS[None]), start=start)

    @property
    def reasoning_tokens(self) -> int:
        return estimate_tokens(self.reasoning_chars)

    def feed(self, reasoning: str | None, answer: str | None, now: float) -> None:
        if answer and self.answer_started_at is None:
            self.answer_started_at = now
        if reasoning:
            self.reasoning_chars += len(reasoning)
            if self.answer_started_at is None:
                self._window = (self._window + normalise(reasoning))[-LOOP_WINDOW_CHARS:]

    def stop_reason(self, now: float) -> str | None:
        """Why the call should stop now, or None. Never once the answer has started."""
        if self.answer_started_at is not None:
            return None
        if self.reasoning_chars >= self._next_check:
            self._next_check = self.reasoning_chars + LOOP_CHECK_EVERY_CHARS
            self.loop_period = loop_period(self._window)
            if self.loop_period is not None:
                return STOP_LOOP
        if self.reasoning_tokens > self.allowance_tokens:
            return STOP_ALLOWANCE
        if now - self.start > self.allowance_seconds:
            return STOP_TIME
        return None

    def describe(self, reason: str, now: float) -> str:
        seconds = now - self.start
        if reason == STOP_LOOP:
            return (f"the reasoning repeated the same {self.loop_period}-character passage over and over "
                    f"(about {self.reasoning_tokens} reasoning tokens, {seconds:.0f} s, no answer)")
        if reason == STOP_ALLOWANCE:
            return (f"about {self.reasoning_tokens} reasoning tokens without an answer, over the allowance of "
                    f"{self.allowance_tokens} for this effort and task ({seconds:.0f} s)")
        return f"no answer after {seconds:.0f} s (allowance {self.allowance_seconds:.0f} s)"
