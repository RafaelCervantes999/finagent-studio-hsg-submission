"""Intent router: sends a developer's chat message to the right agent (blueprint section 04).

One short, cheap LLM call classifies the message. If the model is unsure, fails,
or no gateway is configured, keyword rules decide; if nothing matches, the agent
of the current phase takes the message. The router is part of the orchestrator,
not a sixth agent.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from finagent.llm.gateway import GatewayError, LLMGateway
from finagent.llm.structured import StructuredOutputError
from finagent.llm.types import ChatMessage

RouterIntent = Literal[            # what the router model may answer (its prompt and schema stay unchanged)
    "answer_questions", "edit_requirements", "refine_design", "explain_design",
    "run_tests", "change_request", "other",
]
Intent = Literal[
    "answer_questions", "edit_requirements", "refine_design", "explain_design",
    "run_tests", "change_request", "deployment", "maintenance", "other",
]
PHASE_AGENTS = {"requirements": "requirements_analyst", "design": "designer", "code": "developer", "tests": "tester"}
INTENT_AGENTS = {
    "edit_requirements": "requirements_analyst",
    "refine_design": "designer",
    "explain_design": "designer",
    "run_tests": "tester",
    "change_request": "change_coordinator",
    "deployment": "developer",          # P6 is handled by the Developer with deterministic tools
    "maintenance": "change_coordinator",  # P7: requests, impact, drift and releases (maintenance.py)
}
ROUTER_MAX_TOKENS = 16_384   # a short decision, with room for the model's reasoning (it counts against this)
MIN_CONFIDENCE = 0.6

RUN_TESTS = re.compile(r"\b(re-?run|run)\b.*\btests?\b|\bpytest\b|\btest suite\b")
# "don't run", "do not re-run", "no need to run", "never execute", "stop running", "skip the tests"... A negation
# reaches the run verb across at most three plain words; punctuation ends it ("do not change it, run the tests").
NEGATED_RUN = re.compile(
    r"\b(?:don'?t|do\s+not|never|no\s+need\s+to|not|stop|avoid|without|hold\s+off(?:\s+on)?|refrain\s+from|"
    r"shouldn'?t|should\s+not|won'?t|will\s+not|mustn'?t|must\s+not|cancel)"
    r"(?:\s+[\w']+){0,3}?\s+(?:re-?run|run|re-?running|running|execute|executing|start|starting|launch)\b"
    r"|\bskip(?:ping)?\b.*\b(?:tests?|pytest|test suite)\b"
    r"|\bno\s+(?:test\s+)?runs?\b")
# P6 deployment questions and requests, decided without a model call. A message about requirements, design or
# code ("add a requirement that the app can be deployed") is not a deployment request.
DEPLOYMENT = re.compile(
    r"\b(?:deploy(?:ed|ing|ment)?|publish(?:ed|ing)?|hosted|hosting|streamlit cloud|share\.streamlit|"
    r"roll ?back|go live|release history|deployment history)\b|\bwhere is (?:my|the) (?:app|application)\b")
NOT_DEPLOYMENT = re.compile(r"\b(?:requirements?|req-\d{3}|acceptance|use case|class(?:es)?|diagram|uml|design|"
                            r"method|bug|fix|tests? (?:fail|failing))\b")
SENTENCE_BREAK = re.compile(r"[.;!?\n]+|\bbut\b|\bhowever\b")

# Checked in this order; the first match wins ("run_tests" also needs a sentence that is not negated)
KEYWORD_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("run_tests", RUN_TESTS),
    ("explain_design", re.compile(r"\bwhy\b|\bexplain\b")),
    ("refine_design", re.compile(r"\b(diagram|class|classes|uml|relation|sequence|design)\b")),
    ("edit_requirements", re.compile(r"\b(requirements?|req-\d{3}|acceptance)\b")),
    ("change_request", re.compile(r"\b(change|instead|no longer|from now on|bug|broken|wrong)\b")),
]

ROUTER_PROMPT = (
    "You route a developer's chat message in FinAgent Studio to the right agent. Intents:\n"
    "- answer_questions: the message answers questions an agent asked\n"
    "- edit_requirements: add, remove or reword requirements still in progress\n"
    "- refine_design: change classes, relations or diagrams of the design under review\n"
    "- explain_design: asks why a design choice was made\n"
    "- run_tests: asks to run or re-run the tests\n"
    "- change_request: changes something already approved, or reports a bug\n"
    "- other: anything else\n"
    "Return the intent, your confidence from 0 to 1, and a one-sentence reason."
)


class RouteDecision(BaseModel):
    """What the router model returns."""

    intent: RouterIntent
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1)


class Route(BaseModel):
    """Where a message goes, and why."""

    intent: Intent
    agent: str
    source: Literal["llm", "keywords", "fallback"]
    reason: str


def _sentences(message: str) -> list[str]:
    text = message.lower().replace("\u2019", "'")
    return [part for part in SENTENCE_BREAK.split(text) if part.strip()]


def asks_to_run_tests(message: str) -> bool:
    """A sentence asks to run the tests and is not negated ("run the tests", not "don't run the tests")."""
    return any(RUN_TESTS.search(s) and not NEGATED_RUN.search(s) for s in _sentences(message))


def declines_test_run(message: str) -> bool:
    """The message says not to run the tests (and no other sentence asks for a run)."""
    return not asks_to_run_tests(message) and any(NEGATED_RUN.search(s) for s in _sentences(message))


def is_deployment_message(message: str) -> bool:
    lowered = message.lower()
    return bool(DEPLOYMENT.search(lowered)) and not NOT_DEPLOYMENT.search(lowered)


def agent_for(intent: str, current_phase: str | None) -> str:
    if intent in INTENT_AGENTS:
        return INTENT_AGENTS[intent]
    return PHASE_AGENTS.get(current_phase or "", "requirements_analyst")


class IntentRouter:
    """Classifies chat messages with one cheap LLM call, with keyword fallback."""

    def __init__(self, gateway: LLMGateway | None = None, min_confidence: float = MIN_CONFIDENCE) -> None:
        self.gateway = gateway
        self.min_confidence = min_confidence

    def route(self, message: str, current_phase: str | None = None, awaiting_answers: bool = False) -> Route:
        if is_deployment_message(message) and not (awaiting_answers and current_phase != "deployment"):
            return Route(intent="deployment", agent=agent_for("deployment", current_phase), source="keywords",
                         reason="a deployment question or request (answered from the project's P6 records)")
        if self.gateway is not None:
            try:
                decision = self.gateway.complete_structured(
                    [
                        ChatMessage(role="system", content=ROUTER_PROMPT),
                        ChatMessage(role="user", content=(
                            f"Current phase: {current_phase or 'none'}\n"
                            f"An agent is waiting for answers: {'yes' if awaiting_answers else 'no'}\n"
                            f"Message: {message}"
                        )),
                    ],
                    RouteDecision,
                    agent="router",
                    max_tokens=ROUTER_MAX_TOKENS,
                ).value
                if decision.intent == "run_tests" and declines_test_run(message):
                    pass  # a negated request never becomes a run request; the keyword rules decide
                elif decision.confidence >= self.min_confidence and decision.intent != "other":
                    return Route(intent=decision.intent, agent=agent_for(decision.intent, current_phase),
                                 source="llm", reason=decision.reason)
            except (GatewayError, StructuredOutputError):
                pass  # fall back to keywords
        return self.keyword_route(message, current_phase, awaiting_answers)

    def keyword_route(self, message: str, current_phase: str | None = None, awaiting_answers: bool = False) -> Route:
        lowered = message.lower()
        matched = next((intent for intent, pattern in KEYWORD_RULES
                        if (asks_to_run_tests(message) if intent == "run_tests" else pattern.search(lowered))), None)
        if matched is None and is_deployment_message(message):
            return Route(intent="deployment", agent=agent_for("deployment", current_phase), source="keywords",
                         reason="a deployment question or request")
        if matched is None and declines_test_run(message):
            return Route(intent="other", agent=agent_for("other", current_phase), source="keywords",
                         reason="the message asks not to run the tests")
        if awaiting_answers and matched not in ("run_tests", "explain_design"):
            return Route(intent="answer_questions", agent=agent_for("answer_questions", current_phase),
                         source="keywords", reason="an agent is waiting for answers")
        if matched is not None:
            return Route(intent=matched, agent=agent_for(matched, current_phase),
                         source="keywords", reason=f"matched keywords for {matched}")
        return Route(intent="other", agent=agent_for("other", current_phase), source="fallback",
                     reason="no rule matched; the agent of the current phase takes the message")
    