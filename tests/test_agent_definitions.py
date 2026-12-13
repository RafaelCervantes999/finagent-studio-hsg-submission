"""Tests for the five agent definitions and their result schemas. No network calls."""
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from finagent.agents.definitions import (
    AGENT_NAMES,
    ARTIFACT_MAX_TOKENS,
    TOOL_DESCRIPTIONS,
    agent_spec,
    designer_spec,
)
from finagent.agents.results import (
    ChangePlan,
    CodeProposal,
    DesignProposal,
    FailureDiagnosis,
    TestProposal,
)
from finagent.agents.runner import AgentRunner
from finagent.artifacts.messages import WORKERS
from finagent.artifacts.requirements import RequirementsDocument
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import MAX_TOKENS_CEILING, LLMGateway
from finagent.tools.registry import ToolRegistry

BLUEPRINT_TOOLS = {
    "requirements_analyst": ("date_calc", "decimal_calc", "read_artifact"),
    "designer": ("validate_design", "coverage_check", "read_artifact"),   # render_uml: no renderer installed
    "developer": ("stage_write", "conformance_check", "sequence_check", "fin_lint", "safety_scan", "deploy_check"),
    "tester": ("run_tests", "read_trace", "read_artifact"),
    "change_coordinator": ("impact_query", "drift_scan", "git_diff", "read_artifact"),
}

DESIGN = {
    "project": "Global AR Manager",
    "use_cases": [{"id": "UC-03", "name": "Record payment", "traces": ["REQ-007"]}],
    "classes": [{"id": "CLS-Invoice", "name": "Invoice",
                 "methods": [{"name": "apply_payment", "returns": "Money", "traces": ["REQ-007"]}]}],
    "behavior": [{"id": "SEQ-UC-03", "kind": "sequence", "use_case": "UC-03",
                  "file": "design/behavior/seq_uc03.puml", "traces": ["REQ-007"]}],
}
SEQUENCE = "@startuml\nparticipant \"Invoice\" as CLS_Invoice\n@enduml\n"


def test_the_five_blueprint_agents_exist():
    assert AGENT_NAMES == ("requirements_analyst", "designer", "developer", "tester", "change_coordinator")
    assert set(WORKERS) < set(AGENT_NAMES)


def test_each_agent_has_its_blueprint_tools_and_they_appear_in_its_prompt():
    for name, tools in BLUEPRINT_TOOLS.items():
        spec = agent_spec(name)
        assert spec.tools == tools, name
        for tool in tools:
            assert tool in TOOL_DESCRIPTIONS
            assert f"- {tool}: " in spec.system_prompt, (name, tool)


def test_prompts_follow_the_spike_structure_and_include_the_result_schema():
    for name in AGENT_NAMES:
        prompt = agent_spec(name).system_prompt
        assert "exactly one action" in prompt and "Rules:" in prompt and "JSON Schema" in prompt
    assert '"acceptance"' in agent_spec("requirements_analyst").system_prompt
    assert '"from"' in agent_spec("designer").system_prompt  # DesignModel relations
    assert '"route"' in agent_spec("tester", "diagnose").system_prompt


def test_result_schemas_and_token_limits():
    assert agent_spec("requirements_analyst").result_schema is RequirementsDocument
    assert agent_spec("designer").result_schema is DesignProposal
    assert agent_spec("developer").result_schema is CodeProposal
    assert agent_spec("tester").result_schema is TestProposal
    assert agent_spec("tester", "diagnose").result_schema is FailureDiagnosis
    assert agent_spec("change_coordinator").result_schema is ChangePlan
    assert agent_spec("designer").max_tokens == MAX_TOKENS_CEILING
    assert agent_spec("requirements_analyst").max_tokens == MAX_TOKENS_CEILING


