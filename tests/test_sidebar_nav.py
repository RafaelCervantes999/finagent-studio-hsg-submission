"""Sidebar workflow navigation: scoped to the keyed phase radio, full-height rows, active phase,
structure-agnostic badge colours and preserved colours.

These tests check the stylesheet and the row-height formula. Whether the browser applies them
is verified separately by measuring the rendered rows in the browser console."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.workspace import Workspace
from finagent.ui.brand import BRAND_GREEN, BRAND_SURFACE
from finagent.ui.theme import (
    ACTION_BUTTONS,
    PHASE_NAV_SCOPE,
    PHASE_ROW,
    SIDEBAR_NAV,
    STATUS_STYLES,
    row_height_at,
    sidebar_row_height,
    status_css,
    stylesheet,
)

APP = Path(__file__).resolve().parents[1] / "app.py"


def rule(css, selector):
    """The declarations of the first rule whose selector is exactly `selector`."""
    return css.split(selector + " {", 1)[1].split("}", 1)[0]


def test_navigation_is_scoped_to_the_keyed_phase_radio_and_matches_wrapped_options():
    assert PHASE_NAV_SCOPE == '[data-testid="stSidebar"] .st-key-phase'
    assert PHASE_ROW == PHASE_NAV_SCOPE + ' [role="radiogroup"] label'   # descendant, not child
    css = stylesheet()
    assert '[role="radiogroup"] > label {' not in css                      # the old child-only selector is gone
    width_rule = css.split(PHASE_NAV_SCOPE + ",", 1)[1].split("}", 1)[0]
    assert "width: 100% !important" in width_rule                          # the whole chain stretches


def test_rows_share_the_sidebar_height_with_a_two_line_minimum():
    assert sidebar_row_height() == "clamp(56px, calc((100vh - 426px) / 7), 76px)"   # 426: measured with the usage panel
    row = rule(stylesheet(), PHASE_ROW)
    assert f"min-height: {sidebar_row_height()} !important" in row
    assert "width: 100% !important" in row and "padding: 6px 12px !important" in row


def test_row_height_lands_in_the_target_range_on_common_laptop_viewports():
    for viewport in (720, 760, 800, 830):                  # 13 to 15 inch laptops at 100 % zoom
        assert 55 <= row_height_at(viewport) <= 70, viewport
    assert row_height_at(500) == SIDEBAR_NAV["row_min_px"]  # short screens: minimum, then scrolling
    assert row_height_at(1400) == SIDEBAR_NAV["row_max_px"]


def test_labels_active_state_hover_and_focus():
    css = stylesheet()
    label = rule(css, PHASE_ROW + " p")
    assert "font-size: 16px !important" in label and "font-weight: 500" in label
    assert "display: grid !important" in label                             # uniform two-line grid
    active = rule(css, PHASE_ROW + ":has(input:checked)")
    assert BRAND_SURFACE in active and f"inset 3px 0 0 {BRAND_GREEN}" in active
    assert f"color: {BRAND_GREEN}" in rule(css, PHASE_ROW + ":has(input:checked) p")
    assert "background: #F1F5F9" in rule(css, PHASE_ROW + ":hover")
    assert f"outline: 2px solid {BRAND_GREEN}" in rule(css, PHASE_ROW + ":has(input:focus-visible)")
    assert "justify-self: start" in rule(css, PHASE_ROW + " p span")       # badges line up in one column, under
    # the name (right-aligned badges moved with the name's length in the browser, December 2026 UI review)


def test_badge_colours_work_with_direct_and_wrapped_options():
    first = status_css(["APPROVED"])
    assert "> label:nth-of-type(1) p span" in first and "> :nth-child(1) p span" in first
    assert "#DCFCE7 !important" in first


def test_existing_colours_are_preserved():
    assert BRAND_GREEN == "#004225"
    assert ACTION_BUTTONS["run_phase"][0] == "#F4B942"
    assert ACTION_BUTTONS["approve"][0] == "#21845B"
    assert ACTION_BUTTONS["reject"][0] == "#C73E4D"
    assert STATUS_STYLES["APPROVED"][:2] == ("#DCFCE7", "#166534")
    assert STATUS_STYLES["MISSING"][:2] == ("#FEE2E2", "#991B1B")


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def test_app_renders_six_entries_with_the_navigation_styles(root):
    """Seven internal phases, six sidebar entries: P2 and P3 share "Design & Refinement"."""
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    options = app.sidebar.radio(key="phase").options
    assert len(options) == 6 and sum(o.startswith("**Design & Refinement**") for o in options) == 1
    assert any(PHASE_ROW in block.value for block in app.markdown)
    