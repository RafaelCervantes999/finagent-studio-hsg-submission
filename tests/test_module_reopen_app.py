"""Reopen one accepted module after the final rejection, in the real app.py (Step C-3). Scripted model; no network."""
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
from finagent.ui.modules import module_progress, module_progress_html

APP = Path(__file__).resolve().parents[1] / "app.py"
CATEGORY = 'from enum import Enum\n\n\nclass Category(Enum):\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
EXPENSE = ('from decimal import Decimal\n\nfrom src.category import Category\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def __init__(self, amount: Decimal, category: Category) -> None:\n'
           '        self.amount = amount\n        self.category = category\n')
SERVICE = ('from src.expense import Expense\n\n\nclass ExpenseService:\n    """Records expenses (REQ-001)."""\n\n'
           '    def __init__(self) -> None:\n        self.expenses: list[Expense] = []\n\n'
           '    def add(self, expense: Expense) -> None:\n        self.expenses.append(expense)\n')
SERVICE_V2 = ('from decimal import Decimal\n\nfrom src.expense import Expense\n\n\nclass ExpenseService:\n'
              '    """Records expenses with positive amounts (REQ-001)."""\n\n'
              '    def __init__(self) -> None:\n        self.expenses: list[Expense] = []\n\n'
              '    def add(self, expense: Expense) -> None:\n'
              '        if expense.amount <= Decimal("0"):\n            raise ValueError("amount must be positive")\n'
              '        self.expenses.append(expense)\n')
MODULES = {"src/category.py": CATEGORY, "src/expense.py": EXPENSE, "src/expense_service.py": SERVICE}
SERVICE_PATH = "src/expense_service.py"
REJECTION = "The service must validate positive amounts."
FEEDBACK = "Reject zero and negative amounts with a ValueError."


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


def generate_and_accept(workspace):
    """Every planned module generated and accepted through the real generator (outside the app)."""
    activity = ActivityLog(workspace.events_path)
    for path, content in MODULES.items():
        gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"),
                             client=ScriptedClient([final(path, content)]), cache_dir=workspace.cache_dir)
        generator = ModuleGenerator(workspace, AgentRunner(gateway, ToolRegistry(), activity), activity)
        generator.generate_next()
        generator.accept_module(path)
    return workspace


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


def click(app, key):
    app.button(key=key).click().run()
    assert not app.exception
    return app


def rejected_in_app(app, comment=REJECTION):
    """Submit the accepted modules, then reject the final proposal with a comment, all through the app."""
    click(app, "submit_code")
    app.text_input(key="comment_code").input(comment)
    return click(app, "reject")


def staged_sources(workspace):
    return {path: (workspace.staging_dir / path).read_text() for path in workspace.staged_files()}


def code_state(workspace):
    return workspace.load_manifest().state_of("code")


# ---------- the reopen controls ----------

def test_reopen_is_not_offered_before_a_final_rejection(root):
    generate_and_accept(make_workspace(root))
    use_model()
    app = open_p4()
    assert "reopen_module" not in buttons(app) and "submit_code" in buttons(app)
    click(app, "submit_code")
    assert "reopen_module" not in buttons(app)                                # in final review now


def test_after_rejection_the_card_offers_reopen_with_the_accepted_modules_and_the_comment(root):
    workspace = generate_and_accept(make_workspace(root))
    client = use_model()
    app = rejected_in_app(open_p4())
    assert code_state(workspace) == ArtifactState.DRAFT and staged_sources(workspace) == MODULES
    keys = buttons(app)
    assert {"reopen_module", "submit_code"} <= set(keys) and keys["generate_module"].disabled
    assert app.selectbox(key="comment_reopen_module").options == list(MODULES)
    assert f"Final review comment: {REJECTION}" in markdown(app)
    assert "The final review rejected the code proposal; all 3 modules are accepted" in markdown(app)
    assert client.calls == []


