"""REQ-010: 30/60/90-day summary."""

from datetime import date
from decimal import Decimal

import pytest

from src.account_repository import AccountRepository
from src.ar_item import ArItem
from src.ar_item_repository import ArItemRepository
from src.bank_account import BankAccount
from src.database import Database
from src.forecast_service import ForecastService
from src.fx_rate import FxRate
from src.fx_service import FxService
from src.mock_fx_rate_provider import MockFxRateProvider
from src.money import Money
from src.scheduled_flow import ScheduledFlow
from src.scheduled_flow_repository import ScheduledFlowRepository

AS_OF = date(2026, 3, 15)


def make_services(tmp_path):
    db = Database(str(tmp_path / "test.db"))
    db.initialize_schema()
    account_repo = AccountRepository(db)
    ar_repo = ArItemRepository(db)
    flow_repo = ScheduledFlowRepository(db)
    fx_service = FxService(
        MockFxRateProvider(
            [
                FxRate("USD/CHF", Decimal("0.8815"), AS_OF, "test"),
                FxRate("EUR/CHF", Decimal("0.9412"), AS_OF, "test"),
                FxRate("CHF/CHF", Decimal("1"), AS_OF, "test"),
            ]
        )
    )
    forecast_service = ForecastService(account_repo, ar_repo, flow_repo, fx_service)
    return account_repo, ar_repo, flow_repo, forecast_service


def add_account(repo, account_id="acc-1", currency="CHF", amount="0.00"):
    account = BankAccount(
        account_id=account_id,
        name="Main",
        bank="Bank",
        currency=currency,
        balance=Money(Decimal(amount), currency),
        balance_date=AS_OF,
    )
    repo.save(account)
    return account


def add_ar_item(repo, ar_item_id, currency, amount, receipt_date):
    item = ArItem(
        ar_item_id=ar_item_id,
        customer="Customer",
        invoice_id="INV-" + ar_item_id,
        currency=currency,
        amount=Money(Decimal(amount), currency),
        expected_receipt_date=receipt_date,
    )
    repo.save_many([item])
    return item


def add_flow(repo, flow_id, currency, amount, flow_date, direction):
    flow = ScheduledFlow(
        flow_id=flow_id,
        description="Flow " + flow_id,
        account_id="acc-1",
        currency=currency,
        amount=Money(Decimal(amount), currency),
        flow_date=flow_date,
        direction=direction,
    )
    repo.save(flow)
    return flow


def find_scenario(result, name):
    for scenario in result.scenarios:
        if scenario.name == name:
            return scenario
    raise AssertionError("No scenario named " + name)


def find_summary(result, name):
    for summary in result.summaries:
        if summary.scenario_name == name:
            return summary
    raise AssertionError("No summary for " + name)


def seed_full_example(account_repo, ar_repo, flow_repo):
    add_account(account_repo, amount="24437.10")
    add_ar_item(ar_repo, "ar-usd", "USD", "10000.00", date(2026, 3, 20))
    add_ar_item(ar_repo, "ar-chf", "CHF", "20000.00", date(2026, 4, 10))
    add_flow(flow_repo, "flow-eur", "EUR", "3000.00", date(2026, 5, 1), "inflow")
    add_flow(flow_repo, "flow-chf", "CHF", "5000.00", date(2026, 3, 25), "outflow")


@pytest.mark.req("REQ-010")
def test_base_summary_30_60_90(tmp_path):
    account_repo, ar_repo, flow_repo, forecast_service = make_services(tmp_path)
    seed_full_example(account_repo, ar_repo, flow_repo)

    result = forecast_service.generate_forecast(AS_OF)
    summary = find_summary(result, "base")

    assert summary.day_30 == date(2026, 4, 14)
    assert summary.day_60 == date(2026, 5, 14)
    assert summary.day_90 == date(2026, 6, 13)
    assert summary.balance_30d == Money(Decimal("45370.60"), "CHF")
    assert summary.balance_60d == Money(Decimal("48194.20"), "CHF")
    assert summary.balance_90d == Money(Decimal("48194.20"), "CHF")


@pytest.mark.req("REQ-010")
def test_optimistic_and_pessimistic_90d_balances(tmp_path):
    account_repo, ar_repo, flow_repo, forecast_service = make_services(tmp_path)
    seed_full_example(account_repo, ar_repo, flow_repo)

    result = forecast_service.generate_forecast(AS_OF)
    optimistic = find_summary(result, "optimistic")
    pessimistic = find_summary(result, "pessimistic")

    assert optimistic.balance_90d == Money(Decimal("51075.70"), "CHF")
    assert pessimistic.balance_90d == Money(Decimal("43871.95"), "CHF")


@pytest.mark.req("REQ-010")
def test_summarize_returns_summary_for_scenario(tmp_path):
    account_repo, ar_repo, flow_repo, forecast_service = make_services(tmp_path)
    seed_full_example(account_repo, ar_repo, flow_repo)

    result = forecast_service.generate_forecast(AS_OF)
    base_scenario = find_scenario(result, "base")
    summary = forecast_service.summarize(base_scenario, AS_OF)

    assert summary == find_summary(result, "base")
    assert summary.scenario_name == "base"
    assert summary.balance_90d == Money(Decimal("48194.20"), "CHF")
