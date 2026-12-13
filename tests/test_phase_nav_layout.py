"""Sidebar layout: six fixed entries (P2 and P3 share Design & Refinement), no phase numbers, no versions, a status
badge under each name on one two-line grid."""
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.ui.navigation import NAV_CODES, PHASE_NAMES, nav_status, phase_nav_label
from finagent.ui.state import PhaseView, badge
from finagent.ui.theme import PHASE_ROW, SIDEBAR_NAV, stylesheet

APP = Path(__file__).resolve().parents[1] / "app.py"
FIXED = ["Requirements", "Design & Refinement", "Code", "Testing", "Deployment", "Maintenance"]
LABEL_SHAPE = re.compile(r"^\*\*([A-Za-z &]+)\*\* :[a-z]+-background\[[^\]]+\]$")     # no number, no version


def view(code, state, detail="", artifact="requirements", color="gray"):
    return PhaseView(code=code, title="ignored", artifact=artifact, state=state, color=color, detail=detail)


def name_of(label):
    return LABEL_SHAPE.match(label).group(1)


def test_phase_names_are_fixed_whatever_the_state_or_version():
    assert [PHASE_NAMES[code] for code in NAV_CODES] == FIXED
    for state, detail in [("MISSING", ""), ("DRAFT", "v1"), ("IN_REVIEW", "v3"), ("APPROVED", "v12"), ("STALE", "v2")]:
        assert name_of(phase_nav_label(view("P1", state, detail))) == "Requirements"
    assert name_of(phase_nav_label(view("P3", "MISSING", artifact="design"))) == "Design & Refinement"


def test_status_badge_is_rendered_separately_from_the_name():
    label = phase_nav_label(view("P2", "APPROVED", "v1", artifact="design", color="green"))
    assert label.startswith("**Design & Refinement** ")         # the name holds no status text
    assert badge("Approved", "green") in label
    assert "Approved" not in label.split("**")[1]


def test_status_badges_use_readable_sentence_case_wording():
    expected = {"MISSING": "Not started", "DRAFT": "Draft", "IN_REVIEW": "In review",
                "APPROVED": "Approved", "STALE": "Needs update", "FAILED": "Failed"}
    for state, text in expected.items():
        phase = view("P1", state, "v1")
        label = phase_nav_label(phase)
        assert f"-background[{text}]" in label, state
        assert phase.state == state                                # the backend value is untouched
    assert nav_status("2 open") == "2 open"                        # P7 counts are shown as they are
    assert nav_status("SOMETHING_ELSE") == "SOMETHING_ELSE"


def test_no_phase_number_and_no_version_in_any_label():
    for code in ("P1", "P2", "P3", "P4", "P5", "P6"):
        label = phase_nav_label(view(code, "APPROVED", "v12", artifact="x"))
        assert not re.search(r"\bP\d\b", label) and "v12" not in label and "*v" not in label, code
    maintenance = view("P7", "1 open", "3 change requests", artifact=None, color="blue")
    assert "change requests" not in phase_nav_label(maintenance) and "P7" not in phase_nav_label(maintenance)


def test_every_phase_has_the_same_label_structure():
    phases = [view(code, "MISSING", "", artifact="x") for code in ["P1", "P2", "P3", "P4", "P5", "P6"]]
    phases.append(view("P7", "0 open", "0 change requests", artifact=None))
    for phase in phases:
        assert LABEL_SHAPE.match(phase_nav_label(phase)), phase.code


def test_stylesheet_places_name_status_and_version_on_a_fixed_two_line_grid():
    css = stylesheet()
    label = css.split(PHASE_ROW + " p {", 1)[1].split("}", 1)[0]
    assert "display: grid !important" in label
    assert (f"grid-template-columns: {SIDEBAR_NAV['icon_col']} auto {SIDEBAR_NAV['version_col']} minmax(0, 1fr)"
            in label)
    assert 'grid-template-areas: "icon name name name" ". status version ."' in label   # icon, then name; badge under it
    assert "grid-area: name" in css.split(PHASE_ROW + " p strong {", 1)[1].split("}", 1)[0]
    status = css.split(PHASE_ROW + " p span {", 1)[1].split("}", 1)[0]
    assert "grid-area: status" in status and "justify-self: start" in status
    assert "grid-area: version" in css.split(PHASE_ROW + " p em {", 1)[1].split("}", 1)[0]


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def test_real_sidebar_has_six_fixed_entries_without_versions(root):
    alpha = Workspace.create(root / "a_alpha", "Alpha Expenses")
    manifest = Manifest()
    for _ in range(2):                                         # requirements v2 approved in A
        manifest.start_draft("requirements")
        manifest.submit_for_review("requirements")
        manifest.approve("requirements")
    alpha.save_manifest(manifest)
    Workspace.create(root / "b_beta", "Beta Invoices")          # nothing yet in B

    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    options = app.sidebar.radio(key="phase").options
    assert [name_of(o) for o in options] == FIXED
    assert "[Approved]" in options[0] and "v2" not in " ".join(options)     # requirements v2: no version shown

    app.main.selectbox(key="workspace").set_value("b_beta").run()
    options = app.sidebar.radio(key="phase").options
    assert [name_of(o) for o in options] == FIXED               # the same six names in every workspace
    assert "[Not started]" in options[0]
    app.radio(key="phase").set_value("P2").run()
    assert app.radio(key="phase").value == "P2"                 # selection still returns the phase code


def test_each_phase_row_has_its_own_icon_navy_until_selected():
    from finagent.ui.theme import PHASE_ICONS, phase_icon_css

    css = stylesheet()
    assert tuple(code for code, _ in PHASE_ICONS) == NAV_CODES  # one icon per sidebar entry, in its order
    icons = phase_icon_css()
    for index in range(1, 7):                                   # one rule per row, both Streamlit markups
        assert f"label:nth-of-type({index}) p, " in icons and f":nth-child({index}) p {{ --fa-phase-icon: url(" in icons
    assert ":nth-child(7)" not in icons
    assert len({line.split("url(", 1)[1] for line in icons.splitlines()}) == 6      # six different shapes
    before = css.split(PHASE_ROW + " p::before {", 1)[1].split("}", 1)[0]
    assert "grid-area: icon" in before and "background-color: #18283D" in before   # navy when inactive
    assert f"width: {SIDEBAR_NAV['icon_size']}; height: {SIDEBAR_NAV['icon_size']}" in before
    selected = css.split(PHASE_ROW + ":has(input:checked) p::before {", 1)[1].split("}", 1)[0]
    assert "background-color: #004225" in selected                                  # brand green when selected