def test_empty_feedback_is_refused_and_nothing_is_reopened(root):
    workspace = generate_and_accept(make_workspace(root))
    use_model()
    app = rejected_in_app(open_p4())
    app.selectbox(key="comment_reopen_module").set_value(SERVICE_PATH)
    app.text_area(key="comment_reopen_feedback").input("   ")
    click(app, "reopen_module")
    assert any("Could not reopen the module: describe the changes you want" in box.value for box in app.error)
    assert changes_requested(workspace) == {} and accepted_paths(workspace) == set(MODULES)


def test_full_cycle_reopen_regenerate_accept_resubmit_and_approve_in_the_app(root):
    workspace = generate_and_accept(make_workspace(root))
    client = use_model([final(SERVICE_PATH, SERVICE_V2)])
    app = rejected_in_app(open_p4())

    # Reopen only the service, with feedback: no model call
    app.selectbox(key="comment_reopen_module").set_value(SERVICE_PATH)
    app.text_area(key="comment_reopen_feedback").input(FEEDBACK)
    click(app, "reopen_module")
    assert any("Reopened module 3 of 3: src/expense_service.py" in box.value for box in app.success)
    assert client.calls == [] and list(changes_requested(workspace)) == [SERVICE_PATH]
    assert accepted_paths(workspace) == {"src/category.py", "src/expense.py"}
    keys = buttons(app)
    assert "regenerate_module" in keys and "reopen_module" not in keys and "submit_code" not in keys
    assert f"Your feedback (round 1): {FEEDBACK}" in markdown(app)

    # Regenerate: one model call for that module only, then review the replacement
    click(app, "regenerate_module")
    assert len(client.calls) == 1
    assert (workspace.staging_dir / SERVICE_PATH).read_text() == SERVICE_V2
    keys = buttons(app)
    assert {"accept_module", "request_changes"} <= set(keys) and "submit_code" not in keys

    # Accept the replacement: the other modules are exactly as accepted before
    click(app, "accept_module")
    assert accepted_paths(workspace) == set(MODULES)
    assert staged_sources(workspace) == {**MODULES, SERVICE_PATH: SERVICE_V2}
    assert "submit_code" in buttons(app) and "reopen_module" in buttons(app)  # still revising after rejection

    # Resubmit and approve through the existing final review
    click(app, "submit_code")
    assert code_state(workspace) == ArtifactState.IN_REVIEW
    assert "reopen_module" not in buttons(app)
    click(app, "approve")
    assert code_state(workspace) == ArtifactState.APPROVED
    assert (workspace.root / SERVICE_PATH).read_text() == SERVICE_V2
    assert (workspace.root / "src/category.py").read_text() == CATEGORY
    assert (workspace.root / "module_history/src/expense_service.py.r1").read_text() == SERVICE
    assert len(client.calls) == 1


def test_resubmitting_unchanged_after_rejection_needs_no_model_call(root):
    workspace = generate_and_accept(make_workspace(root))
    client = use_model()
    app = rejected_in_app(open_p4())
    click(app, "submit_code")
    assert code_state(workspace) == ArtifactState.IN_REVIEW and staged_sources(workspace) == MODULES
    assert client.calls == []


def test_reopen_controls_stay_in_their_workspace(root):
    alpha = generate_and_accept(make_workspace(root, "alpha", "Alpha Tracker"))
    beta = generate_and_accept(make_workspace(root, "beta", "Beta Tracker"))
    use_model()
    app = open_p4()
    app.selectbox(key="workspace").set_value("alpha").run()
    app.radio(key="phase").set_value("P4").run()
    rejected_in_app(app)
    app.selectbox(key="comment_reopen_module").set_value(SERVICE_PATH)
    app.text_area(key="comment_reopen_feedback").input(FEEDBACK)
    click(app, "reopen_module")
    assert list(changes_requested(alpha)) == [SERVICE_PATH]
    assert changes_requested(beta) == {} and code_state(beta) == ArtifactState.DRAFT
    progress = module_progress(beta)
    assert not progress.rejected and progress.reopenable == []
    assert "rejected" not in module_progress_html(progress)


