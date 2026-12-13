"""Tests for the design system and the review-only decision controls."""
import tomllib
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.ui.theme import ACTION_BUTTONS, NEXT_ACTION_KEY, TOKENS, card_header, pill, stylesheet

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"


def test_streamlit_theme_uses_the_design_tokens():
    theme = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text())["theme"]
    assert theme["primaryColor"] == TOKENS["brand"] == "#004225"   # British Racing Green
    assert theme["backgroundColor"] == TOKENS["background"] == "#F8FAFC"
    assert theme["textColor"] == TOKENS["text"] == "#1E293B"
    assert theme["borderColor"] == TOKENS["border"] == "#E2E8F0"


def test_action_buttons_have_distinct_meanings():
    assert ACTION_BUTTONS["run_phase"][0] == "#F4B942"   # yellow = execute
    assert ACTION_BUTTONS["approve"][0] == "#21845B"     # green = approve
    assert ACTION_BUTTONS["reject"][0] == "#C73E4D"      # red = reject
    css = stylesheet()
    run_block = css.split(".st-key-run_phase button {")[1].split("}")[0]
    assert "#F4B942" in run_block and "#C73E4D" not in run_block
    assert ".st-key-approve button:disabled" in css  # disabled buttons turn neutral


def test_stylesheet_sets_the_type_scale_and_content_width():
    css = stylesheet()
    assert ".stApp h1 { font-size: 30px" in css
    assert ".stApp h2 { font-size: 21px" in css
    assert "max-width: 1180px" in css
    assert "$" not in css  # every template token was substituted


def test_pills_and_card_headers_are_readable_and_escaped():
    assert ">IN REVIEW</span>" in pill("IN_REVIEW")
    assert "#64748B" in pill("SOMETHING_ELSE")  # unknown states fall back to neutral grey
    header = card_header("P1 <Requirements>", "Handled by the Requirements Analyst", "APPROVED", "v2")
    assert "P1 &lt;Requirements&gt;" in header and "APPROVED" in header and "v2" in header


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def start_app():
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    return app


def keys(app):
    return {button.key for button in app.button}


