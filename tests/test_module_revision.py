"""Request changes and regenerate only that module (Step B, generator). Scripted model; no network, nothing executed."""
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
from finagent.orchestrator.module_generation import (
    MAX_FEEDBACK_CHARS,
    ModuleGenerationError,
    ModuleGenerator,
    accepted_paths,
    changes_requested,
)
from finagent.tools.registry import ToolRegistry

CATEGORY = 'from enum import Enum\n\n\nclass Category(Enum):\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
CATEGORY_V1 = 'class Category:\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
EXPENSE = ('from decimal import Decimal\n\nfrom src.category import Category\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def __init__(self, amount: Decimal, category: Category) -> None:\n'
           '        self.amount = amount\n        self.category = category\n')
EXPENSE_V2 = EXPENSE + '\n    def is_large(self) -> bool:\n        """REQ-001."""\n        return self.amount > Decimal("100")\n'
FEEDBACK = "Use a Python Enum for Category and keep FOOD and RENT explicit."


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


def stage(workspace, path, content):
    generator(workspace, ScriptedClient([final(path, content)])).generate_next()


def sent_back(workspace):
    """Category generated as v1 and sent back with feedback."""
    stage(workspace, "src/category.py", CATEGORY_V1)
    return generator(workspace).request_changes("src/category.py", FEEDBACK)


@pytest.fixture
def workspace(tmp_path):
    return make_workspace(tmp_path)


# ---------- request changes ----------

@pytest.mark.parametrize("feedback", ["", "   \n  ", "x" * (MAX_FEEDBACK_CHARS + 1)])
def test_feedback_is_required_and_bounded(workspace, feedback):
    stage(workspace, "src/category.py", CATEGORY_V1)
    with pytest.raises(ModuleGenerationError, match="describe the changes|feedback is limited"):
        generator(workspace).request_changes("src/category.py", feedback)
    assert changes_requested(workspace) == {}
    assert generator(workspace).pending_paths() == ["src/category.py"]       # still in review


def test_request_changes_keeps_the_source_records_feedback_and_calls_no_model(workspace):
    stage(workspace, "src/category.py", CATEGORY_V1)
    idle = ScriptedClient()
    outcome = generator(workspace, idle).request_changes("src/category.py", f"  {FEEDBACK}  ")
    assert (outcome.path, outcome.position, outcome.total_modules) == ("src/category.py", 1, 3)
    assert outcome.previous == "module_history/src/category.py.r1"
    assert idle.calls == []                                                   # no model call
    assert (workspace.root / outcome.previous).read_text() == CATEGORY_V1     # previous version preserved
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY_V1  # still shown for review
    assert workspace.staged_files() == ["src/category.py"]                    # history is not in the proposal
    review = changes_requested(Workspace.open(workspace.root))["src/category.py"]  # persisted
    assert (review.feedback, review.previous) == (FEEDBACK, outcome.previous)
    gen = generator(workspace)
    assert gen.pending_paths() == [] and gen.needs_changes_paths(gen.plan()) == ["src/category.py"]
    assert accepted_paths(workspace) == set()
    assert workspace.load_manifest().state_of("code") == ArtifactState.DRAFT


@pytest.mark.parametrize("path, message", [
    ("src/expense.py", "src/expense.py is not waiting for review"),
    ("src/unplanned.py", "src/unplanned.py is not a module of the approved design"),
])
def test_only_the_module_in_review_can_be_sent_back(workspace, path, message):
    stage(workspace, "src/category.py", CATEGORY_V1)
    with pytest.raises(ModuleGenerationError, match=message):
        generator(workspace).request_changes(path, FEEDBACK)
    assert changes_requested(workspace) == {}


def test_an_accepted_module_cannot_be_sent_back(workspace):
    stage(workspace, "src/category.py", CATEGORY)
    generator(workspace).accept_module("src/category.py")
    with pytest.raises(ModuleGenerationError, match="src/category.py is not waiting for review"):
        generator(workspace).request_changes("src/category.py", FEEDBACK)
    assert accepted_paths(workspace) == {"src/category.py"}


def test_the_next_module_waits_until_the_module_is_regenerated(workspace):
    sent_back(workspace)
    idle = ScriptedClient()
    with pytest.raises(ModuleGenerationError, match="src/category.py needs changes; regenerate it"):
        generator(workspace, idle).generate_next()
    assert idle.calls == []


# ---------- regenerate ----------

