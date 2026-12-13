"""Module plan from the approved design: one module per class, dependencies first. Pure; no network."""
import pytest

from finagent.artifacts.design import DesignModel
from finagent.orchestrator.module_plan import build_module_plan, dependencies, next_task

EXPENSE_TRACKER = DesignModel.model_validate({"project": "Personal Expense Tracker", "version": 2, "classes": [
    {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": ["REQ-001"],
     "methods": [{"name": "add", "params": [{"name": "expense", "type": "Expense"}], "returns": "None",
                  "traces": ["REQ-002"]}]},
    {"id": "CLS-ExpenseRepository", "name": "ExpenseRepository", "layer": "repository",
     "methods": [{"name": "save", "params": [{"name": "expense", "type": "Expense"}], "returns": "None"}]},
    {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
     "attributes": [{"name": "amount", "type": "Decimal"}, {"name": "category", "type": "Category"}]},
    {"id": "CLS-Category", "name": "Category", "kind": "enum", "values": ["FOOD", "RENT"]},
    {"id": "CLS-ExpenseApp", "name": "ExpenseApp", "layer": "ui", "traces": ["REQ-005"]},
], "relations": [
    {"from": "CLS-ExpenseService", "to": "CLS-ExpenseRepository", "kind": "dependency"},
    {"from": "CLS-ExpenseApp", "to": "CLS-ExpenseService", "kind": "dependency"},
]})

INVOICING = DesignModel.model_validate({"project": "Invoicing", "classes": [
    {"id": "CLS-Invoice", "name": "Invoice", "attributes": [{"name": "lines", "type": "list[InvoiceLine]"}]},
    {"id": "CLS-InvoiceLine", "name": "InvoiceLine", "attributes": [{"name": "net", "type": "Money"}]},
    {"id": "CLS-Money", "name": "Money", "attributes": [{"name": "amount", "type": "Decimal"}]},
]})


def test_one_module_per_class_with_dependencies_first():
    plan = build_module_plan(EXPENSE_TRACKER)
    assert plan.paths == ["src/category.py", "src/expense.py", "src/expense_repository.py",
                          "src/expense_service.py", "src/expense_app.py"]
    assert [t.position for t in plan.tasks] == [1, 2, 3, 4, 5]
    assert plan.design_version == 2 and plan.cycle_breaks == []


def test_dependencies_come_from_relations_and_from_types():
    found = dependencies(EXPENSE_TRACKER)
    assert found["CLS-Expense"] == {"CLS-Category"}                               # attribute type
    assert found["CLS-ExpenseRepository"] == {"CLS-Expense"}                       # parameter type
    assert found["CLS-ExpenseService"] == {"CLS-ExpenseRepository", "CLS-Expense"}  # relation + parameter
    assert found["CLS-Category"] == set()
    service = build_module_plan(EXPENSE_TRACKER).task_for("CLS-ExpenseService")
    assert service.depends_on == ["CLS-Expense", "CLS-ExpenseRepository"]           # in plan order


def test_requirements_include_class_and_method_traces():
    plan = build_module_plan(EXPENSE_TRACKER)
    assert plan.task_for("src/expense_service.py").requirements == ["REQ-001", "REQ-002"]
    assert plan.task_for("ExpenseApp").requirements == ["REQ-005"]
    assert plan.task_for("CLS-Category").requirements == []
    with pytest.raises(KeyError, match="no module for 'CLS-Unknown'"):
        plan.task_for("CLS-Unknown")


def test_the_plan_is_not_tied_to_one_application():
    plan = build_module_plan(INVOICING)
    assert plan.paths == ["src/money.py", "src/invoice_line.py", "src/invoice.py"]   # list[InvoiceLine] counts


def test_mutual_dependencies_are_broken_deterministically_and_reported():
    model = DesignModel.model_validate({"project": "P", "classes": [
        {"id": "CLS-Portfolio", "name": "Portfolio", "attributes": [{"name": "positions", "type": "list[Position]"}]},
        {"id": "CLS-Position", "name": "Position", "attributes": [{"name": "portfolio", "type": "Portfolio"}]},
    ]})
    first, second = build_module_plan(model), build_module_plan(model)
    assert first.paths == second.paths == ["src/portfolio.py", "src/position.py"]
    assert first.cycle_breaks == ["CLS-Portfolio"]


def test_next_task_skips_done_modules_and_ends_with_none():
    plan = build_module_plan(EXPENSE_TRACKER)
    assert next_task(plan, set()).path == "src/category.py"
    assert next_task(plan, {"src/category.py"}).path == "src/expense.py"
    assert next_task(plan, {"src/category.py", "src/expense.py", "src/unrelated.py"}).path == \
        "src/expense_repository.py"
    assert next_task(plan, set(plan.paths)) is None


def test_an_empty_design_gives_an_empty_plan():
    plan = build_module_plan(DesignModel.model_validate({"project": "Empty"}))
    assert plan.tasks == [] and next_task(plan, set()) is None
    