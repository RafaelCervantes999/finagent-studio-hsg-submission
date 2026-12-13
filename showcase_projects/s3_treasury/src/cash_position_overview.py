"""Fully computed cash position overview as of the as_of_date (REQ-015)."""

from datetime import date

from src.cash_position_row import CashPositionRow
from src.currency_subtotal import CurrencySubtotal
from src.money import Money


class CashPositionOverview:
    """The computed cash position overview: one row per account, the subtotal per currency and the total cash in CHF (REQ-015)."""

    as_of_date: date
    rows: list[CashPositionRow]
    subtotals: list[CurrencySubtotal]
    total_cash_chf: Money

    def __init__(
        self,
        as_of_date: date,
        rows: list[CashPositionRow],
        subtotals: list[CurrencySubtotal],
        total_cash_chf: Money,
    ) -> None:
        """Create the overview for the as_of_date from its account rows, per-currency subtotals and CHF total (REQ-015)."""
        self.as_of_date = as_of_date
        self.rows = rows
        self.subtotals = subtotals
        self.total_cash_chf = total_cash_chf
