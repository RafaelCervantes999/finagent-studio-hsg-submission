"""WP6: discard a pending revision of the requirements or the design (no model call, no baseline).

Reject and discard are different decisions:
- reject     asks the agent for changes: the new version stays open as a DRAFT and later phases wait for it;
- discard    drops the new version: its staged proposal is removed and the last approved version applies again
             at once, so the later phases' gates open again.

discard_revision(workspace, artifact)
    For requirements or design that are DRAFT, IN_REVIEW or FAILED in a version newer than the approved one. The
    approved files in the workspace were never touched by the revision (proposals are staged), so only the manifest
    and staging change: Manifest.withdraw_draft brings back the approved version, APPROVED when its inputs are still
    the ones it was approved on (read from the manifest of its approval baseline), otherwise STALE. Nothing is
    approved, so nothing downstream becomes STALE, and no baseline is made. The decision is in the Activity log.
    Refused while a phase run, a P5 requirement correction or a P7 maintenance request is in progress: each has its
    own cancel, which also tidies up its own records.
"""
from __future__ import annotations

import json

from pydantic import BaseModel

from finagent.artifacts.baseline import BaselineError, BaselineStore
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.orchestrator import STAGED_PREFIXES, OrchestratorError
from finagent.orchestrator.run_lock import RunLocked, run_lock

DISCARDABLE = ("requirements", "design")
PENDING = (ArtifactState.DRAFT, ArtifactState.IN_REVIEW, ArtifactState.FAILED)


class DiscardError(OrchestratorError):
    """The revision cannot be discarded; nothing was changed."""


class DiscardOutcome(BaseModel):
    artifact: str
    discarded_version: int
    restored_version: int
    state: ArtifactState


def discardable(workspace: Workspace, artifact: str) -> str | None:
    """Why the pending revision of `artifact` cannot be discarded now, or None when it can."""
    if artifact not in DISCARDABLE:
        return "only a revision of the requirements or the design can be discarded"
    record = workspace.load_manifest().artifacts.get(artifact)
    if record is None or record.state not in PENDING or (
            record.approved_version is not None and record.version <= record.approved_version):
        return f"there is no pending revision of the {artifact} to discard"
    if record.approved_version is None:
        return (f"there is no approved version of the {artifact} to go back to (v{record.version} is the first); "
                "reject it to ask for changes instead")
    from finagent.orchestrator import maintenance, requirement_fixes   # both import the orchestrator module
    request = maintenance.active_request(workspace)
    if request is not None:
        return f"maintenance request {request.id} is in progress: cancel it in P7, which restores its start"
    if artifact == "requirements" and requirement_fixes.active_requirement_correction(workspace) is not None:
        return "a requirement correction from P5 is open: cancel it there (Cancel correction)"
    return None


def _approved_on(workspace: Workspace, artifact: str, version: int) -> dict[str, int] | None:
    """The inputs (artifact -> version) the approved version was built on, from the manifest of the newest baseline
    in which it is APPROVED (its approval made that baseline)."""
    store = BaselineStore(workspace)
    try:
        history = store.history()
    except BaselineError:
        return None
    for baseline in reversed(history):
        try:
            text = store.files_at(baseline.number, [workspace.manifest_path.name])[workspace.manifest_path.name]
            record = Manifest.model_validate(json.loads(text)).artifacts.get(artifact)
        except (BaselineError, KeyError, ValueError):
            continue
        if record is not None and record.state == ArtifactState.APPROVED and record.approved_version == version:
            return dict(record.based_on)
    return None


def discard_revision(workspace: Workspace, artifact: str, activity_log: ActivityLog | None = None) -> DiscardOutcome:
    problem = discardable(workspace, artifact)
    if problem:
        raise DiscardError(problem)
    try:
        with run_lock(workspace.root, artifact):
            return _discard(workspace, artifact, activity_log or ActivityLog(workspace.events_path))
    except RunLocked as exc:
        raise DiscardError(str(exc)) from exc


def _discard(workspace: Workspace, artifact: str, activity_log: ActivityLog) -> DiscardOutcome:
    manifest = workspace.load_manifest()
    record = manifest.artifacts[artifact]
    discarded, approved = record.version, record.approved_version
    based_on = _approved_on(workspace, artifact, approved)
    if based_on is None:
        raise DiscardError(f"the approval of {artifact} v{approved} was not found in the baselines")
    prefixes = STAGED_PREFIXES[artifact]
    workspace.discard_staged([p for p in workspace.staged_files()
                              if any(p == x or (x.endswith("/") and p.startswith(x)) for x in prefixes)])
    # The pending revision (in review, rejected or failed) is withdrawn like an abandoned draft; no gate is checked,
    # because nothing new is approved: the approved version comes back, STALE if its inputs changed since.
    manifest.artifacts[artifact] = record.model_copy(update={"state": ArtifactState.DRAFT})
    restored = manifest.withdraw_draft(artifact, ArtifactState.APPROVED, approved, based_on=based_on)
    workspace.save_manifest(manifest)
    activity_log.record(
        event="decision", agent="developer", action="revision_discarded", artifact=artifact, version=discarded,
        status=restored.state.value,
        observation=(f"{artifact} v{discarded} discarded by the developer; v{restored.version} "
                     f"({restored.state.value}) applies again. No model call, no baseline."))
    return DiscardOutcome(artifact=artifact, discarded_version=discarded, restored_version=restored.version,
                          state=restored.state)
