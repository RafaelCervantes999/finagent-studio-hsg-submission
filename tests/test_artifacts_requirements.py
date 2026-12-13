"""Tests for the requirements artifact schema. No network calls."""
import json

import pytest
from pydantic import ValidationError

from finagent.artifacts.requirements import Requirement, RequirementsDocument
from finagent.llm.structured import json_instruction, parse_structured

REQ_007 = {
    "id": "REQ-007",
    "title": "Record a partial payment",
    "statement": "The system shall record a payment smaller than the outstanding balance "
                 "and reduce the balance by that amount.",
    "type": "functional",
    "priority": "must",
    "acceptance": [{
        "given": "an issued invoice of 10,000.00 EUR",
        "when": "a payment of 4,000.00 EUR is recorded",
        "then": "the outstanding balance is 6,000.00 EUR and the status is PARTIALLY_PAID",
    }],
    "examples": [{"inputs": {"invoice": "10000.00 EUR", "payment": "4000.00 EUR"},
                  "expected": {"outstanding": "6000.00 EUR"}}],
    "assumptions": ["Overpayments are rejected"],
}


def make_document(*requirements, **extra):
    return RequirementsDocument(project="Global AR Manager", requirements=list(requirements), **extra)


def test_blueprint_example_is_valid():
    requirement = Requirement.model_validate(REQ_007)
    assert requirement.id == "REQ-007"
    assert requirement.acceptance[0].then.startswith("the outstanding balance")
    assert requirement.examples[0].expected == {"outstanding": "6000.00 EUR"}


def test_badly_formed_ids_are_rejected():
    for bad_id in ["REQ-7", "req-007", "REQ-0007", "R-007"]:
        with pytest.raises(ValidationError):
            Requirement.model_validate({**REQ_007, "id": bad_id})


def test_statement_must_use_shall():
    with pytest.raises(ValidationError, match="shall"):
        Requirement.model_validate({**REQ_007, "statement": "Payments reduce the balance."})


def test_must_requirement_needs_acceptance_but_should_does_not():
    with pytest.raises(ValidationError, match="acceptance criterion"):
        Requirement.model_validate({**REQ_007, "acceptance": []})
    optional = Requirement.model_validate({**REQ_007, "priority": "should", "acceptance": []})
    assert optional.acceptance == []


def test_empty_acceptance_text_is_rejected():
    criterion = {"given": "an invoice", "when": "   ", "then": "something"}
    with pytest.raises(ValidationError):
        Requirement.model_validate({**REQ_007, "acceptance": [criterion]})


def test_duplicate_ids_are_rejected():
    requirement = Requirement.model_validate(REQ_007)
    with pytest.raises(ValidationError, match="duplicate requirement id"):
        make_document(requirement, requirement)


def test_lookup_helpers():
    must = Requirement.model_validate(REQ_007)
    could = Requirement.model_validate({**REQ_007, "id": "REQ-001", "priority": "could", "acceptance": []})
    document = make_document(could, must)
    assert document.ids() == ["REQ-001", "REQ-007"]
    assert document.get("REQ-007").title == "Record a partial payment"
    assert document.must_requirements() == [must]
    with pytest.raises(KeyError):
        document.get("REQ-999")


def test_next_id():
    assert make_document().next_id() == "REQ-001"
    first = Requirement.model_validate({**REQ_007, "id": "REQ-001"})
    seventh = Requirement.model_validate(REQ_007)
    assert make_document(first, seventh).next_id() == "REQ-008"


def test_markdown_view():
    document = make_document(Requirement.model_validate(REQ_007), open_questions=["Which base currency?"])
    markdown = document.to_markdown()
    assert markdown.startswith("# Requirements: Global AR Manager")
    assert "## REQ-007 Record a partial payment" in markdown
    assert "1. Given an issued invoice of 10,000.00 EUR, when a payment of 4,000.00 EUR is recorded" in markdown
    assert "Expected: outstanding = 6000.00 EUR." in markdown
    assert "## Open questions" in markdown and "- Which base currency?" in markdown


def test_json_round_trip():
    document = make_document(Requirement.model_validate(REQ_007))
    assert RequirementsDocument.model_validate_json(document.model_dump_json()) == document


def test_schema_works_with_the_gateway_parser():
    instruction = json_instruction(RequirementsDocument)
    assert "acceptance" in instruction and "REQ-" in instruction
    reply = "```json\n" + json.dumps({"project": "Global AR Manager", "requirements": [REQ_007]}) + "\n```"
    document = parse_structured(reply, RequirementsDocument)
    assert document.ids() == ["REQ-007"]
    