def test_every_agent_has_the_full_output_capacity_and_high_reasoning_effort():
    # Regression for the real P2 failure: with 16 requirements, reasoning plus the design JSON did not
    # fit in 8,000 tokens (first reply all reasoning, repair cut off mid-JSON). Quality first: no agent
    # gets an artificial output budget below the provider's limit.
    assert designer_spec().max_tokens == MAX_TOKENS_CEILING == 384_000
    assert ARTIFACT_MAX_TOKENS == MAX_TOKENS_CEILING
    for name, task in [("requirements_analyst", None), ("designer", None), ("developer", None),
                       ("tester", "generate"), ("tester", "diagnose"), ("change_coordinator", None)]:
        spec = agent_spec(name, task) if task else agent_spec(name)
        assert (spec.max_tokens, spec.reasoning_effort) == (MAX_TOKENS_CEILING, "high"), name


def test_unknown_agent_or_task_is_an_error():
    with pytest.raises(KeyError, match="unknown agent"):
        agent_spec("marketing")
    with pytest.raises(ValueError, match="unknown tester task"):
        agent_spec("tester", "celebrate")


def test_design_proposal_needs_a_file_for_every_declared_diagram():
    proposal = DesignProposal.model_validate({
        "model": DESIGN, "rationale": "Invoice owns its balance.",
        "behavior_files": [{"path": "design/behavior/seq_uc03.puml", "content": SEQUENCE}],
    })
    assert proposal.behavior_files[0].content == SEQUENCE  # content kept exactly
    with pytest.raises(ValidationError, match="missing"):
        DesignProposal.model_validate({"model": DESIGN, "rationale": "x", "behavior_files": []})
    with pytest.raises(ValidationError, match="@startuml"):
        DesignProposal.model_validate({
            "model": DESIGN, "rationale": "x",
            "behavior_files": [{"path": "design/behavior/seq_uc03.puml", "content": "not uml"}],
        })


def test_code_proposal_only_allows_source_files():
    ok = CodeProposal.model_validate({"files": [{"path": "src/invoice.py", "content": "class Invoice:\n    pass\n"}]})
    assert len(ok.files) == 1
    # deploy/ belongs to the deployment artifact: P6 prepares it from the approved code
    for bad in ["../outside.py", "/etc/passwd", "tests/test_x.py", "manifest.json", "src/../x.py", "deploy/run.sh"]:
        with pytest.raises(ValidationError):
            CodeProposal.model_validate({"files": [{"path": bad, "content": "x"}]})
    with pytest.raises(ValidationError, match="duplicate"):
        CodeProposal.model_validate({"files": [{"path": "src/a.py", "content": "x"}] * 2})


def test_test_proposal_requires_tagged_test_modules():
    content = '@pytest.mark.req("REQ-007")\ndef test_partial_payment():\n    assert True\n'
    ok = TestProposal.model_validate({"files": [{"path": "tests/test_payments.py", "content": content}],
                                      "covers": ["REQ-007"]})
    assert ok.covers == ["REQ-007"]
    with pytest.raises(ValidationError, match="test_"):
        TestProposal.model_validate({"files": [{"path": "tests/payments.py", "content": content}],
                                     "covers": ["REQ-007"]})
    with pytest.raises(ValidationError, match="markers"):
        TestProposal.model_validate({"files": [{"path": "tests/test_p.py", "content": "def test_x(): pass\n"}],
                                     "covers": ["REQ-007"]})
    with pytest.raises(ValidationError, match="requirement IDs"):
        TestProposal.model_validate({"files": [{"path": "tests/test_p.py", "content": content}],
                                     "covers": ["payments"]})


def test_failure_diagnosis_routes():
    diagnosis = FailureDiagnosis(route="developer", diagnosis="outstanding() ignores payments",
                                 refs=["REQ-007", "Invoice.outstanding"])
    assert diagnosis.route == "developer"
    with pytest.raises(ValidationError):
        FailureDiagnosis(route="manager", diagnosis="x")


