"""A browser refresh starts a new Streamlit session: the workspace and phase come back from the page URL.
Real app.py (AppTest), real workspaces; no model calls."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.ui.state import create_workspace

APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / "workspaces"
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(root))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    create_workspace(root, "alpha", "Alpha Tracker")
    create_workspace(root, "beta", "Beta Planner")
    return root


def new_session(**params):
    """What the browser does on a refresh: a new session that only knows the URL."""
    app = AppTest.from_file(str(APP), default_timeout=60)
    for key, value in params.items():
        app.query_params[key] = value
    app.run()
    assert not app.exception
    return app


def test_a_refresh_reopens_the_workspace_and_phase_of_the_url(root):
    """December 2026 browser journey: every refresh landed on the first workspace's P1."""
    app = new_session()
    assert (app.selectbox(key="workspace").value, app.radio(key="phase").value) == ("alpha", "P1")

    app.selectbox(key="workspace").set_value("beta").run()
    app.radio(key="phase").set_value("P5").run()
    assert (app.query_params["workspace"], app.query_params["phase"]) == ("beta", "P5")

    refreshed = new_session(workspace="beta", phase="P5")
    assert (refreshed.selectbox(key="workspace").value, refreshed.radio(key="phase").value) == ("beta", "P5")
    assert any("P5 Testing" in block.value for block in refreshed.markdown)


def test_an_unknown_workspace_or_phase_in_the_url_falls_back_safely(root):
    app = new_session(workspace="deleted_one", phase="P9")
    assert (app.selectbox(key="workspace").value, app.radio(key="phase").value) == ("alpha", "P1")
    assert (app.query_params["workspace"], app.query_params["phase"]) == ("alpha", "P1")


def test_switching_workspace_in_a_session_still_starts_on_p1(root):
    """The URL only restores a new session; a switch inside a session keeps the existing reset to P1."""
    app = new_session(workspace="alpha", phase="P4")
    assert app.radio(key="phase").value == "P4"
    app.selectbox(key="workspace").set_value("beta").run()
    assert app.radio(key="phase").value == "P1" and app.query_params["phase"] == "P1"
