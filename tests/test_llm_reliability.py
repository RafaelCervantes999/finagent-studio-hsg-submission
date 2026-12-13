"""Reliability of long and failing AI generations: streaming, interrupted and empty replies, Retry-After, fewer
output tokens when the provider rejects a request for its size, and state preservation when a phase run fails.

Fake clients only; no network calls, no real waiting."""
from types import SimpleNamespace

import httpx2
import pytest
from pydantic import BaseModel

from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMCallError, LLMGateway
from finagent.llm.retry import adapted_max_tokens, describe_error
from finagent.llm.types import ChatMessage
from finagent.ui.session import _phase_message
from tests.test_orchestrator import S, approve_requirements, final, requirements_result, setup  # noqa: F401

MODEL = "deepseek/deepseek-v4-pro-0813"
HELLO = [ChatMessage(role="user", content="Write the requirements.")]


class APIError(Exception):
    """Stands in for an OpenRouter HTTP error: status, provider message, headers."""

    def __init__(self, status_code, message="", headers=None):
        super().__init__(f"Error code: {status_code} - {message}")
        self.status_code = status_code
        self.body = {"message": message}
        self.response = SimpleNamespace(headers=headers or {})


def chunk(content=None, finish=None, usage=None, error=None):
    return SimpleNamespace(model=MODEL, usage=usage, error=error,
                           choices=[SimpleNamespace(delta=SimpleNamespace(content=content), finish_reason=finish)])


class Stream:
    """A streamed reply: chunks, optionally an exception part-way."""

    def __init__(self, chunks, fail_with=None):
        self.chunks, self.fail_with, self.closed = chunks, fail_with, False

    def __iter__(self):
        yield from self.chunks
        if self.fail_with is not None:
            raise self.fail_with

    def close(self):
        self.closed = True


class Client:
    """Each outcome is a Stream, a complete reply text, or an exception to raise."""

    def __init__(self, outcomes):
        self.outcomes, self.calls = list(outcomes), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        if isinstance(outcome, Stream):
            return outcome
        text, finish = outcome if isinstance(outcome, tuple) else (outcome, "stop")
        choice = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)
        return SimpleNamespace(choices=[choice], model=MODEL, usage=None)


def gateway(outcomes, **config):
    client, sleeps = Client(outcomes), []
    values = {"api_key": "test-key-123-not-real", "model": MODEL, "max_retries": 3, **config}
    return LLMGateway(config=LLMConfig(**values), client=client, sleep=sleeps.append), client, sleeps


class Answer(BaseModel):
    requirements: list[str]


# ---------- streaming ----------

def test_a_streamed_reply_is_joined_with_its_usage_and_finish_reason():
    usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    stream = Stream([chunk("Hel"), chunk("lo"), chunk(finish="stop"), chunk(usage=usage)])
    gw, client, _ = gateway([stream])
    result = gw.complete(HELLO)
    assert (result.text, result.finish_reason, result.usage.total_tokens) == ("Hello", "stop", 15)
    assert client.calls[0]["stream"] is True and stream.closed


def test_a_stream_interrupted_by_the_provider_or_the_network_is_retried():
    broken = Stream([chunk('{"requirements": ['), chunk(error={"code": 502, "message": "upstream overloaded"})])
    dropped = Stream([chunk('{"requirements": [')], fail_with=httpx2.RemoteProtocolError("peer closed connection"))
    whole = Stream([chunk('{"requirements": ["REQ-001"]}', finish="stop")])
    gw, client, sleeps = gateway([broken, dropped, whole])
    assert gw.complete_structured(HELLO, Answer).value.requirements == ["REQ-001"]
    assert len(client.calls) == 3 and sleeps == [2.0, 4.0]


def test_a_streamed_reply_cut_off_at_the_limit_is_continued_not_accepted():
    cut = Stream([chunk('{"requirements": ["REQ-001", "REQ-0'), chunk(finish="length")])
    rest = Stream([chunk('02"]}'), chunk(finish="stop")])
    gw, client, _ = gateway([cut, rest])
    assert gw.complete_structured(HELLO, Answer, max_tokens=4096).value.requirements == ["REQ-001", "REQ-002"]
    assert [c["max_tokens"] for c in client.calls] == [4096, 8192]


# ---------- empty replies, errors, Retry-After ----------

