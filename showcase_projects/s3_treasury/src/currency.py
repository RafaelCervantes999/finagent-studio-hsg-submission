"""Currency enumeration for the Treasury Cash Position and 90-Day Forecast Dashboard.

Implements REQ-004: the system accepts only CHF, EUR, USD and MXN; any other
currency is rejected.
"""

from __future__ import annotations

from enum import Enum


class Currency(str, Enum):
    """The only four currencies the system accepts (REQ-004).

    Members compare equal to their ISO code string, so a value read from a
    form or a CSV file can be checked with ``Currency.CHF == "CHF"``.
    """

    CHF = "CHF"
    EUR = "EUR"
    USD = "USD"
    MXN = "MXN"

    def __str__(self) -> str:
        """Returns the ISO code of the currency, e.g. 'CHF'."""
        return self.value
