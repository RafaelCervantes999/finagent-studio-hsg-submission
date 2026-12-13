"""P2 design review in the real app (AppTest) plus the architecture list builders. No network calls."""
import copy
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.design import DesignModel
from finagent.artifacts.design_rationale import DESIGN_RATIONALE, rationale_markdown
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.ui.design_views import LEGACY_RATIONALE, NO_DESIGN, diagrams_html, relations_html, use_cases_html
from finagent.ui.review_views import TECHNICAL_TITLE

APP = Path(__file__).resolve().parents[1] / "app.py"
SEQUENCE = "@startuml\nparticipant \"ExpenseService\" as CLS_ExpenseService\n@enduml\n"


def model_data():
    return {
        "project": "Personal Expense Tracker",
        "actors": [{"id": "ACT-User", "name": "User"}],
        "use_cases": [{"id": "UC-01", "name": "Record expense", "actors": ["ACT-User"], "traces": ["REQ-001"]}],
        "classes": [
            {"id": "CLS-Expense", "name": "Expense", "attributes": [{"name": "amount", "type": "Decimal"}],
             "traces": ["REQ-001"], "rationale": "An expense is the core record."},
            {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service",
             "methods": [{"name": "add", "params": [{"name": "amount", "type": "Decimal"}], "returns": "Expense",
                          "traces": ["REQ-001"]}]},
        ],
        "relations": [{"from": "CLS-ExpenseService", "to": "CLS-Expense", "kind": "dependency", "label": "creates"}],
        "behavior": [{"id": "SEQ-UC-01", "kind": "sequence", "use_case": "UC-01",
                      "file": "design/behavior/seq_uc01.puml", "traces": ["REQ-001"]}],
    }


def model(data=None, version=1):
    return DesignModel.model_validate({**(data or model_data()), "version": version})


def requirements():
    return RequirementsDocument.model_validate({"project": "Personal Expense Tracker", "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense.",
         "acceptance": [{"given": "no expenses", "when": "one is added", "then": "it is listed"}]},
        {"id": "REQ-002", "title": "Monthly budget", "statement": "The system shall keep a monthly budget.",
         "acceptance": [{"given": "a budget", "when": "it is exceeded", "then": "a warning shows"}]}]})


def approve(manifest, name):
    manifest.start_draft(name)
    manifest.submit_for_review(name)
    manifest.approve(name)


def write_approved(workspace, design, rationale="Approved reasoning: a thin service layer."):
    (workspace.root / "design" / "behavior").mkdir(parents=True, exist_ok=True)
    (workspace.root / "design" / "model.json").write_text(design.to_json() + "\n")
    (workspace.root / "design" / "behavior" / "seq_uc01.puml").write_text(SEQUENCE)
    if rationale:
        (workspace.root / DESIGN_RATIONALE).write_text(rationale_markdown(design.version, rationale))


def stage(workspace, design, diagram=SEQUENCE, rationale="Proposed reasoning: Money uses Decimal."):
    workspace.stage("design/model.json", design.to_json() + "\n")
    workspace.stage("design/behavior/seq_uc01.puml", diagram)
    workspace.stage(DESIGN_RATIONALE, rationale_markdown(design.version, rationale))


def new_workspace(root, slug="s1", approvals=0, code_approved=False, in_review=False,
                  project="Personal Expense Tracker"):
    workspace = Workspace.create(root / slug, project)
    workspace.save_requirements(requirements())
    manifest = Manifest()
    approve(manifest, "requirements")
    for _ in range(approvals):
        approve(manifest, "design")
    if code_approved:
        approve(manifest, "code")
    if in_review:
        manifest.start_draft("design")
        manifest.submit_for_review("design")
    workspace.save_manifest(manifest)
    return workspace


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def open_phase(code="P2"):
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    app.radio(key="phase").set_value(code).run()
    assert not app.exception
    return app


def page(app):
    return " ".join(block.value for block in app.markdown)


def expanders(app):
    return [expander.label for expander in app.expander]


def buttons(app):
    return {button.key for button in app.button}


# ---------- architecture list builders ----------

def test_use_cases_relations_and_diagrams_come_from_the_model():
    design = model()
    use_cases = use_cases_html(design)
    assert ('<span class="fa-req-id">UC-01</span><span><span class="fa-cell-main">Record expense</span></span>'
            '<span><span class="fa-nw">User</span></span><span class="fa-idtext"><span class="fa-nw">REQ-001</span></span>'
            ) in use_cases                                                            # id, name, actors, covers
    relations = relations_html(design)
    assert '<span class="fa-cell-main">ExpenseService → Expense</span><span class="fa-kind">dependency</span>' in relations
    assert "creates" in relations and "1 dependency" in relations
    assert "sequence diagram for UC-01" in diagrams_html(design) and "seq_uc01.puml" in diagrams_html(design)
    assert "Record expense" in diagrams_html(design)                                # the use case it shows
    empty = model({"project": "Empty"})
    assert use_cases_html(empty) == relations_html(empty) == diagrams_html(empty) == ""


# ---------- the real app ----------

