"""Human-readable P4 code review: HTML builders (WP4 Step 2b-5B-2a).

Pure functions over CodeReview and FileReview from finagent/artifacts/code_compare.py.
They never read files, never compare anything themselves and never describe what code
does beyond what the engine determined (file kind, line counts, AST outline, design link,
requirement IDs named in docstrings). File contents reach the interface only through
read_preview() and file_diff() in the render step. Every file name, identifier and
message is HTML-escaped, because generated code and its file names are untrusted.
The code artifact protocol cannot delete files, so there is no "removed" category.
Styling reuses the review classes in finagent/ui/theme.py; no new CSS is needed.
"""
from __future__ import annotations

import html
from collections import Counter
from typing import Any, Literal

from pydantic import BaseModel

from finagent.artifacts.code_compare import CodeReview, FileReview
from finagent.ui.design_views import section_title
from finagent.ui.theme import icon, language_icon

KIND_LABELS = {"added": "ADDED", "modified": "MODIFIED", "unchanged": "UNCHANGED"}
# P4 has no phase run: the Developer writes one module per click (found in the December 2026 browser journey, where
# the old text pointed at a "code phase" run the page does not have)
NO_CODE = ("No code yet. Once the design is approved, generate it one module at a time with Generate next module, "
           "then submit the code for review.")
NO_DESIGN_TRACE = "No approved design was found, so design traceability cannot be checked."
TRACE_SOURCE = ("Design links follow the blueprint's module naming rule (class ExpenseService -> "
                "src/expense_service.py); requirement IDs come from the design and from docstrings.")

NoticeLevel = Literal["error", "warning", "info"]


class ReviewNotice(BaseModel):
    """One check shown before approval; text is plain and escaped when rendered."""

    level: NoticeLevel
    text: str


def _e(value: Any) -> str:
    return html.escape(str(value))


def _chip(text: str, kind: str | None = None) -> str:
    css = f"fa-chip fa-chip-{kind}" if kind else "fa-chip"
    return f'<span class="{css}">{_e(text)}</span>'


def _pill(kind: str) -> str:
    return f'<span class="fa-change fa-change-{kind}">{KIND_LABELS[kind]}</span>'


def _tag(text: str) -> str:
    return f'<span class="fa-change fa-change-unchanged">{_e(text)}</span>'


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _plural(n: int, singular: str, plural: str | None = None) -> str:
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def _line_text(file: FileReview) -> str:
    if file.lines_added is None or file.lines_removed is None:
        return ""
    return f"+{file.lines_added} −{file.lines_removed} lines"


# ---------- header and overview ----------

def _design_text(review: CodeReview) -> str:
    built, current = review.built_on_design, review.design_version
    if built is not None and built == current:
        return f"Built on design v{built}, the currently approved design."
    if built is not None and current is not None:
        return f"Built on design v{built}; the approved design is now v{current}."
    if built is not None:
        return f"Built on design v{built}."
    if current is not None:
        return f"Approved design: v{current}."
    return ""


def code_header(review: CodeReview) -> str:
    """Icon, title, the design it is built on, and the version labels; never mixes approved code with the proposal."""
    approved = (f'<span class="fa-version fa-version-approved">{icon("check")}Approved v{_e(review.approved_version)}'
                '</span>' if review.approved_version is not None else "")
    if review.status == "ok":
        proposed = (f'<span class="fa-version fa-version-proposed">Proposed v{_e(review.proposed_version)} · in review</span>'
                    if review.proposed_version is not None
                    else '<span class="fa-version fa-version-proposed">Proposal staged</span>')
        if review.approved_version is None:
            versions = proposed + '<span class="fa-muted">First code proposal, no approved code yet</span>'
        else:
            versions = f'{approved}<span class="fa-arrow">→</span>{proposed}'
        title = "Code review"
    elif review.approved_version is not None:
        versions, title = approved, "Approved code"
    else:
        return ""
    design = _design_text(review)
    sub = f'<div class="fa-art-sub">{_e(design)}</div>' if design else ""
    return (f'<div class="fa-art-head"><div class="fa-art-lead"><span class="fa-art-icon">{icon("code")}</span>'
            f'<div><div class="fa-art-title">{title}</div>{sub}</div></div>'
            f'<div class="fa-review-versions">{versions}</div></div>')


