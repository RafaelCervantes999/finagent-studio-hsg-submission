"""Agent runner: the bounded tool loop every FinAgent agent uses (blueprint section 05).

Each step the model returns one AgentAction:
  tool      -> runs the tool if this agent may use it; the output returns as an observation
  ask_user  -> the run pauses with questions for the developer
  final     -> the result is validated against the agent's result schema
At most max_steps steps (blueprint: 8). A second invalid reply, a provider error
or the step limit ends the run as failed. Every step is written to the activity log.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from finagent.agents.protocol import AgentAction
from finagent.llm.config import ConfigError
from finagent.llm.gateway import GatewayError, LLMGateway
from finagent.llm.structured import StructuredOutputError, describe_validation_error
from finagent.llm.types import ChatMessage, ReasoningEffort, Usage
from finagent.orchestrator.activity import ActivityLog
from finagent.tools.registry import ToolRegistry, ToolResult

DEFAULT_MAX_STEPS = 8  # blueprint


@dataclass(frozen=True)
class AgentSpec:
    """Who the agent is, which tools it may use, and what its final result must look like."""

    name: str
    system_prompt: str
    tools: tuple[str, ...] = ()
    result_schema: type[BaseModel] | None = None
    max_steps: int = DEFAULT_MAX_STEPS
    max_tokens: int | None = None             # None: the configured default (LLMConfig.max_tokens)
    reasoning_effort: ReasoningEffort | None = None   # None: the provider's default


BUDGET_WARNING_STEPS = 3   # from this many replies left, every observation says how many remain


def step_budget_note(index: int, max_steps: int) -> str:
    """The reminder appended to an observation near the step limit. The model cannot see the limit, and in
    Trial #2 the Analyst spent all 8 steps checking calculations one call at a time and never finished."""
    left = max_steps - index
    if left == 1:
        return ("\n[Step limit: your next reply is the last one allowed. Reply with action 'final' (or 'ask_user'); "
                "a tool call now ends the run without a result.]")
    if 1 < left <= BUDGET_WARNING_STEPS:
        return (f"\n[Step limit: {left} replies left, including your final one. Use the observations you already "
                "have and finish soon.]")
    return ""


class AgentStep(BaseModel):
    """One iteration of the loop."""

    index: int
    action: AgentAction
    tool_ok: bool | None = None
    observation: str | None = None


class RunResult(BaseModel):
    """Outcome of one agent run."""

    run_id: str
    agent: str
    status: Literal["final", "ask_user", "failed"]
    result: dict[str, Any] | None = None
    summary: str | None = None
    questions: list[str] = Field(default_factory=list)
    steps: list[AgentStep] = Field(default_factory=list)
    error: str | None = None
    usage: Usage = Field(default_factory=Usage)


class AgentRunner:
    """Runs AgentSpecs through the gateway, the tool registry and the activity log."""

    def __init__(self, gateway: LLMGateway, registry: ToolRegistry, activity_log: ActivityLog | None = None) -> None:
        self.gateway = gateway
        self.registry = registry
        self.activity_log = activity_log

    def run(self, spec: AgentSpec, task: str, context: str | None = None) -> RunResult:
        run_id = uuid.uuid4().hex[:12]
        user_text = task if not context else f"{task}\n\nContext:\n{context}"
        messages = [
            ChatMessage(role="system", content=spec.system_prompt),
            ChatMessage(role="user", content=user_text),
        ]
        steps: list[AgentStep] = []
        usages: list[Usage] = []

        for index in range(1, spec.max_steps + 1):
            try:
                structured = self.gateway.complete_structured(
                    messages, AgentAction, agent=spec.name, max_tokens=spec.max_tokens,
                    reasoning_effort=spec.reasoning_effort,
                )
            except StructuredOutputError as exc:
                usages += [attempt.usage for attempt in exc.attempts]
                return self._finish(run_id, spec, "failed", steps, usages, error=f"step {index}: {exc}")
            except (GatewayError, ConfigError) as exc:      # the provider or the configuration: nothing is lost
                return self._finish(run_id, spec, "failed", steps, usages, error=f"step {index}: {exc}")

            usages.append(structured.usage)
            action = structured.value
            messages.append(ChatMessage(role="assistant", content=action.model_dump_json(exclude_none=True)))

            if action.action == "tool":
                outcome = self._run_tool(spec, action)
                observation = outcome.observation()
                steps.append(self._log_step(run_id, spec, index, action, outcome.ok, observation))
                messages.append(ChatMessage(role="user", content=f"Observation from {action.tool}: {observation}"
                                                                 f"{step_budget_note(index, spec.max_steps)}"))
                continue

            if action.action == "ask_user":
                steps.append(self._log_step(run_id, spec, index, action))
                return self._finish(run_id, spec, "ask_user", steps, usages, questions=action.questions)

            validated, problem = self._check_result(spec, action.result)
            if problem is not None:
                observation = f"Your final result is not valid: {problem}. Fix it and reply again."
                steps.append(self._log_step(run_id, spec, index, action, False, observation))
                messages.append(ChatMessage(role="user",
                                            content=observation + step_budget_note(index, spec.max_steps)))
                continue
            steps.append(self._log_step(run_id, spec, index, action, True))
            return self._finish(run_id, spec, "final", steps, usages, result=validated, summary=action.summary)

        return self._finish(run_id, spec, "failed", steps, usages,
                            error=f"no final answer after {spec.max_steps} steps")

    # ---------- helpers ----------

    def _run_tool(self, spec: AgentSpec, action: AgentAction) -> ToolResult:
        if action.tool not in spec.tools:
            available = ", ".join(spec.tools) or "none"
            return ToolResult(tool=action.tool or "", ok=False,
                              error=f"tool '{action.tool}' is not available to {spec.name}; available: {available}")
        return self.registry.run(action.tool, action.args, agent=spec.name)

    @staticmethod
    def _check_result(spec: AgentSpec, result: dict[str, Any] | None) -> tuple[dict[str, Any] | None, str | None]:
        if spec.result_schema is None:
            return result, None
        try:
            return spec.result_schema.model_validate(result).model_dump(mode="json"), None
        except ValidationError as exc:
            return None, describe_validation_error(exc)

    def _log_step(self, run_id: str, spec: AgentSpec, index: int, action: AgentAction,
                  ok: bool | None = None, observation: str | None = None) -> AgentStep:
        if self.activity_log is not None:
            self.activity_log.record(
                event="agent_step", run_id=run_id, agent=spec.name, step=index,
                action=action.action, tool=action.tool, why=action.why, ok=ok, observation=observation,
            )
        return AgentStep(index=index, action=action, tool_ok=ok, observation=observation)

    def _finish(self, run_id: str, spec: AgentSpec, status: str, steps: list[AgentStep], usages: list[Usage],
                **fields: Any) -> RunResult:
        usage = Usage.total(usages)
        if self.activity_log is not None:
            self.activity_log.record(
                event="agent_run", run_id=run_id, agent=spec.name, status=status,
                step=len(steps), error=fields.get("error"), total_tokens=usage.total_tokens,
            )
        return RunResult(run_id=run_id, agent=spec.name, status=status, steps=steps, usage=usage, **fields)
    