# ---------- a complete proposal that cannot be submitted (pre-Trial #3 replay recording, December 2026) ----------

def test_a_proposal_nothing_starts_can_be_fixed_by_reopening_the_entry_module(root, monkeypatch):
    """Found while recording the P1-P7 replay: in a P7 change the Developer revised the Streamlit entry module and
    dropped its `if __name__ == "__main__":` block. Submission was refused ("Reopen the entry module and add it"),
    but reopening was offered only after a final rejection: no control in P4 could fix it (dead end)."""
    import finagent.orchestrator.module_generation as mg
    page = SERVICE.replace("from src.expense", "import streamlit as st\n\nfrom src.expense")
    started = page + "\n\nif __name__ == '__main__':\n    ExpenseService()\n"
    monkeypatch.setitem(MODULES, SERVICE_PATH, page)
    workspace = generate_and_accept(make_workspace(root))
    client = use_model([final(SERVICE_PATH, started)])
    app = open_p4()
    # the problem shows before any click, and Submit waits for the fix (it was enabled and refused once)
    assert app.button(key="submit_code").disabled
    assert any("the application cannot be started" in m.value for m in app.markdown)
    assert code_state(workspace) == ArtifactState.DRAFT and mg.final_rejection(workspace) is None
    progress = module_progress(workspace)
    assert progress.blocked and progress.reopenable == list(MODULES)
    assert "cannot be submitted yet" in module_progress_html(progress)

    app.selectbox(key="comment_reopen_module").set_value(SERVICE_PATH)
    app.text_area(key="comment_reopen_feedback").input("Start the page: add the __main__ block.")
    click(app, "reopen_module")
    assert client.calls == [] and list(changes_requested(workspace)) == [SERVICE_PATH]
    click(app, "regenerate_module")
    click(app, "accept_module")
    assert module_progress(workspace).blocked == []
    click(app, "submit_code")
    assert code_state(workspace) == ArtifactState.IN_REVIEW and len(client.calls) == 1


def test_a_submittable_proposal_offers_no_reopen_before_its_review(root):
    workspace = generate_and_accept(make_workspace(root))
    progress = module_progress(workspace)
    assert progress.blocked == [] and progress.reopenable == []


def test_a_revision_after_the_final_rejection_that_breaks_the_whole_pauses_submit_and_says_why(root, monkeypatch):
    """December 2026 browser journey: after a final rejection a reopened class changed its constructor, and its
    caller (accepted earlier) no longer matched. Submitting was refused once, but the card still said "submit the
    code again" and kept Submit enabled; the problem was gone with the message."""
    calling = SERVICE + ("\n    def quick(self, amount: Decimal) -> None:\n        \"\"\"Adds a food expense (REQ-001).\"\"\"\n"
                         "        self.add(Expense(amount, Category.FOOD))\n")
    calling = calling.replace("from src.expense import Expense\n",
                              "from decimal import Decimal\n\nfrom src.category import Category\nfrom src.expense import Expense\n")
    monkeypatch.setitem(MODULES, SERVICE_PATH, calling)
    workspace = generate_and_accept(make_workspace(root))
    with_note = EXPENSE.replace("category: Category) -> None:", "category: Category, note: str) -> None:")
    assert with_note != EXPENSE
    client = use_model([final("src/expense.py", with_note)])
    app = open_p4()
    click(app, "submit_code")
    app.text_input(key="comment_code").input("Expenses need a note.")
    click(app, "reject")
    app.selectbox(key="comment_reopen_module").set_value("src/expense.py")
    app.text_area(key="comment_reopen_feedback").input("Add a required note.")
    click(app, "reopen_module")
    click(app, "regenerate_module")
    click(app, "accept_module")
    progress = module_progress(workspace)
    assert progress.rejected and any("Expense(...) is called without note" in p for p in progress.blocked)
    assert "cannot be submitted yet" in module_progress_html(progress)
    assert app.button(key="submit_code").disabled
    page = " ".join(m.value for m in app.markdown) + " ".join(c.value for c in app.caption)
    assert "Expense(...) is called without note" in page and "Submission is paused" in page
    assert SERVICE_PATH in progress.reopenable                       # the way forward: reopen the caller
    assert len(client.calls) == 1


