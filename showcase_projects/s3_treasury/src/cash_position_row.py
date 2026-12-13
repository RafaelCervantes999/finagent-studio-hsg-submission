"""One account line of the cash position overview with its CHF equivalent, stale flag and any missing-rate message (REQ-007, REQ-015)."""

from dataclasses import dataclass

from src.bank_account import BankAccount
from src.conversion_result import ConversionResult


@dataclass
class CashPositionRow:
    """One account line of the overview: the account, its CHF equivalent, the stale flag and any missing-rate message (REQ-007, REQ-015)."""

    account: BankAccount
    chf_equivalent: ConversionResult | None
    stale: bool = False
    message: str | None = None
