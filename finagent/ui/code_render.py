"""P4 code review in Streamlit (WP4 Step 2b-5B-2b).

render_code() arranges the tested HTML builders from finagent/ui/code_views.py around one
CodeReview from load_code_review(). It is read-only: approval stays in the existing review
decision card, handled by the orchestrator and the manifest.
File contents are fetched only through read_preview() and file_diff(), which enforce the
engine's rules (workspace paths only, no symbolic links, no secret-like files, size limits),
and only for files whose content may be shown. They are displayed with st.code, which renders
plain text, never HTML. Untrusted file names in expander labels are reduced to a safe character
set, because Streamlit renders labels as Markdown.
"""
from __future__ import annotations

import html
import re

from finagent.artifacts.code_compare import CodeReview, FileReview, file_diff, load_code_review, read_preview
from finagent.artifacts.workspace import Workspace
from finagent.ui.code_views import (
    NO_CODE,
    code_header,
    file_groups_html,
    metadata_rows,
    notices_html,
    overview_html,
    review_notices,
    trace_summary,
    traceability_html,
    unchanged_list_html,
)
from finagent.ui.theme import language_icon

CODE_LANGUAGES = {
    "Python": "python", "Shell script": "bash", "TOML": "toml", "YAML": "yaml", "JSON": "json",
    "Markdown": "markdown", "SQL": "sql", "HTML": "html", "CSS": "css", "Dockerfile": "dockerfile",
}
MAX_DETAIL_FILES = 60      # files listed with source and technical details (previews are size-limited)
PROBLEMS_NOTE = ("Items marked BLOCKING should be resolved before you approve: reject with a review comment, "
                 "or run the code phase again.")
_UNSAFE_LABEL = re.compile(r"[^A-Za-z0-9._/\-]")


def safe_label(path: str) -> str:
    """A file name for a Markdown label: every character outside letters, digits and . _ / - becomes _."""
    return _UNSAFE_LABEL.sub("_", path)


def nodeid_label(nodeid: str) -> str:
    """A pytest node ID for a Markdown label: its parts (file, class, test) kept apart with " › " instead of "::"
    (a colon pair can start a Streamlit icon or emoji code), each part made safe like a file name. safe_label alone
    joined them with "__" and showed a name that exists nowhere (December 2026 browser journey, P5)."""
    return " › ".join(safe_label(part) for part in nodeid.split("::"))


def code_language(language: str) -> str:
    """Syntax highlighting language for st.code."""
    return CODE_LANGUAGES.get(language, "text")


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def gate_message(review: CodeReview) -> str | None:
    """Why the manifest will refuse approval (unapproved or outdated inputs), or None."""
    reasons = []
    if review.blocking_inputs:
        names = review.blocking_inputs
        reasons.append(f"{_join(names)} {'is' if len(names) == 1 else 'are'} not approved")
    if review.outdated_inputs:
        reasons.append(f"the proposal is built on an outdated {_join(review.outdated_inputs)}")
    if not reasons:
        return None
    return ("The workflow will refuse approval while " + " and ".join(reasons)
            + ". Run the code phase again once its inputs are approved and current.")


def withheld_reason(file: FileReview) -> str | None:
    """Why no content is shown for a file, or None if its content may be shown."""
    if file.secret:
        return "Content withheld: secret-like file name."
    if file.binary:
        return "Content withheld: binary file."
    if file.too_large:
        return "Content withheld: larger than the review limit."
    return None


def detail_files(review: CodeReview) -> list[FileReview]:
    """Changed files of a proposal; with no proposal, the approved files."""
    if review.status == "ok":
        return [f for f in review.proposal_files if f.kind != "unchanged"]
    return list(review.files)


# ---------- render (Streamlit) ----------

