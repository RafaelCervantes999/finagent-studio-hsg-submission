"""Tests for artifact states, the phase gate and STALE propagation. No network calls."""
import json

import pytest
from pydantic import ValidationError

from finagent.artifacts.manifest import (
    ArtifactState,
    GateClosed,
    InvalidTransition,
    Manifest,
    ManifestError,
    downstream_of,
)

S = ArtifactState
SHA = "a" * 64


def approve_chain(manifest, *names):
    """Draft, submit and approve each artifact in order."""
    for name in names:
        manifest.start_draft(name)
        manifest.submit_for_review(name)
        manifest.approve(name)


def test_first_approval_of_requirements():
    manifest = Manifest()
    assert manifest.start_draft("requirements").version == 1
    assert manifest.submit_for_review("requirements").state == S.IN_REVIEW
    assert manifest.approve("requirements") == []
    record = manifest.artifacts["requirements"]
    assert (record.state, record.version, record.approved_version) == (S.APPROVED, 1, 1)


def test_invalid_transitions_are_refused():
    manifest = Manifest()
    with pytest.raises(InvalidTransition, match="cannot go from nothing to IN_REVIEW"):
        manifest.submit_for_review("requirements")
    manifest.start_draft("requirements")
    with pytest.raises(InvalidTransition, match="DRAFT to APPROVED"):
        manifest.approve("requirements")
    manifest.submit_for_review("requirements")
    manifest.approve("requirements")
    with pytest.raises(InvalidTransition, match="APPROVED to FAILED"):
        manifest.fail("requirements", "boom")


def test_gate_blocks_drafting_before_inputs_are_approved():
    manifest = Manifest()
    with pytest.raises(GateClosed, match="input\\(s\\) not approved: requirements"):
        manifest.start_draft("design")
    approve_chain(manifest, "requirements")
    with pytest.raises(GateClosed, match="design, code"):
        manifest.start_draft("tests")


def test_reject_returns_to_draft_with_the_same_version():
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    record = manifest.reject("requirements")
    assert (record.state, record.version) == (S.DRAFT, 1)
    with pytest.raises(InvalidTransition):
        manifest.reject("requirements")


def test_drafts_remember_which_input_versions_they_used():
    manifest = Manifest()
    approve_chain(manifest, "requirements")
    assert manifest.start_draft("design").based_on == {"requirements": 1}


def test_new_requirements_version_makes_everything_downstream_stale():
    manifest = Manifest()
    approve_chain(manifest, "requirements", "design", "code", "tests", "deployment")
    manifest.start_draft("requirements")  # Net 30 -> Net 60 change
    assert manifest.artifacts["requirements"].version == 2
    manifest.submit_for_review("requirements")
    made_stale = manifest.approve("requirements")
    assert made_stale == ["design", "code", "tests", "deployment"]
    assert manifest.stale_artifacts() == ["design", "code", "tests", "deployment"]


def test_stale_input_blocks_downstream_work():
    manifest = Manifest()
    approve_chain(manifest, "requirements", "design", "code")
    approve_chain(manifest, "requirements")  # version 2
    with pytest.raises(GateClosed, match="design"):
        manifest.start_draft("code")


def test_re_review_keeps_the_version_and_refreshes_inputs():
    manifest = Manifest()
    approve_chain(manifest, "requirements", "design", "code")
    approve_chain(manifest, "requirements")
    manifest.submit_for_review("design")  # STALE -> IN_REVIEW
    assert manifest.approve("design") == []  # same version: nothing new becomes stale
    design = manifest.artifacts["design"]
    assert (design.state, design.version, design.based_on) == (S.APPROVED, 1, {"requirements": 2})
    assert manifest.state_of("code") == S.STALE


def test_regenerate_creates_a_new_version_on_the_new_inputs():
    manifest = Manifest()
    approve_chain(manifest, "requirements", "design")
    approve_chain(manifest, "requirements")
    record = manifest.start_draft("design")  # STALE -> DRAFT
    assert (record.version, record.based_on) == (2, {"requirements": 2})


def test_draft_built_on_outdated_inputs_cannot_be_approved():
    manifest = Manifest()
    approve_chain(manifest, "requirements")
    manifest.start_draft("design")  # built on requirements v1
    approve_chain(manifest, "requirements")  # requirements v2 approved meanwhile
    manifest.submit_for_review("design")
    with pytest.raises(GateClosed, match="older version\\(s\\) of requirements"):
        manifest.approve("design")


def test_failure_and_retry():
    manifest = Manifest()
    manifest.start_draft("requirements")
    failed = manifest.fail("requirements", "LLM timeout")
    assert (failed.state, failed.failure_reason) == (S.FAILED, "LLM timeout")
    retried = manifest.start_draft("requirements")
    assert (retried.state, retried.version, retried.failure_reason) == (S.DRAFT, 1, None)


def test_dependency_order():
    assert downstream_of("requirements") == ["design", "code", "tests", "deployment"]
    assert downstream_of("code") == ["tests", "deployment"]
    assert downstream_of("deployment") == []
    with pytest.raises(ManifestError, match="unknown artifact"):
        Manifest().state_of("slides")


def test_manifest_json_matches_the_blueprint_shape():
    manifest = Manifest()
    approve_chain(manifest, "requirements")
    data = json.loads(manifest.model_dump_json())
    assert data["artifacts"]["requirements"]["state"] == "APPROVED"
    assert data["artifacts"]["requirements"]["version"] == 1
    assert Manifest.model_validate_json(manifest.model_dump_json()) == manifest
    assert manifest.summary()["design"] == "MISSING"


def test_baselines_and_file_records():
    manifest = Manifest()
    assert manifest.next_baseline() == 1
    manifest.record_file("src/invoice.py", SHA)
    assert manifest.files["src/invoice.py"].baseline == 1
    with pytest.raises(ValidationError):
        manifest.record_file("src/bad.py", "not-a-hash")
        