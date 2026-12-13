"""Service computing the cash position overview as of the as_of_date (REQ-015, REQ-007, REQ-006)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.account_repository import AccountRepository
from src.bank_account import BankAccount
from src.cash_position_overview import CashPositionOverview
from src.cash_position_row import CashPositionRow
from src.currency_subtotal import CurrencySubtotal
from src.fx_service import FxService
from src.money import Money
from src.validation_error import ValidationError

STALE_THRESHOLD_DAYS: int = 7
BASE_CURRENCY: str = "CHF"


class CashPositionService:
    """Computes the whole cash position overview so the page only formats it (REQ-015, REQ-007, REQ-006)."""

    account_repository: AccountRepository
    fx_service: FxService

    def __init__(self, account_repository: AccountRepository, fx_service: FxService) -> None:
        """Create the service with the account repository and the FX service it reads through (REQ-015, REQ-006)."""
        self.account_repository = account_repository
        self.fx_service = fx_service

    def get_overview(self, as_of_date: date) -> CashPositionOverview:
        """Returns the overview with one row per account, the currency subtotals, the total cash in CHF and the stale flags (REQ-015, REQ-007, REQ-006).

        Every account stored in the repository becomes exactly one row holding its balance in
        its own currency and its CHF equivalent with the recorded pair, rate, effective date
        and source. An account whose currency has no rate on ``as_of_date`` keeps its row with
        the CHF equivalent left empty and a message naming the account and the missing rate;
        such a row is not part of the CHF total. The subtotals sum the own-currency balances
        per currency, and the total cash in CHF sums the converted rows and is rounded half-up
        to 2 decimals.

        Args:
            as_of_date: The date the cash position is shown for; it also selects the effective FX rates.

        Returns:
            The CashPositionOverview holding one row per account, the subtotal per currency
            and the total cash in CHF as of ``as_of_date``.
        """
        accounts = self.account_repository.find_all()
        rows: list[CashPositionRow] = [self._build_row(account, as_of_date) for account in accounts]
        subtotals = self._build_subtotals(accounts)
        total_cash_chf = self._build_total_cash_chf(rows)
        return CashPositionOverview(
            as_of_date=as_of_date,
            rows=rows,
            subtotals=subtotals,
            total_cash_chf=total_cash_chf,
        )

    def _build_row(self, account: BankAccount, as_of_date: date) -> CashPositionRow:
        """Returns the overview row of one account with its CHF equivalent, its stale flag and any missing-rate message (REQ-015, REQ-007, REQ-006)."""
        stale = account.is_stale(as_of_date, STALE_THRESHOLD_DAYS)
        try:
            conversion = self.fx_service.convert(account.balance, as_of_date)
        except ValidationError as error:
            return CashPositionRow(
                account=account,
                chf_equivalent=None,
                stale=stale,
                message=f"{account.name}: {error.message}",
            )
        return CashPositionRow(
            account=account,
            chf_equivalent=conversion,
            stale=stale,
            message=None,
        )

    def _build_subtotals(self, accounts: list[BankAccount]) -> list[CurrencySubtotal]:
        """Returns the subtotal of all accounts held in each currency, ordered by currency code (REQ-015)."""
        totals: dict[str, Money] = {}
        for account in accounts:
            currency = account.balance.currency
            if currency in totals:
                totals[currency] = totals[currency].add(account.balance)
            else:
                totals[currency] = Money(account.balance.amount, currency)
        return [
            CurrencySubtotal(currency=currency, total=totals[currency])
            for currency in sorted(totals)
        ]

    def _build_total_cash_chf(self, rows: list[CashPositionRow]) -> Money:
        """Returns the total cash in CHF as the sum of the converted rows, rounded half-up to 2 decimals (REQ-015, REQ-006)."""
        total = Money(Decimal("0"), BASE_CURRENCY)
        for row in rows:
            if row.chf_equivalent is not None:
                total = total.add(row.chf_equivalent.amount_chf)
        return total.round_to_cents()
