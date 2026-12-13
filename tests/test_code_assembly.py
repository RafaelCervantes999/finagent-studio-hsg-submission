"""Final code assembly (Step C): accepted modules -> complete proposal -> existing final review and approval.

Real workspace, manifest, runner, gateway and orchestrator; scripted model. No network, nothing executed."""
import json
from types import SimpleNamespace

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.code_assembly import AssemblyError, check_assembly, submit_code_proposal
from finagent.orchestrator.module_generation import ModuleGenerator
from finagent.orchestrator.orchestrator import Orchestrator
from finagent.tools.registry import ToolRegistry

CATEGORY = 'from enum import Enum\n\n\nclass Category(Enum):\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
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


def generator(workspace, client=None):
    client = client or ScriptedClient()
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir)
    activity = ActivityLog(workspace.events_path)
    return ModuleGenerator(workspace, AgentRunner(gateway, ToolRegistry(), activity), activity)


def generate_and_accept(workspace, modules, accept=True):
    """Generate the given modules in plan order through the real generator; accept each one."""
    for path, content in modules.items():
        generator(workspace, ScriptedClient([final(path, content)])).generate_next()
        if accept:
            generator(workspace).accept_module(path)


def code_state(workspace):
    return workspace.load_manifest().state_of("code")


@pytest.fixture
def workspace(tmp_path):
    return make_workspace(tmp_path)


# ---------- completeness ----------

def test_missing_modules_block_the_submission(workspace):
    generate_and_accept(workspace, {"src/category.py": CATEGORY})
    check = check_assembly(workspace)
    assert not check.ready and check.planned == 3 and check.accepted == ["src/category.py"]
    assert check.unresolved == {"src/expense.py": "not generated yet", "src/expense_service.py": "not generated yet"}
    with pytest.raises(AssemblyError, match="src/expense.py not generated yet"):
        submit_code_proposal(workspace)
    assert code_state(workspace) == ArtifactState.DRAFT


def test_a_module_in_review_or_needing_changes_blocks_the_submission(workspace):
    generate_and_accept(workspace, {"src/category.py": CATEGORY, "src/expense.py": EXPENSE})
    generate_and_accept(workspace, {"src/expense_service.py": SERVICE}, accept=False)
    assert check_assembly(workspace).unresolved == {"src/expense_service.py": "waiting for review"}
    generator(workspace).request_changes("src/expense_service.py", "Validate that the amount is positive.")
    assert check_assembly(workspace).unresolved == {"src/expense_service.py": "needs changes"}
    with pytest.raises(AssemblyError, match="src/expense_service.py needs changes"):
        submit_code_proposal(workspace)
    assert code_state(workspace) == ArtifactState.DRAFT


def test_a_changed_accepted_source_is_no_longer_accepted(workspace):
    generate_and_accept(workspace, MODULES)
    workspace.stage("src/expense.py", EXPENSE + "# edited after acceptance\n")
    check = check_assembly(workspace)
    assert check.unresolved == {"src/expense.py": "waiting for review"} and not check.ready


def test_an_unplanned_staged_file_blocks_the_submission(workspace):
    generate_and_accept(workspace, MODULES)
    workspace.stage("src/helpers.py", "def helper() -> int:\n    return 1\n")
    check = check_assembly(workspace)
    assert not check.ready
    assert check.problems == ["src/helpers.py is staged but is not a module of the approved design; "
                              "it would be approved without a module review"]


# ---------- static checks (nothing is executed) ----------

def test_unresolved_project_imports_block_the_submission(workspace):
    broken_service = SERVICE.replace("from src.expense import Expense",
                                     "from src.expense import Expense, Refund\nfrom src.ledger import Ledger")
    generate_and_accept(workspace, {"src/category.py": CATEGORY, "src/expense.py": EXPENSE,
                                    "src/expense_service.py": broken_service})
    check = check_assembly(workspace)
    assert not check.ready and check.unresolved == {}
    assert check.problems == [
        "src/expense_service.py imports Refund from src.expense, which does not define it",
        "src/expense_service.py imports src.ledger, which is not a module of the plan",
    ]


