"""Tests for REQ-007: stale balance flag."""

from datetime import date
from decimal import Decimal

import pytest

from src.bank_account import BankAccount
from src.money import Money

AS_OF_DATE = date(2026, 3, 15)
THRESHOLD_DAYS = 7


def _account_with_balance_date(balance_date: date) -> BankAccount:
    return BankAccount(
        account_id="acc-1",
        name="Operating CHF",
        bank="Example Bank",
        currency="CHF",
        balance=Money(Decimal("12500.00"), "CHF"),
        balance_date=balance_date,
    )


@pytest.mark.req("REQ-007")
def test_balance_14_days_before_as_of_date_is_stale():
    account = _account_with_balance_date(date(2026, 3, 1))

    assert account.is_stale(AS_OF_DATE, THRESHOLD_DAYS) is True


@pytest.mark.req("REQ-007")
def test_balance_exactly_7_days_before_as_of_date_is_not_stale():
    account = _account_with_balance_date(date(2026, 3, 8))

    assert account.is_stale(AS_OF_DATE, THRESHOLD_DAYS) is False
