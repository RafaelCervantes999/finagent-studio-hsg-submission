"""Human-readable artifact review (WP4 Step 2b-3).

Pure HTML builders (tested without Streamlit) plus small render functions that
arrange them. Data comes from finagent/artifacts/compare.py, so the review always
shows the real staged proposal against the real approved version. All text is
escaped; styling comes from finagent/ui/theme.py.
"""
from __future__ import annotations

import html
import json
from typing import Any

from pydantic import BaseModel, ValidationError

from finagent.artifacts.compare import (
    LIST_FIELDS,
    FieldChange,
    RequirementChange,
    RequirementsComparison,
    RequirementsReview,
    load_requirements_review,
)
from finagent.artifacts.requirements import Requirement, RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.ui.theme import icon

KIND_LABELS = {"added": "Added", "modified": "Modified", "removed": "Removed", "unchanged": "Unchanged"}
# Display labels only: the stored priority values stay 'must', 'should' and 'could'.
PRIORITY_LABELS = {"must": "Must", "should": "Should", "could": "Could"}
TECHNICAL_TITLE = "Technical Diff / Advanced Details"
EXPAND_LIMIT = 5  # approved lists this short open every card; longer lists stay collapsed and compact
VISIBLE_LIMIT = 6  # approved lists show this many rows; "Show N more requirements" reveals the rest


def _e(value: Any) -> str:
    return html.escape(str(value))


def _data(item: Any) -> Any:
    return item.model_dump(exclude_none=True) if isinstance(item, BaseModel) else item


# ---------- item formatting ----------

def format_criterion(item: Any) -> str:
    data = _data(item)
    then = str(data.get("then", "")).rstrip(".")
    return (f"<b>Given</b> {_e(data.get('given', ''))}, <b>when</b> {_e(data.get('when', ''))}, "
            f"<b>then</b> {_e(then)}.")


def format_example(item: Any) -> str:
    data = _data(item)
    inputs = ", ".join(f"{_e(k)} = {_e(v)}" for k, v in data.get("inputs", {}).items())
    expected = ", ".join(f"{_e(k)} = {_e(v)}" for k, v in data.get("expected", {}).items())
    note = f' <span class="fa-muted">({_e(data["note"])})</span>' if data.get("note") else ""
    return f"<b>Inputs</b> {inputs} → <b>Expected</b> {expected}{note}"


def format_item(field: str, item: Any) -> str:
    if field == "acceptance":
        return format_criterion(item)
    if field == "examples":
        return format_example(item)
    return _e(item)


# ---------- requirement cards ----------

def priority_label(priority: str) -> str:
    """Sentence-case display label for a stored priority, e.g. 'must' -> 'Must'."""
    return PRIORITY_LABELS.get(priority, str(priority).capitalize())


def priority_pill(priority: str) -> str:
    return f'<span class="fa-priority fa-priority-{_e(priority)}">{_e(priority_label(priority))}</span>'


def change_pill(kind: str) -> str:
    return f'<span class="fa-change fa-change-{kind}">{KIND_LABELS[kind]}</span>'


def _head(requirement: Requirement, kind: str | None = None) -> str:
    pills = priority_pill(requirement.priority) + (change_pill(kind) if kind else "")
    return (f'<div class="fa-req-head"><span class="fa-req-id">{_e(requirement.id)}</span>'
            f'<span class="fa-req-title">{_e(requirement.title)}</span>'
            f'<span class="fa-req-pills">{pills}</span></div>')


def _body(requirement: Requirement) -> str:
    parts = [f'<div class="fa-req-statement">{_e(requirement.statement)}</div>']
    if requirement.acceptance:
        items = "".join(f"<li>{format_criterion(c)}</li>" for c in requirement.acceptance)
        parts.append(f'<div class="fa-label">Acceptance criteria</div><ol class="fa-list">{items}</ol>')
    if requirement.examples:
        items = "".join(f"<li>{format_example(x)}</li>" for x in requirement.examples)
        parts.append(f'<div class="fa-label">Worked examples</div><ul class="fa-list">{items}</ul>')
    if requirement.assumptions:
        items = "".join(f"<li>{_e(a)}</li>" for a in requirement.assumptions)
        parts.append(f'<div class="fa-label">Assumptions</div><ul class="fa-list">{items}</ul>')
    return "".join(parts)


