"""P3: while a design proposal is under review, its diagrams can be compared with the approved design's.

The professor's P3: the environment "updates the design consistently across all the diagrams". Until now the P2/P3
view rendered only the proposal's diagrams, so the developer could not see what a refinement changed in a diagram.
Both sides are computed from their own model.json and behaviour files (approved: the workspace; proposed: staging),
rendered locally; nothing is written."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.design import DesignModel
from finagent.artifacts.design_compare import load_design_review
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator import uml_render as u
from finagent.ui.design_views import diagram_sources
from tests.test_uml_render import model

needs_plantuml = pytest.mark.skipif(u.plantuml_path() is None, reason="PlantUML is not installed")
APP = Path(__file__).resolve().parents[1] / "app.py"
SEQUENCE = "@startuml\nactor Clerk\nClerk -> InvoiceService : {}\n@enduml\n"


def proposal_workspace(root: Path) -> Workspace:
    """Approved design v1 and a proposed v2 that adds an attribute and changes the sequence diagram."""
    workspace = Workspace.create(root / "ar", "AR")
    base = model().model_dump(by_alias=True)
    use_case = base["use_cases"][0]
    base["behavior"] = [{"id": f"SEQ-{use_case['id']}", "kind": "sequence", "use_case": use_case["id"],
                         "file": "design/behavior/seq_main.puml", "traces": use_case["traces"]}]
    approved = DesignModel.model_validate(base)
    workspace.save_design(approved)
    files = [b.file for b in approved.behavior]
    for path in files:
        (workspace.root / path).parent.mkdir(parents=True, exist_ok=True)
        (workspace.root / path).write_text(SEQUENCE.format("approve"), encoding="utf-8")
    data = approved.model_dump(by_alias=True)
    data["version"] = 2
    for c in data["classes"]:
        if c["name"] == "Invoice":
            c["attributes"].append({"name": "proposed_memo", "type": "str"})
    staged = workspace.staging_dir / "design" / "model.json"
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_text(DesignModel.model_validate(data).to_json(), encoding="utf-8")
    for path in files:
        (workspace.staging_dir / path).parent.mkdir(parents=True, exist_ok=True)
        (workspace.staging_dir / path).write_text(SEQUENCE.format("proposed step"), encoding="utf-8")
    manifest = Manifest()
    for name in ("requirements", "design"):
        manifest.start_draft(name)
        manifest.submit_for_review(name)
        manifest.approve(name)
    manifest.start_draft("design")
    manifest.submit_for_review("design")
    workspace.save_manifest(manifest)
    return workspace


def test_both_sides_are_computed_from_their_own_files(tmp_path):
    workspace = proposal_workspace(tmp_path)
    review = load_design_review(workspace)
    proposed = diagram_sources(workspace, review)                          # default: the design on screen
    approved = diagram_sources(workspace, review, side="approved")
    assert "proposed_memo" in proposed["Classes"] and "proposed_memo" not in approved["Classes"]
    behaviour = next(t for t in proposed if t not in u.model_diagrams(review.proposed))
    assert "proposed step" in proposed[behaviour] and "approve" in approved[behaviour]


def test_without_an_approved_design_there_is_nothing_to_compare(tmp_path):
    workspace = proposal_workspace(tmp_path)
    review = load_design_review(workspace).model_copy(update={"approved": None})
    assert diagram_sources(workspace, review, side="approved") == {}


@needs_plantuml
def test_the_review_shows_approved_and_proposed_diagrams_side_by_side(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    workspace = proposal_workspace(tmp_path)
    before = {p: p.read_bytes() for p in workspace.root.rglob("*") if p.is_file() and ".git" not in p.parts}
    app = AppTest.from_file(str(APP), default_timeout=90).run()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    images = lambda: sum("data:image/svg+xml;base64," in m.value for m in app.markdown)  # noqa: E731
    assert images() == 1
    app.toggle(key="uml_compare_ar").set_value(True).run()
    assert not app.exception and images() == 2
    captions = " ".join(str(c.value) for c in app.caption)
    assert "Approved v1" in captions and "Proposed v2" in captions
    after = {p: p.read_bytes() for p in workspace.root.rglob("*") if p.is_file() and ".git" not in p.parts}
    assert after == before                                                 # rendering changes nothing
