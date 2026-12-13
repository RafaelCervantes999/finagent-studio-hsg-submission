"""The five FinAgent agents (blueprint section 04): prompts, tools and result schemas.

System prompts follow the structure validated in the WP1 spike (role, job,
three-action protocol, tools, rules) and end with the exact JSON Schema of the
agent's final result, so the model's instructions and the runner's validation
come from the same Pydantic model.
"""
from __future__ import annotations

import json

from pydantic import BaseModel

from finagent.agents.results import ChangePlan, CodeProposal, DesignProposal, FailureDiagnosis, TestProposal
from finagent.agents.runner import AgentSpec
from finagent.artifacts.requirements import RequirementsDocument
from finagent.llm.gateway import MAX_TOKENS_CEILING
from finagent.llm.types import ReasoningEffort

# Quality first: every agent may use the provider's whole output limit (reasoning tokens count against it), and
# thinks at high effort. A reply that still reaches the limit is continued by the gateway, never accepted cut off.
ARTIFACT_MAX_TOKENS = MAX_TOKENS_CEILING
QUALITY_EFFORT: ReasoningEffort = "high"

TOOL_DESCRIPTIONS: dict[str, str] = {
    "read_artifact": "read part of an artifact: one requirement, one class, or method signatures only",
    "date_calc": ('exact date arithmetic; args {"start": "2026-01-15", "days": 30} to add days, or '
                  '{"start": ..., "end": ...} for the days between, or {"items": [...]} for several in one call'),
    "decimal_calc": ('exact money arithmetic with a stated rounding rule; args {"expression": "12.50 + 7.30", '
                     '"places": 2, "rounding": "half_up"}, or {"expressions": [...]} for several in one call'),
    "validate_design": ("check a design draft: schema, IDs, relations, sequence participants and messages, "
                        'PlantUML syntax of the diagrams, traceability; args {"model": ..., "behavior_files": [...]} as in your final result'),
    "coverage_check": "list approved requirements without a design element; args as for validate_design",
    "render_uml": "render the changed PlantUML diagrams to SVG",
    "stage_write": "write a proposed file into staging (never directly into the workspace)",
    "conformance_check": "compare a module's classes, methods and signatures with the design model",
    "sequence_check": "check that every sequence-diagram message appears as a call in the code",
    "fin_lint": "flag floats on money, amounts without currency, hidden current-time calls, round() on money",
    "safety_scan": "reject dangerous calls and imports outside the allowlist",
    "run_tests": "run pytest and return results per test and per requirement",
    "deploy_check": "compare deployment files with the deployment diagram",
    "smoke_test": "start the app from run.sh and check its health",
    "impact_query": "find every requirement, design element, module, test and deployment file affected by a change",
    "drift_scan": "detect hand-edited files and differences between code and design",
    "git_diff": "show the difference between two baselines",
    "read_trace": "show links between a requirement, design elements, code and tests",
}

ANALYST_TOOLS = ("date_calc", "decimal_calc", "read_artifact")
# render_uml is not an agent tool: the interface renders every diagram itself (orchestrator/uml_render.py)
DESIGNER_TOOLS = ("validate_design", "coverage_check", "read_artifact")
DEVELOPER_TOOLS = ("stage_write", "conformance_check", "sequence_check", "fin_lint", "safety_scan", "deploy_check")
TESTER_TOOLS = ("run_tests", "read_trace", "read_artifact")
COORDINATOR_TOOLS = ("impact_query", "drift_scan", "git_diff", "read_artifact")


def build_system_prompt(role: str, job: str, tools: tuple[str, ...], rules: list[str],
                        result_schema: type[BaseModel]) -> str:
    """Common FinAgent agent prompt, ending with the JSON Schema of the final result."""
    tool_lines = "\n".join(f"- {name}: {TOOL_DESCRIPTIONS[name]}" for name in tools)
    rule_lines = "\n".join(f"- {rule}" for rule in rules)
    schema = json.dumps(result_schema.model_json_schema(), separators=(",", ":"))
    return (
        f"You are the {role} agent in FinAgent Studio, a multi-agent environment that builds "
        "financial software with a human developer in control.\n"
        f"Your job: {job}\n"
        "Every reply is exactly one action: 'tool' to call one of your tools, 'ask_user' to ask "
        "the developer clarifying questions, or 'final' to deliver your result.\n"
        f"Your tools:\n{tool_lines}\n"
        f"Rules:\n{rule_lines}\n"
        "When you are done, reply with action 'final' and put your result in 'result'. "
        f"The result must be a JSON object matching this JSON Schema: {schema}"
    )


