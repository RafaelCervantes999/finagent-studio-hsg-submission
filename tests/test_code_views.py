"""Tests for the P4 code review HTML builders. Pure functions; no Streamlit, no network, nothing executed."""
from finagent.artifacts.code_compare import CodeReview, FileReview, load_code_review
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.ui.code_views import (
    NO_DESIGN_TRACE,
    code_header,
    file_card,
    file_groups_html,
    metadata_rows,
    notices_html,
    overview_html,
    review_notices,
    traceability_html,
    unchanged_list_html,
)

EXPENSE = ('"""Expense record. Implements REQ-001."""\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def is_refund(self) -> bool:\n        return False\n')


def added_file(**overrides):
    data = {"path": "src/expense.py", "kind": "added", "language": "Python", "in_proposal": True,
            "line_count": 8, "lines_added": 8, "lines_removed": 0,
            "description": "Python file added (8 lines), defines Expense", "classes": ["Expense"],
            "requirement_refs": ["REQ-001"], "design_class": "CLS-Expense", "design_traces": ["REQ-001"]}
    return FileReview(**{**data, **overrides})


def kept_file(path):
    return FileReview(path=path, kind="unchanged", language="Python", in_proposal=False, tracked=True,
                      line_count=4, description="Python file unchanged, not part of this proposal")


def review(**overrides):
    data = {"status": "ok", "proposed_version": 1, "design_version": 1, "built_on_design": 1,
            "files": [added_file()]}
    return CodeReview(**{**data, **overrides})


def test_header_distinguishes_first_proposal_revision_approved_code_and_nothing():
    first = code_header(review())
    assert "Code review" in first and "Proposed v1 · in review" in first
    assert "First code proposal, no approved code yet" in first and "Approved v" not in first
    assert "Built on design v1, the currently approved design" in first
    revision = code_header(review(approved_version=1, proposed_version=2, design_version=2))
    assert "Approved v1" in revision and "Proposed v2 · in review" in revision
    assert "Built on design v1; the approved design is now v2" in revision
    approved = code_header(CodeReview(status="no_proposal", approved_version=3, files=[]))
    assert "Approved code" in approved and "Approved v3" in approved and "in review" not in approved
    assert code_header(CodeReview(status="no_proposal")) == ""


def test_overview_counts_the_proposal_and_explains_what_is_not_counted():
    binary = added_file(path="deploy/logo.png", language="File", binary=True, lines_added=None,
                        lines_removed=None, line_count=None, classes=[], description="Binary file added")
    one_kept = overview_html(review(files=[added_file(), binary, kept_file("src/service.py")]))
    assert "2 added" in one_kept and "0 modified" in one_kept and "1 unchanged" not in one_kept
    assert "0 unchanged" in one_kept and "+8 −0 lines" in one_kept
    assert "Line counts exclude 1 file that could not be compared." in one_kept
    assert "1 approved file is not part of this proposal and remains unchanged." in one_kept

    two_kept = overview_html(review(files=[added_file(), kept_file("src/a.py"), kept_file("src/b.py")]))
    assert "2 approved files are not part of this proposal and remain unchanged." in two_kept
    assert "Line counts exclude" not in two_kept

    inventory = overview_html(CodeReview(status="no_proposal", approved_version=1, files=[kept_file("src/a.py")]))
    assert "1 approved file" in inventory and "1 Python" in inventory
    assert overview_html(CodeReview(status="no_proposal")) == ""


def test_added_file_card_shows_outline_design_link_and_requirements():
    html = file_card(added_file())
    assert '<span class="fa-req-id">src/expense.py</span>' in html and "ADDED" in html and "Python" in html
    assert "Python file added (8 lines), defines Expense" in html and "+8 −0 lines" in html
    assert "<li>class Expense</li>" in html
    assert "Implements CLS-Expense · REQ-001" in html
    assert "Requirements named in docstrings" in html and 'class="fa-req fa-req-added"' in html


def test_modified_and_unchanged_cards_show_gaps_and_context():
    modified = file_card(added_file(kind="modified", lines_added=3, lines_removed=1, missing_methods=["is_refund"],
                                    problems=["src/expense.py: methods from the design missing: is_refund"],
                                    description="Python file modified (+3 −1 lines)"))
    assert "MODIFIED" in modified and "+3 −1 lines" in modified
    assert "Design methods missing" in modified and "is_refund()" in modified
    assert "<li>src/expense.py: methods from the design missing: is_refund</li>" in modified
    unchanged = file_card(added_file(kind="unchanged", in_proposal=False, tracked=False, lines_added=None,
                                     lines_removed=None, description="Python file unchanged, not part of this proposal"))
    assert "UNCHANGED" in unchanged and "not part of this proposal · not recorded in the manifest" in unchanged
    listed = unchanged_list_html([kept_file("src/service.py")])
    assert '<span class="fa-req-id">src/service.py</span>' in listed and "not part of this proposal" in listed
    assert unchanged_list_html([]) == ""