def test_an_empty_reply_is_retried_then_the_fallback_model_then_a_clear_error():
    gw, client, sleeps = gateway(["", ("", "error"), ""] + [""] * 4, max_retries=2,
                                 fallback_model="deepseek/deepseek-v4.1-flash-1017")
    with pytest.raises(LLMCallError, match="empty reply .* gave up after 3 attempts") as raised:
        gw.complete(HELLO)
    assert [c["model"] for c in client.calls] == [MODEL] * 3 + ["deepseek/deepseek-v4.1-flash-1017"] * 3
    assert raised.value.retryable and sleeps == [2.0, 4.0, 2.0, 4.0]


def test_an_empty_reply_followed_by_a_good_one_succeeds():
    gw, client, _ = gateway(["", '{"requirements": []}'])
    assert gw.complete_structured(HELLO, Answer).value.requirements == []


def test_the_providers_retry_after_is_honoured():
    gw, _, sleeps = gateway([APIError(429, "rate limited", {"retry-after": "7"}), "ok"])
    assert gw.complete(HELLO).text == "ok" and sleeps == [7.0]


# ---------- requests rejected for their size get fewer output tokens ----------

def test_a_credit_limit_on_max_tokens_is_adapted_without_counting_as_a_retry():
    rejected = APIError(402, "This request requires more credits, or fewer max_tokens. You requested up to "
                             "384000 tokens, but can only afford 51234.")
    gw, client, sleeps = gateway([rejected, "ok"])
    assert gw.complete(HELLO, max_tokens=384_000).text == "ok"
    assert [c["max_tokens"] for c in client.calls] == [384_000, 51_234] and sleeps == []


def test_a_context_window_overflow_fits_the_output_into_the_window():
    overflow = APIError(400, "This endpoint's maximum context length is 163840 tokens. However, you requested "
                             "about 431000 tokens (47000 of text input, 384000 in the output). Please reduce the "
                             "length of either one.")
    gw, client, _ = gateway([overflow, "ok"])
    assert gw.complete(HELLO, max_tokens=384_000).text == "ok"
    assert client.calls[1]["max_tokens"] == 163_840 - 47_000 - 1024


def test_a_max_tokens_limit_of_the_model_is_adapted():
    gw, client, _ = gateway([APIError(400, "max_tokens must be less than or equal to 65536"), "ok"])
    assert gw.complete(HELLO, max_tokens=131_072).text == "ok"
    assert client.calls[1]["max_tokens"] == 65_536


def test_an_input_too_large_for_the_window_is_a_clear_error_not_a_crash():
    overflow = APIError(400, "This endpoint's maximum context length is 163840 tokens. However, you requested "
                             "about 170000 tokens (165000 of text input, 5000 in the output).")
    gw, client, _ = gateway([overflow])
    with pytest.raises(LLMCallError, match="larger than the model's context window .* Shorten the instruction"):
        gw.complete(HELLO, max_tokens=5000)
    assert len(client.calls) == 1                         # no useful smaller request exists: not retried


def test_adaptation_and_messages():
    assert adapted_max_tokens(APIError(402, "can only afford 1000"), 50_000) is None      # too small to be useful
    assert adapted_max_tokens(APIError(500, "can only afford 9000"), 50_000) is None      # not a size problem
    assert "budget for this API key is used up" in describe_error(APIError(402, "Insufficient credits"))
    assert "Add credits on OpenRouter" in describe_error(APIError(402, "Payment required"))
    assert "timed out" in describe_error(httpx2.ReadTimeout("no data"))


# ---------- a failed run never loses what existed ----------

def test_a_failed_rerun_of_an_approved_phase_keeps_the_approved_version(setup):
    orchestrator, workspace, client = setup
    approve_requirements(orchestrator, client)
    approved = workspace.requirements_path.read_text()
    client.add("not json", "still not json")
    outcome = orchestrator.run_phase("requirements", "Add a monthly budget")
    assert outcome.status == "failed" and outcome.kept == "requirements v1 is APPROVED again, unchanged"
    record = workspace.load_manifest().artifacts["requirements"]
    assert (record.state, record.version, record.approved_version) == (S.APPROVED, 1, 1)
    assert workspace.requirements_path.read_text() == approved and workspace.staged_files() == []
    assert orchestrator.activity_log.read()[-1].action == "run_failed_restored"
    message = _phase_message(orchestrator, outcome).text
    assert "Nothing was lost: requirements v1 is APPROVED again, unchanged" in message


