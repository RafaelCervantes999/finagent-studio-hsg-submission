"""P4 module-by-module generation in the real app.py (AppTest) with a scripted model. No network, nothing executed."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, file_sha256
from finagent.ui import session
from finagent.ui.modules import blocked_reason, module_progress, module_progress_html

APP = Path(__file__).resolve().parents[1] / "app.py"
CATEGORY = 'from enum import Enum\n\n\nclass Category(Enum):\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'


def final(path, content):
    return {"action": "final", "summary": "module", "result": {"files": [{"path": path, "content": content}]}}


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


def make_workspace(root, slug="s1", project="Personal Expense Tracker"):
    workspace = Workspace.create(root / slug, project)
    workspace.save_requirements(RequirementsDocument.model_validate({"project": project, "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
         "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]}]}))
    workspace.save_design(DesignModel.model_validate({"project": project, "classes": [
        {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": ["REQ-001"],
         "methods": [{"name": "add", "params": [{"name": "expense", "type": "Expense"}], "returns": "None"}]},
        {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"], "rationale": "One recorded <expense>",
         "attributes": [{"name": "category", "type": "Category"}]},
        {"id": "CLS-Category", "name": "Category", "kind": "enum", "values": ["FOOD", "RENT"],
         "rationale": "Fixed expense categories"},
    ]}))
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    workspace.save_manifest(manifest)
    return workspace


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    yield tmp_path / "workspaces"
    session.set_client_factory(None)


def use_model(replies):
    client = ScriptedClient(replies)
    session.set_client_factory(lambda: client)
    return client


def open_phase(code="P4"):
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    app.radio(key="phase").set_value(code).run()
    assert not app.exception
    return app


def markdown(app):
    return " ".join(block.value for block in app.markdown)


def buttons(app):
    return {button.key: button for button in app.button}


# ---------- P4 in the real app ----------

def test_p4_shows_the_next_planned_module_and_no_whole_application_run(root):
    make_workspace(root)
    app = open_phase()
    html = markdown(app)
    assert "Handled by the Developer, one module at a time" in html
    assert "Module 1 of 3: src/category.py (class Category), next to generate" in html
    assert "Fixed expense categories" in html and "One recorded &lt;expense&gt;" in html
    keys = buttons(app)
    assert "generate_module" in keys and not keys["generate_module"].disabled
    assert "run_phase" not in keys and "approve" not in keys and "reject" not in keys


def test_generate_next_module_stages_one_real_file_and_shows_its_source(root):
    workspace = make_workspace(root)
    client = use_model([final("src/category.py", CATEGORY)])
    app = open_phase()
    app.button(key="generate_module").click().run()
    assert not app.exception
    assert any("generated module 1 of 3: src/category.py" in box.value for box in app.success)
    assert ("python", CATEGORY.rstrip("\n")) in [(block.language, block.value) for block in app.code]
    assert "src/category.py · added" in [expander.label for expander in app.expander]
    assert workspace.staged_files() == ["src/category.py"] and len(client.calls) == 1
    assert "Module 1 of 3: src/category.py (class Category), waiting for your review" in markdown(app)


def test_staging_a_module_does_not_approve_or_submit_the_code_phase(root):
    workspace = make_workspace(root)
    use_model([final("src/category.py", CATEGORY)])
    app = open_phase()
    app.button(key="generate_module").click().run()
    assert workspace.load_manifest().state_of("code") == ArtifactState.DRAFT
    assert not (workspace.root / "src" / "category.py").exists()
    keys = buttons(app)
    assert "approve" not in keys and "reject" not in keys
    assert keys["generate_module"].disabled
    assert "src/category.py is waiting for your review in the Artifact tab." in [c.value for c in app.caption]


def test_a_failed_module_is_reported_and_nothing_is_staged(root):
    workspace = make_workspace(root)
    broken = final("src/category.py", "class Category(Enum:\n    FOOD = 1\n")
    use_model([broken, broken, broken])
    app = open_phase()
    app.button(key="generate_module").click().run()
    assert any("Generating module 1 of 3: src/category.py failed" in box.value for box in app.error)
    assert workspace.staged_files() == [] and not buttons(app)["generate_module"].disabled


def test_the_final_proposal_keeps_the_existing_phase_review(root):
    workspace = make_workspace(root)
    manifest = workspace.load_manifest()
    manifest.start_draft("code")
    manifest.submit_for_review("code")
    workspace.save_manifest(manifest)
    workspace.stage("src/category.py", CATEGORY)
    app = open_phase()
    keys = buttons(app)
    assert "approve" in keys and "reject" in keys and keys["generate_module"].disabled
    assert "The complete code proposal is waiting for your final review." in [c.value for c in app.caption]


def test_other_phases_keep_their_run_phase_button(root):
    make_workspace(root)
    for code in ("P1", "P2"):
        keys = buttons(open_phase(code))
        assert "run_phase" in keys and "generate_module" not in keys


def test_switching_workspaces_shows_only_that_workspaces_modules(root):
    alpha = make_workspace(root, "a_alpha", "Alpha Expenses")
    alpha.stage("src/category.py", CATEGORY)
    make_workspace(root, "b_beta", "Beta Invoices")
    app = open_phase()
    assert "waiting for your review" in markdown(app)
    app.main.selectbox(key="workspace").set_value("b_beta").run()
    app.radio(key="phase").set_value("P4").run()
    assert not app.exception
    assert "Module 1 of 3: src/category.py (class Category), next to generate" in markdown(app)
    assert all(block.value != CATEGORY.rstrip("\n") for block in app.code)
    assert not buttons(app)["generate_module"].disabled


# ---------- progress helpers ----------

def test_progress_reports_approved_in_review_next_and_pending(tmp_path):
    workspace = make_workspace(tmp_path)
    target = workspace.root / "src" / "category.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(CATEGORY)
    manifest = workspace.load_manifest()
    manifest.record_file("src/category.py", file_sha256(target))
    workspace.save_manifest(manifest)
    progress = module_progress(workspace)
    assert progress.status == {"src/category.py": "approved", "src/expense.py": "next",
                               "src/expense_service.py": "pending"}
    assert progress.current.path == "src/expense.py" and not progress.complete
    workspace.stage("src/expense.py", "class Expense:\n    pass\n")
    staged = module_progress(workspace)
    assert staged.status["src/expense.py"] == "in_review" and staged.in_review == ["src/expense.py"]
    assert "Module 2 of 3: src/expense.py (class Expense), waiting for your review" in module_progress_html(staged)


def test_blocked_reasons_cover_every_state(tmp_path):
    progress = module_progress(make_workspace(tmp_path))
    assert blocked_reason(progress, [], False) is None
    assert blocked_reason(progress, ["design"], False) == "Waiting for approval of: design"
    assert blocked_reason(None, [], False) == "There is no approved design to implement yet."
    assert blocked_reason(progress, [], True) == "The complete code proposal is waiting for your final review."


# ---------- submitting the assembled proposal for the final P4 review ----------

EXPENSE = ('from src.category import Category\n\n\nclass Expense:\n    """An expense in CHF (REQ-001)."""\n\n'
           '    def __init__(self, category: Category) -> None:\n        self.category = category\n')
SERVICE = ('from src.expense import Expense\n\n\nclass ExpenseService:\n    """Records expenses (REQ-001)."""\n\n'
           '    def __init__(self) -> None:\n        self.expenses: list[Expense] = []\n\n'
           '    def add(self, expense: Expense) -> None:\n        self.expenses.append(expense)\n')
MODULES = {"src/category.py": CATEGORY, "src/expense.py": EXPENSE, "src/expense_service.py": SERVICE}


def generate_and_accept(workspace, modules):
    """Generate the given modules in plan order through the real generator and accept each one."""
    from finagent.agents.runner import AgentRunner
    from finagent.llm.config import LLMConfig
    from finagent.llm.gateway import LLMGateway
    from finagent.orchestrator.activity import ActivityLog
    from finagent.orchestrator.module_generation import ModuleGenerator
    from finagent.tools.registry import ToolRegistry

    activity = ActivityLog(workspace.events_path)
    for path, content in modules.items():
        gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"),
                             client=ScriptedClient([final(path, content)]), cache_dir=workspace.cache_dir)
        ModuleGenerator(workspace, AgentRunner(gateway, ToolRegistry(), activity), activity).generate_next()
        ModuleGenerator(workspace, runner=None, activity_log=activity).accept_module(path)


def code_state(workspace):
    return workspace.load_manifest().state_of("code")


def staged_sources(workspace):
    return {path: (workspace.staging_dir / path).read_text() for path in workspace.staged_files()}


def submit_in_app(app):
    app.button(key="submit_code").click().run()
    assert not app.exception
    return app


def test_submit_is_offered_once_every_planned_module_is_accepted(root):
    workspace = make_workspace(root)
    generate_and_accept(workspace, MODULES)
    client = use_model([])                                         # any model call would fail: no replies
    app = open_phase()
    keys = buttons(app)
    assert "submit_code" in keys and not keys["submit_code"].disabled
    assert keys["generate_module"].disabled
    assert "approve" not in keys and "reject" not in keys          # no final review before the submission

    submit_in_app(app)
    assert code_state(workspace) == ArtifactState.IN_REVIEW
    assert staged_sources(workspace) == MODULES                    # exactly as accepted, still only staged
    assert not (workspace.root / "src" / "category.py").exists()
    assert client.calls == []
    keys = buttons(app)
    assert "approve" in keys and "reject" in keys and "submit_code" not in keys
    assert any("Submitted code v1 for the final review: 3 accepted module(s)" in box.value for box in app.success)


def test_submit_is_not_offered_while_a_module_is_unaccepted(root):
    workspace = make_workspace(root)
    generate_and_accept(workspace, {"src/category.py": CATEGORY})
    assert "submit_code" not in buttons(open_phase())
    assert code_state(workspace) == ArtifactState.DRAFT


def test_approving_the_submitted_proposal_writes_the_code_and_unlocks_testing(root):
    workspace = make_workspace(root)
    generate_and_accept(workspace, MODULES)
    use_model([])
    app = submit_in_app(open_phase())
    app.button(key="approve").click().run()
    assert not app.exception
    manifest = workspace.load_manifest()
    assert manifest.state_of("code") == ArtifactState.APPROVED and manifest.baseline == 1
    assert manifest.blocking_inputs("tests") == []                 # P5 can start
    for path, content in MODULES.items():
        assert (workspace.root / path).read_text() == content
    assert workspace.staged_files() == []


def test_rejecting_the_assembled_proposal_never_discards_the_accepted_modules(root):
    workspace = make_workspace(root)
    generate_and_accept(workspace, MODULES)
    use_model([])
    app = submit_in_app(open_phase())
    app.button(key="reject").click().run()
    assert not app.exception
    assert code_state(workspace) == ArtifactState.DRAFT            # rejected, back to a revisable draft
    assert staged_sources(workspace) == MODULES                    # every accepted module is kept
    assert any("All 3 accepted modules are kept" in box.value for box in app.info)
    keys = buttons(app)
    assert "reopen_module" in keys and "submit_code" in keys       # revise one module, or resubmit
    assert "approve" not in keys and "reject" not in keys
