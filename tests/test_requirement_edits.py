"""P1: the developer edits the requirements directly (professor: "a requirements document that the developer can
review, edit, and approve"; C3: "the artefacts are visible and editable").

Until now every change went through another Requirements Analyst run. An edit is deterministic: one requirement is
changed, added or removed in the document on screen (the proposal under review, else the approved one), the whole
document is validated with the same model the Analyst's result must pass, and it is staged as an ordinary proposal
that needs the usual approval. No model call; nothing reaches requirements.json and no baseline is made before the
developer approves; approving it marks the downstream phases stale like any requirements change."""
import json

import pytest

from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator import requirement_fixes
from finagent.orchestrator.requirement_edits import RequirementEdit, RequirementEditError, propose_requirement_edit
from tests.test_change_requests import approve_requirements_and_design, final, requirements_result, setup  # noqa: F401

CRITERION = {"given": "no expenses", "when": "15.49 CHF is added", "then": "one expense is listed"}


def approved_requirements(orchestrator, client):
    client.add(final(requirements_result()))
    orchestrator.run_phase("requirements", "Idea")
    orchestrator.approve("requirements")


def staged(workspace):
    return json.loads((workspace.staging_dir / "requirements.json").read_text(encoding="utf-8"))


def edit(**fields):
    base = {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF "
            "with two decimals.", "acceptance": [CRITERION]}
    return RequirementEdit.model_validate({**base, **fields})


def test_an_edit_of_the_approved_requirements_becomes_a_proposal_without_a_model_call(setup):  # noqa: F811
    orchestrator, workspace, client = setup
    approved_requirements(orchestrator, client)
    calls, baselines = len(client.calls), len(BaselineStore(workspace).history())
    approved_text = (workspace.root / "requirements.json").read_text(encoding="utf-8")

    outcome = propose_requirement_edit(workspace, edit(), activity_log=orchestrator.activity_log)
    assert outcome.requirement_id == "REQ-001" and outcome.change == "modified" and outcome.version == 2
    assert workspace.load_manifest().state_of("requirements") == ArtifactState.IN_REVIEW
    assert staged(workspace)["requirements"][0]["statement"].endswith("with two decimals.")
    assert staged(workspace)["version"] == 2
    assert (workspace.staging_dir / "requirements.md").is_file()
    assert (workspace.root / "requirements.json").read_text(encoding="utf-8") == approved_text   # not in place
    assert len(client.calls) == calls and len(BaselineStore(workspace).history()) == baselines
    events = [json.loads(line) for line in workspace.events_path.read_text().splitlines()]
    assert any(e.get("action") == "requirements_edited" and e.get("agent") == "developer"
               and "REQ-001" in e.get("refs", []) for e in events)


def test_approving_an_edit_marks_the_design_stale_like_any_requirements_change(setup):  # noqa: F811
    orchestrator, workspace, client = setup
    approve_requirements_and_design(orchestrator, client)
    propose_requirement_edit(workspace, edit())
    orchestrator.approve("requirements")
    manifest = workspace.load_manifest()
    assert manifest.state_of("requirements") == ArtifactState.APPROVED
    assert manifest.state_of("design") == ArtifactState.STALE
    assert workspace.load_requirements().requirements[0].statement.endswith("with two decimals.")


def test_a_requirement_can_be_added_and_removed(setup):  # noqa: F811
    orchestrator, workspace, client = setup
    approved_requirements(orchestrator, client)
    added = propose_requirement_edit(workspace, edit(id=None, title="Monthly total",
                                                     statement="The system shall show the monthly total."))
    assert added.requirement_id == "REQ-002" and added.change == "added"
    assert [r["id"] for r in staged(workspace)["requirements"]] == ["REQ-001", "REQ-002"]
    removed = propose_requirement_edit(workspace, edit(remove=True))
    assert removed.change == "removed" and [r["id"] for r in staged(workspace)["requirements"]] == ["REQ-002"]


