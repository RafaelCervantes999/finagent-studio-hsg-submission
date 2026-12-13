"""Design rationale file (design/rationale.md).

The Designer explains its main design choices in DesignProposal.rationale. The
orchestrator stages that text as design/rationale.md next to design/model.json,
so it is reviewed, approved and committed in the git baseline together with the
design it explains.
"""
from __future__ import annotations

from pathlib import Path

DESIGN_RATIONALE = "design/rationale.md"
HEADING = "# Design rationale"


def rationale_markdown(version: int, text: str) -> str:
    """The file content for one design version."""
    return f"{HEADING} (v{version})\n\n{text.strip()}\n"


def read_rationale(path: Path) -> str | None:
    """The rationale text without its heading, or None if the file is missing or empty."""
    if not path.exists():
        return None
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines and lines[0].startswith(HEADING):
        lines = lines[1:]
    body = "\n".join(lines).strip()
    return body or None
