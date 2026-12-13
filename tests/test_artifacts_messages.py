"""Tests for typed handoff messages. No network calls."""
import json

import pytest
from pydantic import ValidationError

from finagent.artifacts.messages import WORKERS, HandoffMessage

BLUEPRINT_EXAMPLE = {
    "from": "tester",
    "to": "developer",
    "intent": "fix_request",
    "refs": ["REQ-007", "CLS-Invoice"],
    "reason": "test_req_007_partial_payment fails: outstanding balance ignores earlier payments",
    "payload": {"test": "test_req_007_partial_payment", "expected": "6000.00", "actual": "10000.00"},
}


def test_blueprint_example_is_valid_and_keeps_its_json_keys():
    message = HandoffMessage.model_validate(BLUEPRINT_EXAMPLE)
    assert (message.sender, message.recipient) == ("tester", "developer")
    written = json.loads(message.to_json())
    assert written["from"] == "tester" and written["to"] == "developer"
    assert HandoffMessage.model_validate_json(message.to_json()) == message


def test_unknown_agent_is_rejected():
    with pytest.raises(ValidationError):
        HandoffMessage.model_validate({**BLUEPRINT_EXAMPLE, "to": "intern"})


def test_route_must_match_the_agent_diagram():
    with pytest.raises(ValidationError, match="not allowed from developer to tester"):
        HandoffMessage.model_validate({**BLUEPRINT_EXAMPLE, "from": "developer", "to": "tester"})


def test_agents_cannot_hand_work_to_themselves():
    with pytest.raises(ValidationError, match="cannot hand work to itself"):
        HandoffMessage(sender="tester", recipient="tester", intent="fix_request", reason="loop")


def test_references_must_be_known_identifiers():
    message = HandoffMessage(
        sender="change_coordinator", recipient="developer", intent="change_task",
        reason="Regenerate after the Net 60 change",
        refs=["REQ-009", "UC-03", "CLS-CreditTerms", "CreditTerms.due_date", "SEQ-UC-03",
              "test_req_009_net_60", "design", "src/credit_terms.py"],
    )
    assert len(message.refs) == 8
    for bad in ["../secret", "hello world", "src/../../etc/passwd", "REQ-7"]:
        with pytest.raises(ValidationError, match="unknown reference format"):
            HandoffMessage(sender="tester", recipient="developer", intent="fix_request",
                           reason="x", refs=[bad])


def test_every_message_needs_a_reason():
    with pytest.raises(ValidationError):
        HandoffMessage.model_validate({**BLUEPRINT_EXAMPLE, "reason": "   "})


def test_change_tasks_go_to_workers_only():
    for worker in WORKERS:
        HandoffMessage(sender="change_coordinator", recipient=worker, intent="change_task", reason="x")
    with pytest.raises(ValidationError):
        HandoffMessage(sender="change_coordinator", recipient="orchestrator", intent="change_task", reason="x")


def test_each_message_gets_a_unique_id():
    first = HandoffMessage.model_validate(BLUEPRINT_EXAMPLE)
    second = HandoffMessage.model_validate(BLUEPRINT_EXAMPLE)
    assert len(first.id) == 12 and first.id != second.id
    