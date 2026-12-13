"""FX rate value object for the treasury dashboard (REQ-005, REQ-006)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class FxRate:
    """A rate for a currency pair that is effective on one date and names its source (REQ-005, REQ-006).

    The object is a pure, immutable value: it carries the provenance that every converted
    CHF amount records (pair, rate, effective date and source) and performs no calculation
    of its own. The multiplication and the 2-decimal half-up rounding of the converted
    amount belong to the conversion service, not to this value object.

    Attributes:
        pair: The currency pair the rate applies to, written as 'BASE/QUOTE'
            (for example 'EUR/CHF').
        rate: The rate effective on ``effective_date``, expressed as the number of quote
            currency units per one base currency unit (for example 0.9412 for EUR/CHF).
        effective_date: The date on which this rate is effective; for rates supplied by
            the mock provider this is the as_of_date the user selected.
        source: The name of the source that supplied the rate (for example 'mock' for the
            fixture provider or 'base' for an amount already held in CHF).
    """

    pair: str
    rate: Decimal
    effective_date: date
    source: str
