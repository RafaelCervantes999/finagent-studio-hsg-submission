"""Tests for the design comparison engine and the design review loader. Real workspace files; no network."""
import copy

import pytest

from finagent.artifacts.design import DesignModel
from finagent.artifacts.design_compare import compare_designs, load_design_review
from finagent.artifacts.design_rationale import DESIGN_RATIONALE, rationale_markdown, read_rationale
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace

SEQUENCE = "@startuml\nparticipant \"ExpenseService\" as CLS_ExpenseService\n@enduml\n"


def model_data():
    return {
        "project": "Personal Expense Tracker",
        "actors": [{"id": "ACT-User", "name": "User"}],
        "use_cases": [{"id": "UC-01", "name": "Record expense", "actors": ["ACT-User"], "traces": ["REQ-001"]}],
        "classes": [
            {"id": "CLS-Expense", "name": "Expense", "attributes": [{"name": "amount", "type": "Decimal"}],
             "methods": [{"name": "is_refund", "returns": "bool"}], "traces": ["REQ-001"],
             "rationale": "An expense is the core record."},
            {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service",
             "methods": [{"name": "add", "params": [{"name": "amount", "type": "Decimal"}], "returns": "Expense",
                          "traces": ["REQ-001"]}]},
            {"id": "CLS-BudgetStatus", "name": "BudgetStatus", "kind": "enum", "values": ["OK", "EXCEEDED"],
             "traces": ["REQ-002"]},
        ],
        "relations": [{"from": "CLS-ExpenseService", "to": "CLS-Expense", "kind": "dependency", "label": "creates"}],
        "components": [{"id": "CMP-StreamlitUI", "name": "Streamlit UI"}],
        "deployment": [{"id": "NODE-Laptop", "name": "Laptop", "runs": ["CMP-StreamlitUI"]}],
        "behavior": [{"id": "SEQ-UC-01", "kind": "sequence", "use_case": "UC-01",
                      "file": "design/behavior/seq_uc01.puml", "traces": ["REQ-001"]}],
    }


def model(data=None, version=1):
    return DesignModel.model_validate({**(data or model_data()), "version": version})


def find(comparison, key):
    return next(c for c in comparison.changes if c.key == key)


# ---------- pure comparison ----------

def test_initial_proposal_counts_everything_as_added():
    comparison = compare_designs(None, model())
    assert comparison.is_initial and comparison.approved_version is None and comparison.proposed_version == 1
    assert comparison.counts("class") == {"added": 3, "modified": 0, "removed": 0, "unchanged": 0}
    assert comparison.counts()["added"] == 9 and comparison.has_changes
    assert "New class ExpenseService: module src/expense_service.py will be generated in P4 Code." in comparison.implications


def test_identical_designs_have_no_changes_or_implications():
    comparison = compare_designs(model(), model())
    assert comparison.counts()["unchanged"] == 9 and not comparison.has_changes
    assert comparison.implications == []


def test_classes_added_modified_and_removed_with_readable_details():
    data = copy.deepcopy(model_data())
    data["classes"][0]["attributes"].append({"name": "spent_on", "type": "date"})
    data["classes"][1]["methods"][0]["params"].append({"name": "category", "type": "str"})
    del data["classes"][2]                                         # BudgetStatus removed
    data["classes"].append({"id": "CLS-Category", "name": "Category"})
    comparison = compare_designs(model(), model(data, version=2))
    assert [(c.key, c.kind) for c in comparison.by_group("class")] == [
        ("CLS-Expense", "modified"), ("CLS-ExpenseService", "modified"),
        ("CLS-Category", "added"), ("CLS-BudgetStatus", "removed")]
    assert find(comparison, "CLS-Expense").details == ["attribute added: spent_on: date"]
    assert find(comparison, "CLS-ExpenseService").details == [
        "method changed: add(amount: Decimal) -> Expense → add(amount: Decimal, category: str) -> Expense"]
    assert comparison.implications == [
        "Changed class Expense: module src/expense.py must be regenerated.",
        "Changed class ExpenseService: module src/expense_service.py must be regenerated.",
        "New class Category: module src/category.py will be generated in P4 Code.",
        "Removed class BudgetStatus: module src/budget_status.py will no longer be generated.",
    ]


