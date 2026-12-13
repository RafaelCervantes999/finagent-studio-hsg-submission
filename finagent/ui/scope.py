"""Workspace scope for the interface's session state (WP4, workspace isolation).

Streamlit keeps widget values under their keys across reruns. Project-specific
widgets (instructions, answers, review comments) are keyed by artifact, so
without this guard their text would survive a switch from workspace A to B.
enter_workspace() runs on every rerun once the selected workspace is known: on a
switch it clears those inputs, drops an undisplayed action message and resets the
phase to P1. It never touches files: every view is still read from the selected
workspace on disk, so switching back restores that workspace's persisted data.

Clearing means assigning "" rather than deleting the key. Streamlit (1.67) only
sends a text widget's value back to the browser when the key was assigned through
session state in this run; a deleted key clears the server's copy but leaves the
old text in the browser, which sends it back on the next interaction. That let
text typed in workspace A be submitted as workspace B's instruction.
"""
from __future__ import annotations

from collections.abc import Callable, MutableMapping
from typing import Any

ACTIVE_KEY = "active_workspace"
PHASE_KEY = "phase"
DEFAULT_PHASE = "P1"
PROJECT_KEY_PREFIXES = ("instruction_", "answers_", "comment_")
MESSAGE_AT_KEY = "message_at"  # where a P1 action message is shown (app.store / contextual_feedback)
MESSAGE_HINT_KEY = "message_hint"  # an extra tip shown with a P1 message (e.g. reject without feedback)
TRANSIENT_KEYS = ("message", MESSAGE_AT_KEY, MESSAGE_HINT_KEY)


def chat_input_key(slug: str) -> str:
    """Widget key of the Chat tab's message box, one per workspace.

    An unsent chat draft lives only in the browser, so enter_workspace() cannot clear it.
    A workspace-scoped key gives each workspace its own chat input: on a switch the browser
    mounts a fresh, empty box, and a message typed (or even sent late) from workspace A's box
    belongs to a widget that workspace B's run never creates, so it is never handled as B's.
    """
    return f"chat_input__{slug}"


def project_keys(state: MutableMapping[str, Any]) -> list[str]:
    """Session keys that belong to the current project's inputs."""
    return [key for key in list(state.keys()) if isinstance(key, str) and key.startswith(PROJECT_KEY_PREFIXES)]


def enter_workspace(state: MutableMapping[str, Any], slug: str) -> bool:
    """Scope the session to `slug`. Returns True when the workspace changed (and state was reset)."""
    if state.get(ACTIVE_KEY) == slug:
        return False
    for key in project_keys(state):
        if isinstance(state[key], str):
            state[key] = ""  # assigned, so Streamlit also clears the text in the browser
        else:
            del state[key]  # not a text input: nothing to push back to the browser
    for key in TRANSIENT_KEYS:
        if key in state:
            del state[key]
    state[PHASE_KEY] = DEFAULT_PHASE
    state[ACTIVE_KEY] = slug
    return True


def recover_choice(state: MutableMapping[str, Any], key: str, options: list, stable: Callable[[Any], str]) -> None:
    """Keep a choice whose label changed since the browser drew it (call before the widget is created).

    Streamlit (1.67) sends a radio or selectbox choice back as its label. Labels that carry a status (the phase
    badge "0 open" -> "1 open", a request's "Impact review" -> "Approved") change after an action; the next
    interaction then sends the old label, which matches no option, and the widget's value becomes that raw text.
    The phase fell back to P1 and the click that sent it was lost (found in the December 2026 browser journey:
    Approve proposal right after Create and analyse jumped to P1 and approved nothing); the request card fell back
    to another request. The old label still starts with the option's stable part, so it is mapped back."""
    value = state.get(key)
    if value in options or not isinstance(value, str):
        return
    match = next((option for option in options if value.startswith(stable(option))), None)
    if match is not None:
        state[key] = match


# ---------- the place in the URL ----------
# A browser refresh starts a new session: everything in session state is gone, and the page opened on the first
# workspace's P1 (December 2026 browser journey). The selected workspace and phase are therefore kept in the page's
# query string (?workspace=...&phase=P5); a new session reads them back, so a refresh, a bookmark or a shared link
# opens the same place. A session without them still starts on P1.

URL_WORKSPACE, URL_PHASE = "workspace", "phase"
PHASE_CODES = ("P1", "P2", "P3", "P4", "P5", "P6", "P7")


def workspace_from_url(state: MutableMapping[str, Any], params: MutableMapping[str, Any], slugs: list[str]) -> None:
    """In a new session (no workspace chosen yet), select the workspace the URL names, if it still exists."""
    if "workspace" not in state and params.get(URL_WORKSPACE) in slugs:
        state["workspace"] = params.get(URL_WORKSPACE)


def phase_from_url(state: MutableMapping[str, Any], params: MutableMapping[str, Any]) -> None:
    """In a new session, after enter_workspace() reset the phase to P1: open the phase the URL names instead."""
    if params.get(URL_PHASE) in PHASE_CODES:      # ?phase=P3 (an older link) opens the unified Design & Refinement page
        state[PHASE_KEY] = {"P3": "P2"}.get(params.get(URL_PHASE), params.get(URL_PHASE))


def sync_url(params: MutableMapping[str, Any], slug: str | None, phase: str | None) -> None:
    """Write the current workspace and phase into the URL (only when they changed: each write is a history entry)."""
    for key, value in ((URL_WORKSPACE, slug), (URL_PHASE, phase)):
        if value and params.get(key) != value:
            params[key] = value
