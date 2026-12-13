"""Validation error type for rejected user input.

Implements REQ-002 and REQ-011: carries a clear, user-facing message when an
amount or a date range is rejected.
"""

from __future__ import annotations


class ValidationError(Exception):
    """Raised when user input fails validation (REQ-002, REQ-011).

    Attributes:
        message: Clear, user-facing description of why the input was rejected.
    """

    def __init__(self, message: str) -> None:
        """Create a validation error with a user-facing message.

        Implements REQ-002 and REQ-011.

        Args:
            message: Clear, user-facing description of the rejected input.
        """
        super().__init__(message)
        self.message: str = message

    def __str__(self) -> str:
        """Return the user-facing message (REQ-002, REQ-011)."""
        return self.message

    def __repr__(self) -> str:
        """Return a developer-friendly representation (REQ-002, REQ-011)."""
        return f"ValidationError({self.message!r})"
