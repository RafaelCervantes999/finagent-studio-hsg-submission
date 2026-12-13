"""P2 Design and P3 Design Refinement as one sidebar entry, "Design & Refinement" (December 2026 UI redesign).

The workflow keeps its seven internal phases: P2 and P3 both run the Designer on the one design artifact, with the
same review and approval gates. The sidebar shows six entries; P3 (old links, saved selections, buttons) opens the
unified page; the page title is "P2-P3 Design & Refinement" and its stage line says whether Run phase produces the
first design (P2) or refines the approved one (P3)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator import maintenance as m
from finagent.ui.design_views import ELEMENT_TITLE
from finagent.ui.navigation import (
    DESIGN_TITLE,
    NAV_CODES,
    design_nav_view,
    nav_code,
    nav_views,
    phase_code,
    phase_nav_label,
)
from finagent.ui.scope import PHASE_KEY, phase_from_url
from finagent.ui.state import PhaseView
from tests.test_p7_maintenance import BUDGET_PLAN, analysed, build_workspace, wired

APP = Path(__file__).resolve().parents[1] / "app.py"


def view(code, state, artifact="design"):
    return PhaseView(code=code, title="t", artifact=artifact, state=state, color="green", detail="v2")


# ---------- navigation model ----------

def test_six_entries_with_p3_folded_into_design_and_refinement():
    phases = [view(c, "APPROVED", None if c == "P7" else "x") for c in ("P1", "P2", "P3", "P4", "P5", "P6", "P7")]
    entries = nav_views(phases)
    assert tuple(e.code for e in entries) == NAV_CODES == ("P1", "P2", "P4", "P5", "P6", "P7")
    assert phase_nav_label(entries[1]).startswith("**Design & Refinement** ")


def test_combined_status_is_the_least_finished_design_state_and_never_approved_while_an_update_is_due():
    assert design_nav_view([view("P2", "APPROVED"), view("P3", "IN_REVIEW")]).state == "IN_REVIEW"
    assert design_nav_view([view("P2", "STALE"), view("P3", "APPROVED")]).state == "STALE"
    approved = design_nav_view([view("P2", "APPROVED"), view("P3", "APPROVED")])
    assert approved.state == "APPROVED" and approved.code == "P2"
    pending = design_nav_view([view("P2", "APPROVED"), view("P3", "APPROVED")], refinement_pending=True)
    assert pending.state == "UPDATE_PENDING" and "[Update pending]" in phase_nav_label(pending)
    in_review = design_nav_view([view("P2", "IN_REVIEW"), view("P3", "IN_REVIEW")], refinement_pending=True)
    assert in_review.state == "IN_REVIEW"                      # a real state is never hidden by the pending flag


def test_p3_links_buttons_and_old_labels_open_the_unified_entry():
    assert nav_code("P3") == "P2" and nav_code("P5") == "P5" and nav_code(None) is None
    state = {}
    phase_from_url(state, {"phase": "P3"})
    assert state[PHASE_KEY] == "P2"
    phase_from_url(state, {"phase": "P5"})
    assert state[PHASE_KEY] == "P5"
    assert phase_code("**P3 Design Refinement** :green-background[Approved] *v2*", NAV_CODES) == "P2"
    assert phase_code("**Design & Refinement** :blue-background[In review]", NAV_CODES) == "P2"


# ---------- the unified page in the app ----------

@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def open_app(phase=None):
    app = AppTest.from_file(str(APP), default_timeout=60)
    if phase:
        app.query_params["phase"] = phase
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    return app


def markdown(app):
    return " ".join(m.value for m in app.markdown)


def test_design_stage_follows_the_manifest(root):
    from app import design_stage

    workspace = Workspace.create(root / "s", "Stage")
    assert design_stage(workspace)[0] == "P2"                          # nothing yet: the first design
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    manifest.approve("requirements")
    manifest.start_draft("design")
    manifest.submit_for_review("design")
    workspace.save_manifest(manifest)
    code, text = design_stage(workspace)
    assert code == "P2" and "first design proposal" in text            # the first proposal in review
    manifest.approve("design")
    workspace.save_manifest(manifest)
    code, text = design_stage(workspace)
    assert code == "P3" and "refine the approved design v1" in text and "never overwritten" in text
    manifest.start_draft("design")
    manifest.submit_for_review("design")
    workspace.save_manifest(manifest)
    code, text = design_stage(workspace)
    assert code == "P3" and "refinement of the approved design v1 is in review" in text


def test_an_old_p3_link_opens_the_unified_page_with_the_design_controls(root):
    build_workspace(root / "ws")                                         # design v1 approved
    app = open_app("P3")
    assert app.radio(key="phase").value == "P2" and len(app.radio(key="phase").options) == 6
    page = markdown(app)
    assert f'<div class="fa-card-title">{DESIGN_TITLE.replace("&", "&amp;")}</div>' in page
    assert "Design the solution and iteratively refine it with the Designer." in page
    assert "P3 · Refinement" in page                                     # Run phase refines the approved design
    assert app.text_area(key="instruction_design")                       # the actions work on the design artifact
    assert {b.key for b in app.button} >= {"run_phase"}
    assert app.query_params["phase"] == ["P2"] or app.query_params["phase"] == "P2"


def test_one_green_element_card_before_the_explore_sections(root):
    build_workspace(root / "ws")
    app = open_app("P2")
    labels = [str(e.label) for e in app.expander]
    cards = [label for label in labels if label.startswith(ELEMENT_TITLE)]
    assert len(cards) == 1                                               # one card, no duplicate heading
    explore = next(i for i, label in enumerate(labels) if label.startswith("Requirements traceability"))
    assert labels.index(cards[0]) < explore                              # the key action comes first
    from finagent.ui.theme import stylesheet
    css = stylesheet()
    assert 'content: "Change design  ›"' in css and "background: #F0FAF4" in css


def test_a_maintenance_request_that_updates_the_design_keeps_the_entry_from_reading_approved(root):
    orchestrator, workspace, client = wired(build_workspace(root / "ws"))
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, plan=BUDGET_PLAN).id)
    record = m.start_implementation(workspace, record.id, orchestrator.activity_log)    # no agent run yet
    design = next(s for s in m.progress(workspace, record) if s.artifact == "design")
    assert design.phase == "P2" and design.step not in ("done", "unchanged")   # routed to the unified page
    app = open_app("P2")
    entry = next(o for o in app.radio(key="phase").options if o.startswith("**Design & Refinement**"))
    assert "[Update pending]" in entry and "[Approved]" not in entry
    assert "Maintenance request in progress" in markdown(app)           # the request's banner on the design page
    assert workspace.load_manifest().state_of("design").value == "APPROVED"   # nothing changed by showing it