def requirement_card(requirement: Requirement, kind: str | None = None, collapsible: bool = False,
                     expanded: bool = False) -> str:
    """One requirement. Collapsible cards are <details>: `expanded` opens them by default, and the
    user can still collapse them. The ID and title are visible in the card head, so there is no tooltip."""
    css = f"fa-req fa-requirement fa-req-{kind or 'neutral'}"
    if collapsible:
        state = " open" if expanded else ""
        return (f'<details class="{css}"{state}><summary>{_head(requirement, kind)}</summary>'
                f'{_body(requirement)}</details>')
    return f'<div class="{css}">{_head(requirement, kind)}{_body(requirement)}</div>'


def field_change_html(change: FieldChange, approved_version: int | None, proposed_version: int | None) -> str:
    """Before/after for text fields; removed (−) and added (+) items for list fields."""
    label = _e(change.label)
    if change.field in LIST_FIELDS:
        rows = [f'<li class="fa-removed">− {format_item(change.field, i)}</li>' for i in change.removed_items]
        rows += [f'<li class="fa-added">+ {format_item(change.field, i)}</li>' for i in change.added_items]
        if not rows:
            rows = ['<li class="fa-muted">Same items in a new order</li>']
        return f'<div class="fa-diff"><div class="fa-diff-label">{label}</div><ul class="fa-diff-list">{"".join(rows)}</ul></div>'
    return (f'<div class="fa-diff"><div class="fa-diff-label">{label}</div><div class="fa-diff-cols">'
            f'<div class="fa-before"><div class="fa-col-label">Approved v{_e(approved_version)}</div>{_e(change.before)}</div>'
            f'<div class="fa-after"><div class="fa-col-label">Proposed v{_e(proposed_version)}</div>{_e(change.after)}</div>'
            f'</div></div>')


def modified_card(change: RequirementChange, approved_version: int | None, proposed_version: int | None) -> str:
    requirement = change.after
    fields = "".join(field_change_html(f, approved_version, proposed_version) for f in change.fields)
    count = f'{len(change.fields)} field change{"s" if len(change.fields) != 1 else ""}'
    return (f'<div class="fa-req fa-requirement fa-req-modified">{_head(requirement, "modified")}'
            f'<div class="fa-muted fa-req-count">{count}</div>{fields}'
            f'<details class="fa-req-inner"><summary>Show the full proposed requirement</summary>{_body(requirement)}</details>'
            f'</div>')


# ---------- headers and summary ----------

def version_header(comparison: RequirementsComparison) -> str:
    proposed = f'<span class="fa-version fa-version-proposed">Proposed v{_e(comparison.proposed_version)} · in review</span>'
    if comparison.is_initial:
        versions = f'{proposed}<span class="fa-muted">Initial proposal, nothing approved yet</span>'
    else:
        versions = (f'<span class="fa-version fa-version-approved">Approved v{_e(comparison.approved_version)}</span>'
                    f'<span class="fa-arrow">→</span>{proposed}')
    return (f'<div class="fa-review-head"><div class="fa-review-title">Requirements review</div>'
            f'<div class="fa-review-versions">{versions}</div></div>')


def priority_summary(document: RequirementsDocument) -> str:
    """'3 requirements' plus one pill per priority (Must, Should, Could; zeros shown), from the document."""
    total = len(document.requirements)
    counts = {p: sum(r.priority == p for r in document.requirements) for p in PRIORITY_LABELS}
    pills = "".join(f'<span class="fa-priority fa-priority-{p}{" fa-zero" if not n else ""}">{n} {PRIORITY_LABELS[p]}</span>'
                    for p, n in counts.items())
    noun = "requirement" if total == 1 else "requirements"
    return (f'<span class="fa-priority-summary" role="group" aria-label="Requirements by priority">'
            f'<span class="fa-muted fa-req-total">{total} {noun}</span>{pills}</span>')