def test_editing_a_proposal_under_review_changes_that_proposal(setup):  # noqa: F811
    orchestrator, workspace, client = setup
    client.add(final(requirements_result()))
    orchestrator.run_phase("requirements", "Idea")                      # v1 in review, nothing approved yet
    outcome = propose_requirement_edit(workspace, edit())
    assert outcome.version == 1                                          # the same proposal, edited
    assert workspace.load_manifest().state_of("requirements") == ArtifactState.IN_REVIEW
    assert staged(workspace)["requirements"][0]["statement"].endswith("with two decimals.")


def test_unchanged_examples_and_assumptions_are_kept(setup):  # noqa: F811
    orchestrator, workspace, client = setup
    result = requirements_result()
    result["requirements"][0]["assumptions"] = ["Amounts are in CHF."]
    client.add(final(result))
    orchestrator.run_phase("requirements", "Idea")
    propose_requirement_edit(workspace, edit())
    assert staged(workspace)["requirements"][0]["assumptions"] == ["Amounts are in CHF."]


@pytest.mark.parametrize("bad, message", [
    ({"statement": "  "}, "statement"),
    ({"acceptance": []}, "acceptance"),
    ({"id": "REQ-404"}, "REQ-404"),
])
def test_an_invalid_edit_is_refused_and_changes_nothing(setup, bad, message):  # noqa: F811
    orchestrator, workspace, client = setup
    approved_requirements(orchestrator, client)
    with pytest.raises(RequirementEditError, match=message):
        propose_requirement_edit(workspace, edit(**bad))
    assert workspace.load_manifest().state_of("requirements") == ArtifactState.APPROVED
    assert not (workspace.staging_dir / "requirements.json").exists()


def test_an_edit_that_changes_nothing_is_refused(setup):  # noqa: F811
    orchestrator, workspace, client = setup
    approved_requirements(orchestrator, client)
    with pytest.raises(RequirementEditError, match="nothing changed"):
        propose_requirement_edit(workspace, edit(statement="The system shall record an expense in CHF."))


def test_no_edit_before_there_are_requirements(setup):  # noqa: F811
    _, workspace, _ = setup
    with pytest.raises(RequirementEditError, match="P1"):
        propose_requirement_edit(workspace, edit(id=None))


def test_no_edit_while_a_requirement_correction_is_open(setup, monkeypatch):  # noqa: F811
    orchestrator, workspace, client = setup
    approved_requirements(orchestrator, client)
    monkeypatch.setattr(requirement_fixes, "run_phase_block", lambda ws: "the correction of REQ-001 is open")
    with pytest.raises(RequirementEditError, match="correction of REQ-001"):
        propose_requirement_edit(workspace, edit())


def test_acceptance_criteria_are_written_one_per_line_and_shown_the_same_way():
    from finagent.orchestrator.requirement_edits import acceptance_text, parse_acceptance
    text = "no expenses | 15.49 CHF is added | one expense is listed\n\n  a | b | c  \n"
    criteria = parse_acceptance(text)
    assert [(c.given, c.when, c.then) for c in criteria] == [
        ("no expenses", "15.49 CHF is added", "one expense is listed"), ("a", "b", "c")]
    assert parse_acceptance(acceptance_text(criteria)) == criteria
    with pytest.raises(RequirementEditError, match="line 2"):
        parse_acceptance("a | b | c\nonly given | and when")


def test_no_new_version_while_a_maintenance_request_is_in_progress(setup, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from finagent.orchestrator import maintenance
    orchestrator, workspace, client = setup
    approved_requirements(orchestrator, client)
    monkeypatch.setattr(maintenance, "active_request", lambda ws: SimpleNamespace(id="abc123"))
    with pytest.raises(RequirementEditError, match="abc123"):
        propose_requirement_edit(workspace, edit())
    assert workspace.load_manifest().state_of("requirements") == ArtifactState.APPROVED
