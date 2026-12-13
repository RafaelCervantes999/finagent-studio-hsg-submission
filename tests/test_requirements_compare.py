"""Tests for the requirements comparison engine. Real workspace files; no network."""
import json

import pytest

from finagent.artifacts.compare import compare_requirements, load_requirements_review
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace


def requirement(req_id, title="Record an expense", statement="The system shall record an expense in CHF.",
                priority="must", acceptance=None, examples=None, assumptions=None):
    data = {"id": req_id, "title": title, "statement": statement, "priority": priority,
            "acceptance": acceptance if acceptance is not None else [
                {"given": "no expenses", "when": "15.49 CHF is added", "then": "one expense is listed"}],
            "examples": examples or [], "assumptions": assumptions or []}
    return data


def document(*requirements, version=1, project="Personal Expense Tracker", open_questions=None):
    return RequirementsDocument.model_validate({"project": project, "version": version,
                                                "requirements": list(requirements),
                                                "open_questions": open_questions or []})


# ---------- pure comparison ----------

def test_initial_proposal_counts_everything_as_added():
    proposed = document(requirement("REQ-001"), requirement("REQ-002", title="Budgets"))
    comparison = compare_requirements(None, proposed)
    assert comparison.is_initial and comparison.approved_version is None
    assert comparison.counts == {"added": 2, "modified": 0, "removed": 0, "unchanged": 0}
    assert comparison.has_changes


def test_identical_documents_have_no_changes():
    doc = document(requirement("REQ-001"))
    comparison = compare_requirements(doc, doc)
    assert comparison.counts["unchanged"] == 1 and not comparison.has_changes


def test_added_modified_removed_and_unchanged_by_id():
    approved = document(requirement("REQ-001"), requirement("REQ-002", title="Budgets"),
                        requirement("REQ-003", title="Old export", priority="could", acceptance=[]))
    proposed = document(requirement("REQ-002", title="Monthly budgets"), requirement("REQ-001"),
                        requirement("REQ-004", title="Refunds"), version=2)
    comparison = compare_requirements(approved, proposed)
    assert [(c.requirement_id, c.kind) for c in comparison.changes] == [
        ("REQ-002", "modified"), ("REQ-001", "unchanged"), ("REQ-004", "added"), ("REQ-003", "removed")]
    assert comparison.counts == {"added": 1, "modified": 1, "removed": 1, "unchanged": 1}
    assert comparison.by_kind("removed")[0].title == "Old export"


def test_field_level_changes_for_short_and_long_fields():
    approved = document(requirement("REQ-001"))
    proposed = document(requirement("REQ-001", statement="The system shall record an expense in CHF or EUR.",
                                    priority="should"))
    (change,) = compare_requirements(approved, proposed).changes
    assert change.kind == "modified"
    summaries = {f.field: f.summary for f in change.fields}
    assert summaries == {"statement": "Statement reworded", "priority": "Priority: must → should"}
    statement = next(f for f in change.fields if f.field == "statement")
    assert statement.before.endswith("in CHF.") and statement.after.endswith("CHF or EUR.")


def test_list_fields_report_added_and_removed_items():
    old_criterion = {"given": "no expenses", "when": "15.49 CHF is added", "then": "one expense is listed"}
    new_criterion = {"given": "a budget of 200.00 CHF", "when": "215.50 CHF is spent", "then": "a warning shows"}
    approved = document(requirement("REQ-001", acceptance=[old_criterion]))
    proposed = document(requirement("REQ-001", acceptance=[new_criterion]))
    (field,) = compare_requirements(approved, proposed).changes[0].fields
    assert field.summary == "Acceptance criteria: 1 → 1 (1 added, 1 removed)"
    assert field.added_items == [new_criterion] and field.removed_items == [old_criterion]


