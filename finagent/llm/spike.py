"""Model spike for WP1 Step 8: how well does the model follow the agent protocol?

run_case()        asks for one AgentAction in a realistic agent situation and records
                  JSON validity, schema compliance, decision correctness, tokens,
                  reasoning tokens, latency and billed cost.
run_spike()       runs many cases under a hard call and cost budget.
compute_metrics() turns outcomes into rates, percentiles and a max_tokens recommendation.
Everything goes through LLMGateway, so caching, retries and event logging apply.
"""
from __future__ import annotations

import math
from typing import Callable, Literal, Sequence

from pydantic import BaseModel, Field

from finagent.agents.protocol import AgentAction
from finagent.llm.gateway import GatewayError, LLMGateway
from finagent.llm.structured import StructuredOutputError, extract_json, parse_structured
from finagent.llm.types import ChatMessage, LLMResult, Usage

MAX_CALLS_PER_CASE = 2  # first attempt + at most one repair
ActionName = Literal["tool", "ask_user", "final"]


class SpikeCase(BaseModel):
    """One benchmark scenario and the decision a good agent should make."""

    id: str
    purpose: str
    system: str
    user: str
    expected_action: ActionName
    allowed_tools: list[str] = Field(default_factory=list)
    expected_tool: str | None = None
    required_result_keys: list[str] = Field(default_factory=list)
    expected_result_values: dict[str, str] = Field(default_factory=dict)


class SpikeBudget(BaseModel):
    """Hard limits for one spike run."""

    max_calls: int = Field(default=40, ge=1)
    max_cost_usd: float = Field(default=0.05, gt=0)


class CaseOutcome(BaseModel):
    """Measurements for one case in one run."""

    case_id: str
    run: int
    json_valid_first: bool = False
    schema_valid_first: bool = False
    schema_valid_final: bool = False
    action_correct: bool = False
    repaired: bool = False
    actual_action: str | None = None
    actual_tool: str | None = None
    attempts: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0
    max_call_completion_tokens: int = 0
    billed_cost_usd: float = 0.0
    latency_seconds: float = 0.0
    truncated: bool = False
    from_cache: bool = False
    error: str | None = None


class SpikeReport(BaseModel):
    """All outcomes of a spike run, and why it stopped early (if it did)."""

    outcomes: list[CaseOutcome] = Field(default_factory=list)
    planned_cases: int = 0
    stopped_early: str | None = None


class SpikeMetrics(BaseModel):
    """Aggregated results used for the WP1 decisions."""

    cases_run: int = 0
    calls_made: int = 0
    json_valid_first_rate: float = 0.0
    schema_valid_first_rate: float = 0.0
    schema_valid_final_rate: float = 0.0
    action_correct_rate: float = 0.0
    repair_rate: float = 0.0
    error_rate: float = 0.0
    truncation_rate: float = 0.0
    avg_total_tokens: float = 0.0
    avg_reasoning_tokens: float = 0.0
    max_call_completion_tokens: int = 0
    avg_latency_seconds: float | None = None
    p95_latency_seconds: float | None = None
    total_billed_cost_usd: float = 0.0
    avg_cost_per_case_usd: float = 0.0
    recommended_max_tokens: int = 1024


def build_messages(case: SpikeCase, run: int) -> list[ChatMessage]:
    """The run number makes each run a distinct request, so record/replay keeps them all."""
    return [
        ChatMessage(role="system", content=case.system),
        ChatMessage(role="user", content=f"{case.user}\n\n(benchmark run {run})"),
    ]


def decision_is_correct(case: SpikeCase, action: AgentAction | None) -> bool:
    """Did the model choose the action (and tool, and result values) a good agent would choose?"""
    if action is None or action.action != case.expected_action:
        return False
    if case.expected_action == "tool":
        if action.tool not in case.allowed_tools:
            return False
        if case.expected_tool is not None and action.tool != case.expected_tool:
            return False
    if case.expected_action == "final":
        result = action.result or {}
        if any(key not in result for key in case.required_result_keys):
            return False
        for key, expected in case.expected_result_values.items():
            if str(result.get(key, "")).strip().lower() != expected.strip().lower():
                return False
    return True


def first_reply_checks(attempts: Sequence[LLMResult]) -> tuple[bool, bool]:
    """(JSON valid?, AgentAction valid?) for the first reply, before any repair."""
    if not attempts:
        return False, False
    text = attempts[0].text
    try:
        extract_json(text)
    except StructuredOutputError:
        return False, False
    try:
        parse_structured(text, AgentAction)
    except StructuredOutputError:
        return True, False
    return True, True