REQUIREMENTS_HINT = "Open a requirement to see its statement, acceptance criteria and examples."


def approved_header(version: int | None, document: RequirementsDocument) -> str:
    """Heading and hint, then the summary strip (approved version, total and per-priority counts) that heads the
    requirement list (_render_approved wraps the rows in .fa-req-list right below it)."""
    return (f'<div class="fa-req-intro"><div class="fa-review-title">Approved requirements</div>'
            f'<div class="fa-req-hint">{_e(REQUIREMENTS_HINT)}</div></div>'
            f'<div class="fa-req-strip"><span class="fa-version fa-version-approved">{icon("check")}'
            f'Approved v{_e(version)}</span><span class="fa-strip-sep" aria-hidden="true"></span>'
            f'{priority_summary(document)}</div>')


def summary_html(comparison: RequirementsComparison) -> str:
    counts = comparison.counts
    chips = "".join(f'<span class="fa-chip fa-chip-{kind}">{counts[kind]} {kind}</span>' for kind in counts)
    notes = []
    if comparison.project_renamed:
        notes.append(f"Project renamed: {comparison.project_renamed[0]} → {comparison.project_renamed[1]}")
    if comparison.open_questions_added:
        notes.append(f"{len(comparison.open_questions_added)} new open question(s)")
    if comparison.open_questions_resolved:
        notes.append(f"{len(comparison.open_questions_resolved)} open question(s) resolved")
    if not comparison.is_initial and not comparison.has_changes:
        notes.append("No differences from the approved version.")
    notes_html = "".join(f'<div class="fa-summary-note">{_e(n)}</div>' for n in notes)
    return f'<div class="fa-summary">{chips}</div>{notes_html}'


def review_card_summary(review: RequirementsReview) -> str:
    """The P1 Review decision card's one-line summary: added / modified / removed counts (always all
    three, so a zero is visible) and the unchanged count, from the same comparison the Artifact tab shows."""
    if review.status == "invalid":
        return ('<div class="fa-summary-note" role="note">The proposal could not be read. '
                'Open the Artifact tab for the technical details before deciding.</div>')
    if review.status != "ok" or review.comparison is None:
        return ""
    comparison = review.comparison
    counts = comparison.counts
    chips = "".join(f'<span class="fa-chip fa-chip-{kind}">{counts[kind]} {kind}</span>'
                    for kind in ("added", "modified", "removed"))
    lead = "Initial proposal" if comparison.is_initial else "Proposed changes"
    unchanged = f'<span class="fa-muted">{counts["unchanged"]} unchanged</span>' if counts["unchanged"] else ""
    return (f'<div class="fa-summary" role="group" aria-label="{lead}">'
            f'<span class="fa-muted">{lead}:</span>{chips}{unchanged}</div>')


def section_title(title: str, count: int) -> str:
    return f'<div class="fa-section-title">{_e(title)} <span class="fa-count">{count}</span></div>'


OPEN_QUESTIONS_HINT = ("Left open by the Requirements Analyst. To settle one, mention it in your next instruction "
                       "or edit the requirements yourself below.")


def questions_html(questions: list[str], title: str = "Open questions", hint: str = "") -> str:
    """Open questions as a card: icon, title and count, an optional hint, then numbered rows."""
    if not questions:
        return ""
    items = "".join(f'<li><span class="fa-qnum" aria-hidden="true">{n}</span><span>{_e(q)}</span></li>'
                    for n, q in enumerate(questions, start=1))
    hint_html = f'<div class="fa-qcard-hint">{_e(hint)}</div>' if hint else ""
    return (f'<div class="fa-qcard" role="group" aria-label="{_e(title)}"><div class="fa-qcard-head">'
            f'<span class="fa-qcard-icon">{icon("question")}</span><span class="fa-qcard-title">{_e(title)}</span>'
            f'<span class="fa-count">{len(questions)}</span></div>{hint_html}<ol class="fa-qlist">{items}</ol></div>')


