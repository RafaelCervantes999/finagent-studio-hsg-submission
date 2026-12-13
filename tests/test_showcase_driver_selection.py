"""The scripted showcase driver works in exactly the workspace it names, or stops before anything happens.

Found on 2026-12-07: Studio.open() selected its workspace only when the slug was among the selectbox options, but
the options a test sees are the displayed labels (project names), never the slugs. The selection was skipped without
a word and the app stayed on its default (the first workspace in the folder), so a P1 run meant for a new treasury
workspace ran in another project's workspace. Recordings never showed it: their folder holds a single workspace.

The driver now selects by slug, checks that the app shows exactly that workspace, and stops with ScenarioError
before any click (so before any model call) when it cannot: a missing workspace, or an app that reads another
workspaces folder. It never falls back to the workspace that happens to be selected."""
import hashlib

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.workspace import Workspace
from scripts.showcase_scenarios import APP, ScenarioError, Studio
from tests.test_ui_session import client  # noqa: F401 (fixture)


def snapshot(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file() and ".git" not in p.parts}


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / "workspaces"
    Workspace.create(root / "aaa_first", "Personal Expense Tracker")      # the app's default (first in the folder)
    Workspace.create(root / "zzz_target", "Corporate Treasury Dashboard")
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(root))
    return root


def test_the_named_workspace_is_selected_not_the_default(root):
    assert AppTest.from_file(APP, default_timeout=60).run().session_state["workspace"] == "aaa_first"   # default
    app = Studio(root, "zzz_target", say=lambda text: None).open("P1")
    assert app.session_state["workspace"] == "zzz_target"
    assert app.selectbox(key="workspace").value == "zzz_target"


def test_a_missing_workspace_stops_before_any_click_or_model_call(root, client):  # noqa: F811
    before = {name: snapshot(root / name) for name in ("aaa_first", "zzz_target")}
    studio = Studio(root, "s3_treasury", say=lambda text: None)
    with pytest.raises(ScenarioError, match="s3_treasury"):
        studio.requirements("Our treasury team needs to see our cash and where it is heading.", "answers")
    assert studio.clicks == 0 and client.calls == []
    assert {name: snapshot(root / name) for name in ("aaa_first", "zzz_target")} == before   # nothing changed


def test_an_app_reading_another_workspaces_folder_is_refused(root, tmp_path):
    other = tmp_path / "elsewhere"
    Workspace.create(other / "zzz_target", "Corporate Treasury Dashboard")
    with pytest.raises(ScenarioError, match="workspaces folder"):
        Studio(other, "zzz_target", say=lambda text: None).open("P1")


def test_creating_a_workspace_still_needs_no_selection(root):
    studio = Studio(root, "new_one", say=lambda text: None)
    studio.create("New Project")
    assert (root / "new_one" / "workspace.json").is_file()
    assert studio.open("P1").session_state["workspace"] == "new_one"
