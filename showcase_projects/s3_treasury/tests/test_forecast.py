"""Forecast series, three AR collection scenarios and determinism (REQ-008, REQ-009, REQ-012)."""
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


@pytest.mark.req("REQ-008")
def test_forecast_has_90_daily_points_from_next_day(tmp_path):
    service = make_forecast_service(tmp_path)
    base = _scenario(service.generate_forecast(AS_OF, 0), "base")
    assert len(base.points) == 90
    assert base.points[0].point_date == date(2026, 3, 16)
    assert base.points[-1].point_date == date(2026, 6, 13)
    assert base.points[0].balance_chf == Money(Decimal("24437.10"), CHF)


@pytest.mark.req("REQ-008")
def test_ar_receipts_full_amounts_on_receipt_dates_delay_zero(tmp_path):
    service = make_forecast_service(tmp_path)
    receipts = service._ar_receipts_chf(AS_OF, 0)
    assert receipts[date(2026, 3, 20)] == Money(Decimal("8815.00"), CHF)
    assert receipts[date(2026, 4, 10)] == Money(Decimal("20000.00"), CHF)
    assert len(receipts) == 2


@pytest.mark.req("REQ-008")
def test_ar_receipts_shifted_by_ten_days(tmp_path):
    service = make_forecast_service(tmp_path)
    receipts = service._ar_receipts_chf(AS_OF, 10)
    assert receipts[date(2026, 3, 30)] == Money(Decimal("8815.00"), CHF)
    assert receipts[date(2026, 4, 20)] == Money(Decimal("20000.00"), CHF)
    assert date(2026, 3, 20) not in receipts
    assert date(2026, 4, 10) not in receipts


@pytest.mark.req("REQ-008")
def test_base_scenario_books_ar_on_receipt_date_only(tmp_path):
    service = make_forecast_service(tmp_path)
    base = _scenario(service.generate_forecast(AS_OF, 0), "base")
    # 2026-03-20 is day_offset 5, 2026-03-19 is day_offset 4
    assert base.balance_on(5).subtract(base.balance_on(4)) == Money(Decimal("7933.50"), CHF)
    # no AR receipt on the following day
    assert base.balance_on(6).subtract(base.balance_on(5)) == Money(Decimal("0.00"), CHF)


@pytest.mark.req("REQ-008")
def test_base_scenario_books_ar_on_shifted_date_only(tmp_path):
    service = make_forecast_service(tmp_path)
    base = _scenario(service.generate_forecast(AS_OF, 10), "base")
    # 2026-03-30 is day_offset 15
    assert base.balance_on(15).subtract(base.balance_on(14)) == Money(Decimal("7933.50"), CHF)
    # 2026-03-20 (day_offset 5) no longer carries the receipt
    assert base.balance_on(5).subtract(base.balance_on(4)) == Money(Decimal("0.00"), CHF)


@pytest.mark.req("REQ-008")
def test_scheduled_outflow_never_shifted(tmp_path):
    service = make_forecast_service(tmp_path)
    for delay in (0, 10, 60):
        base = _scenario(service.generate_forecast(AS_OF, delay), "base")
        # 2026-03-25 is day_offset 10
        assert base.balance_on(10).subtract(base.balance_on(9)) == Money(Decimal("-5000.00"), CHF), f"delay {delay}"


@pytest.mark.req("REQ-008")
def test_ar_item_past_horizon_contributes_nothing(tmp_path):
    extra = [ArItem("ar-late", "Customer C", "INV-3", "CHF", Money(Decimal("1000.00"), "CHF"), date(2026, 5, 20))]
    service = make_forecast_service(tmp_path, extra_ar_items=extra)
    receipts = service._ar_receipts_chf(AS_OF, 60)
    assert date(2026, 7, 19) not in receipts
    assert date(2026, 5, 20) not in receipts
    base = _scenario(service.generate_forecast(AS_OF, 60), "base")
    assert base.balance_on(90) == Money(Decimal("48194.20"), CHF)


@pytest.mark.req("REQ-009")
def test_three_scenarios_collect_90_100_75_percent(tmp_path):
    service = make_forecast_service(tmp_path)
    result = service.generate_forecast(AS_OF, 0)
    base = _scenario(result, "base")
    optimistic = _scenario(result, "optimistic")
    pessimistic = _scenario(result, "pessimistic")
    assert base.balance_on(5).subtract(base.balance_on(4)) == Money(Decimal("7933.50"), CHF)
    assert optimistic.balance_on(5).subtract(optimistic.balance_on(4)) == Money(Decimal("8815.00"), CHF)
    assert pessimistic.balance_on(5).subtract(pessimistic.balance_on(4)) == Money(Decimal("6611.25"), CHF)


@pytest.mark.req("REQ-009")
def test_three_scenarios_book_on_shifted_date(tmp_path):
    service = make_forecast_service(tmp_path)
    result = service.generate_forecast(AS_OF, 10)
    base = _scenario(result, "base")
    optimistic = _scenario(result, "optimistic")
    pessimistic = _scenario(result, "pessimistic")
    assert base.balance_on(15).subtract(base.balance_on(14)) == Money(Decimal("7933.50"), CHF)
    assert optimistic.balance_on(15).subtract(optimistic.balance_on(14)) == Money(Decimal("8815.00"), CHF)
    assert pessimistic.balance_on(15).subtract(pessimistic.balance_on(14)) == Money(Decimal("6611.25"), CHF)


@pytest.mark.req("REQ-009")
def test_scheduled_flows_unchanged_in_all_scenarios(tmp_path):
    service = make_forecast_service(tmp_path)
    for delay in (0, 10, 60):
        result = service.generate_forecast(AS_OF, delay)
        for name in ("base", "optimistic", "pessimistic"):
            scenario = _scenario(result, name)
            # outflow 2026-03-25 day_offset 10
            assert scenario.balance_on(10).subtract(scenario.balance_on(9)) == Money(Decimal("-5000.00"), CHF), f"{name} delay {delay}"
            # inflow 2026-05-01 day_offset 47
            assert scenario.balance_on(47).subtract(scenario.balance_on(46)) == Money(Decimal("2823.60"), CHF), f"{name} delay {delay}"


@pytest.mark.req("REQ-009")
def test_ar_past_horizon_collected_in_no_scenario(tmp_path):
    extra = [ArItem("ar-late", "Customer C", "INV-3", "CHF", Money(Decimal("1000.00"), "CHF"), date(2026, 5, 20))]
    service = make_forecast_service(tmp_path, extra_ar_items=extra)
    result = service.generate_forecast(AS_OF, 60)
    assert _scenario(result, "base").balance_on(90) == Money(Decimal("48194.20"), CHF)
    assert _scenario(result, "optimistic").balance_on(90) == Money(Decimal("51075.70"), CHF)
    assert _scenario(result, "pessimistic").balance_on(90) == Money(Decimal("43871.95"), CHF)


@pytest.mark.req("REQ-012")
def test_forecast_is_deterministic(tmp_path):
    service = make_forecast_service(tmp_path)
    first = service.generate_forecast(AS_OF, 10)
    second = service.generate_forecast(AS_OF, 10)
    assert first == second
    for left, right in zip(first.scenarios, second.scenarios):
        assert left == right


@pytest.mark.req("REQ-012")
def test_forecast_component_has_no_model_or_random_dependency():
    import inspect
    from src import forecast_service
    source = inspect.getsource(forecast_service).lower()
    for token in ("import random", "from random", "sklearn", "tensorflow", "torch", "keras", "xgboost", "lightgbm", "statsmodels"):
        assert token not in source, f"forecast component references {token!r}"