def test_after_an_accept_the_message_names_the_button_the_next_module_needs(root):
    """December 2026 browser journey (P7): with modules sent back, every accept said "Click Generate next module",
    a disabled button; the module sent back is rewritten with Regenerate module."""
    from finagent.ui.modules import accept_module_action
    workspace = generate_and_accept(make_workspace(root))
    use_model()
    app = open_p4()
    click(app, "submit_code")
    click(app, "approve")
    assert code_state(workspace) == ArtifactState.APPROVED
    manifest = workspace.load_manifest()
    manifest.start_draft("code")                       # a new code version, as a P7 request opens it
    workspace.save_manifest(manifest)
    activity = ActivityLog(workspace.events_path)
    generator = ModuleGenerator(workspace, AgentRunner(LLMGateway(
        config=LLMConfig(api_key="test-key-123-not-real"), client=ScriptedClient([final("src/expense.py", EXPENSE)]),
        cache_dir=workspace.cache_dir), ToolRegistry(), activity), activity)
    generator.send_back_for_change({"src/expense.py": "Add a note.", SERVICE_PATH: "Use the note."})
    generator.regenerate_module("src/expense.py")
    text = accept_module_action(workspace, "src/expense.py").text
    assert f"Next: {SERVICE_PATH}. Click Regenerate module to continue." in text


def test_a_reopen_can_be_cancelled_before_or_after_regenerating_and_the_module_is_as_before(root):
    """December 2026 browser journey: a reopened module could only be finished by regenerating it (a paid call)
    and accepting it again; there was no way back."""
    workspace = generate_and_accept(make_workspace(root))
    client = use_model([final(SERVICE_PATH, SERVICE_V2)])
    app = rejected_in_app(open_p4())
    before = staged_sources(workspace)
    assert "cancel_reopen" not in buttons(app)

    # Cancel while the module needs changes: accepted again, same source, no model call
    app.selectbox(key="comment_reopen_module").set_value(SERVICE_PATH)
    app.text_area(key="comment_reopen_feedback").input(FEEDBACK)
    click(app, "reopen_module")
    assert "cancel_reopen" in buttons(app)
    click(app, "cancel_reopen")
    assert any(f"Cancelled the reopen of {SERVICE_PATH}: it is accepted again" in box.value for box in app.success)
    assert accepted_paths(workspace) == set(MODULES) and changes_requested(workspace) == {}
    assert staged_sources(workspace) == before and client.calls == []
    assert "submit_code" in buttons(app) and "cancel_reopen" not in buttons(app)

    # Cancel after a regenerated version is waiting for review: the accepted version comes back
    app.selectbox(key="comment_reopen_module").set_value(SERVICE_PATH)
    app.text_area(key="comment_reopen_feedback").input(FEEDBACK)
    click(app, "reopen_module")
    click(app, "regenerate_module")
    assert (workspace.staging_dir / SERVICE_PATH).read_text() == SERVICE_V2
    assert {"accept_module", "cancel_reopen"} <= set(buttons(app))
    click(app, "cancel_reopen")
    assert staged_sources(workspace) == before and accepted_paths(workspace) == set(MODULES)
    kept = [p.read_text() for p in (workspace.root / "module_history/src").glob("expense_service.py.r*")]
    assert SERVICE_V2 in kept                                                    # the regenerated one is kept
    click(app, "submit_code")
    assert code_state(workspace) == ArtifactState.IN_REVIEW


