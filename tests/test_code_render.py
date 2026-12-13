"""P4 code review rendering (render_code) in a real Streamlit run via AppTest.from_function.

No network, no LLM, nothing generated is executed. app.py is not involved yet."""
import os

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.code_compare import load_code_review
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace, file_sha256
from finagent.ui.code_render import PROBLEMS_NOTE, code_language, gate_message, nodeid_label, safe_label
from finagent.ui.code_views import NO_CODE

EXPENSE = ('"""Expense record. Implements REQ-001."""\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def is_refund(self) -> bool:\n        return False\n')
SERVICE = ('class ExpenseService:\n    def add(self, amount):\n'
           '        """Record an expense (REQ-001, REQ-002)."""\n        return amount\n')


def page(root):
    from finagent.artifacts.workspace import Workspace
    from finagent.ui.code_render import render_code

    render_code(Workspace.open(root))


def run(workspace):
    app = AppTest.from_function(page, kwargs={"root": str(workspace.root)}, default_timeout=30)
    app.run()
    assert not app.exception
    return app


def everything(app):
    """All visible text: markdown, code, captions, alerts and expander labels."""
    parts = [e.value for group in (app.markdown, app.code, app.caption, app.error, app.warning) for e in group]
    return " ".join(parts + [e.label for e in app.expander])


def markdown(app):
    return " ".join(block.value for block in app.markdown)


def design():
    return DesignModel.model_validate({"project": "Personal Expense Tracker", "classes": [
        {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
         "methods": [{"name": "is_refund", "returns": "bool", "traces": ["REQ-001"]}]},
        {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service",
         "methods": [{"name": "add", "params": [{"name": "amount", "type": "Decimal"}], "returns": "Expense",
                      "traces": ["REQ-001", "REQ-002"]}]},
    ]})


def approve(manifest, name):
    manifest.start_draft(name)
    manifest.submit_for_review(name)
    manifest.approve(name)


def make_manifest(code_approvals=0, in_review=False, tests_approved=False):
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
    return manifest


def write_approved(workspace, manifest, files):
    for key, content in files.items():
        path = workspace.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        manifest.record_file(key, file_sha256(path))
    workspace.save_manifest(manifest)


@pytest.fixture
def workspace(tmp_path):
    ws = Workspace.create(tmp_path / "s1", "Personal Expense Tracker")
    ws.save_design(design())
    return ws


# ---------- small helpers ----------

def test_labels_and_languages_are_safe_and_deterministic():
    assert safe_label("src/expense_service.py") == "src/expense_service.py"
    assert safe_label("src/[x](http://e).py") == "src/_x__http_//e_.py"   # brackets and parentheses gone: no link
    assert safe_label("deploy/**bold**`code`.sh") == "deploy/__bold___code_.sh"
    assert code_language("Python") == "python" and code_language("Shell script") == "bash"
    assert code_language("File") == "text"


# ---------- states ----------

def test_no_code_shows_the_empty_state(workspace):
    workspace.save_manifest(make_manifest())
    app = run(workspace)
    assert [c.value for c in app.caption] == [NO_CODE]
    assert "Code review" not in markdown(app) and len(app.expander) == 0


def test_first_proposal_shows_cards_traceability_and_safe_source_previews(workspace):
    workspace.save_manifest(make_manifest(in_review=True))
    workspace.stage("src/expense.py", EXPENSE)
    workspace.stage("src/expense_service.py", SERVICE)
    app = run(workspace)
    html = markdown(app)
    assert "Code review" in html and "First code proposal, no approved code yet" in html
    assert "Added files" in html and "Python file added (8 lines), defines Expense" in html
    assert '<span class="fa-mod-path">src/expense.py</span> → <span class="fa-nw">CLS-Expense</span>' in html
    assert [e.label for e in app.expander] == [                                 # three accordions, one row per file
        "Files in this proposal (2)", "src/expense.py · 8 lines", "src/expense_service.py · 4 lines",
        "Design and requirements traceability `2/2 modules linked · 2 requirements`",
        "Technical details (2)", "src/expense.py · added", "src/expense_service.py · added"]
    assert "Proposed source" in [c.value for c in app.caption]
    # st.code shows the exact source; Streamlit trims the final newline of a code element
    assert [(block.language, block.value) for block in app.code] == [
        ("python", EXPENSE.rstrip("\n")), ("python", SERVICE.rstrip("\n"))]
    assert not app.error and not app.warning


