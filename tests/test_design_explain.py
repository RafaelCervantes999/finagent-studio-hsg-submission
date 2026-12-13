"""P2 "discuss the design": a "why" question is answered from the saved design, read-only and without a model call.

The professor's P2: the developer must be able to discuss the diagrams, "for example asking why a choice was made".
Until now the chat answered such questions with a placeholder. The explanation is deterministic: the class's saved
rationale, the requirements it serves, its relations (dependencies), the use cases and behaviour diagrams of those
requirements, its module, and any passage of the approved design rationale (design/rationale.md) that mentions it;
when nothing records an alternative, it says so instead of inventing one."""
import json

from finagent.artifacts.design import DesignModel
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.design_explain import explain_design, find_element

REQUIREMENTS = {"project": "P", "requirements": [
    {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
     "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]},
    {"id": "REQ-002", "title": "Monthly total", "statement": "The system shall show the monthly total.",
     "acceptance": [{"given": "two expenses", "when": "the month is shown", "then": "their sum is shown"}]}]}
DESIGN = {"project": "P",
          "actors": [{"id": "ACT-User", "name": "User"}],
          "use_cases": [{"id": "UC-01", "name": "Record expense", "actors": ["ACT-User"], "traces": ["REQ-001"]},
                        {"id": "UC-02", "name": "See monthly total", "actors": ["ACT-User"], "traces": ["REQ-002"]}],
          "classes": [
              {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
               "rationale": "Keeps one expense and its amount independent of storage and screens.",
               "attributes": [{"name": "amount", "type": "Decimal"}]},
              {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": ["REQ-001", "REQ-002"],
               "rationale": "Holds the rules for recording expenses and totals.",
               "methods": [{"name": "monthly_total", "returns": "Decimal", "traces": ["REQ-002"]}]}],
          "relations": [{"from": "CLS-ExpenseService", "to": "CLS-Expense", "kind": "aggregation", "label": "keeps"}],
          "components": [{"id": "CMP-Domain", "name": "Domain", "description": "The expense rules"}],
          "deployment": [{"id": "NODE-Laptop", "name": "Laptop", "runs": ["CMP-Domain"]}],
          "behavior": [{"id": "SEQ-UC-02", "kind": "sequence", "use_case": "UC-02", "file": "design/behavior/seq_uc02.puml",
                        "traces": ["REQ-002"]}]}
RATIONALE = ("# Design rationale (v1)\n\nExpense is a plain domain class so the totals can be tested without files.\n"
             "We considered storing expenses as dictionaries instead of an Expense class, but chose the class for "
             "type safety.\n"
             "The service layer keeps the user interface thin.\n")


def workspace(tmp_path, rationale=True):
    ws = Workspace.create(tmp_path / "ws", "P")
    ws.save_requirements(RequirementsDocument.model_validate(REQUIREMENTS))
    ws.save_design(DesignModel.model_validate(DESIGN))
    if rationale:
        (ws.root / "design" / "rationale.md").write_text(RATIONALE, encoding="utf-8")
    return ws


def snapshot(ws):
    return {p.relative_to(ws.root).as_posix(): p.read_bytes() for p in ws.root.rglob("*")
            if p.is_file() and ".git" not in p.parts and p.name != "events.jsonl"}


def test_an_element_is_found_by_id_or_by_name():
    model = DesignModel.model_validate(DESIGN)
    assert find_element(model, "Why is Expense a separate class?") == "CLS-Expense"
    assert find_element(model, "why CLS-ExpenseService?") == "CLS-ExpenseService"     # the longer name wins
    assert find_element(model, "explain the ExpenseService") == "CLS-ExpenseService"
    assert find_element(model, "why is there a Laptop node?") == "NODE-Laptop"
    assert find_element(model, "why SEQ-UC-02") == "SEQ-UC-02"
    assert find_element(model, "why this design?") is None


def test_a_class_is_explained_from_its_rationale_requirements_relations_and_diagrams(tmp_path):
    ws = workspace(tmp_path)
    text = explain_design(ws, "Why is Expense a separate class?")
    assert "Expense (CLS-Expense" in text
    assert "Keeps one expense and its amount independent of storage and screens." in text      # its rationale
    assert "REQ-001 Record an expense" in text                                                  # requirements served
    assert "ExpenseService keeps Expense (aggregation)" in text                                 # relations
    assert "UC-01 Record expense" in text                                                       # use case
    assert "src/" in text and "expense.py" in text                                              # its module
    assert "We considered storing expenses as dictionaries" in text                             # recorded alternative


def test_the_selected_element_wins_over_the_words_of_the_message(tmp_path):
    ws = workspace(tmp_path)
    text = explain_design(ws, "why this one?", element_id="CLS-ExpenseService")
    assert "ExpenseService (CLS-ExpenseService" in text and "monthly_total" in text
    assert "SEQ-UC-02" in text                                                                  # behaviour of REQ-002


def test_no_alternative_is_invented_when_none_was_recorded(tmp_path):
    ws = workspace(tmp_path, rationale=False)
    text = explain_design(ws, "why the Laptop node?")
    assert "Laptop (NODE-Laptop" in text and "Domain" in text
    assert "No alternative was recorded" in text


def test_a_general_question_summarises_the_design_and_its_rationale(tmp_path):
    ws = workspace(tmp_path)
    text = explain_design(ws, "why was the design made like this?")
    assert "2 classes" in text and "The service layer keeps the user interface thin." in text


def test_without_a_design_the_answer_says_so(tmp_path):
    ws = Workspace.create(tmp_path / "ws", "P")
    assert "no design yet" in explain_design(ws, "why?").lower()


def test_explaining_changes_no_artifact_and_is_logged(tmp_path):
    ws = workspace(tmp_path)
    before = snapshot(ws)
    explain_design(ws, "Why is Expense a separate class?", activity_log=ActivityLog(ws.events_path))
    assert snapshot(ws) == before
    events = [json.loads(line) for line in ws.events_path.read_text().splitlines()]
    assert events[-1]["action"] == "explain_design" and "CLS-Expense" in events[-1]["refs"]


def test_a_proposal_under_review_is_explained_when_there_is_one(tmp_path):
    ws = workspace(tmp_path)
    proposed = json.loads(json.dumps(DESIGN))
    proposed["classes"][0]["rationale"] = "Proposed: an expense value object."
    target = ws.staging_dir / "design" / "model.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(DesignModel.model_validate(proposed).to_json(), encoding="utf-8")
    text = explain_design(ws, "why Expense?")
    assert "Proposed: an expense value object." in text and "proposed design" in text


def test_a_class_without_a_saved_rationale_is_still_explained(tmp_path):
    ws = workspace(tmp_path)
    model = DesignModel.model_validate({**DESIGN, "classes": [{**DESIGN["classes"][0], "rationale": None},
                                                              DESIGN["classes"][1]]})
    ws.save_design(model)
    assert "no rationale was saved for this class" in explain_design(ws, "why Expense?")