def run_case(gateway: LLMGateway, case: SpikeCase, run: int = 1, max_tokens: int = 2048) -> CaseOutcome:
    """Run one case through the gateway and measure everything."""
    action: AgentAction | None = None
    attempts: tuple[LLMResult, ...] = ()
    error: str | None = None
    try:
        structured = gateway.complete_structured(
            build_messages(case, run), AgentAction, max_tokens=max_tokens, agent=f"spike:{case.id}"
        )
        action, attempts = structured.value, structured.attempts
    except StructuredOutputError as exc:
        attempts, error = exc.attempts, str(exc)
    except GatewayError as exc:
        error = str(exc)

    json_first, schema_first = first_reply_checks(attempts)
    usage = Usage.total(a.usage for a in attempts)
    from_cache = bool(attempts) and all(a.from_cache for a in attempts)

    return CaseOutcome(
        case_id=case.id,
        run=run,
        json_valid_first=json_first,
        schema_valid_first=schema_first,
        schema_valid_final=action is not None,
        action_correct=decision_is_correct(case, action),
        repaired=len(attempts) > 1 and action is not None,
        actual_action=action.action if action else None,
        actual_tool=action.tool if action else None,
        attempts=len(attempts),
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        reasoning_tokens=usage.reasoning_tokens,
        total_tokens=usage.total_tokens,
        max_call_completion_tokens=max((a.usage.completion_tokens for a in attempts), default=0),
        billed_cost_usd=0.0 if from_cache else (usage.cost_usd or 0.0),
        latency_seconds=sum(a.latency_seconds for a in attempts if not a.from_cache),
        truncated=any(a.truncated for a in attempts),
        from_cache=from_cache,
        error=error,
    )


def run_spike(
    gateway: LLMGateway,
    cases: Sequence[SpikeCase],
    runs: int,
    budget: SpikeBudget,
    max_tokens: int = 2048,
    on_outcome: Callable[[CaseOutcome], None] | None = None,
) -> SpikeReport:
    """Run every case `runs` times (run 1 of all cases first), stopping before any limit is crossed."""
    outcomes: list[CaseOutcome] = []
    calls_used = 0
    cost_used = 0.0
    stopped: str | None = None

    for run in range(1, runs + 1):
        for case in cases:
            if calls_used + MAX_CALLS_PER_CASE > budget.max_calls:
                stopped = f"call limit reached ({calls_used} of {budget.max_calls} calls used)"
                break
            if cost_used >= budget.max_cost_usd:
                stopped = f"cost limit reached (${cost_used:.6f} of ${budget.max_cost_usd:.2f})"
                break
            outcome = run_case(gateway, case, run=run, max_tokens=max_tokens)
            outcomes.append(outcome)
            calls_used += outcome.attempts
            cost_used += outcome.billed_cost_usd
            if on_outcome is not None:
                on_outcome(outcome)
        if stopped:
            break

    return SpikeReport(outcomes=outcomes, planned_cases=runs * len(cases), stopped_early=stopped)


def recommend_max_tokens(max_completion: int, floor: int = 1024, step: int = 256) -> int:
    """Twice the largest completion seen, rounded up to a multiple of 256, at least 1024."""
    needed = max(floor, 2 * max_completion)
    return int(math.ceil(needed / step) * step)


def _rate(flags: Sequence[bool]) -> float:
    return sum(flags) / len(flags) if flags else 0.0


def _p95(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(0.95 * len(ordered)) - 1, 0)]


def compute_metrics(outcomes: Sequence[CaseOutcome]) -> SpikeMetrics:
    """Rates, averages and percentiles over all outcomes."""
    count = len(outcomes)
    if count == 0:
        return SpikeMetrics()
    latencies = [o.latency_seconds for o in outcomes if o.attempts and not o.from_cache]
    max_completion = max(o.max_call_completion_tokens for o in outcomes)
    total_cost = sum(o.billed_cost_usd for o in outcomes)
    return SpikeMetrics(
        cases_run=count,
        calls_made=sum(o.attempts for o in outcomes),
        json_valid_first_rate=_rate([o.json_valid_first for o in outcomes]),
        schema_valid_first_rate=_rate([o.schema_valid_first for o in outcomes]),
        schema_valid_final_rate=_rate([o.schema_valid_final for o in outcomes]),
        action_correct_rate=_rate([o.action_correct for o in outcomes]),
        repair_rate=_rate([o.repaired for o in outcomes]),
        error_rate=_rate([o.error is not None for o in outcomes]),
        truncation_rate=_rate([o.truncated for o in outcomes]),
        avg_total_tokens=sum(o.total_tokens for o in outcomes) / count,
        avg_reasoning_tokens=sum(o.reasoning_tokens for o in outcomes) / count,
        max_call_completion_tokens=max_completion,
        avg_latency_seconds=(sum(latencies) / len(latencies)) if latencies else None,
        p95_latency_seconds=_p95(latencies),
        total_billed_cost_usd=total_cost,
        avg_cost_per_case_usd=total_cost / count,
        recommended_max_tokens=recommend_max_tokens(max_completion),
    )
