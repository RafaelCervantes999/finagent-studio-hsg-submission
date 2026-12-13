"""Tests for the human-readable requirements review: HTML builders and the real app."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.compare import compare_requirements
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import Requirement, RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.ui.review_views import (
    TECHNICAL_TITLE,
    field_change_html,
    modified_card,
    requirement_card,
    summary_html,
    version_header,
)

APP = Path(__file__).resolve().parents[1] / "app.py"
CRITERION = {"given": "a food budget of 200.00 CHF", "when": "215.50 CHF is spent", "then": "a warning shows"}


def req(req_id="REQ-001", title="Record an expense", statement="The system shall record an expense in CHF.",
        priority="must", acceptance=None, examples=None, assumptions=None):
    return {"id": req_id, "title": title, "statement": statement, "priority": priority,
            "acceptance": acceptance if acceptance is not None else [CRITERION],
            "examples": examples or [], "assumptions": assumptions or []}


def doc(*requirements, version=1):
    return RequirementsDocument.model_validate({"project": "Personal Expense Tracker", "version": version,
                                                "requirements": list(requirements)})


# ---------- HTML builders ----------

def test_requirement_card_shows_every_part_and_escapes_text():
    card = requirement_card(Requirement.model_validate(req(
        title="Budgets <script>", examples=[{"inputs": {"budget": "200.00 CHF"}, "expected": {"over": "15.50 CHF"}}],
        assumptions=["Single user"])))
    assert '<span class="fa-req-id">REQ-001</span>' in card
    assert "Budgets &lt;script&gt;" in card and "<script>" not in card
    assert ">Must</span>" in card and ">MUST<" not in card and "The system shall record an expense in CHF." in card
    assert "<b>Given</b> a food budget of 200.00 CHF, <b>when</b> 215.50 CHF is spent, <b>then</b> a warning shows." in card
    assert "<b>Inputs</b> budget = 200.00 CHF → <b>Expected</b> over = 15.50 CHF" in card
    assert "Single user" in card


def test_cards_carry_their_change_kind_and_can_collapse():
    requirement = Requirement.model_validate(req())
    added = requirement_card(requirement, "added")
    assert 'class="fa-req fa-requirement fa-req-added"' in added and ">Added</span>" in added and "ADDED" not in added
    collapsible = requirement_card(requirement, collapsible=True)
    assert collapsible.startswith("<details") and "<summary>" in collapsible
    assert "title=" not in collapsible and "open" not in collapsible.split(">", 1)[0]   # no tooltip; collapsed
    assert '<span class="fa-req-id">REQ-001</span><span class="fa-req-title">Record an expense</span>' in collapsible


def test_version_header_separates_approved_and_proposed():
    revision = compare_requirements(doc(req(), version=2), doc(req(), version=3), 2, 3)
    header = version_header(revision)
    assert "Approved v2" in header and "Proposed v3 · in review" in header
    initial = version_header(compare_requirements(None, doc(req()), None, 1))
    assert "Initial proposal, nothing approved yet" in initial and "Approved v" not in initial


def test_summary_lists_real_counts_and_notes():
    approved = doc(req(), req("REQ-002", title="Budgets"))
    proposed = doc(req(), req("REQ-002", title="Monthly budgets"), req("REQ-003", title="Refunds"), version=2)
    html = summary_html(compare_requirements(approved, proposed))
    for chip in ["1 added", "1 modified", "0 removed", "1 unchanged"]:
        assert chip in html
    unchanged = summary_html(compare_requirements(approved, approved))
    assert "No differences from the approved version." in unchanged


def test_text_fields_show_both_versions_side_by_side():
    approved = doc(req(), version=2)
    proposed = doc(req(statement="The system shall record an expense in CHF or EUR."), version=3)
    change = compare_requirements(approved, proposed, 2, 3).changes[0]
    html = field_change_html(change.fields[0], 2, 3)
    assert "Approved v2" in html and "Proposed v3" in html
    assert "expense in CHF." in html and "CHF or EUR." in html


def test_list_fields_show_removed_and_added_items():
    new = {"given": "no expenses", "when": "an expense is added", "then": "it is listed"}
    approved = doc(req(acceptance=[CRITERION]))
    proposed = doc(req(acceptance=[new]))
    change = compare_requirements(approved, proposed, 1, 2).changes[0]
    card = modified_card(change, 1, 2)
    assert 'class="fa-removed">− <b>Given</b> a food budget' in card
    assert 'class="fa-added">+ <b>Given</b> no expenses' in card
    assert "1 field change" in card and "Show the full proposed requirement" in card


# ---------- the real app ----------

@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def start_app():
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    return app


def html_blocks(app):
    return " ".join(block.value for block in app.markdown)


def manifest_with(approvals, in_review):
    manifest = Manifest()
    for _ in range(approvals):
        manifest.start_draft("requirements")
        manifest.submit_for_review("requirements")
        manifest.approve("requirements")
    if in_review:
        manifest.start_draft("requirements")
        manifest.submit_for_review("requirements")
    return manifest


def test_a_revision_is_reviewed_against_the_approved_version(root):
    workspace = Workspace.create(root / "s1", "Personal Expense Tracker")
    workspace.save_manifest(manifest_with(approvals=2, in_review=True))
    workspace.save_requirements(doc(req(), req("REQ-002", title="Budgets"), version=2))
    proposed = doc(req(), req("REQ-002", title="Budgets", statement="The system shall warn at 80 percent of a budget."),
                   req("REQ-003", title="Refunds"), version=3)
    workspace.stage("requirements.json", proposed.model_dump_json())

    app = start_app()
    page = html_blocks(app)
    assert "Approved v2" in page and "Proposed v3 · in review" in page
    assert "1 added" in page and "1 modified" in page and "1 unchanged" in page
    assert "The system shall warn at 80 percent of a budget." in page
    labels = [expander.label for expander in app.expander]
    assert TECHNICAL_TITLE in labels and "Unchanged requirements (1)" in labels
    assert any("requirements.json" in block.value for block in app.code)  # the original diff is kept


def test_without_a_proposal_the_approved_document_is_shown(root):
    workspace = Workspace.create(root / "s1", "Personal Expense Tracker")
    workspace.save_manifest(manifest_with(approvals=1, in_review=False))
    workspace.save_requirements(doc(req()))
    app = start_app()
    page = html_blocks(app)
    assert "Approved requirements" in page and "Approved v1" in page
    assert '<span class="fa-req-id">REQ-001</span><span class="fa-req-title">Record an expense</span>' in page
    assert TECHNICAL_TITLE not in [expander.label for expander in app.expander]


def test_an_invalid_proposal_shows_an_error_and_the_technical_details(root):
    workspace = Workspace.create(root / "s1", "Personal Expense Tracker")
    workspace.save_manifest(manifest_with(approvals=0, in_review=True))
    workspace.stage("requirements.json", "{not json")
    app = start_app()
    assert any("not valid" in box.value for box in app.error)
    assert TECHNICAL_TITLE in [expander.label for expander in app.expander]


def test_a_removed_requirement_keeps_its_approved_content_and_is_marked_removed(root):
    workspace = Workspace.create(root / "s1", "Personal Expense Tracker")
    workspace.save_manifest(manifest_with(approvals=1, in_review=True))
    removed_statement = "The system shall export one month of expenses to a CSV file."
    approved = doc(req(), req("REQ-002", title="CSV export", statement=removed_statement,
                              priority="could", acceptance=[]), version=1)
    workspace.save_requirements(approved)
    proposed = doc(req(), version=2)  # the proposal drops REQ-002
    workspace.stage("requirements.json", proposed.model_dump_json())

    # 1. The comparison identifies REQ-002 as removed
    comparison = compare_requirements(workspace.load_requirements(), proposed, 1, 2)
    assert [(c.requirement_id, c.kind) for c in comparison.changes] == [
        ("REQ-001", "unchanged"), ("REQ-002", "removed")]
    (removed,) = comparison.by_kind("removed")
    assert removed.after is None
    assert removed.before.statement == removed_statement

    # 4. The proposed version itself does not contain the removed requirement
    assert "REQ-002" not in proposed.ids()

    app = start_app()
    page = html_blocks(app)
    assert "1 removed" in page
    # 3. The Removed label and the removed-card styling are applied
    assert 'class="fa-req fa-requirement fa-req-removed"><div class="fa-req-head"><span class="fa-req-id">REQ-002</span>' in page
    assert '<span class="fa-change fa-change-removed">Removed</span>' in page
    # 2. The original approved content stays visible for comparison
    assert removed_statement in page
    # The removed requirement appears exactly once, as the removed card, never as proposed content
    assert page.count('<span class="fa-req-title">CSV export</span>') == 1


# ---------- P1-D: the review card summary ----------

def test_review_card_summary_handles_unreadable_and_missing_proposals():
    from finagent.artifacts.compare import RequirementsReview
    from finagent.ui.review_views import review_card_summary

    invalid = review_card_summary(RequirementsReview(status="invalid"))
    assert "could not be read" in invalid and "Artifact tab" in invalid and 'role="note"' in invalid
    assert review_card_summary(RequirementsReview(status="no_proposal")) == ""


# ---------- P1-F: readable requirement cards ----------

def test_priority_labels_are_sentence_case_and_stored_values_are_kept():
    from finagent.ui.review_views import priority_label, priority_pill

    assert [priority_label(p) for p in ("must", "should", "could")] == ["Must", "Should", "Could"]
    assert priority_pill("should") == '<span class="fa-priority fa-priority-should">Should</span>'
    requirement = Requirement.model_validate(req(priority="could"))
    assert requirement.priority == "could"                                     # the stored value is unchanged
    assert ">Could</span>" in requirement_card(requirement) and "COULD" not in requirement_card(requirement)


def test_change_labels_are_sentence_case_and_comparison_data_is_unchanged():
    from finagent.ui.review_views import change_pill

    assert [change_pill(k) for k in ("added", "modified", "removed", "unchanged")] == [
        f'<span class="fa-change fa-change-{k}">{k.capitalize()}</span>'
        for k in ("added", "modified", "removed", "unchanged")]
    comparison = compare_requirements(doc(req()), doc(req(), req("REQ-002", title="Budgets")), 1, 2)
    assert [c.kind for c in comparison.changes] == ["unchanged", "added"]       # data still lower-case kinds


def test_approved_header_summarises_priorities_with_zeros_and_plurals():
    from finagent.ui.review_views import approved_header, priority_summary

    three = doc(req("REQ-001"), req("REQ-002", priority="must"), req("REQ-003", priority="could", acceptance=[]))
    summary = priority_summary(three)
    assert 'role="group" aria-label="Requirements by priority"' in summary
    assert ">3 requirements</span>" in summary
    assert ">2 Must</span>" in summary and ">0 Should</span>" in summary and ">1 Could</span>" in summary
    assert ">1 requirement</span>" in priority_summary(doc(req()))              # singular
    assert "Approved v4" in approved_header(4, three) and summary in approved_header(4, three)


def test_cards_escape_titles_ids_and_body_and_have_no_duplicate_tooltip():
    card = requirement_card(Requirement.model_validate(req(title='Split "50/50" <b>evenly</b>')),
                            collapsible=True, expanded=True)
    assert "Split &quot;50/50&quot; &lt;b&gt;evenly&lt;/b&gt;" in card and "<b>evenly</b>" not in card
    assert "title=" not in card                                                  # ID and title are visible instead
    assert card.startswith('<details class="fa-req fa-requirement fa-req-neutral" open>')


def approved_app(root, count):
    workspace = Workspace.create(root / "s1", "Personal Expense Tracker")
    workspace.save_manifest(manifest_with(approvals=1, in_review=False))
    workspace.save_requirements(doc(*[req(f"REQ-{n:03d}", title=f"Requirement {n}") for n in range(1, count + 1)]))
    return html_blocks(start_app())


def test_five_or_fewer_approved_requirements_open_by_default(root):
    page = approved_app(root, 5)
    assert page.count('<details class="fa-req fa-requirement fa-req-neutral" open>') == 5
    assert "The system shall record an expense in CHF." in page                 # full statements kept


def test_longer_approved_lists_stay_collapsed(root):
    page = approved_app(root, 6)
    assert page.count('<details class="fa-req fa-requirement fa-req-neutral">') == 6
    assert " open>" not in page.split("Approved requirements", 1)[1]
    assert ">6 requirements</span>" in page and ">6 Must</span>" in page


def test_wrapping_styles_apply_to_p1_requirement_cards_only():
    from finagent.ui.theme import stylesheet

    css = stylesheet()
    title = css.split(".fa-requirement .fa-req-title {", 1)[1].split("}", 1)[0]
    assert "overflow-wrap: anywhere" in title and "min-width: 0" in title
    assert "flex-wrap: wrap" in css.split(".fa-requirement .fa-req-pills {", 1)[1].split("}", 1)[0]
    assert ".fa-req-title { font-size: 17px; font-weight: 600; color: #18283D; }" in css   # shared rule untouched


def test_long_approved_lists_show_six_rows_then_a_show_more_control():
    from finagent.ui.review_views import requirements_list_html

    requirements = [Requirement.model_validate(req(f"REQ-{n:03d}", title=f"Requirement {n}")) for n in range(1, 19)]
    page = requirements_list_html(requirements, toggle_id="more-s1")
    visible, rest = page.split('<div class="fa-req-rest">', 1)
    assert visible.count('<details class="fa-req fa-requirement') == 6 and "REQ-006" in visible and "REQ-007" not in visible
    assert rest.count('<details class="fa-req fa-requirement') == 12                # every row is still there
    assert ">Show 12 more requirements (REQ-007 – REQ-018)</span>" in page
    assert ">Show fewer requirements</span>" in page
    assert '<input type="checkbox" id="more-s1"' in page and '<label for="more-s1"' in page
    one_more = requirements_list_html(requirements[:7])
    assert ">Show 1 more requirement (REQ-007)</span>" in one_more
    for short in (requirements[:6], requirements[:1]):                               # six or fewer: no control
        assert "fa-req-more" not in requirements_list_html(short)


def test_the_show_more_control_is_pure_css_and_keyboard_reachable():
    from finagent.ui.theme import stylesheet

    css = stylesheet()
    assert "display: none" in css.split(".fa-req-rest {", 1)[1].split("}", 1)[0]
    assert ".fa-req-more-toggle:checked ~ .fa-req-rest { display: block; }" in css
    toggle = css.split(".fa-req-more-toggle {", 1)[1].split("}", 1)[0]
    assert "opacity: 0" in toggle and "display: none" not in toggle                  # hidden, still focusable
    assert ".fa-req-more-toggle:focus-visible ~ .fa-req-more { outline: 2px solid" in css


def test_approved_page_with_many_requirements_shows_the_control(root):
    page = approved_app(root, 18)
    assert ">18 requirements</span>" in page and ">18 Must</span>" in page          # counts unchanged
    assert ">Show 12 more requirements (REQ-007 – REQ-018)</span>" in page
    assert page.count('<details class="fa-req fa-requirement fa-req-neutral">') == 18
