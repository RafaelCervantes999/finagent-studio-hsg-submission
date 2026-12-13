"""Request changes and Regenerate module in the real app.py (Step B, interface). Scripted model; no network."""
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
from finagent.orchestrator.module_generation import ModuleGenerator, accepted_paths, changes_requested
from finagent.tools.registry import ToolRegistry
from finagent.ui import session

APP = Path(__file__).resolve().parents[1] / "app.py"
CATEGORY = 'from enum import Enum\n\n\nclass Category(Enum):\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
CATEGORY_V1 = 'class Category:\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
EXPENSE = ('from decimal import Decimal\n\nfrom src.category import Category\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def __init__(self, amount: Decimal, category: Category) -> None:\n'
           '        self.amount = amount\n        self.category = category\n')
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


def stage(workspace, path, content):
    """Stage a generated module directly through the real generator (outside the app)."""
    client = ScriptedClient([final(path, content)])
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir)
    activity = ActivityLog(workspace.events_path)
    ModuleGenerator(workspace, AgentRunner(gateway, ToolRegistry(), activity), activity).generate_next()


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    yield tmp_path / "workspaces"
    session.set_client_factory(None)


def use_model(replies=()):
    client = ScriptedClient(replies)
    session.set_client_factory(lambda: client)
    return client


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


def send_feedback(app, text):
    app.text_area(key="comment_module_feedback").input(text)
    app.button(key="request_changes").click().run()
    assert not app.exception


# ---------- request changes ----------

def test_a_module_in_review_offers_accept_and_request_changes(root):
    stage(make_workspace(root), "src/category.py", CATEGORY_V1)
    use_model()
    keys = buttons(open_p4())
    assert {"accept_module", "request_changes"} <= set(keys) and "regenerate_module" not in keys


def test_empty_feedback_is_refused_and_nothing_changes(root):
    workspace = make_workspace(root)
    stage(workspace, "src/category.py", CATEGORY_V1)
    client = use_model()
    app = open_p4()
    send_feedback(app, "   ")
    assert any("Could not request changes: describe the changes you want" in box.value for box in app.error)
    assert changes_requested(workspace) == {} and client.calls == []
    assert "accept_module" in buttons(app)                                    # still in review


def test_feedback_marks_needs_changes_without_any_model_call(root):
    workspace = make_workspace(root)
    stage(workspace, "src/category.py", CATEGORY_V1)
    client = use_model()
    app = open_p4()
    send_feedback(app, FEEDBACK)
    assert client.calls == []
    assert any("Saved your feedback on module 1 of 3: src/category.py." in box.value for box in app.success)
    html = markdown(app)
    assert re.search(r'<span class="fa-mstatus fa-ms-needs_changes"><svg[^>]*>.*?</svg>Needs changes</span>'
                     r'<span class="fa-mod-path">src/category.py</span>', html)
    assert "Module 1 of 3: src/category.py (class Category), needs changes" in html
    assert f"Your feedback (round 1): {FEEDBACK}" in html
    keys = buttons(app)
    assert "regenerate_module" in keys and "accept_module" not in keys and "request_changes" not in keys
    assert keys["generate_module"].disabled
    assert "src/category.py needs changes; regenerate it first." in [c.value for c in app.caption]
    assert (workspace.root / "module_history/src/category.py.r1").read_text() == CATEGORY_V1
    assert workspace.load_manifest().state_of("code") == ArtifactState.DRAFT


# ---------- regenerate ----------

