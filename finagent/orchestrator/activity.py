"""Activity log: agent steps, run outcomes, decisions, handoffs and chat (blueprint sections 05 and 11).

Written to the same events.jsonl as the gateway's LLM calls. Each reader keeps
only its own event types, so the logs share one file without conflict.
This is the source of the interface's activity panel and chat, and of C4 evidence.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

MAX_LOGGED_TEXT = 300
MAX_MESSAGE_CHARS = 4000


class ActivityEvent(BaseModel):
    """One agent step, run outcome, decision, handoff or chat message."""

    model_config = ConfigDict(frozen=True)

    timestamp: str
    event: Literal["agent_step", "agent_run", "decision", "handoff", "chat"]
    agent: str
    run_id: str | None = None
    step: int | None = None
    action: str | None = None
    tool: str | None = None
    why: str | None = None
    ok: bool | None = None
    observation: str | None = None
    status: str | None = None
    error: str | None = None
    total_tokens: int | None = None
    artifact: str | None = None
    version: int | None = None
    baseline: int | None = None
    recipient: str | None = None
    intent: str | None = None
    refs: list[str] | None = None
    questions: list[str] | None = None
    message: str | None = None


class ActivityLog:
    """Append-only activity entries inside events.jsonl."""

    def __init__(self, path: Path | str, now: Callable[[], datetime] | None = None) -> None:
        self.path = Path(path)
        self._now = now or (lambda: datetime.now(timezone.utc))

    def record(self, **fields) -> ActivityEvent:
        for key in ("observation", "error", "why"):
            if isinstance(fields.get(key), str):
                fields[key] = fields[key][:MAX_LOGGED_TEXT]
        if isinstance(fields.get("message"), str):
            fields["message"] = fields["message"][:MAX_MESSAGE_CHARS]
        event = ActivityEvent(timestamp=self._now().isoformat(timespec="seconds"), **fields)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(event.model_dump_json(exclude_none=True) + "\n")
        return event

    def read(self, run_id: str | None = None) -> list[ActivityEvent]:
        """Activity entries only (LLM-call lines and damaged lines are skipped)."""
        if not self.path.exists():
            return []
        events = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                event = ActivityEvent.model_validate_json(line)
            except ValidationError:
                continue
            if run_id is None or event.run_id == run_id:
                events.append(event)
        return events
    