def test_assumptions_and_examples_and_whitespace():
    approved = document(requirement("REQ-001", assumptions=["Single user"]))
    proposed = document(requirement("REQ-001", assumptions=["Single user", "CHF only"],
                                    examples=[{"inputs": {"budget": "200.00 CHF"}, "expected": {"left": "0.00 CHF"}}]))
    fields = {f.field: f for f in compare_requirements(approved, proposed).changes[0].fields}
    assert fields["assumptions"].added_items == ["CHF only"]
    assert fields["examples"].summary == "Worked examples: 0 → 1 (1 added, 0 removed)"
    padded = document(requirement("REQ-001", title="  Record an expense  ", assumptions=["Single user"]))
    assert compare_requirements(approved, padded).changes[0].kind == "unchanged"  # stripped on load


def test_open_questions_and_project_rename():
    approved = document(requirement("REQ-001"), open_questions=["Which currency?"])
    proposed = document(requirement("REQ-001"), project="Expense Tracker (CHF)",
                        open_questions=["Should refunds be supported?"])
    comparison = compare_requirements(approved, proposed)
    assert comparison.open_questions_added == ["Should refunds be supported?"]
    assert comparison.open_questions_resolved == ["Which currency?"]
    assert comparison.project_renamed == ("Personal Expense Tracker", "Expense Tracker (CHF)")
    assert comparison.has_changes


# ---------- workspace loader ----------

def advance(manifest, approvals):
    """Approve the requirements `approvals` times, then open one more version for review."""
    for _ in range(approvals):
        manifest.start_draft("requirements")
        manifest.submit_for_review("requirements")
        manifest.approve("requirements")


@pytest.fixture
def workspace(tmp_path):
    return Workspace.create(tmp_path / "s1", "Personal Expense Tracker")


def test_no_proposal_reports_the_approved_version(workspace):
    manifest = Manifest()
    advance(manifest, 1)
    workspace.save_manifest(manifest)
    workspace.save_requirements(document(requirement("REQ-001")))
    review = load_requirements_review(workspace)
    assert (review.status, review.approved_version, review.comparison) == ("no_proposal", 1, None)


def test_initial_proposal_from_the_workspace(workspace):
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    workspace.save_manifest(manifest)
    workspace.stage("requirements.json", document(requirement("REQ-001")).model_dump_json())
    review = load_requirements_review(workspace)
    assert review.status == "ok"
    assert (review.approved_version, review.proposed_version) == (None, 1)
    assert review.comparison.is_initial and review.comparison.counts["added"] == 1


def test_revision_keeps_approved_and_proposed_versions_apart(workspace):
    manifest = Manifest()
    advance(manifest, 2)                       # v1 and v2 approved
    manifest.start_draft("requirements")       # v3 in progress
    manifest.submit_for_review("requirements")
    workspace.save_manifest(manifest)
    approved = document(requirement("REQ-001"), requirement("REQ-002", title="Budgets"), version=2)
    workspace.save_requirements(approved)
    proposed = document(requirement("REQ-001"), requirement("REQ-002", title="Monthly budgets"),
                        requirement("REQ-003", title="Multi-currency"), version=3)
    workspace.stage("requirements.json", proposed.model_dump_json())

    review = load_requirements_review(workspace)
    assert (review.approved_version, review.proposed_version) == (2, 3)
    assert review.comparison.counts == {"added": 1, "modified": 1, "removed": 0, "unchanged": 1}
    assert workspace.load_requirements() == approved  # the approved file was only read


def test_invalid_proposals_are_reported_not_raised(workspace):
    workspace.stage("requirements.json", "{not json")
    broken = load_requirements_review(workspace)
    assert broken.status == "invalid" and broken.error.startswith("The proposed requirements are not valid")

    bad = {"project": "P", "requirements": [requirement("REQ-1")]}  # ID does not match REQ-###
    workspace.stage("requirements.json", json.dumps(bad))
    invalid = load_requirements_review(workspace)
    assert invalid.status == "invalid" and "id" in invalid.error


def test_counts_always_list_all_four_kinds():
    comparison = compare_requirements(None, document(requirement("REQ-001")))
    assert list(comparison.counts) == ["added", "modified", "removed", "unchanged"]
    