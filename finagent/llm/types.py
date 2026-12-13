"""Data types returned by the FinAgent Studio LLM gateway.

ChatMessage  - one message sent to the model
Usage        - tokens and cost of a call, as reported by OpenRouter
LLMResult    - everything an agent gets back from one call
This module makes no network calls.
"""
from __future__ import annotations

from typing import Any, Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["system", "user", "assistant"]

# OpenRouter's unified reasoning control (request field reasoning.effort). None = provider default.
ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]
# finish_reason of a call the gateway stopped because its reasoning was unproductive (never sent by a provider)
REASONING_STOPPED = "reasoning_stopped"


def _read(obj: Any, name: str, default: Any = None) -> Any:
    """Read a field from an SDK object or from a plain dict (replay cache)."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


class ChatMessage(BaseModel):
    """One message in a conversation with the model."""

    model_config = ConfigDict(frozen=True)

    role: Role
    content: str


class Usage(BaseModel):
    """Token counts and cost of one call (or a sum of several calls)."""

    model_config = ConfigDict(frozen=True)

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)

    @classmethod
    def from_api(cls, raw: Any) -> "Usage":
        """Build Usage from OpenRouter's usage object or an equivalent dict.

        Missing values become 0 (tokens) or None (cost).
        """
        details = _read(raw, "completion_tokens_details")
        return cls(
            prompt_tokens=_read(raw, "prompt_tokens", 0) or 0,
            completion_tokens=_read(raw, "completion_tokens", 0) or 0,
            reasoning_tokens=_read(details, "reasoning_tokens", 0) or 0,
            total_tokens=_read(raw, "total_tokens", 0) or 0,
            cost_usd=_read(raw, "cost"),
        )

    @property
    def visible_output_tokens(self) -> int:
        """Completion tokens that were not hidden reasoning (never negative)."""
        return max(self.completion_tokens - self.reasoning_tokens, 0)

    def __add__(self, other: "Usage") -> "Usage":
        if not isinstance(other, Usage):
            return NotImplemented
        if self.cost_usd is None and other.cost_usd is None:
            cost = None
        else:
            cost = (self.cost_usd or 0.0) + (other.cost_usd or 0.0)
        return Usage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
            cost_usd=cost,
        )

    @classmethod
    def total(cls, usages: Iterable["Usage"]) -> "Usage":
        """Sum the usage of several calls, e.g. for a daily budget total."""
        result = cls()
        for usage in usages:
            result = result + usage
        return result


class LLMResult(BaseModel):
    """What an agent receives back from one gateway call."""

    model_config = ConfigDict(frozen=True)

    text: str
    requested_model: str
    served_model: str | None = None
    finish_reason: str | None = None
    usage: Usage = Field(default_factory=Usage)
    latency_seconds: float = Field(default=0.0, ge=0)
    from_cache: bool = False
    # Telemetry of a streamed call (defaults when unknown, e.g. a recorded answer)
    provider: str | None = None               # the OpenRouter provider that served the call
    generation_id: str | None = None          # OpenRouter's id of the generation
    reasoning_effort: str | None = None       # the effort requested (None: the provider's default)
    reasoning_chars: int = Field(default=0, ge=0)          # streamed reasoning text, in characters
    first_answer_seconds: float | None = None  # from the request to the first character of the answer
    retries: int = Field(default=0, ge=0)     # provider calls repeated after a temporary error
    stop_reason: str | None = None            # why the gateway stopped an unproductive call (finish REASONING_STOPPED)
    usage_estimated: bool = False             # tokens estimated from the streamed text: the call was stopped early

    @property
    def truncated(self) -> bool:
        """True when the model stopped because it reached max_tokens."""
        return self.finish_reason == "length"

    @property
    def is_empty(self) -> bool:
        """True when the answer contains no visible text."""
        return not self.text.strip()

    @property
    def reasoning_stopped(self) -> bool:
        """True when the gateway stopped the call because it reasoned unproductively (see finagent.llm.reasoning)."""
        return self.finish_reason == REASONING_STOPPED

    @property
    def reasoning_exhausted(self) -> bool:
        """True when the length limit was reached, or the call was stopped, before any visible answer was written.

        Reasoning tokens count against max_tokens, so a model can spend the whole budget
        thinking and return nothing. That is not a formatting error: resending the same
        request would fail the same way.
        """
        return (self.truncated or self.reasoning_stopped) and self.is_empty
    