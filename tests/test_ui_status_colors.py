"""Tests for the colour-coded status system."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.ui.theme import STATUS_STYLES, pill, status_css, status_key

APP = Path(__file__).resolve().parents[1] / "app.py"

EXPECTED = {
    "APPROVED": ("#DCFCE7", "#166534"),
    "MISSING": ("#FEE2E2", "#991B1B"),
    "IN_REVIEW": ("#DBEAFE", "#1E40AF"),
    "DRAFT": ("#FEF3C7", "#92400E"),
    "STALE": ("#F3E8FF", "#6B21A8"),
    "FAILED": ("#FECACA", "#7F1D1D"),
}


def test_palette_matches_the_specification():
    for state, (background, text) in EXPECTED.items():
        assert STATUS_STYLES[state][:2] == (background, text), state


def test_missing_and_failed_differ_by_more_than_hue():
    missing, failed = pill("MISSING"), pill("FAILED")
    assert "dashed" in missing and "solid" in failed
    assert "font-weight: 700" in failed and "font-weight: 600" in missing
    assert STATUS_STYLES["MISSING"][0] != STATUS_STYLES["FAILED"][0]


def test_pills_keep_readable_labels():
    assert ">IN REVIEW</span>" in pill("IN_REVIEW")
    assert ">APPROVED</span>" in pill("APPROVED")
    assert "#DCFCE7" in pill("APPROVED") and "#166534" in pill("APPROVED")


def test_maintenance_states_and_unknown_states_are_mapped_sensibly():
    assert status_key("APPROVED") == "APPROVED"
    assert status_key("2 open") == "OPEN"
    assert status_key("0 open") == "NEUTRAL"   # nothing open is not an alarm
    assert status_key("SOMETHING_ELSE") == "NEUTRAL"


def test_sidebar_rules_follow_the_phase_order():
    css = status_css(["APPROVED", "MISSING", "FAILED"])
    lines = css.splitlines()
    assert len(lines) == 3
    assert "label:nth-of-type(1)" in lines[0] and "#DCFCE7 !important" in lines[0]
    # MISSING reads "Not started" in the sidebar: neutral grey, still dashed (not colour alone)
    assert "label:nth-of-type(2)" in lines[1] and "#F1F5F9 !important" in lines[1] and "dashed" in lines[1]
    assert "#FEE2E2" not in lines[1] and "#991B1B" not in lines[1]
    assert "label:nth-of-type(3)" in lines[2] and "#FECACA !important" in lines[2]


def test_not_started_is_neutral_only_in_the_sidebar():
    bg, fg, _ = STATUS_STYLES["NOT_STARTED"]
    assert bg == STATUS_STYLES["NEUTRAL"][0] and fg == "#475569"   # readable grey (about 6.9:1 contrast)
    assert "#FEE2E2" in pill("MISSING")                           # cards and review screens are unchanged


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def test_app_injects_the_status_colours_for_the_sidebar(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    styles = [block.value for block in app.markdown if "nth-of-type(1) p span" in block.value]   # status_css, not the icons
    # A new workspace: P1 is MISSING, shown as a neutral "Not started" badge rather than red
    assert styles and "#F1F5F9" in styles[0] and "#FEE2E2" not in styles[0]
    assert "[Not started]" in app.sidebar.radio(key="phase").options[0]


def card_headers(app):
    return [block.value for block in app.main.markdown if 'class="fa-card-title"' in block.value]


def test_phase_card_shows_not_started_in_neutral_grey(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    header = next(h for h in card_headers(app) if "P1 Requirements" in h)
    assert ">Not started</span>" in header and "#475569" in header and "dashed" in header
    assert "MISSING" not in header and "#FEE2E2" not in header


def test_other_card_statuses_and_the_review_card_are_unchanged(root):
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    workspace.save_manifest(manifest)
    workspace.stage("requirements.json", '{"project": "Personal Expense Tracker"}\n')
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    headers = card_headers(app)
    assert any("P1 Requirements" in h and ">IN REVIEW</span>" in h for h in headers)
    assert any("Review decision" in h and ">IN REVIEW</span>" in h for h in headers)
    assert all("Not started" not in h for h in headers)


def test_pill_accepts_an_escaped_display_label():
    assert ">Not started</span>" in pill("NOT_STARTED", "Not started")
    assert ">a &lt;b&gt;</span>" in pill("DRAFT", "a <b>")
    assert ">IN REVIEW</span>" in pill("IN_REVIEW")               # default wording is unchanged
    