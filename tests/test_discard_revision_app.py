"""WP6 in the real app: a pending design revision is discarded after an explicit confirmation (no model call)."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.ui.session import approve_action, run_phase_action
from tests.test_ui_session import DESIGN_RESULT, client, final, requirements_result  # noqa: F401 (fixture)

APP = Path(__file__).resolve().parents[1] / "app.py"


def open_phase(tmp_path, monkeypatch, client, phase, design_revision=True):  # noqa: F811
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    workspace = Workspace.create(tmp_path / "workspaces" / "pet", "Personal Expense Tracker")
    client.add(final(requirements_result()))
    run_phase_action(workspace, "requirements", "Expense tracker")
    approve_action(workspace, "requirements")
    client.add(final(DESIGN_RESULT))
    run_phase_action(workspace, "design")
    if design_revision:
        approve_action(workspace, "design")
        client.add(final(DESIGN_RESULT))
        run_phase_action(workspace, "design", "Add a category class")          # design v2 in review
    app = AppTest.from_file(str(APP), default_timeout=90).run()
    app.radio(key="phase").set_value(phase).run()
    assert not app.exception
    return workspace, app


def test_a_design_revision_is_discarded_only_after_the_confirmation(tmp_path, monkeypatch, client):  # noqa: F811
    workspace, app = open_phase(tmp_path, monkeypatch, client, "P2")
    calls = len(client.calls)
    assert app.button(key="discard_revision_design").disabled                  # needs the confirmation first
    app.checkbox(key="discard_confirm_design").check().run()
    app.button(key="discard_revision_design").click().run()
    assert not app.exception
    manifest = workspace.load_manifest()
    assert (manifest.state_of("design"), manifest.artifacts["design"].version) == (ArtifactState.APPROVED, 1)
    assert len(client.calls) == calls                                           # no model call
    assert any("v2" in str(m.value) and "v1" in str(m.value) for m in app.success)


def test_no_discard_for_a_first_version(tmp_path, monkeypatch, client):  # noqa: F811
    _, app = open_phase(tmp_path, monkeypatch, client, "P2", design_revision=False)   # design v1 in review
    assert not [b for b in app.button if b.key == "discard_revision_design"]
