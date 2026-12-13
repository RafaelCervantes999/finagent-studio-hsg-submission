"""Artifact states and the manifest (manifest.json) for FinAgent Studio.

Blueprint state machine (section 05):
  DRAFT -> IN_REVIEW -> APPROVED
  IN_REVIEW -> DRAFT            (reject or edit)
  APPROVED / IN_REVIEW -> STALE (an upstream artifact got a new approved version)
  STALE -> IN_REVIEW            (re-review: developer confirms it still holds)
  STALE / APPROVED -> DRAFT     (regenerate, or start a new version)
  DRAFT -> FAILED -> DRAFT      (agent or tool error, then retry)
  DRAFT -> the state it came from (withdraw_draft: a cancelled revision; no new approval is created)
Phase gate: an artifact can be drafted or approved only when all its inputs are APPROVED.
The manifest also tracks the current baseline number and file hashes (used by later steps).
"""
from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

ArtifactName = Literal["requirements", "design", "code", "tests", "deployment"]


class ArtifactState(StrEnum):
    DRAFT = "DRAFT"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    STALE = "STALE"
    FAILED = "FAILED"


S = ArtifactState

# Blueprint dependency order: requirements -> design -> code -> tests -> deployment
ARTIFACT_ORDER: tuple[str, ...] = ("requirements", "design", "code", "tests", "deployment")
DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "requirements": (),
    "design": ("requirements",),
    "code": ("design",),
    "tests": ("requirements", "design", "code"),
    "deployment": ("design", "code", "tests"),   # P6 deploys the approved code once its tests are approved
}

# None means "this artifact does not exist yet"
ALLOWED_TRANSITIONS: dict[ArtifactState | None, set[ArtifactState]] = {
    None: {S.DRAFT},
    S.DRAFT: {S.IN_REVIEW, S.FAILED},
    S.IN_REVIEW: {S.DRAFT, S.APPROVED, S.STALE},
    S.APPROVED: {S.DRAFT, S.STALE},
    S.STALE: {S.DRAFT, S.IN_REVIEW},
    S.FAILED: {S.DRAFT},
}


class ManifestError(ValueError):
    """Base class for manifest rule violations."""


class InvalidTransition(ManifestError):
    """The requested state change is not allowed by the state machine."""


class GateClosed(ManifestError):
    """An input artifact is not approved, or the artifact was built on outdated inputs."""


def downstream_of(name: str) -> list[str]:
    """Every artifact that depends on `name`, directly or indirectly, in blueprint order."""
    found: set[str] = set()
    frontier = [name]
    while frontier:
        current = frontier.pop()
        for candidate, inputs in DEPENDENCIES.items():
            if current in inputs and candidate not in found:
                found.add(candidate)
                frontier.append(candidate)
    return [artifact for artifact in ARTIFACT_ORDER if artifact in found]


class ArtifactRecord(BaseModel):
    """Lifecycle record of one artifact."""

    state: ArtifactState
    version: int = Field(ge=1, description="Current working version")
    approved_version: int | None = Field(default=None, description="Last approved version")
    based_on: dict[str, int] = Field(default_factory=dict, description="Input name -> approved version used")
    failure_reason: str | None = None


class FileRecord(BaseModel):
    """Hash of a workspace file at a baseline (used for drift detection later)."""

    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    baseline: int = Field(ge=0)
    origin: Literal["generated", "manual"] = "generated"