def test_revision_shows_diff_unchanged_files_and_the_downstream_check(workspace):
    write_approved(workspace, make_manifest(code_approvals=1, tests_approved=True, in_review=True),
                   {"src/expense.py": EXPENSE, "src/expense_service.py": SERVICE})
    workspace.stage("src/expense.py", EXPENSE + "\n    def label(self) -> str:\n        return 'x'\n")
    app = run(workspace)
    html = markdown(app)
    assert "Approved v1" in html and "Proposed v2 · in review" in html and "Modified files" in html
    assert "Approving this code will mark the approved tests as STALE. Nothing changes now" in html
    assert "Unchanged files (1)" in [e.label for e in app.expander]
    assert "src/expense.py · modified" in [e.label for e in app.expander]
    diffs = [b.value for b in app.code if b.language == "diff"]
    assert len(diffs) == 1 and diffs[0].startswith("--- a/src/expense.py\n+++ b/src/expense.py\n")
    assert "+    def label(self) -> str:" in diffs[0]


def test_approved_code_without_proposal_shows_approved_sources(workspace):
    write_approved(workspace, make_manifest(code_approvals=1), {"src/expense.py": EXPENSE})
    app = run(workspace)
    html = markdown(app)
    assert "Approved code" in html and "Approved v1" in html and "in review" not in html
    assert "Added files" not in html and "Checks before approval" not in html
    assert "Approved source" in [c.value for c in app.caption]
    assert "src/expense.py · unchanged" in [e.label for e in app.expander]


def test_unsafe_and_secret_files_are_reported_without_exposing_content(workspace, tmp_path):
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP-SECRET-VALUE")
    workspace.save_manifest(make_manifest(in_review=True))
    (workspace.staging_dir / "src").mkdir(parents=True, exist_ok=True)
    os.symlink(outside, workspace.staging_dir / "src" / "leak.py")
    workspace.stage("src/.env", "API_KEY=sk-live-123456\n")
    workspace.stage("src/expense.py", EXPENSE)
    app = run(workspace)
    text = everything(app)
    assert "symbolic links are not reviewed" in text and "secret-like file in the code artifact" in text
    assert "TOP-SECRET-VALUE" not in text and "sk-live-123456" not in text
    assert "Content withheld: secret-like file name." in [c.value for c in app.caption]
    assert [w.value for w in app.warning] == [PROBLEMS_NOTE]


def test_outdated_design_explains_that_the_workflow_will_refuse_approval(workspace):
    manifest = make_manifest(code_approvals=1, in_review=True)      # code v2 in review, built on design v1
    approve(manifest, "design")                                     # design v2 approved: code becomes STALE
    workspace.save_manifest(manifest)
    workspace.stage("src/expense.py", EXPENSE)
    app = run(workspace)
    errors = [e.value for e in app.error]
    assert errors == ["The workflow will refuse approval while the proposal is built on an outdated design. "
                      "Run the code phase again once its inputs are approved and current."]
    assert "Built on design v1; the approved design is now v2" in markdown(app)


def test_syntax_errors_are_flagged_without_claiming_a_workflow_refusal(workspace):
    workspace.save_manifest(make_manifest(in_review=True))
    workspace.stage("src/expense.py", "class Expense(:\n    pass\n")
    app = run(workspace)
    assert "Python syntax errors in 1 file: src/expense.py." in markdown(app)
    assert not app.error and [w.value for w in app.warning] == [PROBLEMS_NOTE]
    assert gate_message(load_code_review(workspace)) is None


def test_rendering_never_changes_any_file(workspace):
    write_approved(workspace, make_manifest(code_approvals=1, in_review=True), {"src/expense.py": EXPENSE})
    workspace.stage("src/expense.py", EXPENSE + "# revised\n")
    tracked = [p for p in workspace.root.rglob("*") if p.is_file()]
    before = {p: p.read_bytes() for p in tracked}
    run(workspace)
    assert {p: p.read_bytes() for p in tracked} == before


def test_each_workspace_renders_only_its_own_code(tmp_path):
    alpha = Workspace.create(tmp_path / "a_alpha", "Alpha")
    alpha.save_design(design())
    alpha.save_manifest(make_manifest(in_review=True))
    alpha.stage("src/expense.py", EXPENSE)
    beta = Workspace.create(tmp_path / "b_beta", "Beta")
    beta.save_design(design())
    beta.save_manifest(make_manifest())
    assert "src/expense.py" in everything(run(alpha))
    beta_text = everything(run(beta))
    assert "src/expense.py" not in beta_text and NO_CODE in beta_text
    

def test_a_test_label_keeps_the_parts_of_its_node_id_apart():
    """P5 showed tests/test_storage_export.py__test_csv_export... for tests/test_storage_export.py::test_csv_export..."""
    assert nodeid_label("tests/test_storage_export.py::test_csv_export") == "tests/test_storage_export.py › test_csv_export"
    assert nodeid_label("tests/test_a.py::TestX::test_y[1:2]") == "tests/test_a.py › TestX › test_y_1_2_"
    assert ":" not in nodeid_label("tests/t.py::test_x[:smile:]")
