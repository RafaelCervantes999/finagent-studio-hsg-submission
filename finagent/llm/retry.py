"""Retry policy for the FinAgent Studio LLM gateway.

Decides which provider errors are temporary (worth retrying), how long to wait, when a rejected request can be
sent again with fewer output tokens (context window, max_tokens or credit limits), and how to describe an error
in plain language. Messages never include request content or credentials. This module makes no network calls.
"""
from __future__ import annotations

import re

import openai

# HTTP status codes that usually mean "try again later"
RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524, 529}
MAX_DELAY_SECONDS = 60.0
MAX_RETRY_AFTER_SECONDS = 120.0       # a provider's Retry-After is honoured up to this long
MIN_ADAPTED_TOKENS = 4096             # below this an adapted request could not produce a useful answer
CONTEXT_MARGIN_TOKENS = 1024          # head room when the output is fitted into the context window
MAX_DETAIL_CHARS = 200


class ProviderStreamError(RuntimeError):
    """An error the provider reported inside a streamed reply (after the HTTP status was already 200)."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class EmptyReplyError(RuntimeError):
    """The provider ended a reply with no text and no length limit reached (a dropped or failed generation)."""


def _transport_error(exc: BaseException, kind: str) -> bool:
    """True for the HTTP library's own timeout or transport errors (raised while a stream is read), whichever
    httpx package the SDK uses; recognised by class, without importing it."""
    names = {"timeout": ("TimeoutException",), "transport": ("TransportError", "TimeoutException")}[kind]
    return any(cls.__module__.split(".")[0].startswith("httpx") and cls.__name__ in names
               for cls in type(exc).__mro__)


def status_of(exc: BaseException) -> int | None:
    """HTTP status code carried by a provider error, if any."""
    code = getattr(exc, "status_code", None)
    return code if isinstance(code, int) else None


def provider_detail(exc: BaseException) -> str:
    """The provider's own error message (no request content), shortened; empty when there is none."""
    body = getattr(exc, "body", None)
    message = None
    if isinstance(body, dict):
        error = body.get("error") if isinstance(body.get("error"), dict) else body
        message = error.get("message") if isinstance(error, dict) else None
    if not message and isinstance(exc, ProviderStreamError):
        message = str(exc)
    if not message:
        message = getattr(exc, "message", None)
    return " ".join(str(message).split())[:MAX_DETAIL_CHARS] if message else ""


def _text(exc: BaseException) -> str:
    return f"{provider_detail(exc)} {getattr(exc, 'message', '')} {exc}"


def is_context_overflow(exc: BaseException) -> bool:
    return bool(re.search(r"context (length|window)|too many tokens|prompt is too long|reduce the length",
                          _text(exc), re.IGNORECASE))


def is_retryable(exc: BaseException) -> bool:
    """True for temporary problems: rate limits, server errors, timeouts, network drops, dropped streams."""
    if isinstance(exc, EmptyReplyError):
        return True
    code = status_of(exc)
    if code is not None:
        return code in RETRYABLE_STATUS
    if isinstance(exc, ProviderStreamError):
        return True                    # a provider error mid-stream without a status: try again
    return (isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError, TimeoutError, ConnectionError))
            or _transport_error(exc, "transport"))


