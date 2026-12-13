"""Tests for the FinAgent Studio logo and the British Racing Green identity."""
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from finagent.artifacts.workspace import Workspace
from finagent.ui.brand import BRAND_GREEN, LINKS, NODES, PALETTES, logo_png, logo_svg, write_assets
from finagent.ui.theme import ACTION_BUTTONS, TOKENS, brand_block, stylesheet

APP = Path(__file__).resolve().parents[1] / "app.py"
SVG = "{http://www.w3.org/2000/svg}"


def luminance(hex_colour):
    channels = [int(hex_colour.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a, b):
    light, dark = sorted((luminance(a), luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def test_logo_is_valid_svg_with_the_brand_tile():
    root = ET.fromstring(logo_svg(40))
    assert root.get("viewBox") == "0 0 64 64" and root.get("width") == "40"
    assert root.get("aria-label") == "FinAgent Studio" and root.find(f"{SVG}title").text == "FinAgent Studio"
    assert root.find(f"{SVG}rect").get("fill") == BRAND_GREEN == "#004225"


def test_logo_geometry_is_the_shared_agent_network():
    root = ET.fromstring(logo_svg())
    assert len(root.findall(f"{SVG}line")) == len(LINKS) == 4
    assert len(root.findall(f"{SVG}circle")) == len(NODES) == 5


def test_variants_for_light_dark_and_inline_use():
    inverse = ET.fromstring(logo_svg(variant="inverse"))
    assert inverse.find(f"{SVG}rect").get("fill") == "#FFFFFF"
    assert {c.get("fill") for c in inverse.findall(f"{SVG}circle")} >= {BRAND_GREEN}
    mark = ET.fromstring(logo_svg(variant="mark"))
    assert mark.find(f"{SVG}rect") is None
    assert set(PALETTES) == {"tile", "inverse", "mark"}


def test_png_icon_matches_the_vector_logo():
    icon = logo_png(64)
    assert icon.size == (64, 64) and icon.mode == "RGBA"
    tile = icon.getpixel((32, 58))[:3]               # plain tile area
    node = icon.getpixel((22, 16))[:3]               # centre of the top-left node
    assert all(abs(a - b) <= 6 for a, b in zip(tile, (0, 66, 37)))
    assert min(node) >= 240                          # white node
    assert icon.getpixel((0, 0))[3] == 0             # rounded corner stays transparent


def test_brand_green_is_accessible_and_distinct_from_approve():
    assert contrast("#FFFFFF", BRAND_GREEN) >= 7     # WCAG AAA for white text on brand green
    assert TOKENS["brand"] == BRAND_GREEN and ACTION_BUTTONS["approve"][0] == "#21845B"
    assert luminance(ACTION_BUTTONS["approve"][0]) > 2.5 * luminance(BRAND_GREEN)  # clearly brighter


def test_brand_assets_can_be_exported(tmp_path):
    written = write_assets(tmp_path / "brand")
    names = sorted(path.name for path in written)
    assert names == ["finagent-icon-512.png", "finagent-icon-64.png", "finagent-logo-inverse.svg",
                     "finagent-logo.svg", "finagent-mark.svg"]
    ET.parse(tmp_path / "brand" / "finagent-logo.svg")
    assert Image.open(tmp_path / "brand" / "finagent-icon-512.png").size == (512, 512)


def test_theme_uses_the_brand_selectively():
    css = stylesheet()
    assert ".fa-name { font-size: 17px; font-weight: 700; color: #004225" in css
    assert ACTION_BUTTONS["send_answers"][0] == BRAND_GREEN
    assert ACTION_BUTTONS["run_phase"][0] == "#F4B942" and ACTION_BUTTONS["reject"][0] == "#C73E4D"
    block = brand_block()
    assert "<svg" in block and "FinAgent Studio" in block and "fa-mark" not in block


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def test_sidebar_shows_the_new_logo(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    first = app.sidebar.markdown[0].value
    assert '<svg' in first and 'aria-label="FinAgent Studio"' in first
    