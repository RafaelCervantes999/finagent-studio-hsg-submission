"""Tests for context packs and signature extraction. No network calls."""
import ast
import json
from types import SimpleNamespace

import pytest

from finagent.agents.runner import AgentRunner, AgentSpec
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.context import (
    ContextBuilder,
    ContextError,
    ContextTooLarge,
    signatures_from_source,
)
from finagent.tools.registry import ToolRegistry

REQUIREMENTS = RequirementsDocument.model_validate({
    "project": "Global AR Manager",
    "requirements": [
        {"id": "REQ-005", "title": "Money with currency", "priority": "should",
         "statement": "The system shall store every amount with its ISO currency code."},
        {"id": "REQ-007", "title": "Record a partial payment",
         "statement": "The system shall reduce the outstanding balance by each recorded payment.",
         "acceptance": [{"given": "an issued invoice of 10,000.00 EUR", "when": "4,000.00 EUR is paid",
                         "then": "6,000.00 EUR is outstanding"}],
         "examples": [{"inputs": {"invoice": "10000.00 EUR", "payment": "4000.00 EUR"},
                       "expected": {"outstanding": "6000.00 EUR"}}]},
    ],
})

DESIGN = DesignModel.model_validate({
    "project": "Global AR Manager",
    "use_cases": [{"id": "UC-03", "name": "Record payment", "traces": ["REQ-007"]}],
    "classes": [
        {"id": "CLS-Money", "name": "Money", "attributes": [{"name": "amount", "type": "Decimal"}],
         "traces": ["REQ-005"]},
        {"id": "CLS-Invoice", "name": "Invoice",
         "methods": [{"name": "apply_payment", "params": [{"name": "payment", "type": "Payment"}],
                      "returns": "Money", "traces": ["REQ-007"]},
                     {"name": "outstanding", "returns": "Money"}]},
        {"id": "CLS-Payment", "name": "Payment", "attributes": [{"name": "amount", "type": "Money"}]},
    ],
    "behavior": [{"id": "SEQ-UC-03", "kind": "sequence", "use_case": "UC-03",
                  "file": "design/behavior/seq_uc03.puml", "traces": ["REQ-007"]}],
})

SEQUENCE = "@startuml\nparticipant \"Invoice\" as CLS_Invoice\n@enduml\n"

INVOICE_SOURCE = '''from decimal import Decimal


class Invoice:
    """An issued invoice."""

    def apply_payment(self, payment: "Payment") -> "Money":
        """Record a payment and return the new balance. Implements REQ-007."""
        self.paid = self.paid + payment.amount
        return self.amount - self.paid

    def outstanding(self) -> "Money":
        return self.amount - self.paid
'''


def approve(manifest, *names):
    for name in names:
        manifest.start_draft(name)
        manifest.submit_for_review(name)
        manifest.approve(name)


@pytest.fixture
def workspace(tmp_path):
    workspace = Workspace.create(tmp_path / "s2", "Global AR Manager")
    workspace.save_requirements(REQUIREMENTS)
    workspace.save_design(DESIGN)
    (workspace.root / "design" / "behavior" / "seq_uc03.puml").write_text(SEQUENCE)
    (workspace.root / "src" / "invoice.py").write_text(INVOICE_SOURCE)
    manifest = Manifest()
    approve(manifest, "requirements", "design", "code")
    workspace.save_manifest(manifest)
    return workspace


# ---------- signatures ----------

def test_signatures_keep_the_interface_and_hide_every_body():
    source = '''
"""Invoice module."""
from dataclasses import dataclass
from decimal import Decimal

RATE = Decimal("0.05")

@dataclass
class Invoice:
    """An issued invoice. Implements REQ-005."""
    amount: Decimal = Decimal("0")

    def apply_payment(self, payment: "Payment") -> Decimal:
        """Record a payment. Implements REQ-007."""
        self.paid += payment.amount
        return self.outstanding()

    class Status:
        ISSUED = "ISSUED"

async def fetch_rate(pair: str) -> Decimal:
    return RATE

if __name__ == "__main__":
    print("demo")
'''
    result = signatures_from_source(source)
    for kept in ["@dataclass", "class Invoice:", "amount: Decimal", "def apply_payment(self, payment",
                 "-> Decimal", "Implements REQ-007", "class Status:", "async def fetch_rate(pair: str)"]:
        assert kept in result, kept
    for hidden in ["self.paid +=", "return self.outstanding()", "RATE =", 'Decimal("0")',
                   "ISSUED =", "return RATE", "print("]:
        assert hidden not in result, hidden
    ast.parse(result)  # still valid Python