def test_no_design_shows_a_helpful_empty_state(root):
    new_workspace(root)
    app = open_phase()
    assert any(NO_DESIGN in caption.value for caption in app.caption)
    assert "Design review" not in page(app) and TECHNICAL_TITLE not in expanders(app)


def test_first_proposal_review_with_rationale_traceability_and_controls(root):
    workspace = new_workspace(root, in_review=True)
    stage(workspace, model())
    app = open_phase()
    html = page(app)
    assert "Design review" in html and "Proposed v1 · in review" in html
    assert "First design proposal, no approved design yet" in html
    assert "Proposed reasoning: Money uses Decimal." in html
    assert "Every element is new in this first proposal" in html
    assert "Requirements traceability `1/2 requirements traced`" in expanders(app)
    assert "1 of 2 requirements traced" in html
    assert 'title="CLS-Expense Expense"' in html and "Module: src/expense.py" in html
    assert {"approve", "reject"} <= buttons(app)                     # existing decision card is still there
    assert TECHNICAL_TITLE in expanders(app)
    assert any("design/model.json" in block.value for block in app.code)


def test_revision_shows_changes_implications_and_the_stale_warning(root):
    workspace = new_workspace(root, approvals=1, code_approved=True, in_review=True)
    write_approved(workspace, model())
    data = copy.deepcopy(model_data())
    data["classes"].append({"id": "CLS-Category", "name": "Category", "rationale": "Groups expenses."})
    stage(workspace, model(data, version=2), diagram=SEQUENCE + "' revised\n")
    app = open_phase()
    html = page(app)
    assert "Approved v1" in html and "Proposed v2 · in review" in html
    assert any("will mark the approved code as STALE" in box.value for box in app.warning)
    assert "Added elements" in html and "Modified elements" in html
    assert "diagram content changed" in html
    assert "src/category.py will be generated in P4 Code" in html
    assert any(label.startswith("Unchanged elements") for label in expanders(app))


def test_approved_design_without_proposal_has_no_decision_buttons(root):
    workspace = new_workspace(root, approvals=1)
    write_approved(workspace, model())
    app = open_phase()
    html = page(app)
    assert "Approved design" in html and "Approved v1" in html and "in review" not in html
    assert "Design rationale" in html and "Approved reasoning: a thin service layer." in html
    assert "Requirements traceability `1/2 requirements traced`" in expanders(app) and "Change summary" not in html
    assert "approve" not in buttons(app) and "reject" not in buttons(app)
    assert TECHNICAL_TITLE in expanders(app)


def test_invalid_proposal_shows_an_error_and_keeps_the_approved_design_labelled(root):
    workspace = new_workspace(root, approvals=1, in_review=True)
    write_approved(workspace, model())
    workspace.stage("design/model.json", "{not json")
    app = open_phase()
    assert any("The proposed design is not valid" in box.value for box in app.error)
    assert "Approved design" in page(app) and "Design review" not in page(app)
    assert TECHNICAL_TITLE in expanders(app)


def test_legacy_design_without_rationale_gets_an_honest_note(root):
    workspace = new_workspace(root, approvals=1)
    write_approved(workspace, model(), rationale=None)
    app = open_phase()
    assert LEGACY_RATIONALE in page(app)


def test_viewing_the_review_never_changes_any_file(root):
    workspace = new_workspace(root, approvals=1, code_approved=True, in_review=True)
    write_approved(workspace, model())
    stage(workspace, model(version=2))
    tracked = [path for base in (workspace.root / "design", workspace.staging_dir) for path in base.rglob("*")
               if path.is_file()] + [workspace.root / "manifest.json"]
    before = {path: path.read_bytes() for path in tracked}
    open_phase()
    assert {path: path.read_bytes() for path in tracked} == before


def test_design_review_belongs_to_the_selected_workspace(root):
    # Distinct project names: the workspace dropdown shows the project name, and AppTest selects
    # an option by its label, so two identical names would make the switch to b_beta a silent no-op.
    alpha = new_workspace(root, slug="a_alpha", in_review=True, project="Alpha Expenses")
    stage(alpha, model(), rationale="Alpha-only design reasoning.")
    new_workspace(root, slug="b_beta", project="Beta Invoices")

    app = open_phase()
    app.main.selectbox(key="workspace").set_value("a_alpha").run()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    assert app.main.selectbox(key="workspace").value == "a_alpha"
    assert "Alpha-only design reasoning." in page(app)

    app.main.selectbox(key="workspace").set_value("b_beta").run()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    assert app.main.selectbox(key="workspace").value == "b_beta"          # the switch really happened
    assert [title.value for title in app.title] == ["Beta Invoices"]
    assert "Alpha-only design reasoning." not in page(app)
    assert "Design review" not in page(app)
    assert any(NO_DESIGN in caption.value for caption in app.caption)


def test_p3_design_refinement_shows_the_same_design_review(root):
    """P3 has no sidebar entry of its own: an old ?phase=P3 link opens the unified Design & Refinement page."""
    workspace = new_workspace(root, in_review=True)
    stage(workspace, model())
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.query_params["phase"] = "P3"
    app.run()
    assert not app.exception and app.radio(key="phase").value == "P2"
    assert "Design review" in page(app) and "Proposed v1 · in review" in page(app)
    