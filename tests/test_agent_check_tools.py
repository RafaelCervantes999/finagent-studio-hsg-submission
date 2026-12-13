"""The Analyst's date_calc / decimal_calc and the Designer's validate_design / coverage_check.

Found in End-to-End Trial #1: the agents' prompts listed these tools but none was registered, so every call
failed with "unknown tool" and the Analyst asked the developer to do its arithmetic.
"""
from __future__ import annotations

import pytest

from finagent.agents.definitions import agent_spec
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.agent_tools import register_agent_tools
from finagent.orchestrator.design_checks import DesignDraftArgs, coverage_check, validate_design
from finagent.tools.calc import DateCalcArgs, DecimalCalcArgs, date_calc, decimal_calc
from finagent.tools.registry import ToolRegistry

P1_TO_P5_AGENTS = ("requirements_analyst", "designer", "tester")

MODEL = {
    "project": "Expenses",
    "actors": [{"id": "ACT-User", "name": "User"}],
    "use_cases": [{"id": "UC-01", "name": "Add expense", "actors": ["ACT-User"], "traces": ["REQ-001"]}],
    "classes": [
        {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": ["REQ-001"],
         "methods": [{"name": "add_expense", "returns": "Expense", "traces": ["REQ-001"]}]},
        {"id": "CLS-ExpenseRepository", "name": "ExpenseRepository", "layer": "repository",
         "methods": [{"name": "save", "returns": "None"}]},
    ],
    "behavior": [{"id": "SEQ-UC-01", "kind": "sequence", "use_case": "UC-01",
                  "file": "design/behavior/seq_uc01.puml", "traces": ["REQ-001"]}],
}
DIAGRAM = ('@startuml\nactor "User" as ACT_User\nparticipant "ExpenseService" as CLS_ExpenseService\n'
           'participant "ExpenseRepository" as CLS_ExpenseRepository\n'
           "ACT_User -> CLS_ExpenseService: add_expense(amount)\n"
           "CLS_ExpenseService -> CLS_ExpenseRepository: save(expense)\n"
           "CLS_ExpenseRepository --> CLS_ExpenseService: done\n@enduml\n")


def workspace_with_requirements(tmp_path) -> Workspace:
    workspace = Workspace.create(tmp_path / "ws", "Expenses")
    workspace.save_requirements(RequirementsDocument.model_validate({"project": "Expenses", "requirements": [
        {"id": "REQ-001", "title": "Add", "statement": "The system shall add an expense.",
         "acceptance": [{"given": "none", "when": "added", "then": "listed"}]},
        {"id": "REQ-002", "title": "Total", "statement": "The system shall total expenses.",
         "acceptance": [{"given": "two", "when": "totalled", "then": "sum"}]},
        {"id": "REQ-003", "title": "Export", "statement": "The system shall export CSV.", "priority": "could"},
    ]}))
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    manifest.approve("requirements")
    workspace.save_manifest(manifest)
    return workspace


# ---------- every advertised tool exists ----------

def test_every_tool_a_p1_to_p5_agent_is_offered_is_registered_for_it(tmp_path):
    registry = register_agent_tools(ToolRegistry(), Workspace.create(tmp_path / "ws", "P"))
    for agent in P1_TO_P5_AGENTS:
        for tool in agent_spec(agent).tools:
            assert registry.run(tool, {}, agent=agent).error != f"unknown tool '{tool}'", (agent, tool)
            assert "unknown tool" not in (registry.run(tool, {}, agent=agent).error or ""), (agent, tool)


# ---------- decimal_calc ----------

def test_decimal_calc_sums_exactly_without_binary_rounding():
    result = decimal_calc(DecimalCalcArgs.model_validate({"expression": "12.50 + 7.30 + 3.20"}))
    assert result["result"] == "23.00"
    assert decimal_calc(DecimalCalcArgs.model_validate({"expression": "0.1 + 0.2"}))["result"] == "0.30"


def test_decimal_calc_applies_the_stated_rounding_rule():
    half_up = decimal_calc(DecimalCalcArgs.model_validate({"expression": "10 / 4 * 1.01", "places": 1}))
    assert half_up["exact"] == "2.525" and half_up["result"] == "2.5"
    assert decimal_calc(DecimalCalcArgs.model_validate({"expression": "0.125", "rounding": "half_up"}))["result"] == "0.13"
    assert decimal_calc(DecimalCalcArgs.model_validate({"expression": "0.125", "rounding": "half_even"}))["result"] == "0.12"
    assert decimal_calc(DecimalCalcArgs.model_validate({"expression": "100 / 3"}))["result"] == "33.33"


def test_decimal_calc_accepts_an_operation_with_values_and_common_aliases():
    assert decimal_calc(DecimalCalcArgs.model_validate({"op": "sum", "amounts": ["12.50", 7.3, "3.20"]}))["result"] == "23.00"
    assert decimal_calc(DecimalCalcArgs.model_validate({"operation": "subtract", "values": ["50", "12.35"]}))["result"] == "37.65"
    assert decimal_calc(DecimalCalcArgs.model_validate({"expr": "1'200.50 CHF - 200"}))["result"] == "1000.50"


@pytest.mark.parametrize("args, message", [
    ({"expression": "__import__('os').system('x')"}, "only numbers"),
    ({"expression": "2 ** 1000"}, "only numbers"),
    ({"expression": "1 / 0"}, "division by zero"),
    ({}, "nothing to compute"),
    ({"expression": "1 + 1", "rounding": "nearest"}, "unknown rounding"),
])
def test_decimal_calc_refuses_anything_but_arithmetic(args, message):
    with pytest.raises(ValueError, match=message):
        decimal_calc(DecimalCalcArgs.model_validate(args))


