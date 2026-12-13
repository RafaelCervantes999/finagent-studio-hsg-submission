"""File-based record/replay cache for the FinAgent Studio LLM gateway.

Each request is identified by a SHA-256 fingerprint of model, messages,
temperature, max_tokens and, only when one is set, the reasoning effort; so
answers recorded before the effort setting existed keep their keys.
Each entry is a readable JSON file holding the request and the LLMResult.
The API key travels in an HTTP header, never in the request content, so it is
never written here. This module makes no network calls.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from finagent.llm.types import LLMResult


class CacheReadError(RuntimeError):
    """Raised when a cache file exists but cannot be read."""


def request_key(model: str, messages: list[dict], temperature: float, max_tokens: int,
                reasoning_effort: str | None = None) -> str:
    """Fingerprint of a request: identical requests always give the same 64-character key."""
    fields: dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature,
                              "max_tokens": max_tokens}
    if reasoning_effort is not None:
        fields["reasoning_effort"] = reasoning_effort
    canonical = json.dumps(
        fields,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ResponseCache:
    """Stores one JSON file per request fingerprint inside a directory."""

    def __init__(self, directory: Path | str) -> None:
        self.directory = Path(directory)

    def path_for(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def load(self, key: str) -> LLMResult | None:
        """Return the recorded result, or None if this request was never recorded."""
        path = self.path_for(key)
        if not path.exists():
            return None
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            return LLMResult.model_validate(entry["result"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CacheReadError(
                f"Cache entry {path.name} is unreadable ({type(exc).__name__})."
            ) from exc

    def save(self, key: str, request: dict[str, Any], result: LLMResult) -> Path:
        """Write the entry atomically: a temporary file first, then a rename."""
        self.directory.mkdir(parents=True, exist_ok=True)
        entry = {
            "key": key,
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "request": request,
            "result": result.model_dump(mode="json"),
        }
        path = self.path_for(key)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(entry, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
        return path

    def count(self) -> int:
        """Number of recorded entries."""
        if not self.directory.exists():
            return 0
        return len(list(self.directory.glob("*.json")))
    