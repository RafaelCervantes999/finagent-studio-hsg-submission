"""Local JSON persistence for the Global Accounts Receivable Manager (REQ-021)."""

from __future__ import annotations

import json
import os

from src.validation_error import ValidationError


class JsonStore:
    """Reads and writes the single local JSON data file atomically (REQ-021).

    The store owns exactly one file. A missing file means that no data has been
    saved yet; an existing file that cannot be read or parsed is reported as an
    error naming that file and is never overwritten or replaced by empty data.
    """

    path: str

    def __init__(self, path: str) -> None:
        """Create a store bound to the given data file path (REQ-021)."""
        self.path = path

    def load(self) -> dict:
        """Return the stored data, or an empty mapping when nothing is stored yet (REQ-021).

        Raises:
            ValidationError: when the file exists but cannot be read or parsed.
        """
        if not os.path.exists(self.path):
            return {}

        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = handle.read()
        except OSError as exc:
            raise ValidationError(
                self.path,
                "The data file '" + self.path + "' could not be read: " + str(exc),
            ) from exc

        if raw.strip() == "":
            raise ValidationError(
                self.path,
                "The data file '" + self.path + "' is empty and cannot be read as JSON. "
                "It has been left untouched.",
            )

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValidationError(
                self.path,
                "The data file '" + self.path + "' does not contain valid JSON ("
                + str(exc)
                + "). It has been left untouched.",
            ) from exc

        if not isinstance(data, dict):
            raise ValidationError(
                self.path,
                "The data file '" + self.path + "' does not contain a JSON object. "
                "It has been left untouched.",
            )

        return data

    def save(self, data: dict) -> None:
        """Write the data to the file atomically, keeping the previous file intact on failure (REQ-021).

        The payload is first written completely to a temporary file next to the
        data file and only then moved into place, so an interrupted save never
        leaves a half-written data file behind.
        """
        payload = json.dumps(data, indent=2, ensure_ascii=False)

        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)

        temporary_path = self.path + ".tmp"
        with open(temporary_path, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(temporary_path, self.path)
