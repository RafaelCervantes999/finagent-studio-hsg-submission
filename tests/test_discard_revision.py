"""WP6: discard a pending revision of the requirements or the design and go back to the approved version.

Reject asks the agent for changes: the artifact stays a DRAFT of the new version and later phases stay blocked until
it is approved. Discard drops the revision: the staged proposal is removed and the last approved version applies again
at once, with no model call and no new baseline. Discarding never marks later phases STALE (nothing new was
approved). The approved version comes back APPROVED, or STALE when its inputs changed since it was approved (the
inputs it was built on are read from its approval baseline)."""
import json

import pytest

from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator import maintenance
from finagent.orchestrator.requirement_edits import RequirementEdit, propose_requirement_edit
from finagent.orchestrator.revision_discard import DiscardError, discard_revision
from tests.test_p5_revision_safeguards import manifest_with_tests
from tests.test_change_requests import (  # noqa: F401 (fixture)
    DESIGN_RESULT,
    approve_requirements_and_design,
    final,
    requirements_result,
    setup,
)

EDIT = RequirementEdit(id="REQ-001", title="Record an expense", statement="The system shall record an expense in CHF "
                       "with two decimals.", acceptance=[{"given": "none", "when": "added", "then": "listed"}])


def states(workspace):
    manifest = workspace.load_manifest()
    return {name: (manifest.state_of(name), manifest.artifacts[name].version)
            for name in ("requirements", "design") if name in manifest.artifacts}


def events(workspace):
    return [json.loads(line) for line in workspace.events_path.read_text().splitlines()]


def test_a_requirements_revision_in_review_is_discarded_and_the_approved_version_applies_again(setup):  # noqa: F811
    orchestrator, workspace, client = setup
    approve_requirements_and_design(orchestrator, client)
    approved_text = (workspace.root / "requirements.json").read_text(encoding="utf-8")
    baselines = len(BaselineStore(workspace).history())
    propose_requirement_edit(workspace, EDIT)
    assert workspace.load_manifest().inputs_approved("design") is False          # the revision blocks P2

    outcome = discard_revision(workspace, "requirements", activity_log=orchestrator.activity_log)
    assert (outcome.discarded_version, outcome.restored_version, outcome.state) == (2, 1, ArtifactState.APPROVED)
    assert states(workspace) == {"requirements": (ArtifactState.APPROVED, 1), "design": (ArtifactState.APPROVED, 1)}
    assert workspace.load_manifest().inputs_approved("design") is True           # the gate is open again
    assert not [p for p in workspace.staged_files() if p.startswith("requirements")]
    assert (workspace.root / "requirements.json").read_text(encoding="utf-8") == approved_text
    assert len(BaselineStore(workspace).history()) == baselines                  # no new baseline
    assert len(client.calls) == 2                                                 # no model call
    record = [e for e in events(workspace) if e.get("action") == "revision_discarded"]
    assert record and record[-1]["agent"] == "developer" and record[-1]["version"] == 2
    assert "v1" in record[-1]["observation"]


def test_a_design_revision_is_discarded_whether_in_review_or_rejected(setup):  # noqa: F811
    orchestrator, workspace, client = setup
    approve_requirements_and_design(orchestrator, client)
    client.add(final(DESIGN_RESULT))
    orchestrator.run_phase("design", "Add a category class")                     # v2 in review
    discard_revision(workspace, "design")
    assert states(workspace)["design"] == (ArtifactState.APPROVED, 1)
    assert not [p for p in workspace.staged_files() if p.startswith("design/")]

    client.add(final(DESIGN_RESULT))
    orchestrator.run_phase("design", "Add a category class")
    orchestrator.reject("design", "not like this")                               # a rejected draft (v2, DRAFT)
    assert states(workspace)["design"] == (ArtifactState.DRAFT, 2)                # reject keeps the revision open
    discard_revision(workspace, "design")
    assert states(workspace)["design"] == (ArtifactState.APPROVED, 1)


def test_an_approved_version_built_on_older_inputs_comes_back_stale(setup):  # noqa: F811
    orchestrator, workspace, client = setup
    approve_requirements_and_design(orchestrator, client)
    propose_requirement_edit(workspace, EDIT)
    orchestrator.approve("requirements")                                         # requirements v2: design v1 STALE
    client.add(final(DESIGN_RESULT))
    orchestrator.run_phase("design")                                             # design v2 for requirements v2
    outcome = discard_revision(workspace, "design")
    assert outcome.state == ArtifactState.STALE
    assert states(workspace)["design"] == (ArtifactState.STALE, 1)


@pytest.mark.parametrize("artifact, message", [("code", "requirements or the design"),
                                               ("design", "no pending revision")])
def test_only_a_pending_requirements_or_design_revision_can_be_discarded(setup, artifact, message):  # noqa: F811
    orchestrator, workspace, client = setup
    approve_requirements_and_design(orchestrator, client)
    with pytest.raises(DiscardError, match=message):
        discard_revision(workspace, artifact)


def test_a_first_version_has_nothing_to_go_back_to(setup):  # noqa: F811
    orchestrator, workspace, client = setup
    client.add(final(requirements_result()))
    orchestrator.run_phase("requirements", "Idea")
    with pytest.raises(DiscardError, match="no approved version"):
        discard_revision(workspace, "requirements")
    assert states(workspace)["requirements"] == (ArtifactState.IN_REVIEW, 1)


def test_not_during_a_maintenance_request(setup, monkeypatch):  # noqa: F811
    from types import SimpleNamespace
    orchestrator, workspace, client = setup
    approve_requirements_and_design(orchestrator, client)
    propose_requirement_edit(workspace, EDIT)
    monkeypatch.setattr(maintenance, "active_request", lambda ws: SimpleNamespace(id="abc123"))
    with pytest.raises(DiscardError, match="abc123"):
        discard_revision(workspace, "requirements")
    assert states(workspace)["requirements"] == (ArtifactState.IN_REVIEW, 2)


def test_withdraw_draft_judges_the_restored_state_by_the_inputs_it_is_given():
    """The draft was started on the current inputs; the version that comes back was built on older ones (based_on).
    Its state must follow those older inputs: STALE, not APPROVED (found with WP6 Discard revision)."""
    manifest = manifest_with_tests(["start_draft", "submit_for_review", "approve"])     # tests v1 on code v1
    manifest.artifacts["code"] = manifest.artifacts["code"].model_copy(update={"approved_version": 2, "version": 2})
    manifest.start_draft("tests")                                                      # v2, drafted on code v2
    assert manifest.artifacts["tests"].based_on["code"] == 2
    restored = manifest.withdraw_draft("tests", ArtifactState.APPROVED, 1, based_on={"requirements": 1,
                                                                                     "design": 1, "code": 1})
    assert (restored.state, restored.version, restored.based_on["code"]) == (ArtifactState.STALE, 1, 1)
