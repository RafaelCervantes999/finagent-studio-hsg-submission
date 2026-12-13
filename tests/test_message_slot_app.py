"""Action messages appear once at the top of the page without moving the elements below them.
Real app.py (AppTest), a real workspace; no model calls."""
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
    return root


def next_slot(app):
    return next(index for index, child in sorted(app.main.children.items())
                if any(str(getattr(e, "value", "")).startswith("Next:") for e in _walk(child)))


def _walk(node):
    yield node
    for child in getattr(node, "children", {}).values():
        yield from _walk(child)


def test_a_shown_message_does_not_move_the_page_below_it(root):
    """December 2026 browser run: right after Run tests, choosing "Module to fix" in a P5 failure card closed the
    card. The message shown once at the top was gone on that rerun, every element below moved up one slot, and the
    browser rebuilt the moved expanders closed."""
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.run()
    quiet = next_slot(app)

    app.session_state["error"] = "A workspace problem."
    app.session_state["flash"] = "Created the workspace."
    app.session_state["message"] = ("warning", "Test run run-002: 33 passed, 14 failed.")
    app.run()
    assert [box.value for box in app.error] == ["A workspace problem."]
    assert "Test run run-002: 33 passed, 14 failed." in [box.value for box in app.warning]
    assert next_slot(app) == quiet                       # the messages share one slot that is always there

    app.run()                                            # the next rerun: the messages are gone, nothing moved
    assert not app.error and next_slot(app) == quiet
