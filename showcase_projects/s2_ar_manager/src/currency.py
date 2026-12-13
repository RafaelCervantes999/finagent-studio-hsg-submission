"""Supported billing currencies (REQ-002).

This module defines the fixed list of currencies the application accepts for
client billing. Any other currency code (for example SEK) is not part of the
enumeration and therefore cannot be selected or stored.
"""

from __future__ import annotations

from enum import Enum


class Currency(Enum):
    """Fixed list of supported billing currencies (REQ-002).

    The enumeration deliberately contains only the currencies the business
    supports. Because the set is closed, unsupported codes such as ``SEK``
    cannot be represented and are rejected when converting user input with
    ``Currency(value)``.
    """

    CHF = "CHF"
    EUR = "EUR"
    USD = "USD"
    GBP = "GBP"
    JPY = "JPY"
