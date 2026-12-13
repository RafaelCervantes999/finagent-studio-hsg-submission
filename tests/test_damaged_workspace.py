"""Damaged workspace files (audit, December 2026, fault injection through app.py). Before the fix a cut-off
workspace.json stopped Studio for every workspace, and a cut-off manifest.json or design/model.json or a damaged
publishing.json raised a traceback on every phase. Now the damaged file is named, the other workspaces stay usable,
and the file can be put back from the latest baseline (the damaged copy is kept)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.ui.state import damaged_files, list_workspaces, restore_damaged_files, workspace_problem

APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def approved_workspace(root: Path, slug: str, project: str) -> Workspace:
    workspace = Workspace.create(root / slug, project)
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    manifest.approve("requirements")
    workspace.save_manifest(manifest)
    BaselineStore(workspace).commit_baseline("approve requirements v1")
    return workspace


def cut(path: Path) -> None:
    text = path.read_text()
    path.write_text(text[: len(text) // 2])


def open_app(slug: str | None = None, phase: str | None = None) -> AppTest:
    app = AppTest.from_file(APP, default_timeout=60).run()
    if slug:
        app.selectbox(key="workspace").set_value(slug).run()
    if phase:
        app.radio(key="phase").set_value(phase).run()
    return app


def test_a_damaged_workspace_json_does_not_stop_studio_for_the_other_workspaces(root):
    approved_workspace(root, "a_broken", "Broken")
    approved_workspace(root, "b_fine", "Fine")
    (root / "a_broken" / "workspace.json").write_text("{")

    entries = {e.slug: e for e in list_workspaces(root)}
    assert entries["a_broken"].problem.startswith("workspace.json cannot be read")
    app = open_app()
    assert not app.exception
    assert "workspace.json cannot be read" in app.error[0].value and "other workspaces are not affected" in app.error[0].value
    app = open_app("b_fine", "P2")
    assert not app.exception and app.selectbox(key="workspace").value == "b_fine"


@pytest.mark.parametrize("damage", ["cut", "empty", "wrong_shape", "missing"])
def test_a_damaged_manifest_is_reported_and_restored_from_the_latest_baseline(root, damage):
    workspace = approved_workspace(root, "s1_app", "App")
    manifest = workspace.manifest_path
    original = manifest.read_text()
    {"cut": cut, "empty": lambda p: p.write_text(""), "wrong_shape": lambda p: p.write_text('{"artifacts": 5}'),
     "missing": lambda p: p.unlink()}[damage](manifest)

    app = open_app("s1_app")
    assert not app.exception and not app.radio                              # no phase is offered while damaged
    assert "manifest.json cannot be read" in app.error[0].value
    assert app.button(key="restore_damaged").disabled                       # only after the confirmation

    app.checkbox(key="confirm_restore_damaged_s1_app").check().run()
    app.button(key="restore_damaged").click().run()
    assert not app.exception
    assert manifest.read_text() == original
    if damage != "missing":
        assert len(list(manifest.parent.glob("manifest.json.damaged-*"))) == 1      # nothing is lost
    assert any("Restored manifest.json from baseline-1" in s.value for s in app.success)
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception and not app.error


def test_a_damaged_design_model_is_reported_without_a_traceback(root):
    workspace = approved_workspace(root, "s2_app", "App")
    (workspace.root / "design" / "model.json").write_text('{"project": "P", "classes": [{"id": "CLS-')
    assert workspace_problem(workspace.root).startswith("design/model.json cannot be read")
    assert damaged_files(workspace.root) == ["design/model.json"]
    app = open_app("s2_app")
    assert not app.exception and not app.radio
    assert "design/model.json cannot be read" in app.error[0].value
    with pytest.raises(ValueError, match="not in baseline-1; repair it by hand"):  # never approved: no copy
        restore_damaged_files(workspace.root)


def test_a_damaged_publishing_record_only_affects_the_release_history(root):
    workspace = approved_workspace(root, "s3_app", "App")
    (workspace.root / "publishing").mkdir()
    (workspace.root / "publishing" / "publishing.json").write_text("{")
    app = open_app("s3_app")
    for phase in ("P1", "P6", "P7"):
        app.radio(key="phase").set_value(phase).run()
        assert not app.exception
    assert any("release history cannot be shown" in w.value for w in app.warning)


def test_restore_refuses_without_a_baseline_and_when_nothing_is_damaged(root):
    workspace = Workspace.create(root / "fresh", "Fresh")
    with pytest.raises(ValueError, match="no damaged file"):
        restore_damaged_files(workspace.root)
    workspace.manifest_path.write_text("{")
    with pytest.raises(ValueError, match="no approved baseline"):
        restore_damaged_files(workspace.root)
    assert workspace.manifest_path.read_text() == "{"                      # left as it was