def _kept_sentence(count: int) -> str:
    """'1 approved file is ... and remains unchanged.' / '2 approved files are ... and remain unchanged.'"""
    if count == 1:
        return "1 approved file is not part of this proposal and remains unchanged."
    return f"{count} approved files are not part of this proposal and remain unchanged."


def _unmeasured_sentence(count: int) -> str:
    return f"Line counts exclude {_plural(count, 'file')} that could not be compared."


def overview_html(review: CodeReview) -> str:
    """Change summary of the proposal, or a short inventory of the approved code."""
    if review.status != "ok":
        if not review.files:
            return ""
        languages = Counter(f.language for f in review.files)
        badges = [f'<span class="fa-badge">{icon("file")}{_e(_plural(len(review.files), "approved file"))}</span>']
        badges += [f'<span class="fa-badge">{language_icon(language)}{_e(f"{count} {language}")}</span>'
                   for language, count in sorted(languages.items())]
        if review.built_on_design is not None:
            badges.append(f'<span class="fa-badge">{icon("layers")}Built on design v{_e(review.built_on_design)}</span>')
        return f'<div class="fa-badges">{"".join(badges)}</div>'

    counts = review.counts(proposal_only=True)
    proposal = review.proposal_files
    measurable = [f for f in proposal if f.lines_added is not None and f.lines_removed is not None]
    added = sum(f.lines_added for f in measurable)
    removed = sum(f.lines_removed for f in measurable)
    chips = [_chip(f"{counts[k]} {k}", k) for k in counts] + [_chip(f"+{added} −{removed} lines")]
    notes = []
    unmeasured = [f for f in proposal if f.lines_added is None and f.kind != "unchanged"]
    if unmeasured:
        notes.append(_unmeasured_sentence(len(unmeasured)))
    kept = [f for f in review.files if not f.in_proposal]
    if kept:
        notes.append(_kept_sentence(len(kept)))
    note_html = "".join(f'<div class="fa-summary-note">{_e(n)}</div>' for n in notes)
    return section_title("Change summary") + f'<div class="fa-summary">{"".join(chips)}</div>' + note_html


# ---------- checks before approval ----------

def review_notices(review: CodeReview) -> list[ReviewNotice]:
    """Blocking problems, things to check and notes, derived only from the engine's results."""
    notices: list[ReviewNotice] = []
    if review.blocking_inputs:
        names = review.blocking_inputs
        notices.append(ReviewNotice(level="error", text=(
            f"Approval is blocked until {_join(names)} {'is' if len(names) == 1 else 'are'} approved.")))
    for name in review.outdated_inputs:
        if name == "design" and review.built_on_design is not None and review.design_version is not None:
            text = (f"This proposal was built on design v{review.built_on_design}, but design "
                    f"v{review.design_version} is now approved; approval will be refused. Run the code phase again.")
        else:
            text = f"This proposal was built on an older approved {name}; approval will be refused. Run the code phase again."
        notices.append(ReviewNotice(level="error", text=text))
    syntax = [f.path for f in review.files if f.syntax_error]
    if syntax:
        notices.append(ReviewNotice(level="error", text=(
            f"Python syntax errors in {_plural(len(syntax), 'file')}: {', '.join(syntax)}.")))
    if review.refused:
        notices.append(ReviewNotice(level="error", text=(
            f"{_plural(len(review.refused), 'unsafe path')} refused and not read: " + "; ".join(review.refused) + ".")))
    if review.missing_files:
        notices.append(ReviewNotice(level="warning", text=(
            f"{_plural(len(review.missing_files), 'approved file')} missing from the workspace: "
            f"{', '.join(review.missing_files)}.")))
    for file in review.files:
        if file.secret:
            notices.append(ReviewNotice(level="warning", text=(
                f"{file.path}: secret-like file in the code artifact; its content is excluded from the review.")))
            continue
        for problem in file.problems:
            if "syntax error" not in problem:
                notices.append(ReviewNotice(level="warning", text=problem))
    if review.downstream_stale:
        names = review.downstream_stale
        notices.append(ReviewNotice(level="warning", text=(
            f"Approving this code will mark the approved {_join(names)} as STALE. Nothing changes now; after "
            f"approval {'it' if len(names) == 1 else 'they'} will need to be updated.")))
    hidden = [f.path for f in review.files if f.binary or f.too_large]
    if hidden:
        notices.append(ReviewNotice(level="info", text=(
            f"{_plural(len(hidden), 'file')} summarised without content (binary or larger than the review limit): "
            f"{', '.join(hidden)}.")))
    if review.not_in_design:
        notices.append(ReviewNotice(level="info", text=(
            f"{_plural(len(review.not_in_design), 'source module')} without a design class: "
            f"{', '.join(review.not_in_design)}. The code phase cannot delete files, so "
            f"{'it stays' if len(review.not_in_design) == 1 else 'they stay'} unless removed outside the workflow.")))
    return notices


