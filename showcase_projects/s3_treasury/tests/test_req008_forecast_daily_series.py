"""REQ-008: 90-day daily cash forecast in CHF."""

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


def find_point(scenario, day):
    for point in scenario.points:
        if point.point_date == day:
            return point
    raise AssertionError("No forecast point for " + str(day))


@pytest.mark.req("REQ-008")
def test_forecast_has_90_daily_points_and_opening_cash(tmp_path):
    account_repo, _ar_repo, _flow_repo, forecast_service = make_services(tmp_path)
    add_account(account_repo, amount="24437.10")

    result = forecast_service.generate_forecast(AS_OF)
    base = find_scenario(result, "base")

    assert len(base.points) == 90
    assert base.points[0].point_date == date(2026, 3, 16)
    assert base.points[-1].point_date == date(2026, 6, 13)
    assert base.points[0].balance_chf == Money(Decimal("24437.10"), "CHF")


@pytest.mark.req("REQ-008")
def test_forecast_full_example_closing_balance(tmp_path):
    account_repo, ar_repo, flow_repo, forecast_service = make_services(tmp_path)
    add_account(account_repo, amount="24437.10")
    add_ar_item(ar_repo, "ar-usd", "USD", "10000.00", date(2026, 3, 20))
    add_ar_item(ar_repo, "ar-chf", "CHF", "20000.00", date(2026, 4, 10))
    add_flow(flow_repo, "flow-eur", "EUR", "3000.00", date(2026, 5, 1), "inflow")
    add_flow(flow_repo, "flow-chf", "CHF", "5000.00", date(2026, 3, 25), "outflow")

    result = forecast_service.generate_forecast(AS_OF)
    base = find_scenario(result, "base")

    assert base.points[-1].point_date == date(2026, 6, 13)
    assert base.points[-1].balance_chf == Money(Decimal("48194.20"), "CHF")


@pytest.mark.req("REQ-008")
def test_ar_receipt_added_on_expected_date_only(tmp_path):
    account_repo, ar_repo, _flow_repo, forecast_service = make_services(tmp_path)
    add_account(account_repo, amount="0.00")
    add_ar_item(ar_repo, "ar-usd", "USD", "10000.00", date(2026, 3, 20))

    result = forecast_service.generate_forecast(AS_OF)
    base = find_scenario(result, "base")

    for point in base.points:
        if point.point_date < date(2026, 3, 20):
            assert point.balance_chf == Money(Decimal("0.00"), "CHF")
        else:
            assert point.balance_chf == Money(Decimal("7933.50"), "CHF")


@pytest.mark.req("REQ-008")
def test_scheduled_outflow_deducted_on_its_date_in_every_scenario(tmp_path):
    account_repo, _ar_repo, flow_repo, forecast_service = make_services(tmp_path)
    add_account(account_repo, amount="10000.00")
    add_flow(flow_repo, "flow-chf", "CHF", "5000.00", date(2026, 3, 25), "outflow")

    result = forecast_service.generate_forecast(AS_OF)

    for name in ("base", "optimistic", "pessimistic"):
        scenario = find_scenario(result, name)
        assert find_point(scenario, date(2026, 3, 24)).balance_chf == Money(Decimal("10000.00"), "CHF")
        assert find_point(scenario, date(2026, 3, 25)).balance_chf == Money(Decimal("5000.00"), "CHF")
        assert find_point(scenario, date(2026, 3, 26)).balance_chf == Money(Decimal("5000.00"), "CHF")


@pytest.mark.req("REQ-008")
def test_seq_uc05_forecast_service_reads_repositories_and_summarizes(tmp_path):
    account_repo, ar_repo, flow_repo, forecast_service = make_services(tmp_path)
    add_account(account_repo, amount="24437.10")
    add_ar_item(ar_repo, "ar-usd", "USD", "10000.00", date(2026, 3, 20))
    add_ar_item(ar_repo, "ar-chf", "CHF", "20000.00", date(2026, 4, 10))
    add_flow(flow_repo, "flow-eur", "EUR", "3000.00", date(2026, 5, 1), "inflow")
    add_flow(flow_repo, "flow-chf", "CHF", "5000.00", date(2026, 3, 25), "outflow")

    result = forecast_service.generate_forecast(AS_OF)

    assert result.as_of_date == AS_OF
    assert len(result.scenarios) == 3
    assert len(result.summaries) == 3
    assert {scenario.name for scenario in result.scenarios} == {"base", "optimistic", "pessimistic"}
    assert {summary.scenario_name for summary in result.summaries} == {"base", "optimistic", "pessimistic"}
    for scenario in result.scenarios:
        assert len(scenario.points) == 90
