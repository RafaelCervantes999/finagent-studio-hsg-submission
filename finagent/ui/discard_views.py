"""WP6: the Discard revision panel under the review card (requirements and design).

Shown only when the pending revision can be discarded (revision_discard.discardable). Discarding cannot be undone,
so the button waits for an explicit confirmation. Reject stays the way to ask the agent for changes."""
from __future__ import annotations

import streamlit as st

from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.revision_discard import discardable


def discard_panel(workspace: Workspace, artifact: str) -> bool:
    """True when the developer confirmed and clicked Discard revision."""
    if artifact not in ("requirements", "design") or discardable(workspace, artifact) is not None:
        return False
    record = workspace.load_manifest().artifacts[artifact]
    with st.expander(f"Discard this revision (back to {artifact} v{record.approved_version})",
                     icon=":material/undo:"):
        st.markdown(f"Drops {artifact} v{record.version} and makes the approved v{record.approved_version} apply "
                    "again. Nothing is sent to an agent and the later phases are not affected. To ask the agent for "
                    "changes instead, use Reject.")
        confirmed = st.checkbox(f"Discard {artifact} v{record.version}; this cannot be undone",
                                key=f"discard_confirm_{artifact}")
        return st.button("Discard revision", key=f"discard_revision_{artifact}", icon=":material/delete:",
                         disabled=not confirmed)