def test_untrusted_names_and_text_are_escaped():
    evil = added_file(path='src/<script>alert("x")</script>.py', classes=["<img src=x onerror=alert(1)>"],
                      description="<b>injected</b>", problems=["<svg onload=alert(1)>"], design_class=None)
    html = file_card(evil) + notices_html(review_notices(review(files=[evil], refused=["proposal: <iframe>"])))
    assert "<script>" not in html and "<img" not in html and "<svg" not in html and "<iframe>" not in html
    assert "&lt;script&gt;" in html and "&lt;b&gt;injected&lt;/b&gt;" in html
    assert "&lt;svg onload=alert(1)&gt;" in html and "&lt;iframe&gt;" in html


def test_secret_binary_and_large_files_say_why_no_content_is_shown():
    secret = added_file(path="deploy/.env", language="Text", secret=True, classes=[], design_class=None,
                        requirement_refs=[], description="Secret-like file: content excluded from the review",
                        problems=["deploy/.env: secret-like file in the code artifact; its content is not shown"])
    secret_html = file_card(secret)
    assert "Content excluded: secret-like file name" in secret_html and "Problems" not in secret_html
    assert "Binary file: no preview or diff is shown." in file_card(added_file(binary=True))
    assert "Larger than the review limit: no preview or diff is shown." in file_card(added_file(too_large=True))


def test_notices_cover_blocking_outdated_problems_and_downstream_impact():
    syntax = added_file(syntax_error="line 1: invalid syntax",
                        problems=["src/expense.py: Python syntax error at line 1: invalid syntax"])
    big = added_file(path="src/big.py", too_large=True, lines_added=None, lines_removed=None)
    data = review(files=[syntax, big], blocking_inputs=["design"], outdated_inputs=["design"],
                  built_on_design=1, design_version=2,
                  refused=["proposal: src/leak.py: symbolic links are not reviewed"],
                  missing_files=["src/old.py"], downstream_stale=["tests"], not_in_design=["src/helpers.py"])
    levels = [(n.level, n.text) for n in review_notices(data)]
    assert ("error", "Approval is blocked until design is approved.") in levels
    assert ("error", "This proposal was built on design v1, but design v2 is now approved; approval will be "
                     "refused. Run the code phase again.") in levels
    assert ("error", "Python syntax errors in 1 file: src/expense.py.") in levels
    assert ("error", "1 unsafe path refused and not read: "
                     "proposal: src/leak.py: symbolic links are not reviewed.") in levels
    assert ("warning", "1 approved file missing from the workspace: src/old.py.") in levels
    assert ("warning", "Approving this code will mark the approved tests as STALE. Nothing changes now; after "
                       "approval it will need to be updated.") in levels
    assert ("info", "1 file summarised without content (binary or larger than the review limit): "
                    "src/big.py.") in levels
    assert ("info", "1 source module without a design class: src/helpers.py. The code phase cannot delete files, "
                    "so it stays unless removed outside the workflow.") in levels
    assert not any("syntax error at" in text for level, text in levels if level == "warning")
    html = notices_html(review_notices(data))
    assert "BLOCKING" in html and "CHECK" in html and "NOTE" in html
    assert notices_html([]) == ""


def test_traceability_lists_links_and_gaps_and_is_honest_without_a_design():
    html = traceability_html(review(not_in_design=["src/helpers.py"], untraced_design_classes=["CLS-Category"]))
    assert "src/expense.py</span> → <span class=\"fa-nw\">CLS-Expense</span>" in html and "named in docstrings: REQ-001" in html
    assert "Source modules without a design class" in html and "src/helpers.py" in html
    assert "Design classes without a module" in html and "CLS-Category" in html
    assert "Every design class has a module" not in html
    complete = traceability_html(review())
    assert "Every design class has a module and every source module has a design class." in complete
    assert NO_DESIGN_TRACE in traceability_html(review(design_version=None))


def test_builders_work_on_real_engine_output_and_never_show_a_removed_category(tmp_path):
    workspace = Workspace.create(tmp_path / "s1", "Personal Expense Tracker")
    workspace.save_design(DesignModel.model_validate({"project": "P", "classes": [
        {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
         "methods": [{"name": "is_refund", "returns": "bool"}]}]}))
    manifest = Manifest()
    for name in ("requirements", "design"):
        manifest.start_draft(name)
        manifest.submit_for_review(name)
        manifest.approve(name)
    manifest.start_draft("code")
    manifest.submit_for_review("code")
    workspace.save_manifest(manifest)
    workspace.stage("src/expense.py", EXPENSE)
    real = load_code_review(workspace)
    page = code_header(real) + overview_html(real) + file_groups_html(real) + traceability_html(real)
    assert "First code proposal" in page and "Added files" in page and "src/expense.py" in page
    assert "Python file added (8 lines), defines Expense" in page
    assert "REMOVED" not in page and "Removed" not in page
    assert ("Design class", "CLS-Expense") in metadata_rows(real.files[0])
    