def test_regeneration_rewrites_only_that_module_with_feedback_and_previous_source(workspace):
    sent_back(workspace)
    client = ScriptedClient([final("src/category.py", CATEGORY)])
    outcome = generator(workspace, client).regenerate_module("src/category.py")
    assert (outcome.status, outcome.staged, outcome.module.position) == ("staged", "src/category.py", 1)
    message = client.calls[0]["messages"][-1]["content"]
    assert "## Previous implementation of src/category.py (sent back by the developer)" in message
    assert "class Category:\n" in message                                       # the rejected version
    assert f"## Developer feedback to address\n{FEEDBACK}" in message
    assert "Revise module 1 of 3: src/category.py" in message
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY  # the revision is staged
    assert (workspace.root / "module_history/src/category.py.r1").read_text() == CATEGORY_V1  # kept
    gen = generator(workspace)
    assert gen.pending_paths() == ["src/category.py"]                         # needs a new human decision
    assert gen.needs_changes_paths(gen.plan()) == [] and accepted_paths(workspace) == set()
    assert workspace.load_manifest().state_of("code") == ArtifactState.DRAFT
    gen.accept_module("src/category.py")
    assert accepted_paths(workspace) == {"src/category.py"}


def test_earlier_accepted_modules_are_untouched_by_a_revision(workspace):
    stage(workspace, "src/category.py", CATEGORY)
    generator(workspace).accept_module("src/category.py")
    stage(workspace, "src/expense.py", EXPENSE)
    generator(workspace).request_changes("src/expense.py", "Add an is_large() helper for amounts over 100 CHF.")
    client = ScriptedClient([final("src/expense.py", EXPENSE_V2)])
    generator(workspace, client).regenerate_module("src/expense.py")
    assert "## Accepted source of src/category.py" in client.calls[0]["messages"][-1]["content"]
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY
    assert accepted_paths(workspace) == {"src/category.py"}
    assert generator(workspace).pending_paths() == ["src/expense.py"]


def test_a_failed_regeneration_keeps_the_previous_source_and_the_feedback(workspace):
    sent_back(workspace)
    broken = final("src/category.py", "class Category(Enum:\n")
    outcome = generator(workspace, ScriptedClient([broken, broken, broken])).regenerate_module("src/category.py")
    assert outcome.status == "failed"
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY_V1
    assert changes_requested(workspace)["src/category.py"].feedback == FEEDBACK
    retry = generator(workspace, ScriptedClient([final("src/category.py", CATEGORY)])).regenerate_module(
        "src/category.py")
    assert retry.status == "staged"


@pytest.mark.parametrize("wrong_path", ["src/expense.py", "../escape.py"])
def test_a_revision_at_another_path_is_never_staged(workspace, wrong_path):
    sent_back(workspace)
    wrong = final(wrong_path, CATEGORY)
    outcome = generator(workspace, ScriptedClient([wrong, wrong, wrong])).regenerate_module("src/category.py")
    assert outcome.status == "failed" and workspace.staged_files() == ["src/category.py"]
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY_V1


def test_only_a_module_sent_back_can_be_regenerated(workspace):
    stage(workspace, "src/category.py", CATEGORY_V1)
    idle = ScriptedClient()
    with pytest.raises(ModuleGenerationError, match="src/category.py has no requested changes"):
        generator(workspace, idle).regenerate_module("src/category.py")
    assert idle.calls == []


def test_a_second_round_keeps_both_previous_versions(workspace):
    sent_back(workspace)
    generator(workspace, ScriptedClient([final("src/category.py", CATEGORY + "# v2\n")])).regenerate_module(
        "src/category.py")
    second = generator(workspace).request_changes("src/category.py", "Remove the trailing comment.")
    assert second.previous == "module_history/src/category.py.r2"
    assert (workspace.root / "module_history/src/category.py.r1").read_text() == CATEGORY_V1
    assert (workspace.root / second.previous).read_text() == CATEGORY + "# v2\n"
    client = ScriptedClient([final("src/category.py", CATEGORY)])
    generator(workspace, client).regenerate_module("src/category.py")
    assert "Remove the trailing comment." in client.calls[0]["messages"][-1]["content"]


def test_change_requests_never_cross_workspaces(tmp_path):
    alpha, beta = make_workspace(tmp_path, "a_alpha"), make_workspace(tmp_path, "b_beta")
    sent_back(alpha)
    stage(beta, "src/category.py", CATEGORY_V1)
    assert set(changes_requested(alpha)) == {"src/category.py"} and changes_requested(beta) == {}
    assert generator(beta).pending_paths() == ["src/category.py"]
    assert not (beta.root / "module_history").exists()
    

def test_several_modules_sent_back_are_named_with_a_plural_instruction():
    """Audit, December 2026 (live P7 run): a change sent nine modules back and P4 said "src/a.py, ..., src/app.py
    needs changes; regenerate it first"."""
    from types import SimpleNamespace
    from finagent.ui.modules import blocked_reason
    progress = SimpleNamespace(in_review=[], needs_changes=["src/a.py", "src/b.py"], complete=False, tasks=[1, 2])
    assert blocked_reason(progress, [], False) == ("2 modules need changes (src/a.py, src/b.py); regenerate them one "
                                                   "at a time first, starting with the one shown.")
    progress.needs_changes = ["src/a.py"]
    assert blocked_reason(progress, [], False) == "src/a.py needs changes; regenerate it first."