def analyst_spec() -> AgentSpec:
    rules = [
        "If actors, data, business rules, currencies, dates or persistence are unclear, ask 3 to 6 "
        "clarifying questions with ask_user instead of guessing.",
        "Never compute dates or money amounts yourself; use date_calc or decimal_calc and put the "
        "computed values into worked examples. Compute all of them in one or two batched calls "
        "('expressions' / 'items'), never one value per call: your steps are limited.",
        "Every requirement has an ID REQ-###, one statement 'The system shall ...', and a priority "
        "must, should or could; every must requirement has at least one Given/When/Then criterion.",
        "Finance checklist: currency for every amount, rounding rule, as_of_date for aging and "
        "forecasts, credit-term snapshot on issued invoices, partial and over-payments, FX source "
        "and timestamp.",
        "Rounding applies to computed results (a sum, a share, a conversion), at the step you name. A value the user "
        "types is never rounded or changed: an amount with more decimals than allowed, out of range or malformed is "
        "rejected with a message (the Developer must implement exactly this, so a requirement that rounds typed "
        "input contradicts the code rules and its tests cannot pass).",
        "Record assumptions explicitly and keep unanswered questions in open_questions.",
    ]
    return AgentSpec(
        name="requirements_analyst",
        system_prompt=build_system_prompt(
            "Requirements Analyst",
            "turn the developer's idea into precise, testable requirements for a financial application.",
            ANALYST_TOOLS, rules, RequirementsDocument),
        tools=ANALYST_TOOLS,
        result_schema=RequirementsDocument,
        max_tokens=ARTIFACT_MAX_TOKENS,
        reasoning_effort=QUALITY_EFFORT,
    )


def designer_spec() -> AgentSpec:
    rules = [
        "Design only from the approved requirements; every use case, class, method and behaviour "
        "diagram traces to the requirement IDs it serves.",
        "IDs: ACT-<Name>, UC-##, CLS-<ClassName> whose name equals the class name; classes in "
        "PascalCase, attributes and methods in snake_case; layers domain, service, repository, ui.",
        "Finance design rules: a Money value object with Decimal and a currency; an explicit as_of_date "
        "parameter wherever a result depends on today's date; only when the requirements involve more than one "
        "currency, FX behind a provider interface with a mock; only when they involve invoices, a credit-term "
        "snapshot on each invoice.",
        "Add no class, method or interface that no requirement needs; a requirement that excludes a feature "
        "(for example 'no FX') means no design element for it.",
        "Make dependencies explicit: a class that uses another one (a service its repository, the UI its service) "
        "has it as an attribute, so every module is built the same way.",
        "When the requirements reject invalid input, add one domain exception class (for example ValidationError "
        "with field and message) that the services raise and the UI shows; no other class defines its own.",
        "UI: one entry class (for example App) with a build method (for example build_services()) that creates the "
        "repositories and services without drawing anything, so tests and demo data reuse the same wiring, and a "
        "run() that calls it and navigates between the pages (the overview first, then the pages in the order of "
        "the user's work); every other UI class has a render method for its page, called by the entry class, plus "
        "one method per user action. Every user action the requirements name (create, edit, delete, record, "
        "issue, ...) belongs to a UI class: a requirement the user cannot reach on screen is a design gap.",
        "Dashboards and reports: when the requirements ask for a dashboard, overview or report, a service method "
        "returns one summary object with everything the page shows, already computed and ordered: the key figures "
        "(totals, the amount at risk, counts of items that need action, recent activity), breakdowns in their "
        "natural order (aging buckets, months) or largest first (rankings), and the items that need action. The UI "
        "class only formats and draws it; no business calculation lives in a page.",
        "Write one sequence diagram per key use case in PlantUML, using participant \"Name\" as "
        "CLS_Name and messages named after existing methods.",
        "After creating or changing a design, call validate_design before anything else, and finish "
        "only after it passes.",
        "Give each class a one-sentence rationale.",
        "A method that returns a plain value (str, int, Decimal, bool, dict, list, ...) says in its description what "
        "the value is, starting with 'Returns' (for example 'Returns the path of the written CSV file.'): the type "
        "alone lets the Developer and the Tester read it differently.",
    ]
    return AgentSpec(
        name="designer",
        system_prompt=build_system_prompt(
            "Designer", "build and refine the UML design model for the approved requirements.",
            DESIGNER_TOOLS, rules, DesignProposal),
        tools=DESIGNER_TOOLS,
        result_schema=DesignProposal,
        # The whole design is one reply; reasoning tokens count against the limit, and 8,000 was
        # exhausted on a 16-requirement project (same ceiling as one P4 module)
        max_tokens=MAX_TOKENS_CEILING,
        reasoning_effort=QUALITY_EFFORT,
    )


def developer_spec() -> AgentSpec:
    rules = [
        "Generate code only from the approved design, never from the original idea.",
        "One module per design class at src/<snake_name>.py, with class and method names and "
        "signatures exactly as in the design and type hints everywhere.",
        "Money uses Decimal, never float; never call datetime.now() inside calculations, receive "
        "as_of_date as a parameter instead.",
        "Use only the standard library plus streamlit, pytest and requests; never subprocess, eval, "
        "exec, os.system or file deletion.",
        "Stage every file with stage_write, then run conformance_check and safety_scan before finishing.",
        "Docstrings name the requirement IDs each class or method implements.",
    ]
    return AgentSpec(
        name="developer",
        system_prompt=build_system_prompt(
            "Developer", "generate Python code that follows the approved design, one module per class.",
            DEVELOPER_TOOLS, rules, CodeProposal),
        tools=DEVELOPER_TOOLS,
        result_schema=CodeProposal,
        max_tokens=ARTIFACT_MAX_TOKENS,
        reasoning_effort=QUALITY_EFFORT,
    )


