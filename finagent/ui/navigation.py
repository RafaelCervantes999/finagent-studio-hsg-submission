"""Sidebar workflow navigation labels.

The workflow keeps its seven internal phases (P1-P7), but the sidebar shows SIX entries: P2 Design and P3 Design
Refinement work on the same design artifact with the same Designer, so they are one entry, "Design & Refinement"
(P3 is an alias of P2 for links, saved selections and buttons). Each label is two Markdown elements, so the
stylesheet can place them on a fixed two-line grid:
  **Design & Refinement**       -> <strong>  line 1, the fixed name (no phase number)
  :gray-background[Not started] -> <span>    line 2, the status badge (STATUS_LABELS wording)
Versions are not shown in the sidebar; they stay in the phase cards, artifact views, traceability and history.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from finagent.ui.state import PhaseView, badge

PHASE_NAMES: dict[str, str] = {
    "P1": "Requirements",
    "P2": "Design & Refinement",
    "P3": "Design & Refinement",
    "P4": "Code",
    "P5": "Testing",
    "P6": "Deployment",
    "P7": "Maintenance",
}


NAV_CODES: tuple[str, ...] = ("P1", "P2", "P4", "P5", "P6", "P7")   # the six sidebar entries, in order
NAV_ALIASES: dict[str, str] = {"P3": "P2"}                         # P3 Design Refinement opens the unified page
DESIGN_TITLE = "P2-P3 Design & Refinement"
DESIGN_SUBTITLE = "Design the solution and iteratively refine it with the Designer."


def nav_code(code: object) -> object:
    """The sidebar entry for an internal phase code: P3 is shown by the unified Design & Refinement entry (P2)."""
    return NAV_ALIASES.get(code, code) if isinstance(code, str) else code


# Sidebar wording for the manifest states (display only: PhaseView.state keeps the backend value).
# States not listed, such as P7's "2 open", are shown as they are.
STATUS_LABELS: dict[str, str] = {
    "MISSING": "Not started",
    "DRAFT": "Draft",
    "IN_REVIEW": "In review",
    "APPROVED": "Approved",
    "STALE": "Needs update",
    "FAILED": "Failed",
    "UPDATE_PENDING": "Update pending",
}


def nav_status(state: str) -> str:
    """Readable sentence-case status for the sidebar badge, e.g. MISSING -> 'Not started'."""
    return STATUS_LABELS.get(state, state)


def nav_name(phase: PhaseView) -> str:
    """The sidebar name, without the phase number (the page title keeps it, e.g. 'P2-P3 Design & Refinement')."""
    return PHASE_NAMES[phase.code]


def phase_nav_label(phase: PhaseView) -> str:
    """Markdown label: fixed name and status badge, each its own element; never a version number."""
    return f"**{nav_name(phase)}** {badge(nav_status(phase.state), phase.color)}"


# The least finished state first: the unified entry shows the state of whichever design phase still needs work.
_PROGRESS = ("FAILED", "STALE", "DRAFT", "IN_REVIEW", "MISSING", "APPROVED")


def design_nav_view(phases: Iterable[PhaseView], refinement_pending: bool = False) -> PhaseView:
    """The Design & Refinement entry from the P2 and P3 views: the least finished of the two, and never Approved
    while a required design update (a maintenance request's design step) is still to do."""
    views = [p for p in phases if p.code in ("P2", "P3")]
    first = min(views, key=lambda p: _PROGRESS.index(p.state) if p.state in _PROGRESS else 0)
    view = first.model_copy(update={"code": "P2"})
    if view.state == "APPROVED" and refinement_pending:
        view = view.model_copy(update={"state": "UPDATE_PENDING", "color": "orange"})
    return view


def nav_views(phases: list[PhaseView], refinement_pending: bool = False) -> list[PhaseView]:
    """The six sidebar entries in order: P3 folded into the unified Design & Refinement entry (P2)."""
    by_code = {p.code: p for p in phases}
    return [design_nav_view(phases, refinement_pending) if code == "P2" else by_code[code]
            for code in NAV_CODES if code in by_code]


_LABEL_CODE = re.compile(r"\*\*(P\d+) ")                   # labels before the six-entry sidebar: '**P5 Testing**'
_LABEL_NAME = re.compile(r"\*\*(.+?)\*\*")


def phase_code(value: object, codes: Iterable[str]) -> str | None:
    """The phase code behind a sidebar selection: the code itself, or the code a phase label starts with.

    Streamlit sends the radio's value as the option's formatted label. The label includes the status badge, so
    after the badge changes (Reject, a failed run) the browser still sends the old label: it no longer matches an
    option, and Streamlit would fall back to P1. The label always starts with the fixed '**Testing**' name
    (nav_name), so the code can be read from it; older '**P5 Testing**' labels and P3 (shown as P2) still map."""
    codes = list(codes)
    value = nav_code(value)
    if value in codes:
        return str(value)
    if not isinstance(value, str):
        return None
    match = _LABEL_CODE.match(value)
    if match:
        code = nav_code(match.group(1))
        return code if code in codes else None
    match = _LABEL_NAME.match(value)
    names = {PHASE_NAMES[c]: c for c in codes if c in PHASE_NAMES}
    return names.get(match.group(1)) if match else None
