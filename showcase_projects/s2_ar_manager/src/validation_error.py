"""Domain validation error used across the application.

Implements REQ-002 (client field validation) and REQ-026 (field length limits)
by providing one uniform exception that carries the offending field and a
rule-naming message for every rejected input.
"""

from __future__ import annotations


class ValidationError(Exception):
    """A rejected input, reported uniformly.

    Implements REQ-002 and REQ-026.

    Attributes:
        field: The name of the input field that was rejected.
        message: A message naming the rule that the input violated.
    """

    field: str
    message: str

    def __init__(self, field: str, message: str) -> None:
        """Create a validation error for the given field and rule message.

        Implements REQ-002 and REQ-026.
        """
        super().__init__(message)
        self.field = field
        self.message = message
