"""Tests for the interface actions with a fake model. Real workspace and git; no network."""
import json
import shutil
from types import SimpleNamespace

import pytest

from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import MAX_LOGGED_TEXT, ActivityLog
from finagent.ui import session
from finagent.ui.session import (
    answer_action,
    approve_action,
    chat_action,
    reject_action,
    run_phase_action,
)
from finagent.ui.state import chat_history, last_instruction, last_reject_comment, pending_questions

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def requirements_result():
    return {"project": "Personal Expense Tracker", "requirements": [{
        "id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
        "acceptance": [{"given": "no expenses", "when": "15.49 CHF is added", "then": "one expense is listed"}]}]}


DESIGN_RESULT = {
    "model": {"project": "Personal Expense Tracker",
              "classes": [{"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"]}]},
    "behavior_files": [],
    "rationale": "One class records expenses.",
}


def final(result):
    return {"action": "final", "result": result, "summary": "done"}


class ScriptedClient:
    def __init__(self):
        self.replies = []
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def add(self, *replies):
        self.replies += [r if isinstance(r, str) else json.dumps(r) for r in replies]

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(message=SimpleNamespace(content=self.replies.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="m", usage=None)

    def context_of(self, call_index):
        return [m["content"] for m in self.calls[call_index]["messages"] if m["role"] == "user"][0]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    fake = ScriptedClient()
    session.set_client_factory(lambda: fake)
    yield fake
    session.set_client_factory(None)


@pytest.fixture
def workspace(tmp_path):
    return Workspace.create(tmp_path / "s1", "Personal Expense Tracker")


def test_the_first_requirements_run_needs_an_idea(workspace, client):
    result = run_phase_action(workspace, "requirements", "  ")
    assert result.level == "warning" and "Describe your idea" in result.text
    assert client.calls == []
    assert run_phase_action(workspace, "deployment").level == "warning"


def test_running_a_phase_records_the_instruction_and_proposes(workspace, client):
    client.add(final(requirements_result()))
    result = run_phase_action(workspace, "requirements", "Expense tracker in CHF")
    assert result.level == "success" and "proposed requirements v1" in result.text
    assert last_instruction(workspace, "requirements") == "Expense tracker in CHF"
    assert [line.label for line in chat_history(workspace, "requirements")] == ["You", "Requirements Analyst"]


def test_an_empty_requirements_rerun_reuses_the_previous_instruction(workspace, client):
    # Pins the behaviour the P1 "reuse your previous instruction" note describes.
    client.add(final(requirements_result()), final(requirements_result()), final(requirements_result()))
    run_phase_action(workspace, "requirements", "Expense tracker in CHF")
    assert run_phase_action(workspace, "requirements", "").level == "success"          # empty: reuse
    assert client.context_of(1).startswith("Expense tracker in CHF")
    assert run_phase_action(workspace, "requirements", "Add yearly reports").level == "success"  # typed: replaces
    assert client.context_of(2).startswith("Add yearly reports")
    assert last_instruction(workspace, "requirements") == "Add yearly reports"


def test_questions_are_kept_until_answered_and_answers_accumulate(workspace, client):
    client.add({"action": "ask_user", "questions": ["Which currency?"]},
               {"action": "ask_user", "questions": ["Monthly or weekly budgets?"]},
               final(requirements_result()))
    assert run_phase_action(workspace, "requirements", "Expense tracker").level == "warning"
    assert pending_questions(workspace, "requirements") == ["Which currency?"]

    assert answer_action(workspace, "requirements", "CHF only").level == "warning"
    assert pending_questions(workspace, "requirements") == ["Monthly or weekly budgets?"]

    result = answer_action(workspace, "requirements", "Monthly")
    assert result.level == "success"
    assert pending_questions(workspace, "requirements") == []
    third = client.context_of(2)
    assert third.startswith("Expense tracker")  # the original idea is still the task
    assert "- CHF only\n- Monthly" in third


def test_approval_reports_the_baseline_and_the_handoff(workspace, client):
    client.add(final(requirements_result()))
    run_phase_action(workspace, "requirements", "Expense tracker")
    result = approve_action(workspace, "requirements")
    assert result.level == "success"
    assert result.text == "Approved requirements v1 as baseline-1. Handed over to the Designer."
    assert chat_history(workspace, "requirements")[-1].speaker == "orchestrator"


def test_approving_the_design_hands_over_to_the_developer_in_plain_words(workspace, client):
    client.add(final(requirements_result()))
    run_phase_action(workspace, "requirements", "Expense tracker")
    approve_action(workspace, "requirements")
    client.add(final(DESIGN_RESULT))
    run_phase_action(workspace, "design")
    result = approve_action(workspace, "design")
    assert result.text.endswith("Your turn: generate the code module by module in P4 Code.")
    assert "the You" not in result.text

def test_a_rejection_comment_reaches_the_next_design_run(workspace, client):
    client.add(final(requirements_result()))
    run_phase_action(workspace, "requirements", "Expense tracker")
    approve_action(workspace, "requirements")
    client.add(final(DESIGN_RESULT))
    run_phase_action(workspace, "design")

    result = reject_action(workspace, "design", "Add a Category class")
    assert result.level == "info" and "receive your comment" in result.text
    assert last_reject_comment(workspace, "design") == "Add a Category class"

    client.add(final(DESIGN_RESULT))
    assert run_phase_action(workspace, "design").level == "success"
    assert "## Developer comment\nAdd a Category class" in client.context_of(-1)


LONG_REJECTION_ENDING = "Store the single backup beside the main JSON file and overwrite it on every save."
LONG_REJECTION = (
    "Please keep all data in one local JSON file in the user's home folder, never a database. "
    "Amounts are always CHF with two decimal places, and the categories are fixed: food, transport, "
    "housing, leisure and other. Monthly budgets apply per category, and a warning appears at 90 percent "
    "of a budget. Exports are CSV only. " + LONG_REJECTION_ENDING
)


def test_a_long_rejection_comment_reaches_the_next_requirements_run_unchanged(workspace, client):
    # The distinctive ending lies beyond the 300-character activity-log summary
    assert len(LONG_REJECTION) > MAX_LOGGED_TEXT
    assert LONG_REJECTION.index(LONG_REJECTION_ENDING) > MAX_LOGGED_TEXT

    client.add(final(requirements_result()))
    run_phase_action(workspace, "requirements", "Expense tracker")
    rejected = reject_action(workspace, "requirements", LONG_REJECTION)
    assert rejected.level == "info" and "receive your comment" in rejected.text

    client.add(final(requirements_result()))
    assert run_phase_action(workspace, "requirements").level == "success"
    context = client.context_of(-1)
    assert f"## Developer answers\n- {LONG_REJECTION}" in context
    assert LONG_REJECTION_ENDING in context


def test_a_long_rejection_is_summarised_in_the_log_and_kept_in_full_in_the_chat(workspace, client):
    client.add(final(requirements_result()))
    run_phase_action(workspace, "requirements", "Expense tracker")
    reject_action(workspace, "requirements", LONG_REJECTION)

    events = ActivityLog(workspace.events_path).read()
    decision = [e for e in events if e.event == "decision" and e.action == "reject"][-1]
    assert decision.observation == LONG_REJECTION[:MAX_LOGGED_TEXT]  # short summary for logs and display
    chat = [e for e in events if e.event == "chat" and e.agent == "developer" and e.action == "reject"][-1]
    assert chat.message == f"Rejected: {LONG_REJECTION}"  # the complete comment is still recorded


def test_problems_become_readable_messages(workspace, client):
    result = approve_action(workspace, "requirements")
    assert result.level == "error" and "not waiting for review" in result.text

    client.add("not json", "still not json")
    failed = run_phase_action(workspace, "requirements", "Expense tracker")
    assert failed.level == "error" and "phase failed" in failed.text

    blocked = run_phase_action(workspace, "design")
    assert blocked.level == "error" and "requirements" in blocked.text


def test_chat_answers_pending_questions(workspace, client):
    client.add({"action": "ask_user", "questions": ["Which currency?"]}, final(requirements_result()))
    run_phase_action(workspace, "requirements", "Expense tracker")
    result = chat_action(workspace, "requirements", "CHF only")
    assert result.level == "success"
    assert "- CHF only" in client.context_of(-1)


def test_chat_routes_a_change_request_to_the_coordinator(workspace, client):
    plan = {"origin": "requirement", "summary": "Accept EUR as well", "affected": ["REQ-001"],
            "tasks": [{"agent": "requirements_analyst", "instruction": "Extend REQ-001", "refs": ["REQ-001"]}],
            "risks": []}
    client.add({"intent": "change_request", "confidence": 0.95, "reason": "changes approved behaviour"},
               final(plan))
    result = chat_action(workspace, None, "From now on expenses can be in EUR too")
    assert result.level == "success" and "Accept EUR as well (1 task(s))" in result.text
    assert chat_history(workspace, None)[-1].label == "Change Coordinator"
    