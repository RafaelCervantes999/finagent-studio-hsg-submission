"""Tests for workspace layout, atomic storage, staging and path safety. No network calls."""
import hashlib
import json

import pytest

from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, WorkspaceError

REQUIREMENTS = RequirementsDocument.model_validate({
    "project": "Global AR Manager",
    "requirements": [{
        "id": "REQ-007",
        "title": "Record a partial payment",
        "statement": "The system shall reduce the outstanding balance by each recorded payment.",
        "acceptance": [{"given": "an invoice of 10,000.00 EUR", "when": "4,000.00 EUR is paid",
                        "then": "6,000.00 EUR is outstanding"}],
    }],
})

DESIGN = DesignModel.model_validate({
    "project": "Global AR Manager",
    "classes": [
        {"id": "CLS-Invoice", "name": "Invoice", "traces": ["REQ-007"]},
        {"id": "CLS-Payment", "name": "Payment"},
    ],
    "relations": [{"from": "CLS-Invoice", "to": "CLS-Payment", "kind": "aggregation"}],
})


@pytest.fixture
def workspace(tmp_path):
    return Workspace.create(tmp_path / "s2_ar_manager", "Global AR Manager")


# ---------- create and open ----------

def test_create_builds_the_blueprint_layout(workspace):
    for directory in ["design/behavior", "design/generated", "design/rendered",
                      "src", "tests", "deploy", "staging", "llm_cache"]:
        assert (workspace.root / directory).is_dir(), directory
    assert json.loads((workspace.root / "workspace.json").read_text())["project"] == "Global AR Manager"
    assert "staging/" in (workspace.root / ".gitignore").read_text()
    assert workspace.load_manifest() == Manifest()


def test_create_refuses_a_non_empty_folder_and_open_refuses_a_plain_folder(tmp_path):
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "notes.txt").write_text("hello")
    with pytest.raises(WorkspaceError, match="not empty"):
        Workspace.create(occupied, "X")
    with pytest.raises(WorkspaceError, match="not a FinAgent workspace"):
        Workspace.open(occupied)


def test_open_and_manifest_round_trip(workspace):
    manifest = Manifest()
    manifest.start_draft("requirements")
    workspace.save_manifest(manifest)
    reopened = Workspace.open(workspace.root)
    assert reopened.project == "Global AR Manager"
    assert reopened.load_manifest() == manifest


# ---------- artifacts ----------

def test_requirements_are_saved_with_their_markdown_view(workspace):
    assert workspace.load_requirements() is None
    workspace.save_requirements(REQUIREMENTS)
    assert workspace.load_requirements() == REQUIREMENTS
    markdown = workspace.requirements_markdown_path.read_text()
    assert "## REQ-007 Record a partial payment" in markdown
    updated = REQUIREMENTS.model_copy(update={"version": 2})
    workspace.save_requirements(updated)
    assert "Version 2." in workspace.requirements_markdown_path.read_text()


def test_design_is_saved_with_blueprint_keys(workspace):
    assert workspace.load_design() is None
    workspace.save_design(DESIGN)
    assert workspace.load_design() == DESIGN
    assert json.loads(workspace.design_path.read_text())["relations"][0]["from"] == "CLS-Invoice"


def test_atomic_writes_leave_no_temporary_files(workspace):
    workspace.save_requirements(REQUIREMENTS)
    workspace.save_design(DESIGN)
    workspace.stage("src/invoice.py", "class Invoice:\n    pass\n")
    assert list(workspace.root.rglob("*.tmp")) == []


# ---------- path safety ----------

def test_unsafe_and_protected_paths_are_refused(workspace):
    for bad in ["", "/etc/passwd", "../outside.py", "src/../../outside.py", " src/a.py",
                "manifest.json", "workspace.json", "events.jsonl", ".git/config",
                "staging/a.py", "llm_cache/x.json"]:
        with pytest.raises(WorkspaceError):
            workspace.stage(bad, "x")
    assert workspace.stage("src/./invoice.py", "x") == "src/invoice.py"
    assert workspace.stage("design/behavior/seq_uc03.puml", "@startuml\n@enduml\n")


# ---------- staging ----------

def test_staging_never_touches_the_workspace(workspace):
    workspace.stage("src/invoice.py", "class Invoice:\n    pass\n")
    assert not (workspace.root / "src" / "invoice.py").exists()
    assert workspace.staged_files() == ["src/invoice.py"]


def test_diff_shows_new_and_changed_files(workspace):
    workspace.stage("src/invoice.py", "class Invoice:\n    pass\n")
    workspace.apply_staged()
    workspace.stage("src/invoice.py", "class Invoice:\n    status = 'ISSUED'\n")
    workspace.stage("src/payment.py", "class Payment:\n    pass\n")
    diff = workspace.diff_staged()
    assert "-    pass" in diff and "+    status = 'ISSUED'" in diff
    assert "--- /dev/null" in diff and "+++ b/src/payment.py" in diff


def test_apply_moves_files_and_records_hashes(workspace):
    content = "class Invoice:\n    pass\n"
    workspace.stage("src/invoice.py", content)
    applied = workspace.apply_staged()
    expected_hash = hashlib.sha256(content.encode()).hexdigest()
    assert applied == {"src/invoice.py": expected_hash}
    assert (workspace.root / "src" / "invoice.py").read_text() == content
    assert workspace.staged_files() == []
    assert list(workspace.staging_dir.iterdir()) == []
    record = workspace.load_manifest().files["src/invoice.py"]
    assert (record.sha256, record.origin) == (expected_hash, "generated")


def test_apply_only_the_selected_files(workspace):
    workspace.stage("src/invoice.py", "a\n")
    workspace.stage("tests/test_invoice.py", "b\n")
    assert list(workspace.apply_staged(["src/invoice.py"])) == ["src/invoice.py"]
    assert workspace.staged_files() == ["tests/test_invoice.py"]


def test_discard_removes_proposals_only(workspace):
    workspace.stage("src/invoice.py", "original\n")
    workspace.apply_staged()
    workspace.stage("src/invoice.py", "rejected proposal\n")
    assert workspace.discard_staged() == ["src/invoice.py"]
    assert workspace.staged_files() == []
    assert (workspace.root / "src" / "invoice.py").read_text() == "original\n"


def test_applying_something_not_staged_is_an_error(workspace):
    with pytest.raises(WorkspaceError, match="not staged: src/ghost.py"):
        workspace.apply_staged(["src/ghost.py"])
        