# ---------- render functions (Streamlit) ----------

def render_requirements(workspace: Workspace, staged_files: list[str]) -> dict | None:
    """The P1 Artifact view: proposal review when one is staged, otherwise the approved document. Returns the
    developer's edit from the edit panel (the page saves it as a proposal), or None."""
    import streamlit as st

    review = load_requirements_review(workspace)
    if review.status == "ok" and review.comparison is not None:
        _render_proposal(st, review.comparison)
    else:
        if review.status == "invalid":
            st.error(f"{review.error} The technical details below show the raw proposal.")
        _render_approved(st, workspace, review.approved_version)
    with st.container(key="p1_edit_panel"):        # styled as the follow-up of the open questions
        action = edit_panel(st, workspace)
    if staged_files:
        _render_technical(st, workspace, staged_files)
    return action


def edit_panel(st, workspace: Workspace) -> dict | None:
    """P1: edit one requirement of the document on screen (or add one) and save it as a proposal for review."""
    from finagent.orchestrator.requirement_edits import acceptance_text, editable_document

    document = editable_document(workspace)
    if document is None:
        return None
    by_id = {r.id: r for r in document.requirements}
    with st.expander("Edit the requirements yourself", icon=":material/edit_note:",
                     expanded=st.session_state.get("req_edit_target") is not None):
        st.caption("Your edit becomes a proposal you review and approve like the agent's (no AI request). It edits "
                   + ("the proposal under review." if workspace.load_manifest().state_of("requirements").value
                      == "IN_REVIEW" else "a new version of the approved requirements."))
        if st.session_state.get("req_edit_target") not in [*by_id, "new", None]:
            st.session_state.pop("req_edit_target", None)
        target = st.selectbox("Requirement", ["new", *by_id], index=None, key="req_edit_target",
                              placeholder="Choose a requirement to edit, or add a new one",
                              format_func=lambda i: "+ New requirement" if i == "new" else f"{i} · {by_id[i].title}")
        if target is None:
            return None
        current = by_id.get(target)
        title = st.text_input("Title", value=current.title if current else "", key=f"comment_req_edit_title_{target}")
        statement = st.text_area("Statement", value=current.statement if current else "The system shall ",
                                 key=f"comment_req_edit_statement_{target}", height=80)
        acceptance = st.text_area("Acceptance criteria, one per line: given | when | then",
                                  value=acceptance_text(current.acceptance) if current else "",
                                  key=f"comment_req_edit_acceptance_{target}", height=100)
        priorities = ["must", "should", "could"]
        priority = st.selectbox("Priority", priorities, key=f"comment_req_edit_priority_{target}",
                                index=priorities.index(current.priority) if current else 0)
        action = None
        cols = st.columns([1, 1, 3])
        if cols[0].button("Save as proposal", key="req_edit_save", icon=":material/save:"):
            action = {"target": target, "title": title, "statement": statement, "acceptance": acceptance,
                      "priority": priority, "type_": current.type if current else "functional"}
        if cols[1].button("Remove requirement", key="req_edit_remove", icon=":material/delete:",
                          disabled=current is None):
            action = {"target": target, "title": "", "statement": "", "acceptance": "", "remove": True}
        return action


def _render_proposal(st, comparison: RequirementsComparison) -> None:
    st.markdown(version_header(comparison) + summary_html(comparison), unsafe_allow_html=True)
    approved, proposed = comparison.approved_version, comparison.proposed_version
    for kind in ("added", "modified", "removed"):
        changes = comparison.by_kind(kind)
        if not changes:
            continue
        if kind == "modified":
            cards = [modified_card(c, approved, proposed) for c in changes]
        elif kind == "removed":
            cards = [requirement_card(c.before, "removed") for c in changes]
        else:
            cards = [requirement_card(c.after, "added") for c in changes]
        st.markdown(section_title(KIND_LABELS[kind], len(changes)) + "".join(cards), unsafe_allow_html=True)
    unchanged = comparison.by_kind("unchanged")
    if unchanged:
        with st.expander(f"Unchanged requirements ({len(unchanged)})"):
            st.markdown("".join(requirement_card(c.after, "unchanged", collapsible=True) for c in unchanged),
                        unsafe_allow_html=True)
    if comparison.open_questions_added:
        st.markdown(questions_html(comparison.open_questions_added, "New open questions"), unsafe_allow_html=True)


