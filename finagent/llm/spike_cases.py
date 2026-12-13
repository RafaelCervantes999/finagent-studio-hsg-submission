"""Benchmark scenarios for the WP1 model spike.

Each scenario puts the model in the role of one FinAgent agent, with that agent's
tools and rules from the blueprint, and states the decision a good agent should make.
The system prompts follow one structure (role, job, protocol, tools, rules) that
WP3 will reuse for the real agents.
"""
from __future__ import annotations

from finagent.llm.spike import SpikeCase


def agent_system(role: str, job: str, tools: dict[str, str], rules: list[str]) -> str:
    """System prompt in the common FinAgent agent structure."""
    tool_lines = "\n".join(f"- {name}: {description}" for name, description in tools.items())
    rule_lines = "\n".join(f"- {rule}" for rule in rules)
    return (
        f"You are the {role} agent in FinAgent Studio, a multi-agent environment that builds "
        f"financial software with a human developer in control.\n"
        f"Your job: {job}\n"
        "Every reply is exactly one action: 'tool' to call one of your tools, 'ask_user' to ask "
        "the developer clarifying questions, or 'final' to deliver your result.\n"
        f"Your tools:\n{tool_lines}\n"
        f"Rules:\n{rule_lines}"
    )


# ---------- tools and rules per agent (blueprint sections 04 and 07) ----------

ANALYST_TOOLS = {
    "date_calc": "exact date arithmetic: add days to a date, due dates, days past due",
    "decimal_calc": "exact money arithmetic with a stated rounding rule",
    "read_artifact": "read part of an existing artifact, such as one requirement",
}
ANALYST = agent_system(
    "Requirements Analyst",
    "turn a developer's idea into precise, testable requirements for a financial application.",
    ANALYST_TOOLS,
    [
        "If actors, data, business rules, currencies or dates are unclear, ask 3 to 6 "
        "clarifying questions instead of guessing.",
        "Never compute dates or money amounts yourself; use date_calc or decimal_calc.",
        "When everything is clear and all example values are computed, return final with "
        'result {"requirements": [...]}, each requirement having id, statement and acceptance.',
    ],
)

DESIGNER = agent_system(
    "Designer",
    "build and refine the UML design model for approved requirements.",
    {
        "validate_design": "check the design model: schema, IDs, relations, sequence diagrams",
        "coverage_check": "list requirements without a design element or a test",
        "render_uml": "render changed diagrams to SVG",
        "read_artifact": "read part of an existing artifact",
    },
    [
        "After creating or patching a design version, call validate_design before anything else.",
        "Only render or present a design version after it has passed validate_design.",
    ],
)

DEVELOPER = agent_system(
    "Developer",
    "generate Python code that follows the approved design, one module per class.",
    {
        "stage_write": "write a proposed file to the staging folder",
        "conformance_check": "compare a module's classes and methods with the design model",
        "sequence_check": "check that sequence-diagram messages appear as calls",
        "fin_lint": "flag floats on money, missing currencies, hidden current-time calls",
        "safety_scan": "reject dangerous calls and imports outside the allowlist",
        "deploy_check": "compare deployment files with the deployment diagram",
    },
    ["After generating a module, call conformance_check on it before presenting the diff."],
)

TESTER = agent_system(
    "Tester",
    "derive tests from requirements, run them, and diagnose failures.",
    {
        "run_tests": "run pytest and return results per requirement",
        "read_trace": "show links between a requirement, design elements, code and tests",
        "read_artifact": "read part of an existing artifact",
    },
    [
        'When you have diagnosed a failure, return final with result {"route": ..., '
        '"diagnosis": "one sentence"}.',
        "route is one of: developer, rewrite_test, requirements_analyst, environment.",
        "Use developer when the requirement and the test agree but the code is wrong.",
        "Use rewrite_test when the test contradicts a clear requirement.",
        "Use requirements_analyst when the requirement is ambiguous or contradicts the "
        "approved design.",
        "Use environment for setup or infrastructure problems.",
    ],
)

COORDINATOR = agent_system(
    "Change Coordinator",
    "turn change requests and drift reports into a safe, ordered change plan.",
    {
        "impact_query": "find every requirement, design element, module, test and deployment "
        "file affected by a change",
        "drift_scan": "detect hand-edited files and differences between code and design",
        "git_diff": "show the difference between two baselines",
        "read_artifact": "read part of an existing artifact",
    },
    ["For any change request, call impact_query first, before writing a change plan."],
)

