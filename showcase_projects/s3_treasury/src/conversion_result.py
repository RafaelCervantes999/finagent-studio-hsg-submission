"""CHF equivalent of an amount together with the provenance it was computed from (REQ-006, REQ-015)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from src.money import Money


@dataclass
class ConversionResult:
    """CHF equivalent of an amount plus the currency pair, rate, effective date and source it came from (REQ-006, REQ-015).

    amount_chf is the CHF equivalent already rounded half-up to 2 decimals, pair the
    currency pair such as 'EUR/CHF', rate the rate that was applied, effective_date the
    date the rate was applied for and source the origin of the rate ('mock' for fixture
    rates, 'base' for amounts already held in CHF).
    """

    amount_chf: Money
    pair: str
    rate: Decimal
    effective_date: date
    source: str
