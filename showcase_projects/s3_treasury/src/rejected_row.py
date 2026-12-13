"""Rejected row of an AR schedule CSV import (REQ-002, REQ-004)."""

from __future__ import annotations


class RejectedRow:
    """One rejected CSV row with its row number and the reason it was rejected (REQ-002, REQ-004)."""

    row_number: int
    reason: str

    def __init__(self, row_number: int, reason: str) -> None:
        """Create a rejected row from the CSV row number and the user-facing rejection reason."""
        self.row_number = row_number
        self.reason = reason

    def __repr__(self) -> str:
        """Return the developer representation of the rejected row."""
        return f"RejectedRow(row_number={self.row_number!r}, reason={self.reason!r})"

    def __eq__(self, other: object) -> bool:
        """Return True when both objects are rejected rows with the same row number and reason."""
        if not isinstance(other, RejectedRow):
            return NotImplemented
        return self.row_number == other.row_number and self.reason == other.reason

    def __hash__(self) -> int:
        """Return a hash based on the row number and reason."""
        return hash((self.row_number, self.reason))
