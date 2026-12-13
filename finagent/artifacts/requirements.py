"""Requirements artifact (requirements.json) for FinAgent Studio.

Canonical output of phase P1 (blueprint section 08). The human-readable
requirements.md is always rendered from it with to_markdown(), never edited by hand.
The same models are passed to LLMGateway.complete_structured(), so the
Requirements Analyst's output is validated against these rules.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

REQ_ID_PATTERN = r"^REQ-\d{3}$"
RequirementType = Literal["functional", "non_functional"]
Priority = Literal["must", "should", "could"]


class _Artifact(BaseModel):
    """Shared settings: immutable, surrounding whitespace removed from strings."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)


class AcceptanceCriterion(_Artifact):
    """One Given/When/Then criterion; the Tester turns each into a test."""

    given: str = Field(min_length=1, description="Starting situation, e.g. 'an issued invoice of 10,000.00 EUR'")
    when: str = Field(min_length=1, description="Action, e.g. 'a payment of 4,000.00 EUR is recorded'")
    then: str = Field(min_length=1, description="Observable result, e.g. 'the outstanding balance is 6,000.00 EUR'")


class WorkedExample(_Artifact):
    """Exact input and expected values, computed with tools and approved by the developer."""

    inputs: dict[str, Any] = Field(min_length=1, description="Input values, e.g. {'invoice': '10000.00 EUR'}")
    expected: dict[str, Any] = Field(min_length=1, description="Expected values, e.g. {'outstanding': '6000.00 EUR'}")
    note: str | None = Field(default=None, description="Optional remark, e.g. which tool computed the values")


class Requirement(_Artifact):
    """One requirement with a stable ID (blueprint section 08)."""

    id: str = Field(pattern=REQ_ID_PATTERN, description="Unique ID in the form REQ-007")
    title: str = Field(min_length=1, max_length=120, description="Short name")
    statement: str = Field(min_length=1, description="One sentence in the form 'The system shall ...'")
    type: RequirementType = Field(default="functional", description="'functional' or 'non_functional'")
    priority: Priority = Field(default="must", description="'must', 'should' or 'could'")
    acceptance: list[AcceptanceCriterion] = Field(
        default_factory=list, description="Given/When/Then criteria; at least one for 'must' requirements"
    )
    examples: list[WorkedExample] = Field(default_factory=list, description="Worked examples with exact values")
    assumptions: list[str] = Field(default_factory=list, description="Assumptions made, kept visible")

    @field_validator("statement")
    @classmethod
    def statement_uses_shall(cls, value: str) -> str:
        if not re.search(r"\bshall\b", value, re.IGNORECASE):
            raise ValueError("statement must use 'shall', e.g. 'The system shall ...'")
        return value

    @model_validator(mode="after")
    def must_have_acceptance(self) -> "Requirement":
        if self.priority == "must" and not self.acceptance:
            raise ValueError(f"{self.id}: a 'must' requirement needs at least one acceptance criterion")
        return self


class RequirementsDocument(_Artifact):
    """The whole requirements.json artifact."""

    project: str = Field(min_length=1, description="Project name, e.g. 'Global AR Manager'")
    version: int = Field(default=1, ge=1, description="Version number, increased on every approved change")
    requirements: list[Requirement] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list, description="Questions still unanswered")

    @model_validator(mode="after")
    def ids_are_unique(self) -> "RequirementsDocument":
        seen: set[str] = set()
        duplicates: set[str] = set()
        for requirement in self.requirements:
            if requirement.id in seen:
                duplicates.add(requirement.id)
            seen.add(requirement.id)
        if duplicates:
            raise ValueError(f"duplicate requirement id(s): {', '.join(sorted(duplicates))}")
        return self

    def ids(self) -> list[str]:
        return [requirement.id for requirement in self.requirements]

    def get(self, requirement_id: str) -> Requirement:
        for requirement in self.requirements:
            if requirement.id == requirement_id:
                return requirement
        raise KeyError(f"no requirement with id {requirement_id}")

    def must_requirements(self) -> list[Requirement]:
        return [requirement for requirement in self.requirements if requirement.priority == "must"]

    def next_id(self) -> str:
        """The ID for a new requirement: one higher than the highest existing number."""
        numbers = [int(requirement.id.split("-")[1]) for requirement in self.requirements]
        return f"REQ-{(max(numbers, default=0) + 1):03d}"

    def to_markdown(self) -> str:
        """Render the requirements.md view."""
        lines = [
            f"# Requirements: {self.project}",
            "",
            f"Version {self.version}. {len(self.requirements)} requirements "
            f"({len(self.must_requirements())} must).",
            "",
        ]
        for requirement in self.requirements:
            lines += [
                f"## {requirement.id} {requirement.title}",
                "",
                f"Type: {requirement.type.replace('_', '-')} | Priority: {requirement.priority}",
                "",
                requirement.statement,
                "",
            ]
            if requirement.acceptance:
                lines += ["Acceptance criteria:", ""]
                for number, criterion in enumerate(requirement.acceptance, start=1):
                    lines.append(
                        f"{number}. Given {criterion.given}, when {criterion.when}, "
                        f"then {criterion.then.rstrip('.')}."
                    )
                lines.append("")
            if requirement.examples:
                lines += ["Worked examples:", ""]
                for example in requirement.examples:
                    line = f"- Inputs: {_format_values(example.inputs)}. Expected: {_format_values(example.expected)}."
                    if example.note:
                        line += f" ({example.note})"
                    lines.append(line)
                lines.append("")
            if requirement.assumptions:
                lines += ["Assumptions:", ""]
                lines += [f"- {assumption}" for assumption in requirement.assumptions]
                lines.append("")
        if self.open_questions:
            lines += ["## Open questions", ""]
            lines += [f"- {question}" for question in self.open_questions]
            lines.append("")
        return "\n".join(lines)


def _format_values(values: dict[str, Any]) -> str:
    return ", ".join(f"{key} = {value}" for key, value in values.items())