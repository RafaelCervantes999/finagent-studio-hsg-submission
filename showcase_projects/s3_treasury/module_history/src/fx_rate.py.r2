"""FX rate value object for the treasury dashboard (REQ-005, REQ-006)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class FxRate:
    """A rate for a currency pair that is effective on one date and names its source (REQ-005, REQ-006).

    Attributes:
        pair: The currency pair the rate applies to, written as 'BASE/QUOTE' (for example 'EUR/CHF').
        rate: The rate effective on ``effective_date``, expressed as the number of quote
            currency units per one base currency unit.
        effective_date: The date on which this rate becomes effective.
        source: The name of the source that supplied the rate (for example 'mock' or 'base').
    """

    pair: str
    rate: Decimal
    effective_date: date
    source: str