def render_code(workspace: Workspace) -> None:
    """The P4 Artifact view: one card with the header, summary badges and three accordions (files with their source,
    design and requirements traceability, technical details). Read-only; approval stays in the review card."""
    import streamlit as st

    review = load_code_review(workspace)
    notices = review_notices(review)
    if review.status != "ok" and not review.files:
        st.caption(NO_CODE)
        if notices:
            st.markdown(notices_html(notices), unsafe_allow_html=True)
        return

    with st.container(border=True, key="code_artifact_card"):
        st.markdown(code_header(review) + overview_html(review), unsafe_allow_html=True)
        if notices:
            st.markdown(notices_html(notices), unsafe_allow_html=True)
        if review.status == "ok":
            gate = gate_message(review)
            if gate:
                st.error(gate)
            elif any(n.level == "error" for n in notices):
                st.warning(PROBLEMS_NOTE)

        files = detail_files(review)
        if files:
            title = "Files in this proposal" if review.status == "ok" else "Approved files"
            with st.expander(f"{title} ({len(files)})", icon=":material/description:"):
                if review.status == "ok":                     # what each file adds or changes, then its source
                    st.markdown(file_groups_html(review), unsafe_allow_html=True)
                _render_sources(st, workspace, files)
        with st.expander(f"Design and requirements traceability `{trace_summary(review)}`",
                         icon=":material/account_tree:"):
            st.markdown(traceability_html(review), unsafe_allow_html=True)
        unchanged = review.by_kind("unchanged") if review.status == "ok" else []
        if files or unchanged:
            with st.expander(f"Technical details ({len(files)})", icon=":material/tune:"):
                _render_details(st, workspace, files)
                if unchanged:
                    with st.expander(f"Unchanged files ({len(unchanged)})"):
                        st.markdown(unchanged_list_html(unchanged), unsafe_allow_html=True)


def _render_sources(st, workspace: Workspace, files: list[FileReview]) -> None:
    """One compact row per file; each opens on its own to show the source, so no file is rendered unasked."""
    for file in files[:MAX_DETAIL_FILES]:
        lines = f" · {file.line_count} lines" if file.line_count is not None else ""
        with st.expander(f"{safe_label(file.path)}{lines}"):
            about = file.description if file.in_proposal else (
                f"Implements {file.design_class}" if file.design_class else "No design class")
            st.markdown(f'<div class="fa-meta-strip"><span class="fa-meta">{language_icon(file.language)}'
                        f'{html.escape(file.language)}</span><span class="fa-meta fa-muted">'
                        f'{html.escape(about)}</span></div>', unsafe_allow_html=True)
            reason = withheld_reason(file)
            if reason:
                st.caption(reason)
                continue
            preview = read_preview(workspace, file.path, proposed=file.in_proposal)
            if preview is None:
                st.caption("No preview is available for this file.")
            else:
                st.caption("Proposed source" if file.in_proposal else "Approved source")
                st.code(preview, language=code_language(file.language))
    if len(files) > MAX_DETAIL_FILES:
        st.caption(f"Source is shown for the first {MAX_DETAIL_FILES} of {len(files)} files.")


def _render_details(st, workspace: Workspace, files: list[FileReview]) -> None:
    """Per-file rows with the change indicator; each opens to the file's facts and, when modified, its diff."""
    for file in files[:MAX_DETAIL_FILES]:
        with st.expander(f"{safe_label(file.path)} · {file.kind}", icon=":material/code:"):
            rows = "".join(f"<li>{html.escape(name)}: {html.escape(value)}</li>" for name, value in metadata_rows(file))
            st.markdown(f'<ul class="fa-list">{rows}</ul>', unsafe_allow_html=True)
            if withheld_reason(file) is None and file.in_proposal and file.kind == "modified":
                diff = file_diff(workspace, file.path)
                if diff:
                    st.caption("Unified diff (approved → proposed)")
                    st.code(diff, language="diff")
    if len(files) > MAX_DETAIL_FILES:
        st.caption(f"Technical details are shown for the first {MAX_DETAIL_FILES} of {len(files)} files.")
