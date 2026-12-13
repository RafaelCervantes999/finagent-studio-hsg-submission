"""Requirements comparison engine (WP4 Step 2b-2).

compare_requirements()     approved vs proposed document, matched by stable requirement ID:
                           added, modified (with field-level changes), removed, unchanged.
load_requirements_review() the same for a real workspace: approved requirements.json,
                           staged staging/requirements.json, and version numbers from the
                           manifest. Never raises for a missing or invalid proposal.
No Streamlit code here: the review interface (Step 2b-3) only draws these results.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.requirements import Requirement, RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.llm.structured import describe_validation_error

ChangeKind = Literal["added", "modified", "removed", "unchanged"]
KIND_ORDER: tuple[ChangeKind, ...] = ("added", "modified", "removed", "unchanged")

FIELD_LABELS: dict[str, str] = {
    "title": "Title",
    "statement": "Statement",
    "type": "Type",
    "priority": "Priority",
    "acceptance": "Acceptance criteria",
    "examples": "Worked examples",
    "assumptions": "Assumptions",
}
LIST_FIELDS = {"acceptance", "examples", "assumptions"}
SHORT_FIELDS = {"title", "type", "priority"}
STAGED_REQUIREMENTS = "requirements.json"


class FieldChange(BaseModel):
    """One changed field of a modified requirement."""

    field: str
    label: str
    before: Any = None
    after: Any = None
    added_items: list[Any] = Field(default_factory=list)    # list fields only
    removed_items: list[Any] = Field(default_factory=list)  # list fields only
    summary: str


class RequirementChange(BaseModel):
    """What happened to one requirement ID."""

    requirement_id: str
    kind: ChangeKind
    title: str
    before: Requirement | None = None
    after: Requirement | None = None
    fields: list[FieldChange] = Field(default_factory=list)


class RequirementsComparison(BaseModel):
    """Approved vs proposed requirements."""

    approved_version: int | None = None
    proposed_version: int | None = None
    is_initial: bool = False
    changes: list[RequirementChange] = Field(default_factory=list)
    open_questions_added: list[str] = Field(default_factory=list)
    open_questions_resolved: list[str] = Field(default_factory=list)
    project_renamed: tuple[str, str] | None = None

    @property
    def counts(self) -> dict[str, int]:
        return {kind: sum(c.kind == kind for c in self.changes) for kind in KIND_ORDER}

    @property
    def has_changes(self) -> bool:
        counts = self.counts
        return bool(counts["added"] or counts["modified"] or counts["removed"]
                    or self.open_questions_added or self.open_questions_resolved or self.project_renamed)

    def by_kind(self, kind: ChangeKind) -> list[RequirementChange]:
        return [c for c in self.changes if c.kind == kind]


class RequirementsReview(BaseModel):
    """Everything the review interface needs for the requirements artifact."""

    status: Literal["no_proposal", "ok", "invalid"]
    approved_version: int | None = None
    proposed_version: int | None = None
    comparison: RequirementsComparison | None = None
    error: str | None = None


# ---------- field comparison ----------

def _items(values: list[Any]) -> list[Any]:
    return [v.model_dump(exclude_none=True) if isinstance(v, BaseModel) else v for v in values]


def _list_change(field: str, before: list[Any], after: list[Any]) -> FieldChange | None:
    old, new = _items(before), _items(after)
    if old == new:
        return None
    added = [item for item in new if item not in old]
    removed = [item for item in old if item not in new]
    label = FIELD_LABELS[field]
    detail = f"{len(added)} added, {len(removed)} removed" if (added or removed) else "reordered"
    return FieldChange(field=field, label=label, before=old, after=new, added_items=added,
                       removed_items=removed, summary=f"{label}: {len(old)} → {len(new)} ({detail})")


def _scalar_change(field: str, before: Any, after: Any) -> FieldChange | None:
    if before == after:
        return None
    label = FIELD_LABELS[field]
    summary = f"{label}: {before} → {after}" if field in SHORT_FIELDS else f"{label} reworded"
    return FieldChange(field=field, label=label, before=before, after=after, summary=summary)


def field_changes(before: Requirement, after: Requirement) -> list[FieldChange]:
    """Field-level differences between two versions of the same requirement, in a fixed order."""
    changes = []
    for field in FIELD_LABELS:
        old, new = getattr(before, field), getattr(after, field)
        change = _list_change(field, old, new) if field in LIST_FIELDS else _scalar_change(field, old, new)
        if change is not None:
            changes.append(change)
    return changes


# ---------- document comparison ----------

def compare_requirements(
    approved: RequirementsDocument | None,
    proposed: RequirementsDocument,
    approved_version: int | None = None,
    proposed_version: int | None = None,
) -> RequirementsComparison:
    """Compare by requirement ID. Proposed order first, then removed requirements in approved order."""
    old = {r.id: r for r in approved.requirements} if approved else {}
    changes: list[RequirementChange] = []

    for requirement in proposed.requirements:
        previous = old.get(requirement.id)
        if previous is None:
            changes.append(RequirementChange(requirement_id=requirement.id, kind="added",
                                             title=requirement.title, after=requirement))
            continue
        fields = field_changes(previous, requirement)
        changes.append(RequirementChange(requirement_id=requirement.id,
                                         kind="modified" if fields else "unchanged",
                                         title=requirement.title, before=previous, after=requirement,
                                         fields=fields))

    proposed_ids = set(proposed.ids())
    if approved:
        for requirement in approved.requirements:
            if requirement.id not in proposed_ids:
                changes.append(RequirementChange(requirement_id=requirement.id, kind="removed",
                                                 title=requirement.title, before=requirement))

    old_questions = approved.open_questions if approved else []
    renamed = None
    if approved and approved.project != proposed.project:
        renamed = (approved.project, proposed.project)

    return RequirementsComparison(
        approved_version=approved_version if approved_version is not None else (approved.version if approved else None),
        proposed_version=proposed_version if proposed_version is not None else proposed.version,
        is_initial=approved is None,
        changes=changes,
        open_questions_added=[q for q in proposed.open_questions if q not in old_questions],
        open_questions_resolved=[q for q in old_questions if q not in proposed.open_questions],
        project_renamed=renamed,
    )


# ---------- workspace loader ----------

def load_requirements_review(workspace: Workspace) -> RequirementsReview:
    """Approved vs staged requirements for a workspace; versions come from the manifest."""
    record = workspace.load_manifest().artifacts.get("requirements")
    approved_version = record.approved_version if record else None
    proposed_version = record.version if record and record.state == ArtifactState.IN_REVIEW else None

    staged_path = workspace.staging_dir / STAGED_REQUIREMENTS
    if not staged_path.exists():
        return RequirementsReview(status="no_proposal", approved_version=approved_version)

    try:
        proposed = RequirementsDocument.model_validate_json(staged_path.read_text(encoding="utf-8"))
    except ValidationError as exc:
        return RequirementsReview(status="invalid", approved_version=approved_version,
                                  proposed_version=proposed_version,
                                  error=f"The proposed requirements are not valid: {describe_validation_error(exc)}")

    approved = None
    if approved_version is not None:
        try:
            approved = workspace.load_requirements()
        except ValidationError as exc:
            return RequirementsReview(status="invalid", approved_version=approved_version,
                                      proposed_version=proposed_version,
                                      error=f"The approved requirements file is unreadable: "
                                            f"{describe_validation_error(exc)}")

    comparison = compare_requirements(approved, proposed, approved_version,
                                      proposed_version if proposed_version is not None else proposed.version)
    return RequirementsReview(status="ok", approved_version=comparison.approved_version,
                              proposed_version=comparison.proposed_version, comparison=comparison)
