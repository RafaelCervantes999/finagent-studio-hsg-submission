"""Tests for the intent router. Fake model; no network calls."""
import json
from types import SimpleNamespace

from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.router import ROUTER_MAX_TOKENS, IntentRouter


class ScriptedClient:
    def __init__(self, replies):
        self.replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(message=SimpleNamespace(content=self.replies.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="m", usage=None)


def gateway_with(tmp_path, replies):
    client = ScriptedClient(replies)
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=tmp_path / "cache")
    return gateway, client


def test_a_confident_llm_decision_is_used(tmp_path):
    gateway, client = gateway_with(tmp_path, [
        {"intent": "change_request", "confidence": 0.9, "reason": "changes approved credit terms"}])
    route = IntentRouter(gateway).route("Alpine Medical should get Net 60 for new invoices", current_phase="code")
    assert (route.intent, route.agent, route.source) == ("change_request", "change_coordinator", "llm")
    assert len(client.calls) == 1 and client.calls[0]["max_tokens"] == ROUTER_MAX_TOKENS == 16_384
    user_message = [m for m in client.calls[0]["messages"] if m["role"] == "user"][0]["content"]
    assert "Current phase: code" in user_message


def test_an_unsure_llm_falls_back_to_keywords(tmp_path):
    gateway, _ = gateway_with(tmp_path, [{"intent": "refine_design", "confidence": 0.3, "reason": "maybe"}])
    route = IntentRouter(gateway).route("Please re-run the tests")
    assert (route.intent, route.agent, route.source) == ("run_tests", "tester", "keywords")


def test_a_failing_llm_falls_back_to_keywords(tmp_path):
    gateway, _ = gateway_with(tmp_path, ["not json", "still not json"])
    route = IntentRouter(gateway).route("Why is Expense a separate class?")
    assert (route.intent, route.source) == ("explain_design", "keywords")


def test_keyword_rules():
    router = IntentRouter()  # no gateway: keywords only
    cases = {
        "please re-run the tests": ("run_tests", "tester"),
        "why did you choose a service class?": ("explain_design", "designer"),
        "rename the Expense class to Purchase": ("refine_design", "designer"),
        "add a requirement for CSV export": ("edit_requirements", "requirements_analyst"),
        "From now on expenses can be in EUR too": ("change_request", "change_coordinator"),
    }
    for message, (intent, agent) in cases.items():
        route = router.route(message)
        assert (route.intent, route.agent) == (intent, agent), message


def test_waiting_for_answers_goes_to_the_current_phase_agent():
    router = IntentRouter()
    route = router.route("CHF only", current_phase="requirements", awaiting_answers=True)
    assert (route.intent, route.agent) == ("answer_questions", "requirements_analyst")
    assert router.route("why?", current_phase="requirements", awaiting_answers=True).intent == "explain_design"


def test_unmatched_messages_go_to_the_current_phase_agent():
    router = IntentRouter()
    route = router.route("hello there", current_phase="design")
    assert (route.intent, route.agent, route.source) == ("other", "designer", "fallback")
    assert router.route("hello there").agent == "requirements_analyst"
    

# ---------- negative instructions never become a run request ----------

NEGATIVE = ["don't run the tests yet", "Don’t run the tests", "dont run the tests", "Do not re-run the tests",
            "no need to run the tests", "never run pytest", "stop running the tests", "skip the tests for now",
            "please hold off on running the test suite"]


def test_negated_run_requests_are_not_run_tests():
    router = IntentRouter()
    for message in NEGATIVE:
        route = router.route(message, current_phase="tests")
        assert route.intent != "run_tests", message
        assert (route.intent, route.reason) == ("other", "the message asks not to run the tests"), message


def test_a_negation_reaches_only_its_own_sentence_or_clause():
    router = IntentRouter()
    for message in ["do not change anything, run the tests", "Don't approve yet. Run the tests.",
                    "I'm not sure, run the tests", "run the tests, don't skip any"]:
        assert router.route(message).intent == "run_tests", message
    route = router.route("Don't run the tests, but explain why REQ-002 fails")
    assert route.intent == "explain_design"


def test_an_llm_run_tests_decision_on_a_negated_message_is_overruled(tmp_path):
    gateway, client = gateway_with(tmp_path, [{"intent": "run_tests", "confidence": 0.95, "reason": "mentions tests"}])
    route = IntentRouter(gateway).route("don't run the tests yet", current_phase="tests")
    assert (route.intent, route.source) == ("other", "keywords") and len(client.calls) == 1
