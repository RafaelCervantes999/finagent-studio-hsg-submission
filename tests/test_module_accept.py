"""Module-level acceptance (Step A): accept the module in review, keep its source, unlock the next module.

Real workspace, manifest, runner, gateway and app.py (AppTest); scripted model. No network, nothing executed."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.module_generation import ModuleGenerationError, ModuleGenerator, accepted_paths
from finagent.tools.registry import ToolRegistry
from finagent.ui import session
from finagent.ui.modules import module_progress

APP = Path(__file__).resolve().parents[1] / "app.py"
CATEGORY = 'from enum import Enum\n\n\nclass Category(Enum):\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
EXPENSE = ('from decimal import Decimal\n\nfrom src.category import Category\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def __init__(self, amount: Decimal, category: Category) -> None:\n'
           '        self.amount = amount\n        self.category = category\n')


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


def make_workspace(root, slug="s1", project="Personal Expense Tracker"):
    workspace = Workspace.create(root / slug, project)
    workspace.save_requirements(RequirementsDocument.model_validate({"project": project, "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
         "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]}]}))
    workspace.save_design(DesignModel.model_validate({"project": project, "classes": [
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


def stage_first_module(workspace):
    generator(workspace, ScriptedClient([final("src/category.py", CATEGORY)])).generate_next()


@pytest.fixture
def workspace(tmp_path):
    return make_workspace(tmp_path)


# ---------- the generator ----------

def test_accepting_keeps_the_source_staged_records_it_and_unlocks_the_next_module(workspace):
    stage_first_module(workspace)
    idle = ScriptedClient()
    outcome = generator(workspace, idle).accept_module("src/category.py")
    assert (outcome.path, outcome.position, outcome.total_modules, outcome.next_module) == (
        "src/category.py", 1, 3, "src/expense.py")
    assert idle.calls == []                                                   # no model call
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY  # source preserved, unchanged
    assert not (workspace.root / "src/category.py").exists()                   # not applied to the workspace
    assert accepted_paths(workspace) == {"src/category.py"}
    assert generator(workspace).pending_paths() == []
    manifest = workspace.load_manifest()
    assert manifest.state_of("code") == ArtifactState.DRAFT                    # no phase approval
    assert manifest.state_of("requirements") == manifest.state_of("design") == ArtifactState.APPROVED


def test_the_next_module_is_generated_with_the_accepted_source_as_context(workspace):
    stage_first_module(workspace)
    generator(workspace).accept_module("src/category.py")
    client = ScriptedClient([final("src/expense.py", EXPENSE)])
    outcome = generator(workspace, client).generate_next()
    assert (outcome.status, outcome.staged, outcome.module.position) == ("staged", "src/expense.py", 2)
    message = client.calls[0]["messages"][-1]["content"]
    assert "## Accepted source of src/category.py" in message and 'FOOD = "FOOD"' in message
    assert sorted(workspace.staged_files()) == ["src/category.py", "src/expense.py"]
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY  # earlier acceptance intact
    assert accepted_paths(workspace) == {"src/category.py"}


def test_acceptance_survives_a_restart(workspace):
    stage_first_module(workspace)
    generator(workspace).accept_module("src/category.py")
    reopened = Workspace.open(workspace.root)                                  # a new process would do this
    assert accepted_paths(reopened) == {"src/category.py"}
    assert module_progress(reopened).status == {"src/category.py": "accepted", "src/expense.py": "next",
                                                "src/expense_service.py": "pending"}


def test_an_acceptance_is_void_if_the_staged_source_changes_afterwards(workspace):
    stage_first_module(workspace)
    generator(workspace).accept_module("src/category.py")
    workspace.stage("src/category.py", CATEGORY + "# edited after acceptance\n")
    assert accepted_paths(workspace) == set()
    assert generator(workspace).pending_paths() == ["src/category.py"]         # needs a new review


@pytest.mark.parametrize("path, message", [
    ("src/expense.py", "src/expense.py is not waiting for review"),
    ("src/unplanned.py", "src/unplanned.py is not a module of the approved design"),
])
def test_only_the_module_in_review_can_be_accepted(workspace, path, message):
    stage_first_module(workspace)
    with pytest.raises(ModuleGenerationError, match=message):
        generator(workspace).accept_module(path)
    assert accepted_paths(workspace) == set()


def test_invalid_python_cannot_be_accepted_and_nothing_is_accepted_twice(workspace):
    workspace.stage("src/category.py", "class Category(Enum:\n")
    with pytest.raises(ModuleGenerationError, match="is not valid Python and cannot be accepted"):
        generator(workspace).accept_module("src/category.py")
    workspace.stage("src/category.py", CATEGORY)
    generator(workspace).accept_module("src/category.py")
    with pytest.raises(ModuleGenerationError, match="src/category.py is not waiting for review"):
        generator(workspace).accept_module("src/category.py")


def test_modules_cannot_be_accepted_while_the_final_proposal_is_in_review(workspace):
    workspace.stage("src/category.py", CATEGORY)
    manifest = workspace.load_manifest()
    manifest.start_draft("code")
    manifest.submit_for_review("code")
    workspace.save_manifest(manifest)
    with pytest.raises(ModuleGenerationError, match="complete code proposal is waiting for review"):
        generator(workspace).accept_module("src/category.py")


def test_acceptance_never_crosses_workspaces(tmp_path):
    alpha, beta = make_workspace(tmp_path, "a_alpha"), make_workspace(tmp_path, "b_beta")
    stage_first_module(alpha)
    stage_first_module(beta)
    generator(alpha).accept_module("src/category.py")
    assert accepted_paths(alpha) == {"src/category.py"} and accepted_paths(beta) == set()
    assert generator(beta).pending_paths() == ["src/category.py"]


# ---------- the real app ----------

@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    yield tmp_path / "workspaces"
    session.set_client_factory(None)


def open_p4():
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    app.radio(key="phase").set_value("P4").run()
    assert not app.exception
    return app


def buttons(app):
    return {button.key: button for button in app.button}


def markdown(app):
    return " ".join(block.value for block in app.markdown)


def test_accept_module_in_the_app_marks_it_accepted_and_enables_the_next_module(root):
    workspace = make_workspace(root)
    stage_first_module(workspace)
    idle = ScriptedClient()
    session.set_client_factory(lambda: idle)
    app = open_p4()
    assert "accept_module" in buttons(app) and buttons(app)["generate_module"].disabled
    app.button(key="accept_module").click().run()
    assert not app.exception
    assert any("Accepted module 1 of 3: src/category.py. Next: src/expense.py." in box.value for box in app.success)
    html = markdown(app)
    assert re.search(r'<span class="fa-mstatus fa-ms-accepted"><svg[^>]*>.*?</svg>Accepted</span>'
                     r'<span class="fa-mod-path">src/category.py</span>', html)
    assert "Module 2 of 3: src/expense.py (class Expense), next to generate" in html
    keys = buttons(app)
    assert "accept_module" not in keys and not keys["generate_module"].disabled
    assert "approve" not in keys and "reject" not in keys                     # no phase review yet
    assert workspace.load_manifest().state_of("code") == ArtifactState.DRAFT
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY
    assert idle.calls == []


def test_generate_accept_generate_runs_end_to_end_in_the_app(root):
    workspace = make_workspace(root)
    client = ScriptedClient([final("src/category.py", CATEGORY), final("src/expense.py", EXPENSE)])
    session.set_client_factory(lambda: client)
    app = open_p4()
    app.button(key="generate_module").click().run()
    app.button(key="accept_module").click().run()
    app.button(key="generate_module").click().run()
    assert not app.exception
    assert len(client.calls) == 2
    assert "Module 2 of 3: src/expense.py (class Expense), waiting for your review" in markdown(app)
    assert sorted(workspace.staged_files()) == ["src/category.py", "src/expense.py"]
    assert accepted_paths(workspace) == {"src/category.py"}
    assert workspace.load_manifest().state_of("code") == ArtifactState.DRAFT
    

def test_module_counts_use_one_vocabulary_for_accepted_and_approved_modules():
    """December 2026 browser journey (P7 code revision): the list showed accepted modules as APPROVED, the head said
    "All 32 modules are approved" before the final approval, and Submit counted "13 accepted modules"."""
    from finagent.orchestrator.module_plan import ModuleTask
    from finagent.ui.modules import STATUS_LABELS, ModuleProgress, blocked_reason, module_counts, module_progress_html

    tasks = [ModuleTask(position=i, path=f"src/m{i}.py", class_name=f"M{i}", class_id=f"CLS-M{i}",
                        layer="domain")
             for i in (1, 2, 3)]
    mixed = ModuleProgress(tasks=tasks, status={"src/m1.py": "accepted", "src/m2.py": "approved",
                                                "src/m3.py": "approved"})
    assert STATUS_LABELS["accepted"] == "ACCEPTED" and STATUS_LABELS["approved"] == "APPROVED"
    assert module_counts(mixed) == "all 3 modules are ready: 1 accepted in this round, 2 approved and unchanged"
    assert "All 3 modules are ready: 1 accepted in this round, 2 approved and unchanged: submit the code for final " \
           "review." in module_progress_html(mixed)
    assert blocked_reason(mixed, [], False).endswith("Submit the code for final review.")
    approved = mixed.model_copy(update={"status": {t.path: "approved" for t in tasks}})
    assert module_counts(approved) == "all 3 modules are approved" and "All 3 modules are approved." in \
        module_progress_html(approved)
    accepted = mixed.model_copy(update={"status": {t.path: "accepted" for t in tasks}})
    assert module_counts(accepted) == "all 3 modules are accepted"


def test_the_next_line_names_the_p4_step_of_the_module_that_waits(root):
    """December 2026 browser journey: during module generation the header always said "generate the next module, or
    submit the code once every module is accepted", also while a module waited for review."""
    workspace = make_workspace(root)
    stage_first_module(workspace)
    session.set_client_factory(lambda: ScriptedClient())
    app = open_p4()
    nexts = [box.value for box in app.info if box.value.startswith("Next:")]
    assert nexts == ["Next: Continue the code in P4: review src/category.py in the Artifact tab (Accept module or "
                     "Request changes)"]
    app.button(key="accept_module").click().run()
    nexts = [box.value for box in app.info if box.value.startswith("Next:")]
    assert nexts == ["Next: Continue the code in P4: generate module 2 of 3, src/expense.py (Generate next module)"]