def test_a_failed_rerun_keeps_the_pending_proposal_in_review(setup):
    orchestrator, workspace, client = setup
    client.add(final(requirements_result()))
    orchestrator.run_phase("requirements", "Idea: expense tracker in CHF")
    proposal = {p: (workspace.staging_dir / p).read_text() for p in workspace.staged_files()}
    client.add("not json", "still not json")
    outcome = orchestrator.run_phase("requirements", "Also budgets")
    assert outcome.kept == "the proposal of requirements v1 is in review again, unchanged"
    assert workspace.load_manifest().state_of("requirements") == S.IN_REVIEW
    assert {p: (workspace.staging_dir / p).read_text() for p in workspace.staged_files()} == proposal
    assert orchestrator.approve("requirements").version == 1              # the kept proposal is still approvable


def test_a_missing_api_key_fails_the_run_cleanly_and_keeps_the_approved_version(setup):
    orchestrator, workspace, client = setup
    approve_requirements(orchestrator, client)
    orchestrator.runner.gateway = LLMGateway(config=LLMConfig(api_key=None), cache_dir=workspace.cache_dir)
    outcome = orchestrator.run_phase("requirements", "Add a monthly budget")
    assert outcome.status == "failed" and "OPENROUTER_API_KEY is missing" in outcome.error
    assert workspace.load_manifest().state_of("requirements") == S.APPROVED


def test_a_first_draft_that_fails_is_still_recorded_failed(setup):
    orchestrator, workspace, client = setup
    client.add("not json", "still not json")
    outcome = orchestrator.run_phase("requirements", "Idea")
    assert outcome.kept is None and workspace.load_manifest().state_of("requirements") == S.FAILED
    assert "Your approved artifacts are unchanged" in _phase_message(orchestrator, outcome).text


# ---------- live finding: the primary model answered HTTP 404 for this account ----------

NO_ENDPOINTS = "No endpoints found matching your data policy"


def test_a_primary_model_unavailable_for_the_account_falls_back_to_the_fallback_model():
    gw, client, sleeps = gateway([APIError(404, NO_ENDPOINTS), "ok"],
                                 fallback_model="deepseek/deepseek-v4.1-flash-1017")
    result = gw.complete(HELLO)
    assert (result.text, result.requested_model) == ("ok", "deepseek/deepseek-v4.1-flash-1017")
    assert [c["model"] for c in client.calls] == [MODEL, "deepseek/deepseek-v4.1-flash-1017"] and sleeps == []


def test_when_no_model_is_available_the_message_says_why_and_what_to_check():
    gw, client, _ = gateway([APIError(404, NO_ENDPOINTS)] * 2, fallback_model="deepseek/deepseek-v4.1-flash-1017")
    with pytest.raises(LLMCallError) as raised:
        gw.complete(HELLO)
    message = str(raised.value)
    assert f"HTTP 404): {NO_ENDPOINTS}" in message and "privacy settings of your OpenRouter account" in message
    assert raised.value.status == 404 and len(client.calls) == 2


def test_other_permanent_errors_still_do_not_fall_back():
    gw, client, _ = gateway([APIError(401, "bad key")], fallback_model="deepseek/deepseek-v4.1-flash-1017")
    with pytest.raises(LLMCallError, match="OPENROUTER_API_KEY"):
        gw.complete(HELLO)
    assert len(client.calls) == 1


# ---------- live findings on the university key: budget and guardrail rejections are explained ----------

def test_a_used_up_budget_is_not_retried_and_says_when_it_resets():
    budget = APIError(403, "Workspace daily budget of $10.00 exceeded. Contact your org admin. $10.03 of $10.00 "
                           "used; resets 2026-12-06T00:00:00.000Z.")
    gw, client, sleeps = gateway([budget])
    with pytest.raises(LLMCallError, match=r"budget for this API key is used up \(HTTP 403\).*resets 2026-12-06") \
            as raised:
        gw.complete(HELLO)
    assert len(client.calls) == 1 and sleeps == [] and not raised.value.retryable


def test_a_model_blocked_by_the_keys_guardrail_is_named_as_such():
    blocked = APIError(404, "0 endpoints out of 19 requested are available matching your guardrail restrictions "
                            "and data policy. Model blocked by guardrail: 19 endpoints excluded")
    assert "not allowed for this API key" in describe_error(blocked)
