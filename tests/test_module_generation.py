"""Module-by-module generation: one planned module per Developer call, validated and staged.

Real workspace, manifest, runner and gateway; scripted model. No network, nothing generated is executed."""
import json
import os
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
from finagent.orchestrator.module_generation import (
    MODULE_MAX_STEPS,
    MODULE_MAX_TOKENS,
    ModuleGenerationError,
    ModuleGenerator,
    module_context,
    module_spec,
)
from finagent.orchestrator.module_plan import build_module_plan
from finagent.tools.registry import ToolRegistry

CATEGORY = 'from enum import Enum\n\n\nclass Category(Enum):\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
EXPENSE = ('from decimal import Decimal\n\nfrom src.category import Category\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def __init__(self, amount: Decimal, category: Category) -> None:\n'
           '        self.amount = amount\n        self.category = category\n')


def final(files, summary="module"):
    return {"action": "final", "summary": summary, "result": {"files": files}}


def file(path, content):
    return {"path": path, "content": content}


class ScriptedClient:
    def __init__(self, replies):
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
         "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]},
        {"id": "REQ-002", "title": "Monthly budget", "statement": "The system shall warn when a budget is exceeded.",
         "acceptance": [{"given": "a 100 CHF budget", "when": "101 CHF is spent", "then": "a warning is shown"}]},
    ]}))
    workspace.save_design(DesignModel.model_validate({"project": "P", "classes": [
        {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": ["REQ-002"],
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


def approve_module(workspace, path, content):
    """Simulate an earlier approved module: the file is in the workspace and recorded in the manifest."""
    target = workspace.root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    manifest = workspace.load_manifest()
    manifest.record_file(path, file_sha256(target))
    workspace.save_manifest(manifest)


def generator(workspace, client):
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir)
    activity = ActivityLog(workspace.events_path)
    return ModuleGenerator(workspace, AgentRunner(gateway, ToolRegistry(), activity), activity)


def user_message(client, call=0):
    return client.calls[call]["messages"][-1]["content"]


def module_events(workspace, action):
    return [e for e in ActivityLog(workspace.events_path).read() if e.event == "decision" and e.action == action]


@pytest.fixture
def workspace(tmp_path):
    return make_workspace(tmp_path)


# ---------- the happy path ----------

def test_the_first_planned_module_is_generated_and_staged_alone(workspace):
    client = ScriptedClient([final([file("src/category.py", CATEGORY)])])
    outcome = generator(workspace, client).generate_next()
    assert (outcome.status, outcome.staged, outcome.module.position, outcome.total_modules) == (
        "staged", "src/category.py", 1, 3)
    assert workspace.staged_files() == ["src/category.py"]
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY
    assert not (workspace.root / "src/category.py").exists()                     # nothing applied
    manifest = workspace.load_manifest()
    assert manifest.state_of("code") == ArtifactState.DRAFT                      # no premature approval
    assert manifest.state_of("requirements") == manifest.state_of("design") == ArtifactState.APPROVED
    assert len(client.calls) == 1 and client.calls[0]["max_tokens"] == MODULE_MAX_TOKENS
    assert len(module_events(workspace, "module_staged")) == 1


def test_the_next_module_follows_approved_ones_and_sees_their_source(workspace):
    approve_module(workspace, "src/category.py", CATEGORY)
    client = ScriptedClient([final([file("src/expense.py", EXPENSE)])])
    outcome = generator(workspace, client).generate_next()
    assert (outcome.status, outcome.staged, outcome.module.position) == ("staged", "src/expense.py", 2)
    message = user_message(client)
    assert "## Approved source of src/category.py" in message and 'FOOD = "FOOD"' in message
    assert (workspace.root / "src/category.py").read_text() == CATEGORY      # the approved module is untouched


# ---------- module-specific context and prompt ----------

def test_the_context_contains_only_this_module_and_its_dependencies(workspace):
    model, document = workspace.load_design(), workspace.load_requirements()
    plan = build_module_plan(model)
    context = module_context(workspace, model, document, plan, plan.task_for("src/expense.py"))
    assert "## Module to implement\n2 of 3: src/expense.py (class Expense, layer domain)" in context
    assert '"id": "CLS-Expense"' in context and "## Dependency interface: Category" in context
    assert "values: FOOD, RENT" in context
    assert '"id": "REQ-001"' in context and "12.50 CHF is added" in context
    assert "CLS-ExpenseService" not in context and "REQ-002" not in context  # nothing from other modules



def test_the_context_lists_every_design_class_and_the_interface_of_classes_named_in_this_design(tmp_path):
    # Found in End-to-End Trial #1: ExpenseFilter's design said "raises ValidationError", but ValidationError was
    # neither a relation nor a type, so the Developer never saw it and defined a second ValidationError class.
    workspace = make_workspace(tmp_path)
    model = workspace.load_design()
    data = json.loads(model.to_json())
    data["classes"].append({"id": "CLS-ValidationError", "name": "ValidationError", "kind": "class",
                            "attributes": [{"name": "message", "type": "str"}]})
    data["classes"][1]["methods"] = [{"name": "check", "returns": "None",
                                      "description": "Raises ValidationError when the amount is negative"}]
    model = DesignModel.model_validate(data)
    plan = build_module_plan(model)
    context = module_context(workspace, model, workspace.load_requirements(), plan, plan.task_for("src/expense.py"))
    assert "ValidationError: src/validation_error.py (class, domain)" in context
    assert "ExpenseService: src/expense_service.py (class, service)" in context
    assert ("## Interface of ValidationError, named in this class's design (import it from src.validation_error)"
            "\nclass ValidationError (domain) in src/validation_error.py\n  message: str") in context
    assert "## Dependency interface: Category" in context
    assert "Never define a class with the name of another design class" in module_spec(plan.tasks[0]).system_prompt

def test_the_prompt_lists_no_unregistered_tools_and_demands_one_complete_file(workspace):
    task = build_module_plan(workspace.load_design()).task_for("src/category.py")
    prompt = module_spec(task).system_prompt
    for unregistered in ("stage_write", "conformance_check", "safety_scan", "fin_lint"):
        assert unregistered not in prompt
    assert "exactly one module per reply" in prompt and "No placeholders" in prompt
    assert module_spec(task).tools == ()


# ---------- validation ----------

def test_a_reply_with_extra_files_is_corrected_and_only_the_planned_file_is_staged(workspace):
    client = ScriptedClient([
        final([file("src/category.py", CATEGORY), file("src/expense.py", EXPENSE)]),
        final([file("src/category.py", CATEGORY)]),
    ])
    outcome = generator(workspace, client).generate_next()
    assert outcome.status == "staged" and workspace.staged_files() == ["src/category.py"]
    assert "must contain exactly one file, src/category.py" in user_message(client, 1)


def test_invalid_python_is_never_staged(workspace):
    broken = final([file("src/category.py", "class Category(Enum:\n    FOOD = 1\n")])
    client = ScriptedClient([broken] * MODULE_MAX_STEPS)
    outcome = generator(workspace, client).generate_next()
    assert outcome.status == "failed" and f"no final answer after {MODULE_MAX_STEPS} steps" in outcome.error
    assert "src/category.py is not valid Python: line 1" in user_message(client, 1)
    assert workspace.staged_files() == [] and len(client.calls) == MODULE_MAX_STEPS
    assert workspace.load_manifest().state_of("code") == ArtifactState.DRAFT
    assert len(module_events(workspace, "module_failed")) == 1


@pytest.mark.parametrize("path", ["src/other.py", "../escape.py", "tests/test_category.py"])
def test_wrong_or_unsafe_paths_are_never_staged(workspace, path):
    wrong = final([file(path, CATEGORY)])
    outcome = generator(workspace, ScriptedClient([wrong, wrong, wrong])).generate_next()
    assert outcome.status == "failed"
    assert workspace.staged_files() == [] and not (workspace.root.parent / "escape.py").exists()


def test_a_symlinked_staging_folder_is_refused(workspace, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    workspace.staging_dir.mkdir(parents=True, exist_ok=True)
    os.symlink(outside, workspace.staging_dir / "src")
    outcome = generator(workspace, ScriptedClient([final([file("src/category.py", CATEGORY)])])).generate_next()
    assert outcome.status == "failed" and "refused to stage" in outcome.error
    assert "symbolic links are not reviewed" in outcome.error
    assert list(outside.iterdir()) == []


# ---------- gates ----------

def test_a_module_waiting_for_review_blocks_the_next_one_without_a_model_call(workspace):
    generator(workspace, ScriptedClient([final([file("src/category.py", CATEGORY)])])).generate_next()
    idle = ScriptedClient([])
    with pytest.raises(ModuleGenerationError, match="src/category.py is waiting for your review"):
        generator(workspace, idle).generate_next()
    assert idle.calls == []


def test_unapproved_design_and_a_pending_full_proposal_are_refused(tmp_path):
    workspace = make_workspace(tmp_path)
    manifest = workspace.load_manifest()
    manifest.start_draft("design")                                           # design back in draft
    workspace.save_manifest(manifest)
    with pytest.raises(ModuleGenerationError, match="input\\(s\\) not approved: design"):
        generator(workspace, ScriptedClient([])).generate_next()

    reviewing = make_workspace(tmp_path, "s2")
    manifest = reviewing.load_manifest()
    manifest.start_draft("code")
    manifest.submit_for_review("code")
    reviewing.save_manifest(manifest)
    with pytest.raises(ModuleGenerationError, match="complete code proposal is waiting for review"):
        generator(reviewing, ScriptedClient([])).generate_next()


def test_when_every_module_is_approved_the_plan_is_complete(workspace):
    for path, content in (("src/category.py", CATEGORY), ("src/expense.py", EXPENSE),
                          ("src/expense_service.py", "class ExpenseService:\n    pass\n")):
        approve_module(workspace, path, content)
    before = workspace.load_manifest()
    idle = ScriptedClient([])
    outcome = generator(workspace, idle).generate_next()
    assert (outcome.status, outcome.total_modules, outcome.module) == ("complete", 3, None)
    assert idle.calls == [] and workspace.load_manifest() == before


def test_each_workspace_generates_only_its_own_modules(tmp_path):
    alpha, beta = make_workspace(tmp_path, "a_alpha"), make_workspace(tmp_path, "b_beta")
    generator(alpha, ScriptedClient([final([file("src/category.py", CATEGORY)])])).generate_next()
    assert alpha.staged_files() == ["src/category.py"] and beta.staged_files() == []
    assert beta.load_manifest().state_of("code") is None
    