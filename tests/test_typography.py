"""Main-content typography, widget sizes and card dimensions (Step B2-B2a).

These tests check the stylesheet. Whether the browser applies it is verified
separately by reading computed sizes in the browser console."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.ui.brand import BRAND_GREEN
from finagent.ui.theme import (
    ACTION_BUTTONS,
    CARD_KEYS,
    CARD_PADDING,
    CARD_RADIUS,
    SPACING,
    STATUS_STYLES,
    TYPE_SCALE,
    card_selector,
    stylesheet,
)

APP = Path(__file__).resolve().parents[1] / "app.py"


def px(value):
    return int(value.removesuffix("px"))


def rule(css, selector):
    return css.split(selector + " {", 1)[1].split("}", 1)[0]


def test_type_scale_matches_the_targets():
    assert 30 <= px(TYPE_SCALE["title"]) <= 32
    assert 20 <= px(TYPE_SCALE["section"]) <= 22
    assert 17 <= px(TYPE_SCALE["card"]) <= 19
    assert px(TYPE_SCALE["body"]) == px(TYPE_SCALE["control"]) == 16
    assert 13 <= px(TYPE_SCALE["small"]) <= 14 and px(TYPE_SCALE["meta"]) == 13


def test_native_widgets_follow_the_scale():
    css = stylesheet()
    assert "font-size: 16px" in rule(css, ".stApp input, .stApp textarea")
    assert "font-size: 16px" in rule(css, '[data-testid="stSelectbox"] [data-baseweb="select"] > div')
    assert "font-size: 15px" in rule(css, '[data-testid="stWidgetLabel"] p')
    assert "font-size: 16px" in rule(css, ".stApp button p")
    assert "font-size: 16px" in rule(css, '[role="tab"] p')
    assert "min-height: 42px" in rule(css, ".stApp button")


def test_cards_share_one_padding_and_radius():
    assert card_selector() == ", ".join(f".st-key-{key}" for key in CARD_KEYS)
    cards = rule(stylesheet(), card_selector())
    assert f"padding: {CARD_PADDING} !important" in cards and f"border-radius: {CARD_RADIUS} !important" in cards
    assert {"exec_card", "review_card", "questions_card", "chat_questions_card"} <= set(CARD_KEYS)


def test_review_cards_and_questions_are_readable():
    css = stylesheet()
    assert "font-size: 17px" in rule(css, ".fa-req-title")
    assert "font-size: 16px" in rule(css, ".fa-req-statement")
    assert "font-size: 16px" in rule(css, ".fa-q-list li")
    assert "font-size: 18px" in rule(css, ".fa-q-title")


def test_brand_sidebar_and_action_colours_are_untouched():
    css = stylesheet()
    assert ".fa-name { font-size: 17px; font-weight: 700; color: #004225" in css and BRAND_GREEN == "#004225"
    assert ACTION_BUTTONS["run_phase"][0] == "#F4B942" and ACTION_BUTTONS["approve"][0] == "#21845B"
    assert ACTION_BUTTONS["reject"][0] == "#C73E4D"
    assert STATUS_STYLES["APPROVED"][:2] == ("#DCFCE7", "#166534")


def test_footer_and_tagline_use_the_smallest_scale_size():
    css = stylesheet()
    for selector in (".fa-tag", ".fa-footer"):
        assert f"font-size: {TYPE_SCALE['meta']}" in rule(css, selector), selector


def test_dividers_and_header_spacing_follow_the_spacing_scale():
    css = stylesheet()
    xs, sm, md, _ = (f"{value}px" for value in SPACING)
    assert f"margin: {xs} 0 {md}" in rule(css, '[data-testid="stMainBlockContainer"] hr')
    assert f"margin: {sm} 0" in rule(css, '[data-testid="stSidebar"] hr')
    meta = rule(css, ".fa-meta")
    assert f"margin: 0 0 {xs}" in meta and "-" not in meta.split("margin:")[1]  # no negative-margin workaround
    assert f"margin: {xs} 0 {sm}" in rule(css, ".fa-card-sub")


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def test_keyed_cards_render_in_the_real_app(root):
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    workspace.save_manifest(manifest)
    workspace.stage("requirements.json", '{"project": "Personal Expense Tracker"}\n')
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception                                   # keyed execution and review cards render
    assert {"run_phase", "approve", "reject"} <= {button.key for button in app.button}
    assert any(card_selector() in block.value for block in app.markdown)
    