# ---------- date_calc ----------

def test_date_calc_adds_days_and_counts_days_between():
    assert date_calc(DateCalcArgs.model_validate({"start": "2026-01-15", "days": 30}))["result"] == "2026-02-14"
    assert date_calc(DateCalcArgs.model_validate({"date": "2024-02-28", "days": 1}))["result"] == "2024-02-29"
    between = date_calc(DateCalcArgs.model_validate({"start": "2026-03-01", "as_of_date": "2026-03-31"}))
    assert between["days_between"] == 30


def test_date_calc_explains_what_to_send():
    with pytest.raises(ValueError, match="give days or end"):
        date_calc(DateCalcArgs.model_validate({"start": "2026-01-15"}))
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        date_calc(DateCalcArgs.model_validate({"start": "15.01.2026", "days": 3}))


def test_the_registry_runs_the_calculation_tools_for_the_analyst_only(tmp_path):
    registry = register_agent_tools(ToolRegistry(), Workspace.create(tmp_path / "ws", "P"))
    result = registry.run("decimal_calc", {"expression": "12.50 + 7.30"}, agent="requirements_analyst")
    assert result.ok and result.output["result"] == "19.80"
    assert not registry.run("decimal_calc", {"expression": "1 + 1"}, agent="developer").ok


# ---------- validate_design / coverage_check ----------

def test_validate_design_passes_a_consistent_traced_draft(tmp_path):
    workspace = workspace_with_requirements(tmp_path)
    model = {**MODEL, "classes": [*MODEL["classes"][:1],
                                  {**MODEL["classes"][1], "traces": ["REQ-002"]}]}
    result = validate_design(workspace, DesignDraftArgs.model_validate(
        {"model": model, "behavior_files": [{"path": "design/behavior/seq_uc01.puml", "content": DIAGRAM}]}))
    assert result["ok"], result
    assert result["warnings"] == ["requirement REQ-003 has no design element"]   # a could requirement


def test_validate_design_reports_untraced_must_requirements_and_diagram_problems(tmp_path):
    workspace = workspace_with_requirements(tmp_path)
    diagram = DIAGRAM.replace("save(expense)", "persist(expense)").replace(
        'participant "ExpenseRepository"', 'participant "ExpenseRepository"\nparticipant "Clock" as CLS_Clock\n'
        'participant "Other"')
    model = {**MODEL, "use_cases": [{**MODEL["use_cases"][0], "traces": ["REQ-001", "REQ-009"]}]}
    result = validate_design(workspace, DesignDraftArgs.model_validate(
        {"model": model, "behavior_files": [{"path": "design/behavior/seq_uc01.puml", "content": diagram}]}))
    assert not result["ok"]
    problems = "\n".join(result["problems"])
    assert "must requirement REQ-002 has no design element" in problems
    assert "REQ-009 is not an approved requirement" in problems
    assert "persist() is not a method of ExpenseRepository" in problems
    assert "participant CLS_Clock is not a design class" in problems


def test_validate_design_reports_schema_errors_and_missing_diagram_files(tmp_path):
    workspace = workspace_with_requirements(tmp_path)
    broken = validate_design(workspace, DesignDraftArgs.model_validate(
        {"model": {**MODEL, "classes": [{"id": "CLS-Wrong", "name": "Expense"}]}}))
    assert not broken["ok"] and "CLS-Expense" in " ".join(broken["problems"])
    missing = validate_design(workspace, DesignDraftArgs.model_validate({"model": MODEL}))
    assert "design/behavior/seq_uc01.puml: declared in the model but no file delivered" in missing["problems"]


def test_coverage_check_lists_requirements_without_a_design_element(tmp_path):
    workspace = workspace_with_requirements(tmp_path)
    result = coverage_check(workspace, DesignDraftArgs.model_validate({"model": MODEL}))
    assert result["without_design_element"] == ["REQ-002", "REQ-003"]
    assert "CLS-ExpenseService" in result["elements"]["REQ-001"]
    assert coverage_check(workspace, DesignDraftArgs())["ok"] is False


def test_the_designer_adds_fx_and_invoice_elements_only_when_the_requirements_need_them():
    prompt = agent_spec("designer").system_prompt
    assert "only when the requirements involve more than one currency, FX behind a provider interface" in prompt
    assert "only when they involve invoices, a credit-term snapshot" in prompt
    assert "Add no class, method or interface that no requirement needs" in prompt


def test_calculations_are_batched_in_one_call_so_worked_examples_do_not_use_up_the_steps():
    """Trial #2: the Analyst checked every worked example in its own call and hit the 8-step limit."""
    batch = decimal_calc(DecimalCalcArgs.model_validate(
        {"expressions": ["10 * 150.00 + 99.99", "1599.99 * 0.9425", "1 / 0"], "places": 2}))
    assert [r.get("result") for r in batch["results"]] == ["1599.99", "1507.99", None]
    assert "division by zero" in batch["results"][2]["error"]          # one bad entry does not hide the others
    dates = date_calc(DateCalcArgs.model_validate({"items": [{"start": "2026-01-10", "days": 30},
                                                             {"start": "2026-02-09", "end": "2026-03-15"}]}))
    assert dates["results"][0]["result"] == "2026-02-09" and dates["results"][1]["days_between"] == 34
    with pytest.raises(ValueError, match="give start"):
        date_calc(DateCalcArgs.model_validate({}))
