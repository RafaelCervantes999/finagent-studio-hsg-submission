"""Structured JSON outputs for the FinAgent Studio LLM gateway.

Turns a model reply into a validated Pydantic object:
1. extract the JSON (tolerates code fences and surrounding prose),
2. validate it against a Pydantic schema,
3. describe errors briefly so the gateway can send one repair prompt.
This module makes no network calls.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Generic, Sequence, TypeVar

from pydantic import BaseModel, ValidationError

from finagent.llm.types import LLMResult, Usage

T = TypeVar("T", bound=BaseModel)

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_MAX_ERRORS_SHOWN = 5


class StructuredOutputError(RuntimeError):
    """Raised when a reply cannot be turned into the requested schema."""

    def __init__(self, message: str, attempts: Sequence[LLMResult] = ()) -> None:
        super().__init__(message)
        self.attempts = tuple(attempts)  # failed calls still cost tokens; kept for logging


@dataclass(frozen=True)
class StructuredResult(Generic[T]):
    """A validated object plus every call it took to get it."""

    value: T
    attempts: tuple[LLMResult, ...]

    @property
    def repaired(self) -> bool:
        """True when the first reply was invalid and the repair prompt fixed it."""
        return len(self.attempts) > 1

    @property
    def usage(self) -> Usage:
        """Total tokens and cost of all attempts."""
        return Usage.total(result.usage for result in self.attempts)


_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
_VALID_ESCAPES = frozenset('"\\/bfnrtu')


def _fix_escapes(text: str) -> str:
    """Double every backslash that does not start a valid JSON escape (\\' or \\d in generated code), so the
    string keeps the backslash exactly as the model wrote it."""
    return _ESCAPE.sub(lambda m: m.group(0) if m.group(1) in _VALID_ESCAPES else "\\\\" + m.group(1), text)


def _decode(text: str) -> tuple[Any, int]:
    """(value, end) of the JSON value at the start of text.

    Strict JSON first; then the two slips models make inside long strings such as generated source code: raw
    control characters (a literal tab or newline) and invalid escapes like \\'. Raises the strict error."""
    try:
        return json.JSONDecoder().raw_decode(text)
    except json.JSONDecodeError as exc:
        error = exc
    lenient = json.JSONDecoder(strict=False)
    for variant in (text, _fix_escapes(text)):
        try:
            return lenient.raw_decode(variant)
        except json.JSONDecodeError:
            continue
    raise error


def extract_json(text: str | None) -> Any:
    """Return the JSON value in text (objects preferred over arrays).

    A reply that starts with { or [ is the JSON itself (perhaps followed by prose): it is decoded as a whole, and
    when that fails the real decoding error is reported. Searching inside it instead could return a fragment of a
    string, such as the {} of a dict literal in generated code, and hide the actual problem from the repair."""
    if text is None or not text.strip():
        raise StructuredOutputError("The reply was empty.")
    candidate = text.strip()
    fence = _FENCE.search(candidate)
    if fence:
        candidate = fence.group(1).strip()
    if candidate[:1] in ("{", "["):
        try:
            return _decode(candidate)[0]
        except json.JSONDecodeError as exc:
            raise StructuredOutputError(
                f"The reply is not valid JSON: {exc.msg} at line {exc.lineno}, column {exc.colno}. Reply with one "
                "JSON object; inside strings escape every double quote as \\\" and every backslash as \\\\.") from exc
    for opening in ("{", "["):
        for index, char in enumerate(candidate):
            if char == opening:
                try:
                    return _decode(candidate[index:])[0]
                except json.JSONDecodeError:
                    continue
    raise StructuredOutputError("No valid JSON object was found in the reply.")


def require_complete_json(text: str | None) -> None:
    """Raise unless text (optionally in one code fence) is exactly one complete JSON value.

    Used for a reply that reached the output limit: extract_json could otherwise find a complete inner object
    in a cut-off reply and accept part of the answer as if it were all of it."""
    candidate = (text or "").strip()
    if candidate.startswith("```"):
        candidate = candidate.split("\n", 1)[1] if "\n" in candidate else ""
        candidate = candidate.rstrip()
        if candidate.endswith("```"):
            candidate = candidate[:-3]
    candidate = candidate.strip()
    try:
        _, end = _decode(candidate)
    except json.JSONDecodeError as exc:
        raise StructuredOutputError("the reply was cut off before the JSON was complete") from exc
    if candidate[end:].strip():
        raise StructuredOutputError("the reply was cut off before the JSON was complete")


def describe_validation_error(exc: ValidationError) -> str:
    """Short, model-readable list of what is wrong (field and reason only)."""
    parts = []
    for err in exc.errors()[:_MAX_ERRORS_SHOWN]:
        location = ".".join(str(p) for p in err["loc"]) or "root"
        parts.append(f"{location}: {err['msg']}")
    return "; ".join(parts)


def parse_structured(text: str | None, schema: type[T]) -> T:
    """Extract JSON from text and validate it as an instance of schema."""
    data = extract_json(text)
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        raise StructuredOutputError(describe_validation_error(exc)) from exc


def json_instruction(schema: type[BaseModel]) -> str:
    """System instruction telling the model to answer in this exact JSON shape."""
    schema_text = json.dumps(schema.model_json_schema(), separators=(",", ":"))
    return (
        "Respond with a single JSON object only: no explanations, no code fences. "
        f"It must match this JSON Schema: {schema_text}"
    )


def repair_message(error: Exception) -> str:
    """User message for the single repair attempt."""
    return (
        f"Your previous reply could not be used: {error}. "
        "Reply again with only the corrected JSON object."
    )