def test_references_written_as_pytest_node_ids_or_class_names_are_understood():
    """S1 recording, December 2026: 16 of 60 model calls were retries because the Tester named a test the way pytest
    does ("tests/test_app.py::test_run") or a class by its name ("ExpenseApp"), and the error did not say which
    spellings are accepted."""
    diagnosis = FailureDiagnosis(route="rewrite_test", diagnosis="the test expects seven categories", refs=[
        "tests/test_add_expense.py::test_offered_categories", "src/expense_app.py::ExpenseApp.run",
        "tests/test_app.py::_stub_renderers", "ExpenseApp", "REQ-004"])
    assert diagnosis.refs == ["tests/test_add_expense.py", "test_offered_categories", "src/expense_app.py",
                              "ExpenseApp.run", "tests/test_app.py", "CLS-ExpenseApp", "REQ-004"]
    with pytest.raises(ValidationError, match=r"Client\.DEFAULT_TERMS_DAYS \(use requirement IDs"):
        FailureDiagnosis(route="developer", diagnosis="x", refs=["Client.DEFAULT_TERMS_DAYS"])
    with pytest.raises(ValidationError, match="unknown reference format"):
        FailureDiagnosis(route="developer", diagnosis="x", refs=["src/../secrets.py::X"])


def test_change_plan_follows_dependency_order():
    plan = ChangePlan.model_validate({
        "origin": "requirement", "summary": "Net 30 to Net 60 for new invoices",
        "affected": ["REQ-009", "CLS-CreditTerms", "src/credit_terms.py"],
        "tasks": [{"agent": "requirements_analyst", "instruction": "update REQ-009", "refs": ["REQ-009"]},
                  {"agent": "designer", "instruction": "patch CreditTerms"},
                  {"agent": "developer", "instruction": "regenerate credit_terms.py"}],
        "risks": ["issued invoices must keep their due dates"],
    })
    assert [t.agent for t in plan.tasks] == ["requirements_analyst", "designer", "developer"]
    with pytest.raises(ValidationError, match="dependency order"):
        ChangePlan.model_validate({"origin": "design", "summary": "x", "tasks": [
            {"agent": "developer", "instruction": "a"}, {"agent": "designer", "instruction": "b"}]})


def test_bug_plans_start_with_a_reproducing_test():
    plan = ChangePlan.model_validate({"origin": "bug", "summary": "aging off by one day", "tasks": [
        {"agent": "tester", "instruction": "write a failing test"},
        {"agent": "developer", "instruction": "fix aging buckets"},
        {"agent": "tester", "instruction": "re-run the suite"}]})
    assert plan.tasks[0].agent == "tester"
    with pytest.raises(ValidationError, match="reproducing test"):
        ChangePlan.model_validate({"origin": "bug", "summary": "x",
                                   "tasks": [{"agent": "developer", "instruction": "fix"}]})


class ScriptedClient:
    def __init__(self, replies):
        self._replies = [json.dumps(r) for r in replies]
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(message=SimpleNamespace(content=self._replies.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="m", usage=None)


def test_requirements_analyst_runs_end_to_end_with_the_runner(tmp_path):
    final = {"action": "final", "summary": "1 requirement", "result": {
        "project": "Personal Expense Tracker",
        "requirements": [{"id": "REQ-001", "title": "Record an expense",
                          "statement": "The system shall record an expense in CHF.",
                          "acceptance": [{"given": "no expenses", "when": "15.49 CHF is added",
                                          "then": "one expense of 15.49 CHF is listed"}]}]}}
    client = ScriptedClient([final])
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=tmp_path / "cache")
    run = AgentRunner(gateway, ToolRegistry()).run(agent_spec("requirements_analyst"), "Idea: expense tracker in CHF")
    assert run.status == "final"
    assert RequirementsDocument.model_validate(run.result).ids() == ["REQ-001"]
    system_prompts = [m["content"] for m in client.calls[0]["messages"] if m["role"] == "system"]
    assert any("Requirements Analyst agent" in p for p in system_prompts)
    