def test_relations_are_matched_by_source_target_and_kind():
    relabelled = copy.deepcopy(model_data())
    relabelled["relations"][0]["label"] = "records"
    change = compare_designs(model(), model(relabelled)).by_group("relation")[0]
    assert (change.kind, change.label, change.details) == (
        "modified", "ExpenseService → Expense (dependency)", ["label: creates → records"])

    rekinded = copy.deepcopy(model_data())
    rekinded["relations"][0]["kind"] = "association"
    kinds = [c.kind for c in compare_designs(model(), model(rekinded)).by_group("relation")]
    assert kinds == ["added", "removed"]


def test_use_case_and_component_changes_are_described():
    data = copy.deepcopy(model_data())
    data["use_cases"][0]["traces"] = ["REQ-001", "REQ-003"]
    data["use_cases"][0]["description"] = "The user records a purchase."
    data["components"][0]["name"] = "Web UI"
    comparison = compare_designs(model(), model(data))
    assert find(comparison, "UC-01").details == ["traces: added REQ-003", "description added"]
    assert find(comparison, "CMP-StreamlitUI").details == ["name: Streamlit UI → Web UI"]


def test_enum_values_are_structural_but_rationale_or_traces_alone_are_not():
    data = copy.deepcopy(model_data())
    data["classes"][2]["values"].append("WARNING")
    data["classes"][0]["rationale"] = "Expenses are the records the user owns."
    data["classes"][0]["traces"] = ["REQ-001", "REQ-002"]
    comparison = compare_designs(model(), model(data))
    assert find(comparison, "CLS-BudgetStatus").details == ["enum values: added WARNING"]
    assert find(comparison, "CLS-Expense").details == ["traces: added REQ-002", "rationale reworded"]
    assert comparison.implications == ["Changed class BudgetStatus: module src/budget_status.py must be regenerated."]


def test_a_changed_class_without_generated_code_is_generated_not_regenerated():
    """Browser run, December 2026: a P3 refinement before any P4 run said "module ... must be regenerated" for a
    module that did not exist yet. Only a module the workspace has needs regenerating."""
    data = copy.deepcopy(model_data())
    data["classes"][2]["values"].append("WARNING")
    comparison = compare_designs(model(), model(data), existing_modules=set())
    assert comparison.implications == [
        "Changed class BudgetStatus: module src/budget_status.py is not generated yet; "
        "P4 Code will generate it from this design."]
    generated = compare_designs(model(), model(data), existing_modules={"src/budget_status.py"})
    assert generated.implications == ["Changed class BudgetStatus: module src/budget_status.py must be regenerated."]


def test_changed_diagram_text_marks_the_behaviour_diagram_as_modified():
    comparison = compare_designs(model(), model(), changed_diagrams={"SEQ-UC-01"})
    change = find(comparison, "SEQ-UC-01")
    assert change.kind == "modified" and change.details == ["diagram content changed"]


def test_traceability_against_the_approved_requirements():
    comparison = compare_designs(None, model(), requirement_ids=["REQ-001", "REQ-002", "REQ-003"])
    assert comparison.untraced_requirements == ["REQ-003"] and comparison.unknown_requirements == []
    assert comparison.coverage["REQ-002"] == ["CLS-BudgetStatus"]
    assert "UC-01" in comparison.coverage["REQ-001"]
    assert compare_designs(None, model(), requirement_ids=["REQ-001"]).unknown_requirements == ["REQ-002"]


def test_rationale_file_round_trip(tmp_path):
    path = tmp_path / "rationale.md"
    path.write_text(rationale_markdown(3, "  A service layer keeps the UI thin.  "))
    assert path.read_text().startswith("# Design rationale (v3)")
    assert read_rationale(path) == "A service layer keeps the UI thin."
    assert read_rationale(tmp_path / "missing.md") is None


# ---------- workspace loader ----------

def approve(manifest, name):
    manifest.start_draft(name)
    manifest.submit_for_review(name)
    manifest.approve(name)


def requirements():
    return RequirementsDocument.model_validate({"project": "Personal Expense Tracker", "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense.",
         "acceptance": [{"given": "no expenses", "when": "one is added", "then": "it is listed"}]},
        {"id": "REQ-002", "title": "Budget status", "statement": "The system shall show the budget status.",
         "acceptance": [{"given": "a budget", "when": "it is exceeded", "then": "EXCEEDED shows"}]}]})


