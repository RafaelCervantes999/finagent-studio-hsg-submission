"""Safe final rejection (Step C-2): rejecting an assembled code proposal keeps every accepted module.

Real workspace, manifest, runner, gateway and orchestrator; scripted model. No network, nothing executed."""
import json
from types import SimpleNamespace

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, file_sha256
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.code_assembly import check_assembly, submit_code_proposal
from finagent.orchestrator.module_generation import ModuleGenerator, accepted_modules, accepted_paths
from finagent.orchestrator.orchestrator import Orchestrator, OrchestratorError
from finagent.tools.registry import ToolRegistry

CATEGORY = 'from enum import Enum\n\n\nclass Category(Enum):\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
CATEGORY_V1 = 'class Category:\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
EXPENSE = ('from decimal import Decimal\n\nfrom src.category import Category\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def __init__(self, amount: Decimal, category: Category) -> None:\n'
           '        self.amount = amount\n        self.category = category\n')
SERVICE = ('from src.expense import Expense\n\n\nclass ExpenseService:\n    """Records expenses (REQ-001)."""\n\n'
           '    def __init__(self) -> None:\n        self.expenses: list[Expense] = []\n\n'
           '    def add(self, expense: Expense) -> None:\n        self.expenses.append(expense)\n')
MODULES = {"src/category.py": CATEGORY, "src/expense.py": EXPENSE, "src/expense_service.py": SERVICE}


def final(path, content):
    return {"action": "final", "summary": "module", "result": {"files": [{"path": path, "content": content}]}}


