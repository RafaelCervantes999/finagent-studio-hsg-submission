"""Typed handoff messages between agents (blueprint section 05).

  {"from": "tester", "to": "developer", "intent": "fix_request",
   "refs": ["REQ-007", "CLS-Invoice"], "reason": "...", "payload": {...}}

Each intent allows only the sender -> recipient routes of the agent interaction
diagram, so an agent cannot hand work to the wrong place. Every message carries
a reason, which the activity panel shows (evidence for C4).
JSON uses the blueprint keys "from" and "to".
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AgentName = Literal[
    "orchestrator", "requirements_analyst", "designer", "developer",
    "tester", "change_coordinator", "human",
]
Intent = Literal["artifact_ready", "fix_request", "clarify_requirement", "change_task", "report_to_human"]

WORKERS = ("requirements_analyst", "designer", "developer", "tester")
AGENTS = ("orchestrator", *WORKERS, "change_coordinator")

ALLOWED_ROUTES: dict[str, set[tuple[str, str]]] = {
    "artifact_ready": {
        ("requirements_analyst", "designer"),
        ("designer", "developer"),
        ("developer", "tester"),
    },
    "fix_request": {("tester", "developer")},
    "clarify_requirement": {("tester", "requirements_analyst"), ("designer", "requirements_analyst")},
    "change_task": {("change_coordinator", worker) for worker in WORKERS},
    "report_to_human": {(agent, "human") for agent in AGENTS},
}

REF_PATTERNS = (
    r"REQ-\d{3}",                                      # requirement
    r"UC-\d{2}",                                       # use case
    r"(ACT|CLS|CMP|NODE)-[A-Z][A-Za-z0-9]*",           # actor, class, component, node
    r"(SEQ|ACT-FLOW)-UC-\d{2}",                        # behaviour diagram
    r"[A-Z][A-Za-z0-9]*\.[a-z_][a-z0-9_]*",            # method, e.g. Invoice.apply_payment
    r"test_[a-z0-9_]+",                                # test name
    r"(requirements|design|code|tests|deployment)",    # artifact name
    r"(src|tests|deploy|design)/[A-Za-z0-9_./-]+",     # workspace file
)
REF_RE = re.compile("^(" + "|".join(REF_PATTERNS) + ")$")


class HandoffMessage(BaseModel):
    """One unit of work handed from one agent to another."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, str_strip_whitespace=True)

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12], pattern=r"^[0-9a-f]{12}$")
    sender: AgentName = Field(alias="from")
    recipient: AgentName = Field(alias="to")
    intent: Intent
    refs: list[str] = Field(default_factory=list, description="IDs or files this message is about")
    reason: str = Field(min_length=1, description="Why this handoff happens, shown in the activity panel")
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("refs")
    @classmethod
    def refs_are_known_identifiers(cls, refs: list[str]) -> list[str]:
        bad = [ref for ref in refs if ".." in ref or not REF_RE.match(ref)]
        if bad:
            raise ValueError(f"unknown reference format: {', '.join(bad)}")
        return refs

    @model_validator(mode="after")
    def route_is_allowed(self) -> "HandoffMessage":
        if self.sender == self.recipient:
            raise ValueError(f"{self.sender} cannot hand work to itself")
        allowed = ALLOWED_ROUTES[self.intent]
        if (self.sender, self.recipient) not in allowed:
            routes = ", ".join(sorted(f"{s} -> {r}" for s, r in allowed))
            raise ValueError(
                f"intent '{self.intent}' is not allowed from {self.sender} to {self.recipient}; "
                f"allowed: {routes}"
            )
        return self

    def to_json(self) -> str:
        """JSON with the blueprint keys "from" and "to"."""
        return self.model_dump_json(by_alias=True)
    