def adapted_max_tokens(exc: BaseException, max_tokens: int) -> int | None:
    """Fewer output tokens that let a rejected request through, or None when that is not the problem.

    - HTTP 402 "... can only afford N": N tokens (the request is otherwise fine).
    - context window: the window minus the prompt, from the provider's numbers.
    - max_tokens above the model's own limit: that limit.
    Never below MIN_ADAPTED_TOKENS: a smaller answer would be cut off anyway.
    """
    code = status_of(exc)
    text = _text(exc)
    candidate = None
    if code == 402:
        match = re.search(r"can only afford (\d+)", text)
        candidate = int(match.group(1)) if match else None
    elif code in (400, 413, 422) or isinstance(exc, ProviderStreamError):
        window = re.search(r"maximum context length is (\d+) tokens", text, re.IGNORECASE)
        prompt = re.search(r"(\d+) (?:tokens )?(?:of|in the) (?:text )?input", text, re.IGNORECASE)
        limit = re.search(r"max(?:imum)?[_ ](?:completion[_ ])?tokens?\b[^0-9]{0,40}?(?:<=|at most|maximum(?: of)?|"
                          r"limit(?: of| is)?|cannot exceed|must be less than or equal to)\s*(\d+)",
                          text, re.IGNORECASE)
        if window and prompt:
            candidate = int(window.group(1)) - int(prompt.group(1)) - CONTEXT_MARGIN_TOKENS
        elif limit:
            candidate = int(limit.group(1))
    if candidate is None or candidate < MIN_ADAPTED_TOKENS or candidate >= max_tokens:
        return None
    return candidate


def describe_error(exc: BaseException) -> str:
    """Plain-language description of a provider error, with what to do about it."""
    code = status_of(exc)
    detail = provider_detail(exc)
    suffix = f": {detail}" if detail else ""
    if isinstance(exc, EmptyReplyError):
        return f"the provider returned an empty reply{suffix}"
    if code in (402, 403) and re.search(r"budget|credit|spend", detail, re.IGNORECASE):
        return (f"the OpenRouter budget for this API key is used up (HTTP {code}){suffix}. Nothing was lost; run it "
                "again after the budget resets, or ask the account's administrator to raise it")
    if code == 404 and re.search(r"guardrail", detail, re.IGNORECASE):
        return (f"this model is not allowed for this API key (HTTP 404){suffix}. Set FINAGENT_MODEL to a model the "
                "key may use")
    if code in (400, 413, 422) and is_context_overflow(exc):
        return (f"the request is larger than the model's context window (HTTP {code}){suffix}. Shorten the "
                "instruction or split the work")
    if code == 400:
        return f"request rejected by the provider (HTTP 400){suffix}"
    if code == 401:
        return "authentication failed (HTTP 401): check OPENROUTER_API_KEY in .env"
    if code == 402:
        return (f"API credits or daily budget exhausted (HTTP 402){suffix}. Add credits on OpenRouter, then run "
                "it again")
    if code == 403:
        return f"access denied by the provider (HTTP 403){suffix}"
    if code == 404:
        return (f"model or endpoint not available (HTTP 404){suffix}. Check FINAGENT_MODEL, and the provider and "
                "privacy settings of your OpenRouter account")
    if code == 429:
        return "rate limit reached (HTTP 429)"
    if code is not None and code >= 500:
        return f"provider server error (HTTP {code})"
    if code is not None:
        return f"provider returned HTTP {code}{suffix}"
    if isinstance(exc, ProviderStreamError):
        return f"the provider interrupted the reply{suffix}"
    if isinstance(exc, (openai.APITimeoutError, TimeoutError)) or _transport_error(exc, "timeout"):
        return "the request timed out (no data from the provider for too long)"
    if isinstance(exc, (openai.APIConnectionError, ConnectionError)) or _transport_error(exc, "transport"):
        return "network connection to OpenRouter failed"
    return f"unexpected error ({type(exc).__name__})"


def backoff_delays(max_retries: int, base: float = 2.0) -> list[float]:
    """Waiting times before each retry: 2, 4, 8, ... seconds, capped at 60."""
    return [min(base * (2**i), MAX_DELAY_SECONDS) for i in range(max(max_retries, 0))]


def retry_delay(exc: BaseException, default: float) -> float:
    """The provider's Retry-After (seconds) when it sent one, else the backoff delay."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    value = headers.get("retry-after") if headers is not None else None
    try:
        seconds = float(value) if value is not None else None
    except (TypeError, ValueError):
        seconds = None
    if seconds is None or seconds < 0:
        return default
    return min(max(seconds, default), MAX_RETRY_AFTER_SECONDS)