def write_approved_design(workspace, design, diagram=SEQUENCE, rationale="Approved reasoning."):
    (workspace.root / "design" / "behavior").mkdir(parents=True, exist_ok=True)
    (workspace.root / "design" / "model.json").write_text(design.to_json() + "\n")
    (workspace.root / "design" / "behavior" / "seq_uc01.puml").write_text(diagram)
    (workspace.root / DESIGN_RATIONALE).write_text(rationale_markdown(design.version, rationale))


def stage_design(workspace, design, diagram=SEQUENCE, rationale="Proposed reasoning."):
    workspace.stage("design/model.json", design.to_json() + "\n")
    workspace.stage("design/behavior/seq_uc01.puml", diagram)
    workspace.stage(DESIGN_RATIONALE, rationale_markdown(design.version, rationale))


@pytest.fixture
def workspace(tmp_path):
    ws = Workspace.create(tmp_path / "s1", "Personal Expense Tracker")
    ws.save_requirements(requirements())
    return ws


def test_no_proposal_returns_the_approved_design_and_rationale(workspace):
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    workspace.save_manifest(manifest)
    write_approved_design(workspace, model())
    review = load_design_review(workspace)
    assert (review.status, review.approved_version, review.comparison) == ("no_proposal", 1, None)
    assert review.approved.project == "Personal Expense Tracker"
    assert review.approved_rationale == "Approved reasoning."


def test_initial_proposal_from_the_workspace(workspace):
    manifest = Manifest()
    approve(manifest, "requirements")
    manifest.start_draft("design")
    manifest.submit_for_review("design")
    workspace.save_manifest(manifest)
    stage_design(workspace, model())
    review = load_design_review(workspace)
    assert review.status == "ok" and review.approved is None
    assert (review.approved_version, review.proposed_version) == (None, 1)
    assert review.comparison.is_initial and review.rationale == "Proposed reasoning."
    assert review.staged_diagrams == ["design/behavior/seq_uc01.puml"]
    assert review.comparison.untraced_requirements == [] and review.downstream_stale == []


def test_revision_keeps_approved_and_proposed_apart_and_reports_downstream(workspace):
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")                      # design v1 approved
    approve(manifest, "code")                        # code built on design v1
    manifest.start_draft("design")                   # design v2 in review
    manifest.submit_for_review("design")
    workspace.save_manifest(manifest)
    write_approved_design(workspace, model())
    approved_bytes = (workspace.root / "design" / "model.json").read_bytes()

    data = copy.deepcopy(model_data())
    data["classes"].append({"id": "CLS-Category", "name": "Category"})
    stage_design(workspace, model(data, version=2), diagram=SEQUENCE + "' revised\n")

    review = load_design_review(workspace)
    assert (review.approved_version, review.proposed_version) == (1, 2)
    assert review.comparison.counts("class")["added"] == 1
    assert find(review.comparison, "SEQ-UC-01").details == ["diagram content changed"]
    assert review.downstream_stale == ["code"]
    assert (workspace.root / "design" / "model.json").read_bytes() == approved_bytes   # only read


def test_invalid_proposals_are_reported_not_raised(workspace):
    workspace.stage("design/model.json", "{not json")
    broken = load_design_review(workspace)
    assert broken.status == "invalid" and broken.error.startswith("The proposed design is not valid")

    data = copy.deepcopy(model_data())
    data["classes"][0]["id"] = "CLS-Purchase"                    # id must match the class name
    workspace.stage("design/model.json", __import__("json").dumps(data))
    invalid = load_design_review(workspace)
    assert invalid.status == "invalid" and "CLS-Expense" in invalid.error
    

def test_the_review_says_regenerate_only_for_modules_the_workspace_has(workspace):
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    manifest.start_draft("design")
    manifest.submit_for_review("design")
    workspace.save_manifest(manifest)
    write_approved_design(workspace, model())
    data = copy.deepcopy(model_data())
    data["classes"][2]["values"].append("WARNING")
    stage_design(workspace, model(data, version=2))

    assert load_design_review(workspace).comparison.implications == [
        "Changed class BudgetStatus: module src/budget_status.py is not generated yet; "
        "P4 Code will generate it from this design."]
    (workspace.root / "src").mkdir(exist_ok=True)
    (workspace.root / "src" / "budget_status.py").write_text("class BudgetStatus: ...\n", encoding="utf-8")
    assert load_design_review(workspace).comparison.implications == [
        "Changed class BudgetStatus: module src/budget_status.py must be regenerated."]