# ---------- packs per agent ----------

def test_analyst_pack_contains_current_requirements_and_answers(tmp_path, workspace):
    empty = Workspace.create(tmp_path / "empty", "New project")
    assert ContextBuilder(empty).for_analyst().sections == []
    pack = ContextBuilder(workspace).for_analyst(answers=["Base currency is EUR"])
    rendered = pack.render()
    assert "REQ-007" in rendered and "- Base currency is EUR" in rendered


def test_designer_pack_needs_approved_requirements(tmp_path, workspace):
    fresh = Workspace.create(tmp_path / "fresh", "Global AR Manager")
    fresh.save_requirements(REQUIREMENTS)
    with pytest.raises(ContextError, match="input\\(s\\) not approved: requirements"):
        ContextBuilder(fresh).for_designer()
    pack = ContextBuilder(workspace).for_designer(comment="Split Payment allocation out")
    assert pack.section("Approved requirements (requirements.json)") is not None
    assert pack.section("Current design (design/model.json)") is not None
    assert "@startuml" in pack.render()
    assert pack.section("Developer comment") == "Split Payment allocation out"


def test_developer_pack_has_the_design_and_never_the_requirements_text(workspace):
    rendered = ContextBuilder(workspace).for_developer().render()
    assert '"CLS-Invoice"' in rendered and "@startuml" in rendered
    assert "- CLS-Invoice -> src/invoice.py" in rendered
    assert "## Current src/invoice.py" in rendered
    assert "issued invoice of 10,000.00 EUR" not in rendered  # acceptance criteria stay out


def test_developer_pack_includes_only_the_selected_modules(workspace):
    pack = ContextBuilder(workspace).for_developer(modules=["CLS-Payment"])
    assert pack.section("Modules to generate") == "- CLS-Payment -> src/payment.py"
    assert "self.amount - self.paid" not in pack.render()
    with pytest.raises(ContextError, match="unknown module or class 'Ghost'"):
        ContextBuilder(workspace).for_developer(modules=["Ghost"])


def test_tester_pack_has_signatures_but_never_method_bodies(workspace):
    pack = ContextBuilder(workspace).for_tester()
    rendered = pack.render()
    assert "6,000.00 EUR is outstanding" in rendered          # acceptance criterion
    assert '"outstanding": "6000.00 EUR"' in rendered         # worked example
    assert "@startuml" in rendered                            # sequence diagram
    assert "def apply_payment(self, payment" in rendered      # signature from code
    assert "Implements REQ-007" in rendered                   # docstring kept
    assert "self.amount - self.paid" not in rendered          # body hidden
    assert "self.paid + payment.amount" not in rendered


def test_tester_signatures_fall_back_to_the_design_for_missing_modules(workspace):
    signatures = ContextBuilder(workspace).for_tester().section("Method signatures (bodies hidden)")
    assert "# src/money.py\nclass Money:\n    amount: Decimal" in signatures


def test_tester_pack_can_focus_on_some_requirements(workspace):
    section = ContextBuilder(workspace).for_tester(requirement_ids=["REQ-007"]).section(
        "Requirements to test (acceptance criteria and worked examples)")
    assert [item["id"] for item in json.loads(section)] == ["REQ-007"]
    with pytest.raises(ContextError, match="unknown requirement id"):
        ContextBuilder(workspace).for_tester(requirement_ids=["REQ-999"])


def test_diagnosis_pack_includes_the_involved_implementation(workspace):
    (workspace.root / "tests" / "test_payments.py").write_text("def test_partial(): ...\n")
    pack = ContextBuilder(workspace).build(
        "tester", task="diagnose", failure="AssertionError: expected 6000.00, got 10000.00",
        test_path="tests/test_payments.py", modules=["Invoice"])
    rendered = pack.render()
    assert pack.task == "diagnose"
    assert "expected 6000.00, got 10000.00" in rendered
    assert "def test_partial" in rendered
    assert "self.amount - self.paid" in rendered  # bodies allowed for diagnosis


