"""CHF equivalent of an amount together with the provenance it was computed from (REQ-006, REQ-015)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from src.money import Money


@dataclass
class ConversionResult:
    """CHF equivalent of an amount plus the currency pair, rate, effective date and source it came from (REQ-006, REQ-015)."""

    amount_chf: Money
    pair: str
    rate: Decimal
    effective_date: date
    source: str
