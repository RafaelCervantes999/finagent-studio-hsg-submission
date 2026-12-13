"""Agent action protocol for FinAgent Studio (blueprint section 05).

Every agent step returns exactly one AgentAction as JSON:
  {"action": "tool", "tool": "validate_design", "args": {...}, "why": "..."}
  {"action": "ask_user", "questions": ["..."]}
  {"action": "final", "result": {...}, "summary": "..."}
The schema is flat so the JSON the model writes matches the blueprint exactly;
a validator enforces the fields each action needs.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class AgentAction(BaseModel):
    """One step of an agent: call a tool, ask the developer, or finish."""

    action: Literal["tool", "ask_user", "final"] = Field(
        description="'tool' to call a tool, 'ask_user' to ask clarifying questions, 'final' to finish."
    )
    tool: str | None = Field(
        default=None, description="Name of the tool to call. Required when action is 'tool'."
    )
    args: dict[str, Any] = Field(
        default_factory=dict, description="Arguments for the tool. Used when action is 'tool'."
    )
    why: str | None = Field(default=None, description="One sentence explaining the choice.")
    questions: list[str] = Field(
        default_factory=list,
        description="Clarifying questions. Required (at least one) when action is 'ask_user'.",
    )
    result: dict[str, Any] | None = Field(
        default=None, description="The finished output. Required when action is 'final'."
    )
    summary: str | None = Field(default=None, description="Short summary of the final result.")

    @model_validator(mode="after")
    def check_required_fields(self) -> "AgentAction":
        if self.action == "tool" and not self.tool:
            raise ValueError("action 'tool' requires the field 'tool'")
        if self.action == "ask_user" and not self.questions:
            raise ValueError("action 'ask_user' requires at least one question")
        if self.action == "final" and self.result is None:
            raise ValueError("action 'final' requires the field 'result'")
        return self
    