"""Change log (changes.jsonl): change requests, plans and decisions (blueprint section 08).

Append-only: every update writes the full record again, and the latest line for
an id is its current state. The file is committed with each baseline, so the
whole P7 history (request -> plan -> approval -> tasks) stays auditable.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, ValidationError

from finagent.agents.results import ChangePlan

# planned/done/needs_input: change requests of P5 requirement corrections and Orchestrator.plan_change (kept as they
# are). The P7 maintenance lifecycle: draft -> analyzing -> impact_review -> approved -> implementing -> testing ->
# ready_for_deployment -> deployed -> closed, or rejected, cancelled, failed, superseded (see maintenance.py).
ChangeStatus = Literal["planned", "approved", "rejected", "done", "needs_input", "failed",
                       "draft", "analyzing", "impact_review", "implementing", "testing", "ready_for_deployment",
                       "deployed", "closed", "cancelled", "superseded"]
Category = Literal["new_feature", "modification", "bug_fix", "requirement_change", "design_correction", "refactoring",
                   "performance", "security", "dependency_update", "test_maintenance", "deployment_configuration",
                   "feature_removal", "technical_debt"]
Priority = Literal["low", "medium", "high", "critical"]


class HistoryEntry(BaseModel):
    """One step in a request's life: a status change, a decision, feedback, or a phase event. Never rewritten."""

    at: str
    actor: str = "developer"                   # developer, orchestrator, change_coordinator, system
    action: str                                # created, analyzed, approved, rejected, revision_requested, ...
    status: str | None = None                  # the status after this step
    note: str | None = None
    refs: list[str] = Field(default_factory=list)


class StartPoint(BaseModel):
    """The approved state a maintenance request starts from (its last known-good version)."""

    baseline: int = 0
    versions: dict[str, int | None] = Field(default_factory=dict)   # artifact -> approved version
    inputs: dict[str, dict[str, int]] = Field(default_factory=dict) # artifact -> the input versions it was built on
    release: int | None = None                                      # deployment version in use


class ChangeRecord(BaseModel):
    """One change request and where it stands."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    timestamp: str = ""
    request: str = Field(min_length=1)          # the original request, never replaced
    status: ChangeStatus
    plan: ChangePlan | None = None
    next_task: int = Field(default=0, ge=0)
    note: str | None = None
    # P7 maintenance requests (kind="maintenance"); defaults keep older lines valid
    kind: Literal["change", "maintenance"] = "change"
    title: str | None = None
    category: Category | None = None
    priority: Priority | None = None
    workspace: str | None = None                # the workspace (project) the request belongs to
    created_at: str | None = None
    revisions: list[str] = Field(default_factory=list)              # clarifications added later, oldest first
    plans: list[ChangePlan] = Field(default_factory=list)           # earlier proposals (revised analyses)
    impact: dict[str, Any] | None = None                            # the persisted ImpactReport
    start: StartPoint | None = None
    progress: dict[str, str] = Field(default_factory=dict)          # artifact -> step
    test_results: list[str] = Field(default_factory=list)           # "run-003: 41 passed"
    release: dict[str, Any] | None = None                           # deployment version and baseline it shipped in
    superseded_by: str | None = None
    supersedes: str | None = None
    history: list[HistoryEntry] = Field(default_factory=list)
    # P7 execution mode: "automatic" (AI Automatic: the agents implement, test and release a low-risk change under the
    # user's authorization) or "manual" (step by step); None for requests made before the modes existed (manual)
    mode: Literal["automatic", "manual"] | None = None
    automation: dict[str, Any] | None = None    # AI Automatic progress (auto_maintenance.py): status, steps, summary


class ChangeLog:
    """Append-only changes.jsonl."""

    def __init__(self, path: Path | str, now: Callable[[], datetime] | None = None) -> None:
        self.path = Path(path)
        self._now = now or (lambda: datetime.now(timezone.utc))

    def save(self, record: ChangeRecord) -> ChangeRecord:
        stamped = record.model_copy(update={"timestamp": self._now().isoformat(timespec="seconds")})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(stamped.model_dump_json() + "\n")
        return stamped

    def _entries(self) -> list[ChangeRecord]:
        if not self.path.exists():
            return []
        entries = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    entries.append(ChangeRecord.model_validate_json(line))
                except ValidationError:
                    continue
        return entries

    def get(self, change_id: str) -> ChangeRecord:
        """The latest state of one change."""
        matches = [entry for entry in self._entries() if entry.id == change_id]
        if not matches:
            raise KeyError(f"unknown change '{change_id}'")
        return matches[-1]

    def all(self) -> list[ChangeRecord]:
        """Latest state of every change, oldest request first."""
        latest: dict[str, ChangeRecord] = {}
        for entry in self._entries():
            latest[entry.id] = entry
        return list(latest.values())
    