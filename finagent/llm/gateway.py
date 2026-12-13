"""LLM gateway for FinAgent Studio: the single access point to the model.

WP1 Step 3: live calls.
WP1 Step 4: structured JSON outputs with Pydantic validation and one repair.
WP1 Step 5: retries with backoff, readable errors, optional fallback model.
WP1 Step 6: live, record and replay modes with a file-based response cache.
WP1 Step 7: event logging of tokens, cost, latency and errors.
WP1 Step 8: truncation-aware repair (a cut-off reply gets twice the token limit).
WP4 code generation: optional reasoning effort (OpenRouter reasoning.effort), and a
reasoning-exhaustion recovery that never resends an identical request.
Reliability: streamed replies (the timeout is the silence between chunks, never the length of a reply),
Retry-After, retries of empty or interrupted replies, fewer output tokens when the provider rejects a request
for its size (context window, max_tokens, credits), and continuation of replies cut off at the output limit:
the cut-off text is kept and the model continues it. A reply is accepted only when it is complete.
Adaptive reasoning (finagent.llm.reasoning): a streamed call whose reasoning loops or runs far beyond what its effort
and task justify, with no answer, is stopped; complete_structured retries it with the same context and a lower effort.
Every call is logged with its provider, effort, reasoning, time to the first answer, retries and stop reason.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Sequence

from pydantic import BaseModel

from finagent.llm.cache import ResponseCache, request_key
from finagent.llm.config import MODEL_MAX_OUTPUT_TOKENS, PROJECT_ROOT, LLMConfig, load_config
from finagent.llm.events import EventLog
from finagent.llm.reasoning import ReasoningWatchdog, estimate_tokens, lower_effort
from finagent.llm.retry import (
    EmptyReplyError,
    ProviderStreamError,
    adapted_max_tokens,
    backoff_delays,
    describe_error,
    is_retryable,
    retry_delay,
    status_of,
)
from finagent.llm.structured import (
    StructuredOutputError,
    StructuredResult,
    T,
    json_instruction,
    parse_structured,
    repair_message,
    require_complete_json,
)
from finagent.llm.types import REASONING_STOPPED, ChatMessage, LLMResult, ReasoningEffort, Usage, _read

MAX_REPAIR_ATTEMPTS = 1  # blueprint: one repair prompt for an invalid reply, then FAILED
MAX_TOKENS_CEILING = MODEL_MAX_OUTPUT_TOKENS  # the provider's output limit; same upper bound as LLMConfig.max_tokens
MAX_CONTINUATIONS = 4    # a reply cut off at the output limit is continued up to this many times
MAX_TOKEN_ADJUSTMENTS = 2  # a request rejected for its size is resent with fewer output tokens at most this often
OVERLAP_MIN_CHARS = 12   # a continuation that repeats at least this much of the end of the reply is de-duplicated
OVERLAP_MAX_CHARS = 2000
DEFAULT_CACHE_DIR = PROJECT_ROOT / "llm_cache"  # development cache (git-ignored)
MAX_LOGGED_ERROR_CHARS = 300
TRUNCATION_REPAIR = (
    "Your previous reply was cut off because it reached the output limit. Continue it from exactly where it "
    "stopped: write only the remaining text, without repeating anything and without starting over, so that your "
    "previous reply followed by this one is the complete JSON object."
)
CONTINUATION_CONTEXT_CHARS = 200  # the end of the kept text, shown to the model
CONTINUATION_ANCHOR_CHARS = 30    # the part it repeats first; the repeat is cut off when the texts are joined


def continuation_request(partial: str) -> str:
    """The continuation message. Live finding (December 2026): a continuation that starts cold re-sends or drops
    the characters around the cut (a duplicated quote broke the JSON; a dropped space glued two words). So the model
    first repeats the last CONTINUATION_ANCHOR_CHARS characters exactly; join_continuation removes that repeat, and
    the text after it keeps its own spacing and quoting."""
    context = partial[-CONTINUATION_CONTEXT_CHARS:]
    anchor = partial[-CONTINUATION_ANCHOR_CHARS:]
    return (f"{TRUNCATION_REPAIR} Your reply so far ends with these characters (between the markers):\n"
            f"<<<{context}>>>\nStart your reply by repeating exactly these last {len(anchor)} characters:\n"
            f"<<<{anchor}>>>\nthen continue the JSON from there. Do not add code fences or any explanation.")


REASONING_REPAIR = (
    "Your previous reply used the whole output budget for reasoning and contained no answer. "
    "Think briefly, then reply with the complete JSON object only."
)
STALLED_REPAIR = (
    "Your previous attempt was stopped: it kept reasoning without starting the answer. Everything above is still "
    "valid. Reason concisely, do not revisit settled points, and start the JSON answer as soon as you can."
)
RECOVERY_EFFORT: ReasoningEffort = "low"          # widely supported; leaves most of the budget for the answer
# The lowest effort each kind of recovery goes to: an exhausted output limit lowers the effort to "low" and then
# raises the limit; a stopped call (unproductive reasoning, not a lack of room) can go down to no reasoning at all.
EXHAUSTION_FLOOR: ReasoningEffort = RECOVERY_EFFORT
STALL_FLOOR: ReasoningEffort = "none"


class GatewayError(RuntimeError):
    """Raised when a gateway call cannot be completed."""


class LLMCallError(GatewayError):
    """Raised when the provider call fails after the allowed retries."""

    def __init__(self, message: str, *, retryable: bool, attempts: int, status: int | None = None) -> None:
        super().__init__(message)
        self.retryable = retryable  # True: a temporary problem that did not go away
        self.attempts = attempts    # calls made to the provider for the last model tried
        self.status = status        # the provider's HTTP status, when there was one

    @property
    def model_unavailable(self) -> bool:
        """The model cannot serve this request for this account (HTTP 404: unknown model, or no provider endpoint
        allowed by the account's settings): another model may."""
        return self.status == 404


class CacheMissError(GatewayError):
    """Raised in replay mode when no recorded answer exists for a request."""


def result_from_response(response: Any, requested_model: str, latency_seconds: float) -> LLMResult:
    """Turn an OpenRouter chat completion (SDK object or dict) into an LLMResult."""
    choices = _read(response, "choices") or []
    if not choices:
        raise GatewayError("The model returned no choices.")
    first = choices[0]
    message = _read(first, "message")
    return LLMResult(
        text=_read(message, "content") or "",
        requested_model=requested_model,
        served_model=_read(response, "model"),
        finish_reason=_read(first, "finish_reason"),
        usage=Usage.from_api(_read(response, "usage")),
        latency_seconds=max(latency_seconds, 0.0),
    )


class LLMGateway:
    """Sends chat messages to the configured model and returns LLMResult objects."""

    def __init__(
        self,
        config: LLMConfig | None = None,
        client: Any | None = None,
        clock: Callable[[], float] = time.perf_counter,
        sleep: Callable[[float], None] = time.sleep,
        cache_dir: Path | str | None = None,
        event_log: EventLog | None = None,
    ) -> None:
        self.config = config if config is not None else load_config()
        self._client = client  # tests inject a fake client here
        self._clock = clock    # tests inject a fake clock here
        self._sleep = sleep    # tests inject a fake sleep so retries run instantly
        self.cache = ResponseCache(cache_dir if cache_dir is not None else DEFAULT_CACHE_DIR)
        self.event_log = event_log  # None: no logging (keeps tests and scripts file-free)

    def _get_client(self) -> Any:
        """Create the real OpenRouter client only when a live call needs it."""
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(
                base_url=self.config.base_url,
                api_key=self.config.require_api_key(),
                max_retries=0,  # the gateway owns retries
            )
        return self._client

    def complete(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        agent: str | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        purpose: str | None = None,
    ) -> LLMResult:
        """Send messages to the model and return its answer as an LLMResult.

        purpose (telemetry only): why the call is made, e.g. "answer", "continuation", "reasoning_recovery".

        reasoning_effort is sent as OpenRouter's reasoning.effort only when it is set;
        None keeps the provider's default, exactly as before.

        live:   call OpenRouter (with retries and fallback).
        record: call OpenRouter, then save the answer in the cache.
        replay: answer only from the cache; never call OpenRouter.
        Every call, successful or failed, is written to the event log if one is set.
        """
        if not messages:
            raise GatewayError("At least one message is required.")

        chosen_model = model or self.config.model
        payload = [m.model_dump() for m in messages]
        tokens = max_tokens or self.config.max_tokens
        temp = self.config.temperature if temperature is None else temperature
        key = request_key(chosen_model, payload, temp, tokens, reasoning_effort)

        try:
            if self.config.mode == "replay":
                result = self._replay(key, chosen_model)
            else:
                result = self._call_live(chosen_model, payload, tokens, temp, reasoning_effort)
                if self.config.mode == "record":
                    request = {
                        "model": chosen_model,
                        "messages": payload,
                        "temperature": temp,
                        "max_tokens": tokens,
                    }
                    if reasoning_effort is not None:
                        request["reasoning"] = {"effort": reasoning_effort}
                    self.cache.save(key, request, result)
        except Exception as exc:
            self._log_error(exc, agent=agent, key=key, model=chosen_model, effort=reasoning_effort, purpose=purpose)
            raise

        self._log_success(result, agent=agent, key=key, purpose=purpose)
        return result

    def _log_recovery(self, agent: str | None, recoveries: list[str], attempts: list[LLMResult], outcome: str) -> None:
        """One llm_recovery event when a stalled or exhausted call was retried: what was changed, and whether a valid
        answer came back ("recovered") or not ("failed")."""
        if self.event_log is None or not recoveries:
            return
        self.event_log.record_recovery(agent=agent, mode=self.config.mode,
                                       **_recovery_fields(recoveries, attempts, outcome))

    def _replay(self, key: str, chosen_model: str) -> LLMResult:
        """Return the recorded answer for this request, or raise CacheMissError."""
        cached = self.cache.load(key)
        if cached is None:
            raise CacheMissError(
                f"No recorded answer in replay mode for this request "
                f"(model {chosen_model}, key {key[:12]}). "
                "Run it once with FINAGENT_LLM_MODE=record."
            )
        return cached.model_copy(update={"from_cache": True})

    def _log_success(self, result: LLMResult, *, agent: str | None, key: str, purpose: str | None = None) -> None:
        if self.event_log is None:
            return
        usage = result.usage
        self.event_log.record(
            agent=agent,
            mode=self.config.mode,
            status="stopped" if result.reasoning_stopped else "ok",
            requested_model=result.requested_model,
            served_model=result.served_model,
            request_key=key[:12],
            from_cache=result.from_cache,
            finish_reason=result.finish_reason,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            reasoning_tokens=usage.reasoning_tokens,
            total_tokens=usage.total_tokens,
            recorded_cost_usd=usage.cost_usd,
            billed_cost_usd=0.0 if result.from_cache else usage.cost_usd,
            latency_seconds=None if result.from_cache else result.latency_seconds,
            purpose=purpose,
            reasoning_effort=result.reasoning_effort,
            provider=result.provider,
            generation_id=result.generation_id,
            reasoning_chars=result.reasoning_chars,
            first_answer_seconds=None if result.from_cache else result.first_answer_seconds,
            retries=result.retries,
            stop_reason=result.stop_reason,
            usage_estimated=result.usage_estimated,
        )

    def _log_error(self, exc: Exception, *, agent: str | None, key: str, model: str,
                   effort: ReasoningEffort | None = None, purpose: str | None = None) -> None:
        if self.event_log is None:
            return
        self.event_log.record(
            agent=agent,
            mode=self.config.mode,
            status="error",
            requested_model=model,
            request_key=key[:12],
            purpose=purpose,
            reasoning_effort=effort,
            retries=max(getattr(exc, "attempts", 1) - 1, 0),
            error_type=type(exc).__name__,
            error_message=str(exc)[:MAX_LOGGED_ERROR_CHARS],
        )

    def _call_live(
        self, chosen_model: str, payload: list[dict], tokens: int, temp: float,
        reasoning_effort: ReasoningEffort | None = None,
    ) -> LLMResult:
        """Call the chosen model; if it keeps failing temporarily, try the fallback."""
        candidates = [chosen_model]
        fallback = self.config.fallback_model
        if fallback and fallback != chosen_model:
            candidates.append(fallback)

        client = self._get_client()
        for index, model_name in enumerate(candidates):
            try:
                return self._call_with_retries(client, model_name, payload, tokens, temp, reasoning_effort)
            except LLMCallError as exc:
                is_last = index == len(candidates) - 1
                if (not exc.retryable and not exc.model_unavailable) or is_last:
                    raise  # permanent error, or nothing left to fall back to
        raise GatewayError("No model could be called.")  # safeguard; not reached

    def _call_with_retries(
        self,
        client: Any,
        model_name: str,
        payload: list[dict],
        max_tokens: int,
        temperature: float,
        reasoning_effort: ReasoningEffort | None = None,
    ) -> LLMResult:
        """Call one model, retrying temporary errors after 2, 4, 8 ... seconds (or the provider's Retry-After).

        A request rejected for its size (context window, max_tokens or credits) is sent again with the fewer
        output tokens the provider allows, without counting as a retry. An empty or interrupted reply is retried.
        """
        delays = backoff_delays(self.config.max_retries)
        total_attempts = len(delays) + 1
        extra = {"extra_body": {"reasoning": {"effort": reasoning_effort}}} if reasoning_effort else {}
        tokens, adjustments, attempt = max_tokens, 0, 0

        prompt_chars = sum(len(str(message.get("content") or "")) for message in payload)

        while True:
            attempt += 1
            start = self._clock()
            watchdog = ReasoningWatchdog.for_request(reasoning_effort, prompt_chars, start)
            try:
                result = self._request(client, model_name, payload, tokens, temperature, extra, start, watchdog)
                return result.model_copy(update={"retries": attempt - 1, "reasoning_effort": reasoning_effort})
            except GatewayError:
                raise                          # a malformed response (for example no choices): reported as it is
            except Exception as exc:
                adapted = adapted_max_tokens(exc, tokens) if adjustments < MAX_TOKEN_ADJUSTMENTS else None
                if adapted is not None:
                    adjustments += 1
                    tokens = adapted
                    attempt -= 1               # the same attempt, with output tokens the provider accepts
                    continue
                reason = describe_error(exc)
                if not is_retryable(exc):
                    raise LLMCallError(
                        f"{reason} [model {model_name}]; not retried",
                        retryable=False,
                        attempts=attempt,
                        status=status_of(exc),
                    ) from exc
                if attempt >= total_attempts:
                    raise LLMCallError(
                        f"{reason} [model {model_name}]; gave up after {attempt} attempts",
                        retryable=True,
                        attempts=attempt,
                        status=status_of(exc),
                    ) from exc
                self._sleep(retry_delay(exc, delays[attempt - 1]))

    def _request(self, client: Any, model_name: str, payload: list[dict], max_tokens: int, temperature: float,
                 extra: dict, start: float, watchdog: ReasoningWatchdog | None = None) -> LLMResult:
        """One provider request, streamed when configured; a client that answers with a complete response
        (no stream) is read the same way."""
        kwargs: dict[str, Any] = dict(model=model_name, messages=payload, max_tokens=max_tokens,
                                      temperature=temperature, timeout=self.config.timeout_seconds, **extra)
        if self.config.stream:
            kwargs.update(stream=True, stream_options={"include_usage": True})
        response = client.chat.completions.create(**kwargs)
        if _read(response, "choices") is not None:
            result = result_from_response(response, model_name, self._clock() - start)
        else:
            result = self._collect_stream(response, model_name, start, watchdog)
        if result.finish_reason == "error":
            raise ProviderStreamError("the provider ended the reply with an error")
        if result.is_empty and not result.truncated and not result.reasoning_stopped:
            raise EmptyReplyError(f"finish reason {result.finish_reason or 'none'}")
        return result

    def _collect_stream(self, stream: Any, model_name: str, start: float,
                        watchdog: ReasoningWatchdog | None = None) -> LLMResult:
        """Join a streamed reply; a provider error inside the stream raises ProviderStreamError.

        With a watchdog, the streamed reasoning is watched while no answer has started: an unproductive call is
        stopped (the stream is closed) and returned with finish reason REASONING_STOPPED, no text and estimated
        token counts. Such a result is never a valid answer."""
        parts: list[str] = []
        finish_reason = served = usage = provider = generation_id = stop_reason = None
        reasoning_chars = 0
        first_answer: float | None = None
        try:
            for chunk in stream:
                served = _read(chunk, "model") or served
                usage = _read(chunk, "usage") or usage
                provider = provider or _read(chunk, "provider")
                generation_id = generation_id or _read(chunk, "id")
                error = _read(chunk, "error")
                if error:
                    code = _read(error, "code")
                    raise ProviderStreamError(str(_read(error, "message") or "the provider reported an error"),
                                              status_code=code if isinstance(code, int) else None)
                for choice in _read(chunk, "choices") or []:
                    delta = _read(choice, "delta")
                    content = _read(delta, "content")
                    reasoning = _read(delta, "reasoning")
                    if isinstance(reasoning, str):
                        reasoning_chars += len(reasoning)
                    else:
                        reasoning = None
                    if content:
                        parts.append(content)
                    if (content or reasoning) and watchdog is not None:
                        now = self._clock()
                        if content and first_answer is None:
                            first_answer = now - start
                        watchdog.feed(reasoning, content, now)
                    finish_reason = _read(choice, "finish_reason") or finish_reason
                if watchdog is not None and not parts:
                    now = self._clock()
                    reason = watchdog.stop_reason(now)
                    if reason is not None:
                        stop_reason = f"{reason}: {watchdog.describe(reason, now)}"
                        break
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                close()
        latency = max(self._clock() - start, 0.0)
        telemetry = dict(provider=provider if isinstance(provider, str) else None,
                         generation_id=generation_id if isinstance(generation_id, str) else None,
                         reasoning_chars=reasoning_chars, first_answer_seconds=first_answer)
        if stop_reason is not None:
            tokens = estimate_tokens(reasoning_chars)
            return LLMResult(text="", requested_model=model_name, served_model=served, finish_reason=REASONING_STOPPED,
                             usage=Usage(completion_tokens=tokens, reasoning_tokens=tokens, total_tokens=tokens),
                             latency_seconds=latency, stop_reason=stop_reason, usage_estimated=True, **telemetry)
        return LLMResult(text="".join(parts), requested_model=model_name, served_model=served,
                         finish_reason=finish_reason, usage=Usage.from_api(usage), latency_seconds=latency, **telemetry)

    def complete_structured(
        self,
        messages: Sequence[ChatMessage],
        schema: type[T],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        repair_attempts: int = 1,
        agent: str | None = None,
        reasoning_effort: ReasoningEffort | None = None,
    ) -> StructuredResult[T]:
        """Ask for JSON matching schema; validate it; continue a cut-off reply; repair at most once.

        - Cut off at the output limit with text: the text is kept and the model continues it (up to
          MAX_CONTINUATIONS times), each continuation with twice the limit (up to MAX_TOKENS_CEILING). The joined
          reply is used only once it is complete; a reply that hit the limit is never accepted unless it is one
          complete JSON value (an inner object of a cut-off reply never counts).
        - Reasoning exhausted (length limit reached, no visible answer): the reasoning effort is lowered one step
          (high -> medium -> low; the provider's default straight to low), then the limit doubles on each further
          attempt (up to MAX_CONTINUATIONS times, never beyond MAX_TOKENS_CEILING).
        - Reasoning stopped by the watchdog (a loop, or far more reasoning than the effort and task justify, with no
          answer): the same conversation is sent again with the effort one step lower (down to "none") and a short
          note to answer sooner. Approved context and the steps of the agent's run are part of the messages: nothing
          is lost. Each recovery is logged as an llm_recovery event with its outcome.
        - Otherwise invalid: one repair with a message describing the validation error (blueprint rule).
        No step ever repeats an identical request.
        """
        if not messages:
            raise GatewayError("At least one message is required.")
        if not (isinstance(schema, type) and issubclass(schema, BaseModel)):
            raise GatewayError("schema must be a Pydantic model class.")

        # Never more than the blueprint maximum, never negative
        repairs_left = max(0, min(repair_attempts, MAX_REPAIR_ATTEMPTS))

        call_tokens = max_tokens  # None means the config default
        effort = reasoning_effort
        root = [ChatMessage(role="system", content=json_instruction(schema)), *messages]  # what the reply answers
        conversation = root
        attempts: list[LLMResult] = []
        last_error: StructuredOutputError | None = None
        partial = ""              # the reply so far while it is being continued
        continuations = 0
        attempt_tokens = call_tokens or self.config.max_tokens
        purpose = "answer"
        recoveries: list[str] = []   # how each stalled or exhausted call was recovered (telemetry)

        while True:
            attempt_tokens = call_tokens or self.config.max_tokens  # the budget this call really gets
            result = self.complete(
                conversation,
                model=model,
                max_tokens=call_tokens,
                temperature=temperature,
                agent=agent,
                reasoning_effort=effort,
                purpose=purpose,
            )
            attempts.append(result)
            text = join_continuation(partial, result.text) if partial else result.text
            candidates = [text, result.text] if partial else [text]
            value, last_error = _first_valid(candidates, schema, complete_only=result.truncated)
            if value is not None:
                self._log_recovery(agent, recoveries, attempts, "recovered")
                return StructuredResult(value=value, attempts=tuple(attempts))

            if result.reasoning_exhausted:
                # A reasoning problem, not a formatting error: lower the effort first; an exhausted limit then gets
                # more room each time (like a cut-off reply). Stop when nothing can change (never an identical
                # request).
                if continuations >= MAX_CONTINUATIONS:
                    break
                current = call_tokens or self.config.max_tokens
                if result.reasoning_stopped:
                    lower, repair = lower_effort(effort, STALL_FLOOR), STALLED_REPAIR
                    if lower is None:
                        break
                    effort = lower
                    recoveries.append(f"stopped ({result.stop_reason.split(':')[0]}) -> effort {effort}")
                else:
                    lower, repair = lower_effort(effort, EXHAUSTION_FLOOR), REASONING_REPAIR
                    if lower is not None:
                        effort = lower
                        recoveries.append(f"output limit used by reasoning -> effort {effort}")
                    elif current < MAX_TOKENS_CEILING:
                        call_tokens = min(current * 2, MAX_TOKENS_CEILING)
                        recoveries.append(f"output limit used by reasoning -> {call_tokens} tokens")
                    else:
                        break
                continuations += 1
                purpose = "reasoning_recovery"
                if not partial:           # nothing visible yet: ask for the answer (the reply so far is kept otherwise)
                    conversation = [*root, ChatMessage(role="assistant", content="(empty reply)"),
                                    ChatMessage(role="user", content=repair)]
                continue

            if result.truncated and text.strip():
                if continuations >= MAX_CONTINUATIONS:
                    break
                purpose = "continuation"
                continuations += 1
                partial = text
                call_tokens = min((call_tokens or self.config.max_tokens) * 2, MAX_TOKENS_CEILING)
                conversation = [*root, ChatMessage(role="assistant", content=partial),
                                ChatMessage(role="user", content=continuation_request(partial))]
                continue

            if repairs_left == 0:
                break
            repairs_left -= 1
            purpose = "repair"
            partial = ""
            root = conversation = [*root, ChatMessage(role="assistant", content=text or "(empty reply)"),
                                   ChatMessage(role="user", content=repair_message(last_error))]

        calls = f"{len(attempts)} attempt(s)"
        self._log_recovery(agent, recoveries, attempts, "failed")
        if attempts[-1].reasoning_stopped:
            raise StructuredOutputError(
                f"No valid JSON after {calls}: the model kept reasoning without answering, also at reasoning effort "
                f"{effort or 'default'} (last attempt stopped: {attempts[-1].stop_reason}).",
                attempts=attempts,
            )
        if attempts[-1].reasoning_exhausted:
            raise StructuredOutputError(
                f"No valid JSON after {calls}: the model used its whole output budget "
                f"({attempt_tokens} tokens) for reasoning and returned no answer.",
                attempts=attempts,
            )
        if attempts[-1].truncated:
            # A reply cut off mid-JSON can still contain a complete inner object; its validation error
            # (for example "action: Field required") would hide the real problem, so report the cut-off.
            raise StructuredOutputError(
                f"No valid JSON after {calls}: the reply was still cut off at the {attempt_tokens}-token "
                f"limit after {continuations} continuation(s), so it was not used.",
                attempts=attempts,
            )
        raise StructuredOutputError(
            f"No valid JSON after {calls}: {last_error}",
            attempts=attempts,
        )


def _recovery_fields(recoveries: list[str], attempts: list[LLMResult], outcome: str) -> dict:
    return dict(outcome=outcome, steps=recoveries, attempts=len(attempts),
                reasoning_tokens=sum(a.usage.reasoning_tokens for a in attempts),
                seconds=round(sum(a.latency_seconds for a in attempts), 1),
                efforts=[a.reasoning_effort for a in attempts])


def join_continuation(previous: str, piece: str) -> str:
    """The reply so far followed by its continuation, without a repeated overlap or a re-opened code fence."""
    if not piece:
        return previous
    stripped = piece.lstrip()
    if stripped.startswith("```") and not previous.rstrip().endswith("```"):
        piece = stripped.split("\n", 1)[1] if "\n" in stripped else ""
    longest = min(len(previous), len(piece), OVERLAP_MAX_CHARS)
    for size in range(longest, OVERLAP_MIN_CHARS - 1, -1):
        if previous.endswith(piece[:size]):
            return previous + piece[size:]
    # The repeated end often differs only in how it is written: a real line break or tab where the reply had the
    # JSON escape \n or \t, or a different number of spaces (found in End-to-End Trial #1: the repeat was appended
    # as new text, duplicating a line of generated code). Compare a canonical form instead; at the seam the
    # continuation's own spaces win.
    before, _ = _canonical(previous[-2 * OVERLAP_MAX_CHARS:])
    after, starts = _canonical(piece[:2 * OVERLAP_MAX_CHARS])
    for size in range(min(len(before), len(after)), OVERLAP_MIN_CHARS - 1, -1):
        if before.endswith(after[:size]):
            if after[size - 1] == " ":           # the overlap ends in spaces: keep the continuation's spaces
                return previous.rstrip(" ") + piece[starts[size - 1]:]
            return previous + piece[starts[size] if size < len(starts) else len(piece):]
    return previous + piece


def _canonical(text: str) -> tuple[str, list[int]]:
    """Text for locating an overlap: real line breaks and tabs written as their JSON escapes, every run of spaces as
    one space; with the index in `text` where each canonical character comes from."""
    chars: list[str] = []
    starts: list[int] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == " ":
            chars.append(" ")
            starts.append(index)
            while index < len(text) and text[index] == " ":
                index += 1
            continue
        if char == "\r" and text[index + 1:index + 2] == "\n":
            index += 1
            continue
        escaped = {"\n": "\\n", "\t": "\\t"}.get(char, char)
        chars.extend(escaped)
        starts.extend([index] * len(escaped))
        index += 1
    return "".join(chars), starts


def _first_valid(candidates: list[str], schema: type[T], complete_only: bool) -> tuple[T | None, StructuredOutputError]:
    """The first candidate that validates; with complete_only (the reply hit the output limit), only a candidate
    that is exactly one complete JSON value counts."""
    first_error: StructuredOutputError | None = None
    for candidate in candidates:
        try:
            if complete_only:
                require_complete_json(candidate)
            return parse_structured(candidate, schema), None  # type: ignore[return-value]
        except StructuredOutputError as exc:
            first_error = first_error or exc
    return None, first_error  # type: ignore[return-value]