def test_the_analyst_and_the_developer_agree_that_typed_amounts_are_never_rounded():
    """Browser run, December 2026: the Analyst wrote "a typed 10.005 is stored as 10.01" while the Developer's rules
    reject such input; code and tests then follow opposite rules and the P5 loop cannot converge."""
    from finagent.orchestrator.module_generation import MODULE_RULES
    analyst = agent_spec("requirements_analyst").system_prompt
    assert "A value the user types is never rounded or changed" in analyst and "rejected with a message" in analyst
    assert any("Validation never changes what the user entered" in rule for rule in MODULE_RULES)


def test_a_design_must_say_what_a_plain_return_value_is():
    """December 2026 browser journey (P7): export_month_csv(month, path) -> str was a file path to the Tester and a
    confirmation message to the Developer; the Tester's fix loop repeated the same wrong assertion."""
    def proposal(description):
        method = {"name": "export_month_csv", "params": [{"name": "month", "type": "str"}], "returns": "str",
                  "traces": ["REQ-017"]}
        if description is not None:
            method["description"] = description
        model = {"project": "Budget", "classes": [
            {"id": "CLS-ExportService", "name": "ExportService", "layer": "service", "traces": ["REQ-017"],
             "methods": [method, {"name": "money", "returns": "Money", "traces": ["REQ-017"]},
                         {"name": "clear", "returns": "None", "traces": ["REQ-017"]}]},
            {"id": "CLS-Money", "name": "Money", "traces": ["REQ-017"]}]}
        return {"model": model, "behavior_files": [], "rationale": "r"}

    for vague in (None, "Write a header row and one row per transaction of the month to a CSV file."):
        with pytest.raises(ValidationError, match=r"say what each of these methods returns.*"
                                                  r"CLS-ExportService\.export_month_csv"):
            DesignProposal.model_validate(proposal(vague))
    DesignProposal.model_validate(proposal("Write the month's CSV file. Returns the path of the written file."))
    from finagent.artifacts.workspace import Workspace
    from finagent.orchestrator.design_checks import DesignDraftArgs, validate_design
    import tempfile
    with tempfile.TemporaryDirectory() as folder:                   # the Designer's own check says it before finishing
        checked = validate_design(Workspace.create(f"{folder}/ws", "Budget"),
                                  DesignDraftArgs.model_validate({"model": proposal(None)["model"]}))
    assert not checked["ok"] and ("CLS-ExportService.export_month_csv: say what it returns in its description, "
                                  "starting with 'Returns'") in checked["problems"]
    assert "starting with 'Returns'" in agent_spec("designer").system_prompt
    assert "never a guessed value" in agent_spec("tester").system_prompt


def test_the_tester_checks_streamlit_calls_against_the_real_library():
    """S3 Treasury run (2026-12-07): every UI test replaced streamlit with a MagicMock, which accepts any argument;
    64 tests passed while the Forecast page crashed on st.line_chart(sort=False). A page test must use the real
    streamlit API: streamlit.testing.v1.AppTest, or the real function's signature for every call it fakes."""
    from finagent.agents.definitions import tester_spec   # imported here: pytest would collect "tester_spec"
    prompt = tester_spec("generate").system_prompt
    assert "MagicMock" in prompt and "AppTest" in prompt and "signature" in prompt


def test_the_tester_leaves_the_deployment_package_to_p6_and_wires_services_like_the_app():
    """S3 Treasury run (2026-12-07):
    - a P5 test asserted on deploy/README and deploy/requirements.txt, which P6 writes only after the tests pass:
      the fix loop could never succeed (deadlock);
    - every test built its own FX provider with test rates; the app built its provider with no rates at all, so
      EUR, USD and MXN never converted in the running app while 124 tests passed."""
    from finagent.agents.definitions import tester_spec   # imported here: pytest would collect "tester_spec"
    prompt = tester_spec("generate").system_prompt
    assert "deploy/" in prompt and "P6" in prompt
    assert "exactly as the application's entry point" in prompt
