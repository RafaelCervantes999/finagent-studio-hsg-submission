"""P4 code review in the real app.py (AppTest). Deterministic fixtures; no network, no LLM, nothing executed."""
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, file_sha256
from finagent.ui import session
from finagent.ui.code_render import PROBLEMS_NOTE
from finagent.ui.code_views import NO_CODE

APP = Path(__file__).resolve().parents[1] / "app.py"
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

EXPENSE = ('"""Expense record. Implements REQ-001."""\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def is_refund(self) -> bool:\n        return False\n')
SERVICE = ('class ExpenseService:\n    def add(self, amount):\n'
           '        """Record an expense (REQ-001, REQ-002)."""\n        return amount\n')


def design():
    return DesignModel.model_validate({"project": "Personal Expense Tracker", "classes": [
        {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
         "methods": [{"name": "is_refund", "returns": "bool", "traces": ["REQ-001"]}]},
        {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service",
         "methods": [{"name": "add", "params": [{"name": "amount", "type": "Decimal"}], "returns": "Expense",
                      "traces": ["REQ-001", "REQ-002"]}]},
    ]})


def invoicing_design():
    """A different application, so nothing in it is named like the expense tracker's modules."""
    return DesignModel.model_validate({"project": "Invoicing", "classes": [
        {"id": "CLS-Invoice", "name": "Invoice", "traces": ["REQ-001"],
         "attributes": [{"name": "total", "type": "Decimal"}]},
    ]})


def requirements():
    return RequirementsDocument.model_validate({"project": "Personal Expense Tracker", "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense.",
         "acceptance": [{"given": "no expenses", "when": "one is added", "then": "it is listed"}]}]})


def approve(manifest, name):
    manifest.start_draft(name)
    manifest.submit_for_review(name)
    manifest.approve(name)


def make_workspace(root, slug="s1", project="Personal Expense Tracker", code_approvals=0,
                   in_review=False, tests_approved=False, approved_files=None, design_model=None):
    """Requirements and design approved; code optionally approved and/or in review."""
    workspace = Workspace.create(root / slug, project)
    workspace.save_requirements(requirements())
    workspace.save_design(design_model or design())
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    for _ in range(code_approvals):
        approve(manifest, "code")
    if tests_approved:
        approve(manifest, "tests")
    if in_review:
        manifest.start_draft("code")
        manifest.submit_for_review("code")
    for key, content in (approved_files or {}).items():
        path = workspace.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        manifest.record_file(key, file_sha256(path))
    workspace.save_manifest(manifest)
    return workspace


class ScriptedClient:
    """Fake LLM client; approval and rejection never call the model, so it has no replies."""

    def __init__(self):
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        raise AssertionError("the model must not be called while reviewing, approving or rejecting code")


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    fake = ScriptedClient()
    session.set_client_factory(lambda: fake)
    yield fake
    session.set_client_factory(None)


def open_phase(code="P4"):
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    app.radio(key="phase").set_value(code).run()
    assert not app.exception
    return app


def markdown(app):
    return " ".join(block.value for block in app.markdown)


def everything(app):
    parts = [e.value for group in (app.markdown, app.code, app.caption, app.error, app.warning, app.info)
             for e in group]
    return " ".join(parts + [e.label for e in app.expander])


def labels(app):
    return [expander.label for expander in app.expander]


def buttons(app):
    return {button.key for button in app.button}


# ---------- P4 states in the real app ----------

def test_p4_without_code_shows_the_empty_state(root):
    make_workspace(root)
    app = open_phase()
    assert NO_CODE in [caption.value for caption in app.caption]
    assert "Code review" not in markdown(app)
    assert "approve" not in buttons(app) and "reject" not in buttons(app)


def test_p4_first_proposal_shows_the_review_and_the_decision_controls(root):
    workspace = make_workspace(root, in_review=True)
    workspace.stage("src/expense.py", EXPENSE)
    workspace.stage("src/expense_service.py", SERVICE)
    app = open_phase()
    html = markdown(app)
    assert "Code review" in html and "First code proposal, no approved code yet" in html
    assert "Added files" in html and "Python file added (8 lines), defines Expense" in html
    assert any(label.startswith("Design and requirements traceability `") for label in labels(app))
    assert "src/expense.py · added" in labels(app) and "src/expense_service.py · added" in labels(app)
    assert ("python", EXPENSE.rstrip("\n")) in [(block.language, block.value) for block in app.code]
    assert {"approve", "reject"} <= buttons(app)
    assert app.text_input(key="comment_code") is not None


def test_p4_revision_shows_the_diff_unchanged_files_and_the_stale_check(root):
    workspace = make_workspace(root, code_approvals=1, tests_approved=True, in_review=True,
                               approved_files={"src/expense.py": EXPENSE, "src/expense_service.py": SERVICE})
    workspace.stage("src/expense.py", EXPENSE + "\n    def label(self) -> str:\n        return 'x'\n")
    app = open_phase()
    html = markdown(app)
    assert "Approved v1" in html and "Proposed v2 · in review" in html and "Modified files" in html
    assert "Approving this code will mark the approved tests as STALE. Nothing changes now" in html
    assert "Unchanged files (1)" in labels(app) and "src/expense.py · modified" in labels(app)
    diffs = [block.value for block in app.code if block.language == "diff"]
    assert len(diffs) == 1 and "+    def label(self) -> str:" in diffs[0]