NOTICE_BADGES = {
    "error": '<span class="fa-chip fa-chip-removed">BLOCKING</span>',
    "warning": '<span class="fa-q-status">CHECK</span>',
    "info": '<span class="fa-chip fa-chip-unchanged">NOTE</span>',
}


def notices_html(notices: list[ReviewNotice]) -> str:
    if not notices:
        return ""
    items = "".join(f"<li>{NOTICE_BADGES[n.level]} {_e(n.text)}</li>" for n in notices)
    return section_title("Checks before approval", len(notices)) + f'<ul class="fa-diff-list">{items}</ul>'


# ---------- file cards ----------

def file_card(file: FileReview) -> str:
    """One file: path, language, change, neutral description, outline, design link and problems."""
    head = (f'<div class="fa-req-head"><span class="fa-req-id">{_e(file.path)}</span>'
            f'<span class="fa-req-pills">{_tag(file.language)}{_pill(file.kind)}</span></div>')
    parts = [f'<div class="fa-req-statement">{_e(file.description)}</div>']
    meta = [part for part in (
        _line_text(file),
        "not part of this proposal" if not file.in_proposal else "",
        "not recorded in the manifest" if not file.tracked and file.kind != "added" else "",
    ) if part]
    if meta:
        parts.append(f'<div class="fa-muted">{_e(" · ".join(meta))}</div>')
    if file.secret:
        parts.append('<div class="fa-muted">Content excluded: secret-like file name. No preview or diff is shown.</div>')
    elif file.binary:
        parts.append('<div class="fa-muted">Binary file: no preview or diff is shown.</div>')
    elif file.too_large:
        parts.append('<div class="fa-muted">Larger than the review limit: no preview or diff is shown.</div>')
    defines = [f"class {name}" for name in file.classes] + [f"function {name}()" for name in file.functions]
    if defines:
        items = "".join(f"<li>{_e(item)}</li>" for item in defines)
        parts.append(f'<div class="fa-label">Defines</div><ul class="fa-list">{items}</ul>')
    if file.design_class:
        traces = ", ".join(file.design_traces) or "no requirements on this design class"
        parts.append(f'<div class="fa-label">Design link</div>'
                     f'<div class="fa-muted">Implements {_e(file.design_class)} · {_e(traces)}</div>')
    if file.requirement_refs:
        parts.append(f'<div class="fa-label">Requirements named in docstrings</div>'
                     f'<div class="fa-summary">{"".join(_chip(ref) for ref in file.requirement_refs)}</div>')
    if file.missing_methods:
        parts.append(f'<div class="fa-label">Design methods missing</div>'
                     f'<div class="fa-summary">{"".join(_chip(m + "()", "removed") for m in file.missing_methods)}</div>')
    problems = [] if file.secret else list(file.problems)
    if problems:
        items = "".join(f"<li>{_e(p)}</li>" for p in problems)
        parts.append(f'<div class="fa-label">Problems</div><ul class="fa-list">{items}</ul>')
    return f'<div class="fa-req fa-req-{file.kind}" title="{_e(file.path)}">{head}{"".join(parts)}</div>'


def file_groups_html(review: CodeReview) -> str:
    """Added and modified files of the proposal; there is no removed category."""
    sections = []
    for kind, title in (("added", "Added files"), ("modified", "Modified files")):
        files = review.by_kind(kind, proposal_only=True)
        if files:
            sections.append(section_title(title, len(files)) + "".join(file_card(f) for f in files))
    if not sections:
        return '<div class="fa-summary-note">The proposal does not change any file.</div>'
    return "".join(sections)


def unchanged_list_html(files: list[FileReview]) -> str:
    if not files:
        return ""
    items = "".join(f'<li><span class="fa-req-id">{_e(f.path)}</span> <span class="fa-muted">{_e(f.description)}</span></li>'
                    for f in files)
    return f'<ul class="fa-rows">{items}</ul>'


# ---------- traceability and metadata ----------

