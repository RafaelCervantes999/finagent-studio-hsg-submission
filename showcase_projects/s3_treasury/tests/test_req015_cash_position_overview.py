"""Tests for REQ-015: cash position overview as of the as_of_date."""

from datetime import date
from decimal import Decimal

import pytest

from src.account_repository import AccountRepository
from src.bank_account import BankAccount
from src.cash_position_overview import CashPositionOverview
from src.cash_position_service import CashPositionService
from src.database import Database
from src.fx_rate import FxRate
from src.fx_service import FxService
from src.mock_fx_rate_provider import MockFxRateProvider
from src.money import Money

AS_OF_DATE = date(2026, 3, 15)


@pytest.fixture()
def account_repository(tmp_path) -> AccountRepository:
    database = Database(str(tmp_path / "cash_position.db"))
    database.initialize_schema()
    return AccountRepository(database)


@pytest.fixture()
def cash_position_service(account_repository: AccountRepository) -> CashPositionService:
    provider = MockFxRateProvider(
        [
            FxRate(
                pair="EUR/CHF",
                rate=Decimal("0.9412"),
                effective_date=AS_OF_DATE,
                source="mock",
            ),
            FxRate(
                pair="USD/CHF",
                rate=Decimal("0.8815"),
                effective_date=AS_OF_DATE,
                source="mock",
            ),
        ]
    )
    return CashPositionService(account_repository, FxService(provider))


def _seed_worked_example_accounts(repository: AccountRepository) -> None:
    repository.save(
        BankAccount(
            account_id="acc-chf",
            name="Operating CHF",
            bank="Example Bank",
            currency="CHF",
            balance=Money(Decimal("12500.00"), "CHF"),
            balance_date=date(2026, 3, 15),
        )
    )
    repository.save(
        BankAccount(
            account_id="acc-eur",
            name="EUR account",
            bank="Example Bank",
            currency="EUR",
            balance=Money(Decimal("8000.00"), "EUR"),
            balance_date=date(2026, 3, 1),
        )
    )
    repository.save(
        BankAccount(
            account_id="acc-usd",
            name="USD account",
            bank="Example Bank",
            currency="USD",
            balance=Money(Decimal("5000.00"), "USD"),
            balance_date=date(2026, 3, 15),
        )
    )


def _rows_by_name(overview: CashPositionOverview) -> dict:
    return {row.account.name: row for row in overview.rows}


def _subtotals_by_currency(overview: CashPositionOverview) -> dict:
    return {subtotal.currency: subtotal.total for subtotal in overview.subtotals}


@pytest.mark.req("REQ-015")
def test_overview_lists_every_account_with_own_currency_balance_and_chf_equivalent(
    account_repository: AccountRepository, cash_position_service: CashPositionService
):
    _seed_worked_example_accounts(account_repository)

    overview = cash_position_service.get_overview(AS_OF_DATE)

    assert overview.as_of_date == AS_OF_DATE
    rows = _rows_by_name(overview)
    assert set(rows) == {"Operating CHF", "EUR account", "USD account"}

    assert rows["Operating CHF"].account.balance == Money(Decimal("12500.00"), "CHF")
    assert rows["Operating CHF"].chf_equivalent.amount_chf == Money(Decimal("12500.00"), "CHF")

    assert rows["EUR account"].account.balance == Money(Decimal("8000.00"), "EUR")
    assert rows["EUR account"].chf_equivalent.amount_chf == Money(Decimal("7529.60"), "CHF")

    assert rows["USD account"].account.balance == Money(Decimal("5000.00"), "USD")
    assert rows["USD account"].chf_equivalent.amount_chf == Money(Decimal("4407.50"), "CHF")


@pytest.mark.req("REQ-015")
def test_overview_shows_subtotal_per_currency(
    account_repository: AccountRepository, cash_position_service: CashPositionService
):
    _seed_worked_example_accounts(account_repository)

    overview = cash_position_service.get_overview(AS_OF_DATE)

    subtotals = _subtotals_by_currency(overview)
    assert subtotals["CHF"] == Money(Decimal("12500.00"), "CHF")
    assert subtotals["EUR"] == Money(Decimal("8000.00"), "EUR")
    assert subtotals["USD"] == Money(Decimal("5000.00"), "USD")


@pytest.mark.req("REQ-015")
def test_overview_total_cash_in_chf_matches_worked_example(
    account_repository: AccountRepository, cash_position_service: CashPositionService
):
    _seed_worked_example_accounts(account_repository)

    overview = cash_position_service.get_overview(AS_OF_DATE)

    assert overview.total_cash_chf == Money(Decimal("24437.10"), "CHF")


@pytest.mark.req("REQ-015")
def test_overview_flags_only_the_stale_eur_account(
    account_repository: AccountRepository, cash_position_service: CashPositionService
):
    _seed_worked_example_accounts(account_repository)

    overview = cash_position_service.get_overview(AS_OF_DATE)

    rows = _rows_by_name(overview)
    assert rows["EUR account"].stale is True
    assert rows["Operating CHF"].stale is False
    assert rows["USD account"].stale is False


@pytest.mark.req("REQ-015")
def test_overview_exposes_provenance_for_every_chf_equivalent(
    account_repository: AccountRepository, cash_position_service: CashPositionService
):
    _seed_worked_example_accounts(account_repository)

    overview = cash_position_service.get_overview(AS_OF_DATE)

    rows = _rows_by_name(overview)

    eur = rows["EUR account"].chf_equivalent
    assert eur.pair == "EUR/CHF"
    assert eur.rate == Decimal("0.9412")
    assert eur.effective_date == AS_OF_DATE
    assert eur.source == "mock"

    usd = rows["USD account"].chf_equivalent
    assert usd.pair == "USD/CHF"
    assert usd.rate == Decimal("0.8815")
    assert usd.effective_date == AS_OF_DATE
    assert usd.source == "mock"

    chf = rows["Operating CHF"].chf_equivalent
    assert chf.source == "base"


@pytest.mark.req("REQ-015")
def test_seq_uc04_view_cash_position_overview_scenario(
    account_repository: AccountRepository, cash_position_service: CashPositionService
):
    """SEQ-UC-04: accounts are read from the repository, converted through the FX service and drawn as one overview."""
    _seed_worked_example_accounts(account_repository)

    overview = cash_position_service.get_overview(AS_OF_DATE)

    assert overview.as_of_date == AS_OF_DATE
    assert len(overview.rows) == 3

    rows = _rows_by_name(overview)
    assert rows["EUR account"].chf_equivalent.amount_chf == Money(Decimal("7529.60"), "CHF")
    assert rows["USD account"].chf_equivalent.amount_chf == Money(Decimal("4407.50"), "CHF")
    assert rows["Operating CHF"].chf_equivalent.amount_chf == Money(Decimal("12500.00"), "CHF")

    subtotals = _subtotals_by_currency(overview)
    assert subtotals["CHF"] == Money(Decimal("12500.00"), "CHF")
    assert subtotals["EUR"] == Money(Decimal("8000.00"), "EUR")
    assert subtotals["USD"] == Money(Decimal("5000.00"), "USD")

    assert overview.total_cash_chf == Money(Decimal("24437.10"), "CHF")
    assert rows["EUR account"].stale is True
    assert rows["Operating CHF"].stale is False
    assert rows["USD account"].stale is False
