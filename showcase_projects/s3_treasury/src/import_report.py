"""Per-row result of one AR schedule CSV import (REQ-002)."""

from __future__ import annotations

from src.rejected_row import RejectedRow


class ImportReport:
    """Result of one AR schedule CSV import: how many rows were stored and every rejected row (REQ-002)."""

    imported_count: int
    rejected_rows: list[RejectedRow]

    def __init__(
        self,
        imported_count: int = 0,
        rejected_rows: list[RejectedRow] | None = None,
    ) -> None:
        """Create the report with the number of imported rows and the list of rejected rows (REQ-002)."""
        self.imported_count = imported_count
        self.rejected_rows = list(rejected_rows) if rejected_rows is not None else []

    def __repr__(self) -> str:
        """Return the developer representation of the import report."""
        return (
            f"ImportReport(imported_count={self.imported_count!r}, "
            f"rejected_rows={self.rejected_rows!r})"
        )

    def __eq__(self, other: object) -> bool:
        """Return True when both objects are import reports with the same count and rejected rows."""
        if not isinstance(other, ImportReport):
            return NotImplemented
        return (
            self.imported_count == other.imported_count
            and self.rejected_rows == other.rejected_rows
        )

    def __hash__(self) -> int:
        """Return a hash based on the imported count and the rejected rows."""
        return hash((self.imported_count, tuple(self.rejected_rows)))
