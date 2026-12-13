"""30/60/90-day summary of each scenario (REQ-010)."""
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
CHF = "CHF"


def _fixture_rates():
    return [
        FxRate(pair="USD/CHF", rate=Decimal("0.8815"), effective_date=AS_OF, source="fixture"),
        FxRate(pair="EUR/CHF", rate=Decimal("0.9412"), effective_date=AS_OF, source="fixture"),
        FxRate(pair="CHF/CHF", rate=Decimal("1"), effective_date=AS_OF, source="fixture"),
    ]


def make_forecast_service(tmp_path, extra_ar_items=None):
    db = Database(str(tmp_path / "forecast.db"))
    db.initialize_schema()
    account_repo = AccountRepository(db)
    ar_repo = ArItemRepository(db)
    flow_repo = ScheduledFlowRepository(db)

    account_repo.save(BankAccount(
        account_id="acc-chf",
        name="Main CHF",
        bank="Test Bank",
        currency="CHF",
        balance=Money(Decimal("24437.10"), "CHF"),
        balance_date=AS_OF,
    ))

    ar_items = [
        ArItem("ar-usd", "Customer A", "INV-1", "USD", Money(Decimal("10000.00"), "USD"), date(2026, 3, 20)),
        ArItem("ar-chf", "Customer B", "INV-2", "CHF", Money(Decimal("20000.00"), "CHF"), date(2026, 4, 10)),
    ]
    if extra_ar_items:
        ar_items.extend(extra_ar_items)
    ar_repo.save_many(ar_items)

    flow_repo.save(ScheduledFlow("flow-eur", "EUR inflow", "acc-chf", "EUR", Money(Decimal("3000.00"), "EUR"), date(2026, 5, 1), "inflow"))
    flow_repo.save(ScheduledFlow("flow-chf", "CHF outflow", "acc-chf", "CHF", Money(Decimal("5000.00"), "CHF"), date(2026, 3, 25), "outflow"))

    fx_service = FxService(MockFxRateProvider(_fixture_rates()))
    return ForecastService(account_repo, ar_repo, flow_repo, fx_service)


def _scenario(result, name):
    for scenario in result.scenarios:
        if scenario.name.lower() == name.lower():
            return scenario
    raise AssertionError(f"scenario {name!r} not found; have {[s.name for s in result.scenarios]}")


def _summary(result, name):
    for summary in result.summaries:
        if summary.scenario_name.lower() == name.lower():
            return summary
    raise AssertionError(f"summary {name!r} not found; have {[s.scenario_name for s in result.summaries]}")


@pytest.mark.req("REQ-010")
def test_base_summary_delay_zero(tmp_path):
    service = make_forecast_service(tmp_path)
    summary = _summary(service.generate_forecast(AS_OF, 0), "base")
    assert summary.day_30 == date(2026, 4, 14)
    assert summary.day_60 == date(2026, 5, 14)
    assert summary.day_90 == date(2026, 6, 13)
    assert summary.balance_30d == Money(Decimal("45370.60"), CHF)
    assert summary.balance_60d == Money(Decimal("48194.20"), CHF)
    assert summary.balance_90d == Money(Decimal("48194.20"), CHF)
    assert summary.collections_delay_days == 0


@pytest.mark.req("REQ-010")
def test_optimistic_and_pessimistic_90d(tmp_path):
    service = make_forecast_service(tmp_path)
    result = service.generate_forecast(AS_OF, 0)
    assert _summary(result, "optimistic").balance_90d == Money(Decimal("51075.70"), CHF)
    assert _summary(result, "pessimistic").balance_90d == Money(Decimal("43871.95"), CHF)


@pytest.mark.req("REQ-010")
def test_base_summary_delay_ten(tmp_path):
    service = make_forecast_service(tmp_path)
    summary = _summary(service.generate_forecast(AS_OF, 10), "base")
    assert summary.balance_30d == Money(Decimal("27370.60"), CHF)
    assert summary.balance_60d == Money(Decimal("48194.20"), CHF)
    assert summary.balance_90d == Money(Decimal("48194.20"), CHF)
    assert summary.collections_delay_days == 10


@pytest.mark.req("REQ-010")
def test_base_summary_delay_sixty(tmp_path):
    service = make_forecast_service(tmp_path)
    summary = _summary(service.generate_forecast(AS_OF, 60), "base")
    assert summary.balance_30d == Money(Decimal("19437.10"), CHF)
    assert summary.balance_60d == Money(Decimal("22260.70"), CHF)
    assert summary.balance_90d == Money(Decimal("48194.20"), CHF)
    assert summary.collections_delay_days == 60


@pytest.mark.req("REQ-010")
def test_summarize_returns_delay_used(tmp_path):
    service = make_forecast_service(tmp_path)
    result = service.generate_forecast(AS_OF, 10)
    base = _scenario(result, "base")
    summary = service.summarize(base, AS_OF, 10)
    assert summary.collections_delay_days == 10
    assert summary.balance_30d == Money(Decimal("27370.60"), CHF)