class Manifest(BaseModel):
    """The whole manifest.json artifact."""

    baseline: int = Field(default=0, ge=0)
    artifacts: dict[ArtifactName, ArtifactRecord] = Field(default_factory=dict)
    files: dict[str, FileRecord] = Field(default_factory=dict)

    # ---------- queries ----------

    def state_of(self, name: str) -> ArtifactState | None:
        self._known(name)
        record = self.artifacts.get(name)
        return record.state if record else None

    def blocking_inputs(self, name: str) -> list[str]:
        """Inputs of `name` that are not APPROVED (the reason a gate is closed)."""
        self._known(name)
        return [up for up in DEPENDENCIES[name] if self.state_of(up) != S.APPROVED]

    def inputs_approved(self, name: str) -> bool:
        return not self.blocking_inputs(name)

    def outdated_inputs(self, name: str) -> list[str]:
        """Inputs whose approved version differs from the one this artifact was built on."""
        record = self.artifacts.get(name)
        if record is None:
            return []
        current = self._approved_inputs(name)
        return [up for up in DEPENDENCIES[name] if record.based_on.get(up) != current.get(up)]

    def stale_artifacts(self) -> list[str]:
        return [n for n in ARTIFACT_ORDER if self.state_of(n) == S.STALE]

    def summary(self) -> dict[str, str]:
        """Artifact name -> state, for the interface sidebar."""
        return {n: (self.state_of(n).value if self.state_of(n) else "MISSING") for n in ARTIFACT_ORDER}

    # ---------- lifecycle actions ----------

    def start_draft(self, name: str) -> ArtifactRecord:
        """Create a draft: first version, new version (from APPROVED/STALE), or retry/reject."""
        self._check(name, S.DRAFT)
        self._require_inputs(name, "draft")
        record = self.artifacts.get(name)
        if record is None:
            version = 1
        elif record.state in (S.APPROVED, S.STALE):
            version = record.version + 1
        else:  # FAILED (retry) or IN_REVIEW (reject): same version
            version = record.version
        self.artifacts[name] = ArtifactRecord(
            state=S.DRAFT,
            version=version,
            approved_version=record.approved_version if record else None,
            based_on=self._approved_inputs(name),
        )
        return self.artifacts[name]

    def submit_for_review(self, name: str) -> ArtifactRecord:
        """DRAFT -> IN_REVIEW, or STALE -> IN_REVIEW (re-review against the new inputs)."""
        self._check(name, S.IN_REVIEW)
        record = self.artifacts[name]
        update: dict = {"state": S.IN_REVIEW}
        if record.state == S.STALE:
            update["based_on"] = self._approved_inputs(name)
        self.artifacts[name] = record.model_copy(update=update)
        return self.artifacts[name]

    def reject(self, name: str) -> ArtifactRecord:
        """IN_REVIEW -> DRAFT: the developer asks for changes."""
        if self.state_of(name) != S.IN_REVIEW:
            raise InvalidTransition(f"{name}: only an artifact IN_REVIEW can be rejected")
        return self.start_draft(name)

    def approve(self, name: str) -> list[str]:
        """IN_REVIEW -> APPROVED. Returns the downstream artifacts this made STALE."""
        self._check(name, S.APPROVED)
        self._require_inputs(name, "approve")
        outdated = self.outdated_inputs(name)
        if outdated:
            raise GateClosed(
                f"cannot approve {name}: it was built on older version(s) of "
                f"{', '.join(outdated)}; start a new draft"
            )
        record = self.artifacts[name]
        changed = record.approved_version is not None and record.version > record.approved_version
        self.artifacts[name] = record.model_copy(update={
            "state": S.APPROVED,
            "approved_version": record.version,
            "failure_reason": None,
        })
        return self._mark_downstream_stale(name) if changed else []

    def withdraw_draft(self, name: str, state: ArtifactState, version: int,
                       based_on: dict[str, int] | None = None) -> ArtifactRecord:
        """DRAFT -> the state and version it was drafted from, when the draft is abandoned unchanged.

        Only the last approved version can come back as APPROVED, and only while its inputs are still the
        approved versions it was built on; otherwise it comes back STALE. IN_REVIEW likewise falls back to STALE
        when its inputs changed. Nothing is approved that was not approved before.
        """
        record = self.artifacts.get(name)
        if record is None or record.state != S.DRAFT:
            raise InvalidTransition(f"{name}: only a DRAFT can be withdrawn")
        if state not in (S.APPROVED, S.STALE, S.IN_REVIEW, S.DRAFT) or not 1 <= version <= record.version:
            raise InvalidTransition(f"{name}: cannot withdraw the draft to {state.value} v{version}")
        if state == S.APPROVED and record.approved_version != version:
            raise InvalidTransition(f"{name}: v{version} is not the last approved version")
        if based_on is not None:                  # the inputs the earlier state was built on: judged below
            record = record.model_copy(update={"based_on": dict(based_on)})
            self.artifacts[name] = record
        if state in (S.APPROVED, S.IN_REVIEW) and (self.blocking_inputs(name) or self.outdated_inputs(name)):
            state = S.STALE
        self.artifacts[name] = record.model_copy(update={"state": state, "version": version, "failure_reason": None})
        return self.artifacts[name]

    def fail(self, name: str, reason: str) -> ArtifactRecord:
        """DRAFT -> FAILED; the last approved version stays recorded."""
        self._check(name, S.FAILED)
        self.artifacts[name] = self.artifacts[name].model_copy(
            update={"state": S.FAILED, "failure_reason": reason}
        )
        return self.artifacts[name]

    # ---------- baselines and files ----------

    def next_baseline(self) -> int:
        self.baseline += 1
        return self.baseline

    def record_file(self, path: str, sha256: str, origin: Literal["generated", "manual"] = "generated") -> None:
        self.files[path] = FileRecord(sha256=sha256, baseline=self.baseline, origin=origin)

    # ---------- internals ----------

    @staticmethod
    def _known(name: str) -> None:
        if name not in DEPENDENCIES:
            raise ManifestError(f"unknown artifact '{name}'; expected one of {', '.join(ARTIFACT_ORDER)}")

    def _check(self, name: str, new_state: ArtifactState) -> None:
        old = self.state_of(name)
        if new_state not in ALLOWED_TRANSITIONS[old]:
            old_label = old.value if old else "nothing"
            raise InvalidTransition(f"{name}: cannot go from {old_label} to {new_state.value}")

    def _require_inputs(self, name: str, action: str) -> None:
        blocking = self.blocking_inputs(name)
        if blocking:
            raise GateClosed(f"cannot {action} {name}: input(s) not approved: {', '.join(blocking)}")

    def _approved_inputs(self, name: str) -> dict[str, int]:
        result: dict[str, int] = {}
        for up in DEPENDENCIES[name]:
            record = self.artifacts.get(up)
            if record is not None and record.approved_version is not None:
                result[up] = record.approved_version
        return result

    def _mark_downstream_stale(self, name: str) -> list[str]:
        made_stale = []
        for downstream in downstream_of(name):
            record = self.artifacts.get(downstream)
            if record is not None and record.state in (S.APPROVED, S.IN_REVIEW):
                self.artifacts[downstream] = record.model_copy(update={"state": S.STALE})
                made_stale.append(downstream)
        return made_stale
    