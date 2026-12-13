"""P2/P3: discuss and change one design element (professor: "the developer comments on a diagram, asks for a change,
or points out a problem, and the environment updates the design consistently across all the diagrams").

The developer selects any element (actor, use case, class, relation, component, node, behaviour diagram) by its
stable ID, asks why it exists (answered from the saved design, recorded in Chat and Activity, nothing changes), or
requests a change: a comment naming the element goes to the Designer through the normal run-phase path, which stages
an ordinary design proposal for human approval. The approved design is never edited in place and no baseline is made
until the developer approves."""
import json

from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.design import DesignModel
from finagent.artifacts.design_compare import load_design_review
from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.design_explain import element_options, explain_design
from finagent.ui.design_views import diagram_sources
from finagent.ui.session import approve_action, design_change_action, explain_element_action, run_phase_action
from finagent.ui.state import chat_history
from tests.test_design_explain import DESIGN
from tests.test_ui_session import client, final, requirements_result, workspace  # noqa: F401 (fixtures)

TWO_CLASSES = {
    "model": {"project": "Personal Expense Tracker",
              "classes": [{"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
                           "rationale": "One recorded expense."},
                          {"id": "CLS-ExpenseBook", "name": "ExpenseBook", "layer": "service", "traces": ["REQ-001"],
                           "rationale": "Keeps the expenses."}],
              "relations": [{"from": "CLS-ExpenseBook", "to": "CLS-Expense", "kind": "aggregation",
                             "label": "keeps"}]},
    "behavior_files": [],
    "rationale": "A book keeps expenses.",
}
REVISED = json.loads(json.dumps(TWO_CLASSES))
REVISED["model"]["classes"][0]["name"] = "Purchase"
REVISED["model"]["classes"][0]["id"] = "CLS-Purchase"
REVISED["model"]["relations"][0]["to"] = "CLS-Purchase"


def approved_design(workspace, client):  # noqa: F811
    client.add(final(requirements_result()))
    run_phase_action(workspace, "requirements", "Expense tracker")
    approve_action(workspace, "requirements")
    client.add(final(TWO_CLASSES))
    run_phase_action(workspace, "design")
    approve_action(workspace, "design")


def files(workspace):  # noqa: F811
    return {p.relative_to(workspace.root).as_posix(): p.read_bytes() for p in workspace.root.rglob("*")
            if p.is_file() and ".git" not in p.parts and p.name != "events.jsonl"}


def test_every_kind_of_element_can_be_selected_by_a_stable_id():
    options = element_options(DesignModel.model_validate(DESIGN))
    kinds = {label.split(" · ")[0] for label in options.values()}
    assert kinds == {"Actor", "Use case", "Class", "Relation", "Component", "Node", "Behaviour diagram"}
    assert options["CLS-Expense"] == "Class · Expense (CLS-Expense)"
    relation = next(i for i in options if i.startswith("REL:"))
    assert relation == "REL:CLS-ExpenseService->CLS-Expense:aggregation"


def test_a_relation_is_explained(tmp_path):
    from tests.test_design_explain import workspace as design_workspace
    ws = design_workspace(tmp_path)
    text = explain_design(ws, "why?", element_id="REL:CLS-ExpenseService->CLS-Expense:aggregation")
    assert "ExpenseService keeps Expense (aggregation)" in text
    assert "REQ-001" in text


def test_asking_why_about_a_selected_element_is_answered_in_the_chat_and_changes_nothing(workspace, client):  # noqa: F811
    approved_design(workspace, client)
    calls, before = len(client.calls), files(workspace)
    result = explain_element_action(workspace, "CLS-ExpenseBook")
    assert result.level == "info" and "ExpenseBook (CLS-ExpenseBook" in result.text and "Keeps the expenses." in result.text
    assert len(client.calls) == calls and files(workspace) == before
    chat = [line.text for line in chat_history(workspace, "design")]
    assert any("CLS-ExpenseBook" in line and line.startswith("Why") for line in chat)
    assert any("Keeps the expenses." in line for line in chat)


def test_a_change_request_names_the_element_and_stages_a_normal_proposal(workspace, client):  # noqa: F811
    approved_design(workspace, client)
    approved = (workspace.root / "design" / "model.json").read_text(encoding="utf-8")
    baselines = len(BaselineStore(workspace).history())

    client.add(final(REVISED))
    result = design_change_action(workspace, "CLS-Expense", "Call it Purchase, it also covers refunds.")
    assert result.level == "success", result.text
    context = client.context_of(-1)
    assert "## Developer comment" in context
    assert "Class · Expense (CLS-Expense)" in context and "Call it Purchase, it also covers refunds." in context

    assert workspace.load_manifest().state_of("design") == ArtifactState.IN_REVIEW      # a proposal to review
    assert (workspace.root / "design" / "model.json").read_text(encoding="utf-8") == approved   # not edited in place
    assert len(BaselineStore(workspace).history()) == baselines                       # no baseline before approval

    review = load_design_review(workspace)                     # validated, and every diagram from the same proposal
    assert review.status == "ok" and review.proposed is not None
    classes = diagram_sources(workspace, review)["Classes"]
    assert "Purchase" in classes and '"Expense"' not in classes


def test_an_empty_change_request_is_refused_without_a_model_call(workspace, client):  # noqa: F811
    approved_design(workspace, client)
    calls = len(client.calls)
    result = design_change_action(workspace, "CLS-Expense", "   ")
    assert result.level == "warning" and len(client.calls) == calls


def test_a_change_request_does_not_become_the_task_of_later_design_runs(workspace, client):  # noqa: F811
    from finagent.ui.state import last_instruction
    approved_design(workspace, client)
    client.add(final(REVISED))
    design_change_action(workspace, "CLS-Expense", "Call it Purchase.")
    assert last_instruction(workspace, "design") is None


def test_the_design_page_lets_the_developer_discuss_and_change_an_element(tmp_path, monkeypatch, client):  # noqa: F811
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    from finagent.artifacts.workspace import Workspace

    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    ws = Workspace.create(tmp_path / "workspaces" / "pet", "Personal Expense Tracker")
    approved_design(ws, client)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=90).run()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    selector = app.selectbox(key="design_element_pet")
    assert "ExpenseBook — Service" in selector.options and "Expense — Domain class" in selector.options
    selector.set_value("CLS-ExpenseBook").run()
    assert any("Keeps the expenses." in m.value for m in app.markdown)          # its context, no model call
    assert app.button(key="design_element_change").disabled                     # nothing asked yet

    assert "design_element_why" not in {b.key for b in app.button}               # the full card is on demand
    app.button(key="design_element_details").click().run()                       # Show element details: no AI
    assert any("Related requirements" in m.value for m in app.markdown)
    app.button(key="design_element_why").click().run()
    assert not app.exception
    assert any("Keeps the expenses." in line.text for line in chat_history(ws, "design"))

    client.add(final(REVISED))
    app.text_area(key="comment_design_element_CLS-ExpenseBook").set_value("Rename it to Ledger.").run()
    app.button(key="design_element_change").click().run()
    assert not app.exception
    assert ws.load_manifest().state_of("design") == ArtifactState.IN_REVIEW       # a proposal, for review
    assert "Class · ExpenseBook (CLS-ExpenseBook): Rename it to Ledger." in client.context_of(-1)
