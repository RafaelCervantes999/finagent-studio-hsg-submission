"""Tests for the design model schema. No network calls."""
import copy
import json

import pytest
from pydantic import ValidationError

from finagent.artifacts.design import DesignClass, DesignModel
from finagent.llm.structured import json_instruction, parse_structured


def ar_model_data():
    """A small slice of the S2 Global AR Manager design."""
    return {
        "project": "Global AR Manager",
        "version": 1,
        "actors": [
            {"id": "ACT-ARClerk", "name": "AR clerk"},
            {"id": "ACT-FxSource", "name": "FX rate source", "kind": "system"},
        ],
        "use_cases": [
            {"id": "UC-03", "name": "Record payment", "actors": ["ACT-ARClerk"], "traces": ["REQ-007"]},
        ],
        "classes": [
            {"id": "CLS-Money", "name": "Money",
             "attributes": [{"name": "amount", "type": "Decimal"}, {"name": "currency", "type": "str"}],
             "traces": ["REQ-005"]},
            {"id": "CLS-Invoice", "name": "Invoice",
             "attributes": [{"name": "amount", "type": "Money"}, {"name": "due_date", "type": "date"}],
             "methods": [
                 {"name": "apply_payment", "params": [{"name": "payment", "type": "Payment"}],
                  "returns": "Money", "traces": ["REQ-007"]},
                 {"name": "outstanding", "returns": "Money"},
             ],
             "traces": ["REQ-005", "REQ-007"], "rationale": "Invoice owns its balance."},
            {"id": "CLS-Payment", "name": "Payment", "attributes": [{"name": "amount", "type": "Money"}]},
            {"id": "CLS-InvoiceStatus", "name": "InvoiceStatus", "kind": "enum",
             "values": ["ISSUED", "PARTIALLY_PAID", "PAID"]},
            {"id": "CLS-PaymentService", "name": "PaymentService", "layer": "service",
             "methods": [{"name": "record_payment",
                          "params": [{"name": "invoice_id", "type": "str"}, {"name": "payment", "type": "Payment"}],
                          "returns": "Money", "traces": ["REQ-007"]}]},
        ],
        "relations": [
            {"from": "CLS-Invoice", "to": "CLS-Payment", "kind": "aggregation", "label": "payments",
             "source_multiplicity": "1", "target_multiplicity": "*"},
            {"from": "CLS-PaymentService", "to": "CLS-Invoice", "kind": "dependency"},
        ],
        "components": [
            {"id": "CMP-StreamlitUI", "name": "Streamlit UI", "depends_on": ["CMP-SQLiteDB"]},
            {"id": "CMP-SQLiteDB", "name": "SQLite database"},
        ],
        "deployment": [{"id": "NODE-Laptop", "name": "Developer laptop", "runs": ["CMP-StreamlitUI", "CMP-SQLiteDB"]}],
        "behavior": [{"id": "SEQ-UC-03", "kind": "sequence", "use_case": "UC-03",
                      "file": "design/behavior/seq_uc03.puml", "traces": ["REQ-007"]}],
    }


@pytest.fixture
def model():
    return DesignModel.model_validate(ar_model_data())


def test_valid_model_uses_blueprint_json_keys_and_round_trips(model):
    written = json.loads(model.to_json())
    assert written["relations"][0]["from"] == "CLS-Invoice"
    assert written["relations"][0]["to"] == "CLS-Payment"
    assert DesignModel.model_validate_json(model.to_json()) == model


def test_class_id_must_match_its_name():
    data = ar_model_data()
    data["classes"][1]["id"] = "CLS-Bill"
    with pytest.raises(ValidationError, match="class id must be CLS-Invoice"):
        DesignModel.model_validate(data)