def test_p4_approved_code_without_proposal_has_no_decision_buttons(root):
    make_workspace(root, code_approvals=1, approved_files={"src/expense.py": EXPENSE})
    app = open_phase()
    html = markdown(app)
    assert "Approved code" in html and "Approved v1" in html and "in review" not in html
    assert "Approved source" in [caption.value for caption in app.caption]
    assert "approve" not in buttons(app) and "reject" not in buttons(app)


def test_p4_invalid_python_is_flagged_without_crashing(root):
    workspace = make_workspace(root, in_review=True)
    workspace.stage("src/expense.py", "class Expense(:\n    pass\n")
    app = open_phase()
    assert "Python syntax errors in 1 file: src/expense.py." in markdown(app)
    assert PROBLEMS_NOTE in [warning.value for warning in app.warning]
    assert {"approve", "reject"} <= buttons(app)      # the manifest rules are unchanged


def test_p4_unsafe_and_secret_files_never_expose_their_content(root, tmp_path):
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP-SECRET-VALUE")
    workspace = make_workspace(root, in_review=True)
    (workspace.staging_dir / "src").mkdir(parents=True, exist_ok=True)
    os.symlink(outside, workspace.staging_dir / "src" / "leak.py")
    workspace.stage("src/.env", "API_KEY=sk-live-123456\n")
    workspace.stage("src/expense.py", EXPENSE)
    app = open_phase()
    text = everything(app)
    assert "symbolic links are not reviewed" in text and "secret-like file in the code artifact" in text
    assert "TOP-SECRET-VALUE" not in text and "sk-live-123456" not in text


def test_opening_the_code_review_never_changes_any_file(root):
    workspace = make_workspace(root, code_approvals=1, in_review=True, approved_files={"src/expense.py": EXPENSE})
    workspace.stage("src/expense.py", EXPENSE + "# revised\n")
    tracked = [path for path in workspace.root.rglob("*") if path.is_file()]
    before = {path: path.read_bytes() for path in tracked}
    open_phase()
    assert {path: path.read_bytes() for path in tracked} == before


# ---------- other phases and isolation ----------

def test_p1_and_the_design_page_keep_their_own_reviews(root):
    make_workspace(root, in_review=True).stage("src/expense.py", EXPENSE)
    requirements_view = open_phase("P1")
    assert '<span class="fa-req-title">Record an expense</span>' in markdown(requirements_view)
    assert "Code review" not in markdown(requirements_view)
    design_view = open_phase("P2")                   # Design & Refinement: the P2 and P3 page
    assert "Approved design" in markdown(design_view)
    assert "Code review" not in markdown(design_view)


def test_switching_workspaces_shows_only_the_selected_code_review(root):
    # Beta implements a different design, so nothing on its page may mention Alpha's module or source.
    alpha = make_workspace(root, slug="a_alpha", project="Alpha Expenses", in_review=True)
    alpha.stage("src/expense.py", EXPENSE)
    make_workspace(root, slug="b_beta", project="Beta Invoices", design_model=invoicing_design())
    alpha_marker = "Expense record. Implements REQ-001."                     # only in Alpha's staged source
    app = open_phase()
    assert "src/expense.py · added" in labels(app) and {"approve", "reject"} <= buttons(app)
    assert any(alpha_marker in block.value for block in app.code)

    app.main.selectbox(key="workspace").set_value("b_beta").run()
    app.radio(key="phase").set_value("P4").run()
    assert not app.exception
    assert app.main.selectbox(key="workspace").value == "b_beta"
    beta_page = everything(app)
    assert "src/expense.py" not in beta_page and alpha_marker not in beta_page
    assert "Module 1 of 1: src/invoice.py (class Invoice), next to generate" in markdown(app)
    assert "waiting for your review" not in beta_page and "Code review" not in markdown(app)
    assert NO_CODE in [caption.value for caption in app.caption]
    assert "approve" not in buttons(app) and "reject" not in buttons(app)

    app.main.selectbox(key="workspace").set_value("a_alpha").run()        # and back: Alpha is intact
    app.radio(key="phase").set_value("P4").run()
    assert not app.exception
    assert "src/expense.py · added" in labels(app) and {"approve", "reject"} <= buttons(app)
    assert any(alpha_marker in block.value for block in app.code)
    assert "src/invoice.py" not in everything(app)


# ---------- approval and rejection through the existing workflow ----------

@needs_git
def test_approve_and_reject_still_use_the_existing_workflow(root, client):
    approving = make_workspace(root, slug="a_alpha", project="Alpha Expenses", in_review=True)
    approving.stage("src/expense.py", EXPENSE)
    rejecting = make_workspace(root, slug="b_beta", project="Beta Invoices", in_review=True)
    rejecting.stage("src/expense.py", EXPENSE)

    app = open_phase()
    app.button(key="approve").click().run()
    assert not app.exception
    success = " ".join(box.value for box in app.success)
    assert "Approved code v1 as baseline-" in success and "Handed over to the Tester." in success
    assert (approving.root / "src" / "expense.py").read_text() == EXPENSE        # applied only on approval
    assert approving.staged_files() == []
    assert "Approved code" in markdown(app) and "approve" not in buttons(app)

    app.main.selectbox(key="workspace").set_value("b_beta").run()
    app.radio(key="phase").set_value("P4").run()
    app.text_input(key="comment_code").input("Use Decimal for the amount")
    app.button(key="reject").click().run()
    assert not app.exception
    assert any("Rejected the code proposal" in box.value for box in app.info)
    assert rejecting.staged_files() == [] and not (rejecting.root / "src" / "expense.py").exists()
    assert any("[Draft]" in option for option in app.radio(key="phase").options)
    assert client.calls == []
    