def test_regenerate_shows_the_revision_and_asks_for_a_new_decision(root):
    workspace = make_workspace(root)
    stage(workspace, "src/category.py", CATEGORY_V1)
    client = use_model([final("src/category.py", CATEGORY)])
    app = open_p4()
    send_feedback(app, FEEDBACK)
    app.button(key="regenerate_module").click().run()
    assert not app.exception
    assert len(client.calls) == 1
    assert FEEDBACK in client.calls[0]["messages"][-1]["content"]
    assert any("The Developer revised module 1 of 3: src/category.py" in box.value for box in app.success)
    assert "Module 1 of 3: src/category.py (class Category), waiting for your review" in markdown(app)
    keys = buttons(app)
    assert {"accept_module", "request_changes"} <= set(keys) and "regenerate_module" not in keys
    labels = [expander.label for expander in app.expander]
    assert "Revision history: src/category.py, round 1" in labels
    code_blocks = [(block.language, block.value) for block in app.code]
    assert ("python", CATEGORY_V1.rstrip("\n")) in code_blocks              # previous version
    assert ("python", CATEGORY.rstrip("\n")) in code_blocks                 # revised version
    diffs = [value for language, value in code_blocks if language == "diff" and value.startswith("--- previous/")]
    assert len(diffs) == 1 and "+from enum import Enum" in diffs[0]
    assert accepted_paths(workspace) == set()                                # not accepted automatically
    assert workspace.load_manifest().state_of("code") == ArtifactState.DRAFT


def test_full_cycle_request_regenerate_accept_then_next_module(root):
    workspace = make_workspace(root)
    stage(workspace, "src/category.py", CATEGORY_V1)
    client = use_model([final("src/category.py", CATEGORY), final("src/expense.py", EXPENSE)])
    app = open_p4()
    send_feedback(app, FEEDBACK)
    app.button(key="regenerate_module").click().run()
    app.button(key="accept_module").click().run()
    assert accepted_paths(workspace) == {"src/category.py"}
    assert not buttons(app)["generate_module"].disabled
    app.button(key="generate_module").click().run()
    assert not app.exception
    assert len(client.calls) == 2
    assert "Module 2 of 3: src/expense.py (class Expense), waiting for your review" in markdown(app)
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY  # accepted revision untouched
    assert workspace.load_manifest().state_of("code") == ArtifactState.DRAFT


def test_a_failed_regeneration_keeps_feedback_and_offers_a_retry(root):
    workspace = make_workspace(root)
    stage(workspace, "src/category.py", CATEGORY_V1)
    broken = final("src/category.py", "class Category(Enum:\n")
    use_model([broken, broken, broken])
    app = open_p4()
    send_feedback(app, FEEDBACK)
    app.button(key="regenerate_module").click().run()
    assert any("Regenerating module 1 of 3: src/category.py failed" in box.value for box in app.error)
    assert "regenerate_module" in buttons(app)
    assert (workspace.staging_dir / "src/category.py").read_text() == CATEGORY_V1
    assert changes_requested(workspace)["src/category.py"].feedback == FEEDBACK


# ---------- isolation ----------

def test_feedback_and_history_stay_in_their_workspace(root):
    alpha = make_workspace(root, "a_alpha", "Alpha Expenses")
    beta = make_workspace(root, "b_beta", "Beta Expenses")
    stage(alpha, "src/category.py", CATEGORY_V1)
    stage(beta, "src/category.py", CATEGORY)
    use_model()
    app = open_p4()
    app.text_area(key="comment_module_feedback").input("Alpha-only feedback text")
    app.main.selectbox(key="workspace").set_value("b_beta").run()             # typed, not sent: must not travel
    app.radio(key="phase").set_value("P4").run()
    assert app.text_area(key="comment_module_feedback").value in ("", None)
    app.main.selectbox(key="workspace").set_value("a_alpha").run()
    app.radio(key="phase").set_value("P4").run()
    send_feedback(app, FEEDBACK)
    app.main.selectbox(key="workspace").set_value("b_beta").run()
    app.radio(key="phase").set_value("P4").run()
    assert not app.exception
    page = markdown(app) + " ".join(expander.label for expander in app.expander)
    assert FEEDBACK not in page and "NEEDS CHANGES" not in page and "Revision history" not in page
    assert "accept_module" in buttons(app) and "regenerate_module" not in buttons(app)
    assert changes_requested(beta) == {} and not (beta.root / "module_history").exists()
    