def test_names_follow_python_conventions():
    data = ar_model_data()
    data["classes"][2]["name"] = "payment"
    data["classes"][2]["id"] = "CLS-payment"
    with pytest.raises(ValidationError):
        DesignModel.model_validate(data)
    data = ar_model_data()
    data["classes"][1]["methods"][0]["name"] = "ApplyPayment"
    with pytest.raises(ValidationError):
        DesignModel.model_validate(data)


def test_duplicate_methods_are_rejected():
    data = ar_model_data()
    invoice = data["classes"][1]
    invoice["methods"].append(copy.deepcopy(invoice["methods"][1]))
    with pytest.raises(ValidationError, match="duplicate method"):
        DesignModel.model_validate(data)


def test_enum_values_rules():
    data = ar_model_data()
    data["classes"][3]["values"] = []
    with pytest.raises(ValidationError, match="enum needs at least one value"):
        DesignModel.model_validate(data)
    data = ar_model_data()
    data["classes"][0]["values"] = ["X"]
    with pytest.raises(ValidationError, match="only enums may have values"):
        DesignModel.model_validate(data)


def test_duplicate_element_ids_are_rejected():
    data = ar_model_data()
    data["classes"].append(copy.deepcopy(data["classes"][0]))
    with pytest.raises(ValidationError, match="duplicate element id"):
        DesignModel.model_validate(data)


def test_all_broken_references_are_reported_together():
    data = ar_model_data()
    data["relations"].append({"from": "CLS-Invoice", "to": "CLS-Ghost"})
    data["use_cases"][0]["actors"].append("ACT-Nobody")
    data["deployment"][0]["runs"].append("CMP-Missing")
    data["behavior"].append({"id": "SEQ-UC-09", "kind": "sequence", "use_case": "UC-09",
                             "file": "design/behavior/seq_uc09.puml"})
    with pytest.raises(ValidationError) as info:
        DesignModel.model_validate(data)
    message = str(info.value)
    for name in ["CLS-Ghost", "ACT-Nobody", "CMP-Missing", "UC-09"]:
        assert name in message


def test_behavior_id_must_match_kind_and_use_case():
    data = ar_model_data()
    data["behavior"][0]["kind"] = "activity"
    with pytest.raises(ValidationError, match="must have kind 'sequence'"):
        DesignModel.model_validate(data)
    data = ar_model_data()
    data["behavior"][0]["use_case"] = "UC-04"
    with pytest.raises(ValidationError, match="must belong to use case UC-03"):
        DesignModel.model_validate(data)


def test_module_paths_follow_the_naming_rule(model):
    paths = model.module_paths()
    assert paths["CLS-Invoice"] == "src/invoice.py"
    assert paths["CLS-PaymentService"] == "src/payment_service.py"
    assert DesignClass(id="CLS-ARReport", name="ARReport").module_path == "src/ar_report.py"


def test_elements_tracing_a_requirement(model):
    assert model.elements_tracing("REQ-007") == [
        "UC-03", "CLS-Invoice", "Invoice.apply_payment", "PaymentService.record_payment", "SEQ-UC-03",
    ]


def test_coverage_helpers(model):
    assert model.untraced_requirements(["REQ-005", "REQ-007", "REQ-009"]) == ["REQ-009"]
    assert model.unknown_trace_ids(["REQ-007"]) == ["REQ-005"]


def test_lookups_and_method_signature(model):
    assert model.get_class("Invoice") is model.get_class("CLS-Invoice")
    signature = model.get_class("Invoice").method("apply_payment").signature()
    assert signature == "apply_payment(payment: Payment) -> Money"
    with pytest.raises(KeyError):
        model.get_class("Ghost")
    with pytest.raises(KeyError):
        model.get_class("Invoice").method("refund")


def test_schema_works_with_the_gateway_parser():
    instruction = json_instruction(DesignModel)
    assert '"from"' in instruction and "CLS-" in instruction
    reply = "Here is the design:\n" + json.dumps(ar_model_data())
    parsed = parse_structured(reply, DesignModel)
    assert parsed.get_class("PaymentService").layer == "service"
    