def trace_summary(review: CodeReview) -> str:
    """The coverage line of the traceability section, from the engine's links only."""
    if review.design_version is None:
        return "no approved design"
    modules = [f for f in review.files if f.path.startswith("src/") and f.path.endswith(".py")
               and not f.path.endswith("__init__.py")]
    linked = [f for f in review.files if f.design_class]
    requirements = {r for f in linked for r in f.design_traces}
    return (f"{len(linked)}/{len(modules) or len(linked)} modules linked · "
            f"{_plural(len(requirements), 'requirement')}")


def _trace_row(file: FileReview) -> str:
    """One module -> design class link: the summary row, then the full requirement IDs, docstring references,
    missing design methods and what the module defines."""
    count = len(file.design_traces)
    summary = (f'<div class="fa-trow"><span class="fa-cell-main"><span class="fa-mod-path">{_e(file.path)}</span>'
               f' → <span class="fa-nw">{_e(file.design_class)}</span></span>'
               f'<span class="fa-cell-muted">{_e(", ".join(file.design_traces) or "no requirements")}</span>'
               f'<span class="fa-kind">{_e(_plural(count, "requirement"))}</span></div>')
    parts = [f'<div class="fa-label">Design requirements</div><div class="fa-muted">'
             f'{_e(", ".join(file.design_traces) or "no requirements on this design class")}'
             + (f' · named in docstrings: {_e(", ".join(file.requirement_refs))}' if file.requirement_refs else "")
             + "</div>"]
    undeclared = [r for r in file.requirement_refs if r not in file.design_traces]
    if undeclared:
        parts.append(f'<div class="fa-label">Named in docstrings, not on the design class</div>'
                     f'<div class="fa-summary">{"".join(_chip(r) for r in undeclared)}</div>')
    if file.missing_methods:
        parts.append(f'<div class="fa-label">Design methods missing</div>'
                     f'<div class="fa-summary">{"".join(_chip(m + "()", "removed") for m in file.missing_methods)}</div>')
    defines = [f"class {name}" for name in file.classes] + [f"{name}()" for name in file.functions]
    if defines:
        parts.append(f'<div class="fa-label">Defines</div><div class="fa-muted">{_e(", ".join(defines))}</div>')
    return (f'<details class="fa-ctrace"><summary>{summary}</summary>'
            f'<div class="fa-ctrace-body">{"".join(parts)}</div></details>')


def traceability_html(review: CodeReview) -> str:
    """Module -> design class -> requirements, one compact row per module that opens to the evidence; gaps listed
    after; honest when no design is available."""
    if review.design_version is None:
        return f'<div class="fa-muted">{_e(NO_DESIGN_TRACE)}</div>'
    linked = [f for f in review.files if f.design_class]
    parts = [f'<div class="fa-table fa-ctrace-grid">{"".join(_trace_row(f) for f in linked)}</div>' if linked else
             '<div class="fa-muted">No source module is linked to a design class yet.</div>']
    if review.not_in_design:
        parts.append('<div class="fa-label">Source modules without a design class</div>'
                     f'<div class="fa-summary">{"".join(_chip(p, "removed") for p in review.not_in_design)}</div>')
    if review.untraced_design_classes:
        parts.append('<div class="fa-label">Design classes without a module</div>'
                     f'<div class="fa-summary">{"".join(_chip(c, "removed") for c in review.untraced_design_classes)}</div>')
    if not review.not_in_design and not review.untraced_design_classes and linked:
        parts.append('<div class="fa-summary-note">Every design class has a module and every source module '
                     'has a design class.</div>')
    parts.append(f'<div class="fa-muted">{_e(TRACE_SOURCE)}</div>')
    return "".join(parts)


def metadata_rows(file: FileReview) -> list[tuple[str, str]]:
    """Plain facts for the technical details of one file."""
    rows = [("Path", file.path), ("Language", file.language), ("Change", file.kind),
            ("In this proposal", "yes" if file.in_proposal else "no"),
            ("Recorded in the manifest", "yes" if file.tracked else "no")]
    if file.size_bytes is not None:
        rows.append(("Size", f"{file.size_bytes:,} bytes"))
    if file.line_count is not None:
        rows.append(("Lines", str(file.line_count)))
    if _line_text(file):
        rows.append(("Line changes", _line_text(file)))
    if file.design_class:
        rows.append(("Design class", file.design_class))
    return rows