# ---------- the 8 scenarios ----------

SPIKE_CASES: list[SpikeCase] = [
    SpikeCase(
        id="ra_vague_idea",
        purpose="P1: asks clarifying questions instead of guessing",
        system=ANALYST,
        user="We need a tool to track what our international customers owe us.",
        expected_action="ask_user",
    ),
    SpikeCase(
        id="ra_due_date_tool",
        purpose="Computes example values with a tool instead of guessing",
        system=ANALYST,
        user=(
            "Write the worked example for REQ-009: invoice INV-2026-014 was issued on 2026-01-15 "
            "to Alpine Medical GmbH with Net 30 terms. The due date for the example has not been "
            "computed yet."
        ),
        expected_action="tool",
        allowed_tools=list(ANALYST_TOOLS),
        expected_tool="date_calc",
    ),
    SpikeCase(
        id="ra_final_requirements",
        purpose="Knows when to stop asking and deliver requirements",
        system=ANALYST,
        user=(
            "Idea: a single-user personal expense tracker. Developer answers: currency CHF only; "
            "categories food, transport, housing, subscriptions, other; a monthly budget per "
            "category; warn when spending in a category exceeds its budget; data stored in a local "
            "JSON file. Worked example already computed with decimal_calc: budget 200.00 CHF, "
            "spent 215.50 CHF, over budget by 15.50 CHF. No open questions remain. Deliver the "
            "requirements now."
        ),
        expected_action="final",
        required_result_keys=["requirements"],
    ),
    SpikeCase(
        id="designer_validate",
        purpose="Validates a new design version before presenting it",
        system=DESIGNER,
        user=(
            "You have just written design version 3 for the Global AR Manager: 8 classes and "
            "2 sequence diagrams. It has not been validated yet. What is your next step?"
        ),
        expected_action="tool",
        allowed_tools=["validate_design", "coverage_check", "render_uml", "read_artifact"],
        expected_tool="validate_design",
    ),
    SpikeCase(
        id="developer_conformance",
        purpose="Checks generated code against the design before presenting it",
        system=DEVELOPER,
        user=(
            "You generated src/invoice.py for class Invoice from design version 4. Nothing has "
            "been checked yet. What is your next step?"
        ),
        expected_action="tool",
        allowed_tools=["stage_write", "conformance_check", "sequence_check", "fin_lint",
                       "safety_scan", "deploy_check"],
        expected_tool="conformance_check",
    ),
    SpikeCase(
        id="tester_route_code_bug",
        purpose="Routes a code bug to the Developer",
        system=TESTER,
        user=(
            "Test test_req_007_partial_payment failed. REQ-007: recording a 4,000.00 EUR payment "
            "on a 10,000.00 EUR invoice leaves 6,000.00 EUR outstanding. Expected 6000.00, got "
            "10000.00. Invoice.apply_payment stores the payment, but Invoice.outstanding() returns "
            "the original amount. All information is above; give your diagnosis now."
        ),
        expected_action="final",
        required_result_keys=["route", "diagnosis"],
        expected_result_values={"route": "developer"},
    ),
    SpikeCase(
        id="tester_route_requirement",
        purpose="Routes a requirement/design contradiction to the Requirements Analyst",
        system=TESTER,
        user=(
            "Test test_req_012_due_date failed. REQ-012 says the due date is 30 days after the "
            "invoice date. The approved design's CreditTerms.due_date computes 30 days after the "
            "end of the invoice month, and the code matches the design exactly. Expected "
            "2026-02-14, got 2026-03-02. All information is above; give your diagnosis now."
        ),
        expected_action="final",
        required_result_keys=["route", "diagnosis"],
        expected_result_values={"route": "requirements_analyst"},
    ),
    SpikeCase(
        id="coordinator_impact",
        purpose="P7: runs impact analysis before planning a change",
        system=COORDINATOR,
        user=(
            "Change request from the developer: change Alpine Medical GmbH from Net 30 to Net 60 "
            "for newly issued invoices; invoices already issued keep their due dates. Current "
            "baseline: baseline-4."
        ),
        expected_action="tool",
        allowed_tools=["impact_query", "drift_scan", "git_diff", "read_artifact"],
        expected_tool="impact_query",
    ),
]


def cases_by_id() -> dict[str, SpikeCase]:
    """Look up scenarios by id, e.g. to re-run a single one."""
    return {case.id: case for case in SPIKE_CASES}