def test_imports_without_the_src_prefix_are_warnings(workspace):
    generate_and_accept(workspace, {"src/category.py": CATEGORY,
                                    "src/expense.py": EXPENSE.replace("from src.category", "from category"),
                                    "src/expense_service.py": SERVICE})
    check = check_assembly(workspace)
    assert check.ready
    assert check.warnings == ["src/expense.py imports category without the 'src.' prefix"]


# ---------- submission and the existing final review ----------

def test_submission_moves_code_to_in_review_with_every_accepted_module(workspace):
    generate_and_accept(workspace, MODULES)
    check = check_assembly(workspace)
    assert check.ready and check.problems == [] and check.unresolved == {}
    outcome = submit_code_proposal(workspace)
    assert outcome.files == ["src/category.py", "src/expense.py", "src/expense_service.py"]
    assert code_state(workspace) == ArtifactState.IN_REVIEW                    # not APPROVED
    assert sorted(workspace.staged_files()) == sorted(MODULES)
    for path, content in MODULES.items():
        assert (workspace.staging_dir / path).read_text() == content           # exactly as accepted
        assert not (workspace.root / path).exists()                            # not applied before approval
    manifest = workspace.load_manifest()
    assert manifest.state_of("requirements") == manifest.state_of("design") == ArtifactState.APPROVED
    assert manifest.blocking_inputs("tests") == ["code"]                       # P5 still locked
    events = [e for e in ActivityLog(workspace.events_path).read() if e.action == "code_proposal_submitted"]
    assert len(events) == 1 and events[0].refs == outcome.files


def test_submission_makes_no_model_call_and_cannot_be_repeated(workspace, monkeypatch):
    generate_and_accept(workspace, MODULES)

    def no_model(*args, **kwargs):
        raise AssertionError("final assembly must not call the model")

    monkeypatch.setattr(LLMGateway, "complete", no_model)                     # any model call would fail
    monkeypatch.setattr(LLMGateway, "complete_structured", no_model)
    outcome = submit_code_proposal(workspace)
    assert outcome.version == 1 and code_state(workspace) == ArtifactState.IN_REVIEW
    with pytest.raises(AssemblyError, match="not DRAFT"):
        submit_code_proposal(workspace)


def test_final_approval_promotes_all_modules_and_unlocks_testing(workspace):
    generate_and_accept(workspace, MODULES)
    submit_code_proposal(workspace)
    activity = ActivityLog(workspace.events_path)
    orchestrator = Orchestrator(workspace, AgentRunner(None, ToolRegistry(), activity), activity_log=activity)
    outcome = orchestrator.approve("code")
    assert sorted(outcome.applied) == sorted(MODULES)
    assert code_state(workspace) == ArtifactState.APPROVED
    for path, content in MODULES.items():
        assert (workspace.root / path).read_text() == content
        assert path in workspace.load_manifest().files
    assert workspace.staged_files() == []
    assert workspace.load_manifest().blocking_inputs("tests") == []            # P5 unlocked only now
    assert outcome.handoff is not None and outcome.handoff.recipient == "tester"


def test_an_unapproved_design_blocks_the_submission(workspace):
    generate_and_accept(workspace, MODULES)
    manifest = workspace.load_manifest()
    manifest.start_draft("design")
    workspace.save_manifest(manifest)
    with pytest.raises(AssemblyError, match="input\\(s\\) not approved: design"):
        submit_code_proposal(workspace)


def test_assembly_never_crosses_workspaces(tmp_path):
    alpha, beta = make_workspace(tmp_path, "a_alpha"), make_workspace(tmp_path, "b_beta")
    generate_and_accept(alpha, MODULES)
    generate_and_accept(beta, {"src/category.py": CATEGORY})
    assert check_assembly(alpha).ready and not check_assembly(beta).ready
    submit_code_proposal(alpha)
    assert code_state(alpha) == ArtifactState.IN_REVIEW and code_state(beta) == ArtifactState.DRAFT
    assert beta.staged_files() == ["src/category.py"]
    