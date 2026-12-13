"""Tests for the deterministic code review engine. Real workspace files; no network; nothing executed."""
import os

import pytest

from finagent.artifacts.code_compare import (
    CODE_ROOTS,
    MAX_REVIEW_BYTES,
    SECRET_DESCRIPTION,
    file_diff,
    is_secret_name,
    load_code_review,
    python_outline,
    read_preview,
)
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace, file_sha256
from finagent.orchestrator.orchestrator import STAGED_PREFIXES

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
        {"id": "CLS-Category", "name": "Category", "traces": ["REQ-002"]},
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


def by_path(review, path):
    return next(f for f in review.files if f.path == path)


# ---------- states and change kinds ----------

def test_no_proposal_lists_the_approved_files_as_unchanged(workspace):
    write_approved(workspace, make_manifest(code_approvals=1), {"src/expense.py": EXPENSE})
    review = load_code_review(workspace)
    assert (review.status, review.approved_version, review.proposed_version) == ("no_proposal", 1, None)
    assert [(f.path, f.kind, f.in_proposal) for f in review.files] == [("src/expense.py", "unchanged", False)]


def test_first_proposal_adds_files_with_outline_design_link_and_versions(workspace):
    workspace.save_manifest(make_manifest(in_review=True))
    workspace.stage("src/expense.py", EXPENSE)
    workspace.stage("src/expense_service.py", SERVICE)
    review = load_code_review(workspace)
    assert review.status == "ok" and review.counts(proposal_only=True)["added"] == 2
    assert (review.approved_version, review.proposed_version) == (None, 1)
    assert review.design_version == review.built_on_design == 1 and review.outdated_inputs == []
    expense = by_path(review, "src/expense.py")
    assert expense.description == "Python file added (8 lines), defines Expense"
    assert (expense.lines_added, expense.lines_removed) == (8, 0)
    assert expense.design_class == "CLS-Expense" and expense.design_traces == ["REQ-001"]
    assert expense.requirement_refs == ["REQ-001"] and expense.problems == []
    assert by_path(review, "src/expense_service.py").design_traces == ["REQ-001", "REQ-002"]
    assert review.untraced_design_classes == ["CLS-Category"]
    assert review.downstream_stale == [] and review.deletions_supported is False


def test_modified_files_have_exact_line_counts_and_untouched_files_stay_unchanged(workspace):
    write_approved(workspace, make_manifest(code_approvals=1, in_review=True),
                   {"src/expense.py": EXPENSE, "src/expense_service.py": SERVICE})
    workspace.stage("src/expense.py", EXPENSE + "\n    def label(self) -> str:\n        return 'x'\n")
    review = load_code_review(workspace)
    expense = by_path(review, "src/expense.py")
    assert expense.kind == "modified" and (expense.lines_added, expense.lines_removed) == (3, 0)
    assert expense.description == "Python file modified (+3 −0 lines)" and expense.tracked
    service = by_path(review, "src/expense_service.py")
    assert (service.kind, service.in_proposal) == ("unchanged", False)
    assert service.description == "Python file unchanged, not part of this proposal"
    assert (review.approved_version, review.proposed_version) == (1, 2)


def test_a_staged_file_identical_to_the_approved_one_is_unchanged(workspace):
    write_approved(workspace, make_manifest(code_approvals=1, in_review=True), {"src/expense_service.py": SERVICE})
    workspace.stage("src/expense_service.py", SERVICE)
    service = by_path(load_code_review(workspace), "src/expense_service.py")
    assert (service.kind, service.in_proposal) == ("unchanged", True)
    assert service.description.endswith("identical in the proposal")


def test_deletions_are_not_supported_and_design_gaps_are_reported(workspace):
    write_approved(workspace, make_manifest(code_approvals=1, in_review=True), {"src/old_helper.py": "X = 1\n"})
    workspace.stage("src/expense.py", EXPENSE)
    review = load_code_review(workspace)
    assert review.deletions_supported is False
    assert by_path(review, "src/old_helper.py").kind == "unchanged"       # stays: the protocol cannot delete it
    assert review.not_in_design == ["src/old_helper.py"]
    assert review.untraced_design_classes == ["CLS-ExpenseService", "CLS-Category"]


def test_conformance_with_the_design_is_checked_from_the_syntax_tree(workspace):
    workspace.save_manifest(make_manifest(in_review=True))
    workspace.stage("src/expense.py", "class Expense:\n    pass\n")              # is_refund missing
    workspace.stage("src/category.py", "VALUE = 1\n")                            # class missing
    review = load_code_review(workspace)
    assert by_path(review, "src/expense.py").missing_methods == ["is_refund"]
    assert "src/expense.py: methods from the design missing: is_refund" in review.problems
    assert "src/category.py: design class Category is not defined in this module" in review.problems


def test_invalid_python_is_reported_not_raised(workspace):
    workspace.save_manifest(make_manifest(in_review=True))
    workspace.stage("src/expense.py", "class Expense(:\n    pass\n")
    expense = by_path(load_code_review(workspace), "src/expense.py")
    assert expense.syntax_error.startswith("line 1")
    assert any("Python syntax error" in problem for problem in expense.problems)