def _render_approved(st, workspace: Workspace, version: int | None) -> None:
    try:
        document = workspace.load_requirements()
    except ValidationError:
        st.error("The approved requirements file could not be read.")
        return
    if document is None:
        st.markdown(empty_requirements_html(), unsafe_allow_html=True)
        return
    expanded = len(document.requirements) <= EXPAND_LIMIT  # short lists open; long lists stay compact
    rows = requirements_list_html(document.requirements, expanded, f"fa-req-more-{workspace.root.name}")
    # Keyed by workspace, so a switch mounts a fresh list: the browser keeps a reused checkbox's state, and another
    # project's list would otherwise open already expanded
    with st.container(key=f"p1_requirements_{workspace.root.name}"):
        st.markdown(approved_header(version if version is not None else document.version, document) + rows
                    + questions_html(document.open_questions, hint=OPEN_QUESTIONS_HINT), unsafe_allow_html=True)


def empty_requirements_html() -> str:
    """The Artifact tab before any requirements are approved: a quiet placeholder that says what comes next."""
    return ('<div class="fa-empty" role="note"><span class="fa-empty-icon">' + icon("requirements") + '</span><div>'
            '<div class="fa-empty-title">No approved requirements yet</div>'
            '<div class="fa-empty-text">Describe your project idea above and run the requirements phase. The '
            "Requirements Analyst's proposal appears here for your review.</div></div></div>")


def requirements_list_html(requirements: list[Requirement], expanded: bool = False, toggle_id: str = "fa-req-more",
                           limit: int = VISIBLE_LIMIT) -> str:
    """The approved requirements as one grouped list: the first `limit` rows, then the rest behind a full-width
    "Show N more requirements (REQ-a – REQ-b)" control that turns into "Show fewer requirements". The control is a
    visually hidden checkbox and its label (pure CSS, no rerun), so each row keeps its own open/closed state and the
    page does not reload. A list of `limit` rows or fewer has no control."""
    cards = [requirement_card(r, collapsible=True, expanded=expanded) for r in requirements]
    if len(cards) <= limit:
        return f'<div class="fa-req-list">{"".join(cards)}</div>'
    rest = requirements[limit:]
    count = len(rest)
    span = _e(rest[0].id) if count == 1 else f"{_e(rest[0].id)} – {_e(rest[-1].id)}"
    more = f"Show {count} more requirement{'s' if count != 1 else ''} ({span})"
    toggle = _e(toggle_id)
    return (f'<div class="fa-req-list">{"".join(cards[:limit])}'
            f'<input type="checkbox" id="{toggle}" class="fa-req-more-toggle" aria-label="Show all requirements">'
            f'<div class="fa-req-rest">{"".join(cards[limit:])}</div>'
            f'<label for="{toggle}" class="fa-req-more"><span class="fa-more-show">{more}</span>'
            f'<span class="fa-more-hide">Show fewer requirements</span></label></div>')


def _render_technical(st, workspace: Workspace, staged_files: list[str]) -> None:
    with st.expander(TECHNICAL_TITLE, icon=":material/code:"):
        st.caption("Staged files: " + ", ".join(staged_files))
        st.code(workspace.diff_staged(staged_files) or "(no changes)", language="diff")
        raw_path = workspace.staging_dir / "requirements.json"
        if raw_path.exists():
            raw = raw_path.read_text(encoding="utf-8")
            try:
                st.json(json.loads(raw), expanded=False)
            except json.JSONDecodeError:
                st.code(raw, language="json")
                