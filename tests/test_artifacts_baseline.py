"""Tests for git baselines in a workspace. Uses real git in temporary folders; no network."""
import shutil

import pytest

from finagent.artifacts.baseline import BaselineError, BaselineStore, approve_and_baseline
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def requirements(statement, version=1):
    return RequirementsDocument.model_validate({
        "project": "Global AR Manager",
        "version": version,
        "requirements": [{
            "id": "REQ-009",
            "title": "Credit terms",
            "statement": statement,
            "acceptance": [{"given": "a new invoice", "when": "it is issued", "then": "the due date follows the terms"}],
        }],
    })


REQ_V1 = requirements("The system shall apply Net 30 terms to new invoices.")
REQ_V2 = requirements("The system shall apply Net 60 terms to new invoices for Alpine Medical GmbH.", version=2)
DESIGN = DesignModel.model_validate({
    "project": "Global AR Manager",
    "classes": [{"id": "CLS-CreditTerms", "name": "CreditTerms", "traces": ["REQ-009"]}],
})


@pytest.fixture
def workspace(tmp_path):
    return Workspace.create(tmp_path / "s2_ar_manager", "Global AR Manager")


@pytest.fixture
def store(workspace):
    return BaselineStore(workspace)


def draft_and_submit(workspace, name):
    manifest = workspace.load_manifest()
    manifest.start_draft(name)
    manifest.submit_for_review(name)
    workspace.save_manifest(manifest)


def test_init_creates_a_separate_repository_once(workspace, store):
    assert not store.initialised
    store.init()
    store.init()  # second call is harmless
    assert (workspace.root / ".git").is_dir()
    assert store.history() == []


def test_first_baseline_commits_and_tags(workspace, store):
    workspace.save_requirements(REQ_V1)
    baseline = store.commit_baseline("initial requirements")
    assert baseline.number == 1
    assert len(baseline.commit) == 40
    assert workspace.load_manifest().baseline == 1
    assert store.is_clean()
    assert "requirements.json" in store.tracked_files()


def test_staging_is_never_committed(workspace, store):
    workspace.stage("src/invoice.py", "class Invoice:\n    pass\n")
    store.commit_baseline("empty project")
    assert not any(path.startswith("staging/") for path in store.tracked_files())


def test_file_hashes_are_refreshed_to_the_new_baseline(workspace, store):
    workspace.stage("src/invoice.py", "class Invoice:\n    pass\n")
    workspace.apply_staged()
    assert workspace.load_manifest().files["src/invoice.py"].baseline == 0
    store.commit_baseline("code v1")
    assert workspace.load_manifest().files["src/invoice.py"].baseline == 1


def test_history_lists_baselines_in_order(workspace, store):
    workspace.save_requirements(REQ_V1)
    store.commit_baseline("requirements v1")
    workspace.save_requirements(REQ_V2)
    store.commit_baseline("requirements v2")
    history = store.history()
    assert [b.number for b in history] == [1, 2]
    assert [b.message for b in history] == ["requirements v1", "requirements v2"]


def test_diff_and_changed_files_between_baselines(workspace, store):
    workspace.save_requirements(REQ_V1)
    store.commit_baseline("requirements v1")
    workspace.save_requirements(REQ_V2)
    store.commit_baseline("requirements v2")
    diff = store.diff(1, 2, paths=["requirements.md"])
    assert "-The system shall apply Net 30 terms" in diff
    assert "+The system shall apply Net 60 terms" in diff
    assert store.changed_files(1, 2) == ["manifest.json", "requirements.json", "requirements.md"]


def test_diff_against_the_current_files(workspace, store):
    workspace.save_requirements(REQ_V1)
    store.commit_baseline("requirements v1")
    workspace.save_requirements(REQ_V2)  # not committed yet
    assert not store.is_clean()
    assert "Net 60" in store.diff(1)


def test_approve_and_baseline_commits_the_approved_state(workspace, store):
    draft_and_submit(workspace, "requirements")
    workspace.save_requirements(REQ_V1)
    baseline, made_stale = approve_and_baseline(workspace, store, "requirements")
    assert (baseline.number, baseline.message, made_stale) == (1, "approve requirements v1", [])
    committed_manifest = store._run("show", "baseline-1:manifest.json")
    assert '"state": "APPROVED"' in committed_manifest


def test_requirement_change_scenario(workspace, store):
    draft_and_submit(workspace, "requirements")
    workspace.save_requirements(REQ_V1)
    approve_and_baseline(workspace, store, "requirements")

    draft_and_submit(workspace, "design")
    workspace.save_design(DESIGN)
    approve_and_baseline(workspace, store, "design")

    draft_and_submit(workspace, "requirements")  # Net 30 -> Net 60
    workspace.save_requirements(REQ_V2)
    baseline, made_stale = approve_and_baseline(workspace, store, "requirements")

    assert made_stale == ["design"]
    assert baseline.number == 3
    assert baseline.message == "approve requirements v2 (stale: design)"
    assert workspace.load_manifest().state_of("design") == ArtifactState.STALE
    assert [b.number for b in store.history()] == [1, 2, 3]


def test_unknown_baseline_is_a_clear_error(workspace, store):
    store.commit_baseline("start")
    with pytest.raises(BaselineError, match="unknown baseline baseline-9"):
        store.diff(1, 9)


def test_commits_use_the_finagent_identity(workspace, store):
    store.commit_baseline("start")
    assert store._run("log", "-1", "--format=%an <%ae>").strip() == "FinAgent Studio <finagent@localhost>"


def test_missing_git_is_reported_clearly(workspace):
    with pytest.raises(BaselineError, match="git is not installed"):
        BaselineStore(workspace, git="git-does-not-exist").commit_baseline("start")
        