def test_approved_files_missing_from_disk_are_reported(workspace):
    manifest = make_manifest(code_approvals=1)
    write_approved(workspace, manifest, {"src/expense.py": EXPENSE, "src/expense_service.py": SERVICE})
    (workspace.root / "src" / "expense_service.py").unlink()
    review = load_code_review(workspace)
    assert review.missing_files == ["src/expense_service.py"]
    assert "approved file missing from the workspace: src/expense_service.py" in review.problems


# ---------- security ----------

def test_symbolic_links_are_refused_and_never_read(workspace, tmp_path):
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP-SECRET-VALUE")
    workspace.save_manifest(make_manifest(in_review=True))
    (workspace.staging_dir / "src").mkdir(parents=True, exist_ok=True)
    os.symlink(outside, workspace.staging_dir / "src" / "leak.py")
    os.symlink(outside, workspace.root / "src" / "evil.py")
    review = load_code_review(workspace)
    assert any("src/leak.py: symbolic links are not reviewed" in r for r in review.refused)
    assert any("src/evil.py: symbolic links are not reviewed" in r for r in review.refused)
    assert "TOP-SECRET-VALUE" not in review.model_dump_json()
    assert read_preview(workspace, "src/leak.py") is None and file_diff(workspace, "src/leak.py") is None
    assert read_preview(workspace, "../outside_secret.txt") is None


def test_secret_like_files_are_flagged_and_their_content_is_never_shown(workspace):
    workspace.save_manifest(make_manifest(in_review=True))
    workspace.stage("src/.env", "API_KEY=sk-live-123456\n")
    workspace.stage("src/.env.example", "API_KEY=\n")
    review = load_code_review(workspace)
    secret = by_path(review, "src/.env")
    assert secret.secret and secret.description == SECRET_DESCRIPTION
    assert "sk-live-123456" not in review.model_dump_json()
    assert read_preview(workspace, "src/.env") is None and file_diff(workspace, "src/.env") is None
    assert not by_path(review, "src/.env.example").secret
    assert read_preview(workspace, "src/.env.example") == "API_KEY=\n"
    assert is_secret_name("deploy/server.pem") and not is_secret_name("src/secrets_service.py")


def test_large_binary_and_long_files_are_bounded(workspace):
    workspace.save_manifest(make_manifest(in_review=True))
    workspace.stage("src/big.py", "x = 1\n" * (MAX_REVIEW_BYTES // 6 + 10))
    (workspace.staging_dir / "src").mkdir(parents=True, exist_ok=True)
    (workspace.staging_dir / "src" / "logo.png").write_bytes(b"\x89PNG\x00\x00binary")
    workspace.stage("src/long.py", "y = 1\n" * 500)
    review = load_code_review(workspace)
    big = by_path(review, "src/big.py")
    assert big.too_large and big.lines_added is None and "too large to compare" in big.description
    assert by_path(review, "src/logo.png").binary
    assert read_preview(workspace, "src/big.py") is None and read_preview(workspace, "src/logo.png") is None
    preview = read_preview(workspace, "src/long.py")
    assert preview.endswith("… 100 more lines not shown") and preview.count("y = 1") == 400


# ---------- versions, impact, isolation, read-only ----------

def test_revision_reports_downstream_stale_artifacts_using_the_manifest_rule(workspace):
    write_approved(workspace, make_manifest(code_approvals=1, tests_approved=True, in_review=True),
                   {"src/expense.py": EXPENSE})
    workspace.stage("src/expense.py", EXPENSE + "# revised\n")
    review = load_code_review(workspace)
    assert (review.approved_version, review.proposed_version) == (1, 2)
    assert review.downstream_stale == ["tests"]           # deployment does not exist, so it is not listed


def test_review_is_read_only_and_limited_to_its_own_workspace(workspace, tmp_path):
    write_approved(workspace, make_manifest(code_approvals=1, in_review=True), {"src/expense.py": EXPENSE})
    workspace.stage("src/expense.py", EXPENSE + "# revised\n")
    other = Workspace.create(tmp_path / "s2", "Other Project")
    (other.root / "src" / "other_module.py").write_text("OTHER = True\n")
    tracked = [p for p in workspace.root.rglob("*") if p.is_file()]
    before = {p: p.read_bytes() for p in tracked}
    review = load_code_review(workspace)
    read_preview(workspace, "src/expense.py")
    file_diff(workspace, "src/expense.py")
    assert {p: p.read_bytes() for p in tracked} == before
    assert all(not f.path.endswith("other_module.py") for f in review.files)
    assert "+# revised" in file_diff(workspace, "src/expense.py")


def test_code_roots_match_the_orchestrator_staging_prefixes():
    assert STAGED_PREFIXES["code"] == tuple(f"{root}/" for root in CODE_ROOTS)


def test_python_outline_parses_without_executing(tmp_path):
    marker = tmp_path / "executed.txt"
    source = (f'open({str(marker)!r}, "w").write("ran")\nraise SystemExit(1)\n\n'
              'class Budget:\n    """Monthly budget (REQ-004)."""\n    async def refresh(self):\n        pass\n\n'
              'def helper():\n    """Implements REQ-005."""\n')
    outline = python_outline(source)
    assert outline.classes == ["Budget"] and outline.functions == ["helper"]
    assert outline.methods == {"Budget": ["refresh"]} and outline.requirement_refs == ["REQ-004", "REQ-005"]
    assert not marker.exists()
    