class ScriptedClient:
    def __init__(self, replies=()):
        self.replies = [json.dumps(r) if isinstance(r, dict) else r for r in replies]
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(message=SimpleNamespace(content=self.replies.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="m", usage=None)


def approve(manifest, name):
    manifest.start_draft(name)
    manifest.submit_for_review(name)
    manifest.approve(name)


def make_workspace(root, slug="s1"):
    workspace = Workspace.create(root / slug, "Personal Expense Tracker")
    workspace.save_requirements(RequirementsDocument.model_validate({"project": "P", "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
         "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]}]}))
    workspace.save_design(DesignModel.model_validate({"project": "P", "classes": [
        {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": ["REQ-001"],
         "methods": [{"name": "add", "params": [{"name": "expense", "type": "Expense"}], "returns": "None"}]},
        {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
         "attributes": [{"name": "amount", "type": "Decimal"}, {"name": "category", "type": "Category"}]},
        {"id": "CLS-Category", "name": "Category", "kind": "enum", "values": ["FOOD", "RENT"], "traces": ["REQ-001"]},
    ]}))
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    workspace.save_manifest(manifest)
    return workspace


def runner(workspace, client=None):
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client or ScriptedClient(),
                         cache_dir=workspace.cache_dir)
    return AgentRunner(gateway, ToolRegistry(), ActivityLog(workspace.events_path))


def generator(workspace, client=None):
    return ModuleGenerator(workspace, runner(workspace, client), ActivityLog(workspace.events_path))


def orchestrator(workspace, client=None):
    return Orchestrator(workspace, runner(workspace, client), activity_log=ActivityLog(workspace.events_path))


def submitted(workspace):
    """Every module generated and accepted (category after one change request), then submitted."""
    generator(workspace, ScriptedClient([final("src/category.py", CATEGORY_V1)])).generate_next()
    generator(workspace).request_changes("src/category.py", "Use a Python Enum.")
    generator(workspace, ScriptedClient([final("src/category.py", CATEGORY)])).regenerate_module("src/category.py")
    generator(workspace).accept_module("src/category.py")
    for path in ("src/expense.py", "src/expense_service.py"):
        generator(workspace, ScriptedClient([final(path, MODULES[path])])).generate_next()
        generator(workspace).accept_module(path)
    submit_code_proposal(workspace)
    return workspace


def snapshot(workspace):
    return {path: (workspace.staging_dir / path).read_bytes() for path in workspace.staged_files()}


def code_record(workspace):
    return workspace.load_manifest().artifacts["code"]


@pytest.fixture
def workspace(tmp_path):
    return submitted(make_workspace(tmp_path))


# ---------- the assembled proposal is recognised from the persisted log ----------

def test_the_assembled_proposal_is_recognised_and_survives_a_restart(workspace):
    assert orchestrator(workspace).assembled_proposal_in_review()
    assert orchestrator(Workspace.open(workspace.root)).assembled_proposal_in_review()


# ---------- rejection keeps the work ----------

def test_final_rejection_keeps_every_accepted_module_byte_for_byte(workspace, monkeypatch):
    before_files, before_hashes = snapshot(workspace), accepted_modules(workspace)

    def no_model(*args, **kwargs):
        raise AssertionError("final rejection must not call the model")

    monkeypatch.setattr(LLMGateway, "complete", no_model)
    monkeypatch.setattr(LLMGateway, "complete_structured", no_model)
    outcome = orchestrator(workspace).reject("code", "The service must validate positive amounts.")
    assert outcome.status == "draft" and sorted(outcome.staged) == sorted(MODULES)
    assert snapshot(workspace) == before_files                                  # staged sources untouched
    assert accepted_modules(workspace) == before_hashes                         # same SHA-256 per module
    assert accepted_paths(workspace) == set(MODULES)                            # acceptances still valid
    for path in MODULES:
        assert file_sha256(workspace.staging_dir / path) == before_hashes[path]
    assert (workspace.root / "module_history/src/category.py.r1").read_text() == CATEGORY_V1


def test_final_rejection_returns_code_to_a_revisable_draft_and_keeps_the_gates(workspace):
    version = code_record(workspace).version
    orchestrator(workspace).reject("code", "Not yet.")
    record = code_record(workspace)
    assert (record.state, record.version, record.approved_version) == (ArtifactState.DRAFT, version, None)
    manifest = workspace.load_manifest()
    assert manifest.state_of("requirements") == manifest.state_of("design") == ArtifactState.APPROVED
    assert manifest.blocking_inputs("tests") == ["code"]                       # P5 stays locked
    assert not any((workspace.root / path).exists() for path in MODULES)       # nothing was applied
    reject = [e for e in ActivityLog(workspace.events_path).read() if e.action == "reject"][-1]
    assert (reject.observation, reject.status) == ("Not yet.", "modules_kept")


def test_after_rejection_nothing_is_regenerated_and_the_proposal_can_be_resubmitted(workspace):
    orchestrator(workspace).reject("code", "Look again.")
    idle = ScriptedClient()
    assert generator(workspace, idle).generate_next().status == "complete"      # every module still accepted
    assert idle.calls == []
    assert check_assembly(workspace).ready
    resubmitted = submit_code_proposal(workspace)
    assert resubmitted.files == list(MODULES) and code_record(workspace).state == ArtifactState.IN_REVIEW
    applied = orchestrator(workspace).approve("code").applied                   # the existing final Approve
    assert sorted(applied) == sorted(MODULES) and code_record(workspace).state == ArtifactState.APPROVED
    for path, content in MODULES.items():
        assert (workspace.root / path).read_text() == content
    assert workspace.load_manifest().blocking_inputs("tests") == []


def test_re_running_the_whole_code_phase_over_an_assembled_proposal_is_refused(workspace):
    before = snapshot(workspace)
    idle = ScriptedClient()
    with pytest.raises(OrchestratorError, match="assembled from accepted modules"):
        orchestrator(workspace, idle).run_phase("code")
    assert idle.calls == [] and snapshot(workspace) == before
    assert code_record(workspace).state == ArtifactState.IN_REVIEW


# ---------- legacy whole-phase proposals keep their behaviour ----------

def test_a_whole_phase_code_proposal_is_still_discarded_on_rejection(tmp_path):
    legacy = make_workspace(tmp_path, "legacy")
    proposal = {"action": "final", "summary": "whole phase",
                "result": {"files": [{"path": path, "content": content} for path, content in MODULES.items()]}}
    assert orchestrator(legacy, ScriptedClient([proposal])).run_phase("code").status == "in_review"
    assert not orchestrator(legacy).assembled_proposal_in_review()
    orchestrator(legacy).reject("code", "Start over.")
    assert legacy.staged_files() == [] and code_record(legacy).state == ArtifactState.DRAFT


def test_a_legacy_proposal_after_an_assembled_one_is_recognised_as_legacy(workspace):
    orchestrator(workspace).reject("code", "Try the whole phase instead.")
    proposal = {"action": "final", "summary": "whole phase",
                "result": {"files": [{"path": "src/category.py", "content": CATEGORY}]}}
    orchestrator(workspace, ScriptedClient([proposal])).run_phase("code")
    assert code_record(workspace).state == ArtifactState.IN_REVIEW
    assert not orchestrator(workspace).assembled_proposal_in_review()


# ---------- isolation ----------

def test_rejection_never_touches_another_workspace(tmp_path, workspace):
    other = submitted(make_workspace(tmp_path, "other"))
    other_files = snapshot(other)
    orchestrator(workspace).reject("code", "Only this workspace.")
    assert code_record(other).state == ArtifactState.IN_REVIEW and snapshot(other) == other_files
    assert orchestrator(other).assembled_proposal_in_review()
    