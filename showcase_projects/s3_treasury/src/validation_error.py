"""Domain exception raised for rejected typed or imported values (REQ-004)."""

from __future__ import annotations


class ValidationError(Exception):
    """The single domain exception raised for every rejected typed or imported value (REQ-004).

    Attributes:
        field: Name of the input field or imported column the rejected value came from.
        message: Clear, user-facing reason why the value was rejected.
    """

    def __init__(self, field: str, message: str) -> None:
        """Create a rejection carrying the offending field and a user-facing reason (REQ-004)."""
        self.field: str = field
        self.message: str = message
        super().__init__(message)

    def __str__(self) -> str:
        """Returns the user-facing rejection message."""
        return self.message

    def __repr__(self) -> str:
        """Returns a developer-facing representation of the rejection."""
        return f"ValidationError(field={self.field!r}, message={self.message!r})"
