"""Domain error signalling an unreadable or corrupt data file.

Implements REQ-016: the application must report a clear error and refuse to
write when the expense data file is unreadable or corrupt, without ever
destroying the original file content.
"""

from __future__ import annotations


class DataFileError(Exception):
    """Raised when a data file cannot be read or parsed.

    Implements REQ-016. The error carries the human readable ``message`` and
    the ``file_path`` of the offending file so the presentation layer can show
    a clear error and the repository can refuse to overwrite the file.
    """

    message: str
    file_path: str

    def __init__(self, message: str, file_path: str) -> None:
        """Create the error with a clear message and the affected file path.

        Implements REQ-016.
        """
        self.message: str = message
        self.file_path: str = file_path
        super().__init__(message)

    def __str__(self) -> str:
        """Return the clear, user facing error message.

        Implements REQ-016.
        """
        return self.message

    def __repr__(self) -> str:
        """Return an unambiguous representation for debugging.

        Implements REQ-016.
        """
        return f"DataFileError(message={self.message!r}, file_path={self.file_path!r})"