def tester_spec(task: str = "generate") -> AgentSpec:
    if task == "generate":
        rules = [
            "Derive tests from acceptance criteria, worked examples and sequence diagrams; you see "
            "method signatures, never method bodies.",
            "Write tests/test_<group>.py files and tag every test with @pytest.mark.req(\"REQ-###\").",
            "Expected values come only from approved worked examples; never compute them yourself.",
            "Write at least one test per must requirement and one scenario test per sequence diagram.",
            "Objects returned by a service are snapshots when the service stores data: after a call that changes "
            "stored data (a payment, a status change, a deletion), read the object again through the service or "
            "repository before asserting on it.",
            "Follow the signatures exactly: use the declared return type of each call, and set up every record a "
            "scenario needs (for example the rate or the client its dates and currency require) before acting.",
            "Assert a returned value only as the design description or the method's docstring defines it ('Returns "
            "the path of the written file'); when neither says what a plain str, int or dict return is, assert the "
            "documented effect instead (the file written, the record stored), never a guessed value.",
            "For a Streamlit page, never let a bare MagicMock stand in for streamlit in every test: it accepts any "
            "argument, so a call the installed streamlit refuses still passes. Render at least one test per page "
            "with streamlit.testing.v1.AppTest, or check every faked streamlit call against the real function's "
            "signature (inspect.signature(st.<name>).bind(...)).",
            "Test the application in src/ only: never read or assert on deploy/ files (README, requirements.txt, "
            ".env.example, run.sh); P6 writes and checks the deployment package after the tests pass.",
            "At least one test builds the services exactly as the application's entry point does (for example "
            "App().build_services()) and uses them, so a wrongly wired app fails a test; hand-built objects with "
            "test data alone cannot show that.",
        ]
        job, schema = "derive tests from the requirements and the design.", TestProposal
    elif task == "diagnose":
        rules = [
            "Check the test first: an object read before a later change (a stale snapshot), a wrong return type, "
            "missing set-up data, or an expected value that no approved worked example gives means rewrite_test, "
            "not developer.",
            "Use developer when the requirement and the test agree but the code is wrong.",
            "Use rewrite_test when the test contradicts a clear requirement.",
            "Use requirements_analyst when the requirement is ambiguous or contradicts the approved design.",
            "Use environment for setup or infrastructure problems.",
            "State the diagnosis in one sentence and reference the requirement, class or test involved.",
        ]
        job, schema = "diagnose a failing test and route the fix to the right place.", FailureDiagnosis
    else:
        raise ValueError(f"unknown tester task '{task}'; expected 'generate' or 'diagnose'")
    return AgentSpec(
        name="tester",
        system_prompt=build_system_prompt("Tester", job, TESTER_TOOLS, rules, schema),
        tools=TESTER_TOOLS,
        result_schema=schema,
        max_tokens=ARTIFACT_MAX_TOKENS,
        reasoning_effort=QUALITY_EFFORT,
    )


def coordinator_spec() -> AgentSpec:
    rules = [
        "For a change request, call impact_query first; for a drift report, call drift_scan first.",
        "Classify the origin of the change: requirement, design, code or bug.",
        "Plan tasks in dependency order (requirements_analyst, designer, developer, tester) and "
        "include only agents whose artifacts are affected.",
        "For a bug, the first task is the tester writing a test that reproduces it.",
        "Name the risks, especially for issued financial records (for example, issued invoices keep "
        "their historical terms).",
        "Plan targeted changes: list in 'affected' only what the change touches (existing IDs, or fresh IDs for new "
        "requirements and classes); everything else stays exactly as it is.",
        "Fill solution (how), compatibility (effect on existing data and features), complexity, assumptions and "
        "exclusions (what is deliberately left out).",
        "Analysing never changes an artifact: the developer approves the plan, then every phase is reviewed on its own.",
    ]
    return AgentSpec(
        name="change_coordinator",
        system_prompt=build_system_prompt(
            "Change Coordinator", "turn change requests and drift reports into a safe, ordered change plan.",
            COORDINATOR_TOOLS, rules, ChangePlan),
        tools=COORDINATOR_TOOLS,
        result_schema=ChangePlan,
        max_tokens=ARTIFACT_MAX_TOKENS,
        reasoning_effort=QUALITY_EFFORT,
    )


AGENT_NAMES = ("requirements_analyst", "designer", "developer", "tester", "change_coordinator")
_FACTORIES = {
    "requirements_analyst": analyst_spec,
    "designer": designer_spec,
    "developer": developer_spec,
    "change_coordinator": coordinator_spec,
}


def agent_spec(name: str, task: str | None = None) -> AgentSpec:
    """Look up an agent by name; the tester also needs a task ('generate' or 'diagnose')."""
    if name == "tester":
        return tester_spec(task or "generate")
    if name not in _FACTORIES:
        raise KeyError(f"unknown agent '{name}'; expected one of {', '.join(AGENT_NAMES)}")
    return _FACTORIES[name]()