def test_cancelling_the_reopen_of_approved_code_leaves_the_approved_module_untouched(root):
    """After a final rejection an approved module (outside the revision) can be reopened too; cancelling it removes
    its staged copy, so the approved code applies again."""
    workspace = generate_and_accept(make_workspace(root))
    use_model([final(SERVICE_PATH, SERVICE_V2)])
    app = click(open_p4(), "submit_code")
    click(app, "approve")
    from finagent.orchestrator.module_generation import ModuleGenerator, open_reopen
    generator = ModuleGenerator(workspace, runner=None)
    generator.send_back_approved(SERVICE_PATH, "Check the total")       # P5 fix loop: a code revision opens
    with pytest.raises(Exception, match="is not reopened"):
        generator.cancel_reopen(SERVICE_PATH)                             # a P5 fix is not a reopen
    app = click(open_p4(), "regenerate_module")
    click(app, "accept_module")
    rejected_in_app(app)

    category = (workspace.root / "src/category.py").read_text()
    app.selectbox(key="comment_reopen_module").set_value("src/category.py")
    app.text_area(key="comment_reopen_feedback").input(FEEDBACK)
    click(app, "reopen_module")
    assert "src/category.py" in workspace.staged_files() and open_reopen(workspace, "src/category.py")
    click(app, "cancel_reopen")
    assert any("Cancelled the reopen of src/category.py: it is approved again" in box.value for box in app.success)
    assert "src/category.py" not in workspace.staged_files() and changes_requested(workspace) == {}
    assert (workspace.root / "src/category.py").read_text() == category
    assert re.search(r'<span class="fa-mstatus fa-ms-approved"><svg[^>]*>.*?</svg>Approved</span>'
                     r'<span class="fa-mod-path">src/category.py</span>', markdown(app))
    click(app, "submit_code")
    assert code_state(workspace) == ArtifactState.IN_REVIEW


def test_a_module_a_change_request_sent_back_can_be_kept_unchanged(root):
    """December 2026 browser run (P7): a display-only fix sent 13 modules back, validation_error.py among them only
    for "the naming rule", and each could only be regenerated (a paid call). Keep unchanged restores the approved
    version exactly; the modules the request does need are still regenerated."""
    workspace = generate_and_accept(make_workspace(root))
    use_model()
    app = open_p4()
    click(app, "submit_code")
    click(app, "approve")
    approved = {p: (workspace.root / p).read_bytes() for p in MODULES}
    manifest = workspace.load_manifest()
    manifest.start_draft("code")                       # a new code version, as a P7 request opens it
    workspace.save_manifest(manifest)
    activity = ActivityLog(workspace.events_path)
    client = ScriptedClient([final(SERVICE_PATH, SERVICE_V2)])
    generator = ModuleGenerator(workspace, AgentRunner(LLMGateway(
        config=LLMConfig(api_key="test-key-123-not-real"), client=client, cache_dir=workspace.cache_dir),
        ToolRegistry(), activity), activity)
    generator.send_back_for_change({"src/expense.py": "Change request: positive amounts.", SERVICE_PATH: "Validate."})

    app = open_p4()
    assert any(str(m.value).startswith("Next: Continue the code in P4: regenerate src/expense.py for the change "
                                       "request (Regenerate module), or keep it as approved") for m in app.info)
    assert app.button(key="cancel_reopen").label == "Keep unchanged"
    click(app, "cancel_reopen")
    assert any("Kept src/expense.py unchanged: it stays approved exactly as before the change request" in box.value
               for box in app.success)
    assert set(changes_requested(workspace)) == {SERVICE_PATH} and client.calls == []
    assert not (workspace.staging_dir / "src/expense.py").exists()
    assert (workspace.root / "src/expense.py").read_bytes() == approved["src/expense.py"]
    use_model([final(SERVICE_PATH, SERVICE_V2)])
    click(app, "regenerate_module")
    click(app, "accept_module")
    click(app, "submit_code")
    click(app, "approve")
    assert code_state(workspace) == ArtifactState.APPROVED
    assert (workspace.root / SERVICE_PATH).read_text() == SERVICE_V2
    assert {p: (workspace.root / p).read_bytes() for p in MODULES if p != SERVICE_PATH} == {
        p: b for p, b in approved.items() if p != SERVICE_PATH}
