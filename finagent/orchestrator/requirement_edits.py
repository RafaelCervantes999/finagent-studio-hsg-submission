"""P1: the developer edits the requirements directly, without a model call.

The professor's P1 asks for "a requirements document that the developer can review, edit, and approve", and C3 for
artefacts that are "visible and editable". Agent runs stay the way to generate or rework requirements; this is the
developer's own pen.

propose_requirement_edit(workspace, edit)
    One requirement is changed (by ID), added (no ID: the next free one) or removed, in the document on screen: the
    proposal under review when there is one, else the approved document. The whole document is validated with the
    same model the Requirements Analyst's result must pass, then staged exactly like an agent proposal:
    - a proposal under review is edited in place (same version, still in review);
    - otherwise a new version starts (DRAFT) and is submitted for review.
    Nothing reaches requirements.json and no baseline is made before the developer approves; approving it is the
    normal approval (it marks design and later phases stale, like any requirements change). Worked examples and
    assumptions of a changed requirement are kept. Refused while a requirement correction from P5 is open, and
    (except for a proposal already in review) while a P7 maintenance request is in progress.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.requirements import AcceptanceCriterion, Priority, RequirementsDocument, RequirementType
from finagent.artifacts.workspace import Workspace
from finagent.llm.structured import describe_validation_error
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.orchestrator import OrchestratorError

ARTIFACT = "requirements"
FILES = ("requirements.json", "requirements.md")


class RequirementEditError(OrchestratorError):
    """The edit cannot be made (nothing to edit, invalid, unchanged or blocked); nothing was changed."""


class RequirementEdit(BaseModel):
    """The developer's edit of one requirement. id None: a new requirement."""

    id: str | None = None
    title: str = ""
    statement: str = ""
    type: RequirementType = "functional"
    priority: Priority = "must"
    acceptance: list[AcceptanceCriterion] = Field(default_factory=list)
    remove: bool = False


class EditOutcome(BaseModel):
    requirement_id: str
    change: Literal["modified", "added", "removed"]
    version: int


def parse_acceptance(text: str) -> list[AcceptanceCriterion]:
    """Acceptance criteria written one per line as "given | when | then" (blank lines are ignored)."""
    criteria = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3 or not all(parts):
            raise RequirementEditError(f"acceptance criterion on line {number} needs three parts: given | when | then")
        criteria.append(AcceptanceCriterion(given=parts[0], when=parts[1], then=parts[2]))
    return criteria


def acceptance_text(criteria: list[AcceptanceCriterion]) -> str:
    return "\n".join(f"{c.given} | {c.when} | {c.then}" for c in criteria)


def _staged(workspace: Workspace) -> RequirementsDocument | None:
    path = workspace.staging_dir / "requirements.json"
    if not path.is_file():
        return None
    try:
        return RequirementsDocument.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, ValueError):
        return None


def editable_document(workspace: Workspace) -> RequirementsDocument | None:
    """The document an edit starts from: the proposal under review, else the approved one."""
    if workspace.load_manifest().state_of(ARTIFACT) == ArtifactState.IN_REVIEW:
        staged = _staged(workspace)
        if staged is not None:
            return staged
    record = workspace.load_manifest().artifacts.get(ARTIFACT)
    if record is None or record.approved_version is None:
        return None
    try:
        return workspace.load_requirements()
    except (ValidationError, ValueError):
        return None


def _apply(document: RequirementsDocument, edit: RequirementEdit) -> tuple[dict, str, str]:
    """(new document data, requirement ID, kind of change)."""
    data = document.model_dump(mode="json")
    requirements = data["requirements"]
    ids = [r["id"] for r in requirements]
    if edit.id is not None and edit.id not in ids:
        raise RequirementEditError(f"there is no requirement {edit.id} to edit")
    if edit.remove:
        if edit.id is None:
            raise RequirementEditError("choose the requirement to remove")
        data["requirements"] = [r for r in requirements if r["id"] != edit.id]
        return data, edit.id, "removed"
    fields = {"title": edit.title.strip(), "statement": edit.statement.strip(), "type": edit.type,
              "priority": edit.priority, "acceptance": [c.model_dump(mode="json") for c in edit.acceptance]}
    if edit.id is None:
        new_id = document.next_id()
        requirements.append({"id": new_id, **fields})
        return data, new_id, "added"
    index = ids.index(edit.id)
    requirements[index] = {**requirements[index], **fields}      # examples and assumptions are kept
    return data, edit.id, "modified"


def propose_requirement_edit(workspace: Workspace, edit: RequirementEdit,
                             activity_log: ActivityLog | None = None) -> EditOutcome:
    from finagent.orchestrator import requirement_fixes   # imports the orchestrator module

    blocked = requirement_fixes.run_phase_block(workspace)
    if blocked:
        raise RequirementEditError(f"the requirements cannot be edited now: {blocked}")
    document = editable_document(workspace)
    if document is None:
        raise RequirementEditError("there are no requirements to edit yet: run P1 Requirements first")
    data, requirement_id, change = _apply(document, edit)
    if not edit.remove and (not edit.statement.strip() or not edit.title.strip()):
        raise RequirementEditError("a requirement needs a title and a statement")
    if not edit.remove and not edit.acceptance:
        raise RequirementEditError("a requirement needs at least one acceptance criterion")
    try:
        edited = RequirementsDocument.model_validate(data)
    except ValidationError as exc:
        raise RequirementEditError(f"the edited requirements are not valid: {describe_validation_error(exc)}") from exc
    if edited.model_dump(mode="json")["requirements"] == document.model_dump(mode="json")["requirements"]:
        raise RequirementEditError("nothing changed: edit the requirement first")

    manifest = workspace.load_manifest()
    in_review = manifest.state_of(ARTIFACT) == ArtifactState.IN_REVIEW
    if not in_review:
        from finagent.orchestrator import maintenance   # imports the orchestrator module
        request = maintenance.active_request(workspace)
        if request is not None:
            raise RequirementEditError(f"maintenance request {request.id} is in progress: finish it in P7 first (a "
                                       "new requirements version now would not be part of it)")
        if manifest.state_of(ARTIFACT) != ArtifactState.DRAFT:
            manifest.start_draft(ARTIFACT)
        workspace.save_manifest(manifest)
    version = workspace.load_manifest().artifacts[ARTIFACT].version
    edited = edited.model_copy(update={"version": version})
    workspace.stage("requirements.json", edited.model_dump_json(indent=2) + "\n")
    workspace.stage("requirements.md", edited.to_markdown())
    if not in_review:
        manifest = workspace.load_manifest()
        manifest.submit_for_review(ARTIFACT)
        workspace.save_manifest(manifest)
    (activity_log or ActivityLog(workspace.events_path)).record(
        event="decision", agent="developer", action="requirements_edited", artifact=ARTIFACT, version=version,
        refs=[requirement_id], status=change,
        observation=f"{requirement_id} {change} by the developer (no model call); staged for review")
    return EditOutcome(requirement_id=requirement_id, change=change, version=version)