def test_coordinator_pack_is_an_index_not_full_artifacts(workspace):
    rendered = ContextBuilder(workspace).for_coordinator("Change Net 30 to Net 60 for new invoices").render()
    assert "Change Net 30 to Net 60" in rendered
    assert "Current baseline: 0" in rendered and "- design: APPROVED" in rendered
    assert "- REQ-007 [must] Record a partial payment" in rendered
    assert "- CLS-Invoice -> src/invoice.py" in rendered
    assert "6,000.00 EUR is outstanding" not in rendered


def test_oversized_packs_are_refused(workspace):
    with pytest.raises(ContextTooLarge, match="limit 200"):
        ContextBuilder(workspace, max_chars=200).for_developer()


def test_unknown_agent_has_no_pack(workspace):
    with pytest.raises(ContextError, match="no context pack"):
        ContextBuilder(workspace).build("marketing")


class ScriptedClient:
    def __init__(self, reply):
        self.reply = json.dumps(reply)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(message=SimpleNamespace(content=self.reply), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="m", usage=None)


def test_rendered_pack_reaches_the_agent_through_the_runner(tmp_path, workspace):
    client = ScriptedClient({"action": "final", "result": {"ok": True}})
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=tmp_path / "cache")
    pack = ContextBuilder(workspace).for_designer()
    AgentRunner(gateway, ToolRegistry()).run(AgentSpec(name="designer", system_prompt="x"),
                                             "Create the design.", context=pack.render())
    first_user = [m for m in client.calls[0]["messages"] if m["role"] == "user"][0]["content"]
    assert "Context:\n## Approved requirements (requirements.json)" in first_user
    

PREVIOUS_PROPOSAL = ("Your previous proposal, rejected for the feedback in the task: revise it (keep every file and "
                     "test of it the feedback does not mention, change what it names)")


def test_after_a_rejection_the_tester_revises_its_previous_proposal_instead_of_starting_over(workspace):
    """December 2026 browser journey (P7): each rejected tests proposal was discarded and the Tester wrote the next
    one from scratch, so a fix that passed in one round (102.06 -> 102.1) was lost and the same failure returned."""
    from finagent.agents.runner import AgentRunner
    from finagent.orchestrator.activity import ActivityLog
    from finagent.orchestrator.orchestrator import Orchestrator

    activity = ActivityLog(workspace.events_path)
    orchestrator = Orchestrator(workspace, AgentRunner(None, ToolRegistry(), activity), activity_log=activity)

    def propose(files):
        manifest = workspace.load_manifest()
        if manifest.state_of("tests") is None:
            manifest.start_draft("tests")
        for path, source in files.items():
            workspace.stage(path, source)
        manifest.submit_for_review("tests")
        workspace.save_manifest(manifest)
        activity.record(event="decision", agent="orchestrator", action="submit_for_review", artifact="tests",
                        version=1)

    assert ContextBuilder(workspace).for_tester().section(PREVIOUS_PROPOSAL) is None
    propose({"tests/test_invoice.py": "def test_rounding():\n    assert '102.1'\n",
             "tests/test_aging.py": "def test_aging():\n    assert True\n"})
    orchestrator.reject("tests", "test_aging fails")
    previous = ContextBuilder(workspace).for_tester().section(PREVIOUS_PROPOSAL)
    assert "### tests/test_invoice.py" in previous and "assert '102.1'" in previous
    assert "### tests/test_aging.py" in previous
    assert not (workspace.staging_dir / "tests" / "test_invoice.py").exists()     # the proposal itself is discarded

    propose({"tests/test_invoice.py": "def test_rounding():\n    assert '102.1'\n"})
    assert ContextBuilder(workspace).for_tester().section(PREVIOUS_PROPOSAL) is None   # a newer proposal answers it
    orchestrator.reject("tests", "one more")
    previous = ContextBuilder(workspace).for_tester().section(PREVIOUS_PROPOSAL)
    assert "test_invoice.py" in previous and "test_aging.py" not in previous         # only the latest proposal