def luminance(hex_colour):
    channels = [int(hex_colour.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def test_next_step_banner_uses_subtle_brand_colours():
    css = stylesheet()
    box = css.split(f'.st-key-{NEXT_ACTION_KEY} [data-testid="stAlertContainer"] {{', 1)[1].split("}", 1)[0]
    assert f"background: {TOKENS['brand_surface']} !important" in box
    assert f"border-left: 3px solid {TOKENS['brand']} !important" in box and TOKENS["brand"] == "#004225"
    text = css.split(f'.st-key-{NEXT_ACTION_KEY} [data-testid="stAlertContainer"] p {{', 1)[1].split("}", 1)[0]
    assert f"color: {TOKENS['navy']}" in text
    light, dark = luminance(TOKENS["brand_surface"]), luminance(TOKENS["navy"])
    assert (light + 0.05) / (dark + 0.05) >= 7                   # readable text (WCAG AAA)


def blocks(node):
    for child in getattr(node, "children", {}).values():
        yield child
        yield from blocks(child)


def test_next_step_banner_is_a_keyed_info_above_the_phase_card(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    banner = next(b for b in blocks(app.main) if getattr(b.proto, "id", "").endswith(f"-{NEXT_ACTION_KEY}"))
    assert [info.value for info in banner.info] == ["Next: Run the requirements phase"]
    order = [b.proto.id for b in blocks(app.main) if getattr(b.proto, "id", "")]
    banner_at = next(i for i, block_id in enumerate(order) if block_id.endswith(f"-{NEXT_ACTION_KEY}"))
    card_at = next(i for i, block_id in enumerate(order) if block_id.endswith("-exec_card"))
    assert banner_at < card_at                                    # stays above the phase card


def test_empty_installation_has_no_next_step_banner(root):
    app = start_app()
    assert not any(getattr(b.proto, "id", "").endswith(f"-{NEXT_ACTION_KEY}") for b in blocks(app.main))


def is_wrapping_row(block):
    proto = getattr(block, "proto", None)
    if proto is None or "flex_container" not in proto.DESCRIPTOR.fields_by_name or not proto.HasField("flex_container"):
        return False                                             # plain elements and non-flex blocks
    flex = proto.flex_container
    return flex.direction == flex.HORIZONTAL and flex.wrap


def row_holding(app, *keys):
    """The innermost wrapping horizontal row whose buttons include all the given keys, or None."""
    rows = [b for b in blocks(app.main) if is_wrapping_row(b) and set(keys) <= {x.key for x in b.button}]
    return min(rows, key=lambda b: len(b.button), default=None)


def in_review_app(root):
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    workspace.save_manifest(manifest)
    workspace.stage("requirements.json", '{"project": "Personal Expense Tracker"}\n')
    return start_app()


def test_approve_and_reject_keep_their_natural_width_in_a_wrapping_row(root):
    app = in_review_app(root)
    row = row_holding(app, "approve", "reject")
    assert row is not None and {button.key for button in row.button} == {"approve", "reject"}
    assert not any(type(b).__name__ == "Column" and {"approve", "reject"} & {x.key for x in b.button}
                   for b in blocks(app.main))                   # no longer squeezed into 1/6-width columns
    # P1 (PR #5): the review comment is a multiline feedback field for the Requirements Analyst
    assert app.text_area(key="comment_requirements").label == "Feedback for the Requirements Analyst"


def test_run_phase_sits_in_a_wrapping_action_row(root):
    app = in_review_app(root)
    row = row_holding(app, "run_phase")
    assert row is not None
    assert any("Re-running replaces" in caption.value for caption in row.caption)


def test_chips_and_titles_cannot_overflow_narrow_screens():
    css = stylesheet()
    chip = css.split(".fa-meta .fa-chip {", 1)[1].split("}", 1)[0]
    assert "max-width: 100%" in chip and "overflow-wrap: anywhere" in chip and "nowrap" not in chip
    assert "overflow-wrap: anywhere" in css.split(".stApp h1 {", 1)[1].split("}", 1)[0]


def test_decision_buttons_appear_only_during_review(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    assert "run_phase" in keys(app)
    assert "approve" not in keys(app) and "reject" not in keys(app)


def test_review_card_shows_decision_controls(root):
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    workspace.save_manifest(manifest)
    workspace.stage("requirements.json", '{"project": "Personal Expense Tracker"}\n')
    app = start_app()
    assert {"run_phase", "approve", "reject"} <= keys(app)
    assert not app.button(key="approve").disabled
    assert app.text_area(key="comment_requirements") is not None


# ---------- P1-H: contrast fixes found in the accessibility audit ----------

def contrast(foreground, background):
    channel = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    lum = lambda c: sum(w * channel(int(c.lstrip("#")[i:i + 2], 16) / 255) for w, i in ((0.2126, 0), (0.7152, 2), (0.0722, 4)))
    light, dark = sorted((lum(foreground), lum(background)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def test_captions_are_fully_opaque_so_guidance_text_is_readable():
    # Regression: Streamlit renders captions at opacity 0.6, so the muted caption colour measured about 2.3:1 on the
    # white P1 card in Chrome (WCAG AA needs 4.5:1). The theme keeps captions opaque and muted.
    css = stylesheet()
    assert '[data-testid="stCaptionContainer"] { opacity: 1; }' in css
    assert contrast(TOKENS["muted"], "#FFFFFF") >= 4.5 and contrast(TOKENS["muted"], TOKENS["background"]) >= 4.5


def test_unchanged_chip_text_meets_contrast():
    css = stylesheet()
    rule = css.split(".fa-chip-unchanged {", 1)[1].split("}", 1)[0]
    assert "color: #475569" in rule and contrast("#475569", "#F1F5F9") >= 4.5   # was #64748B: 4.3:1
