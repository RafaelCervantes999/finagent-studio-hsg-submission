"""Collections-delay assumption for the forecast (REQ-017)."""
from datetime import date
from decimal import Decimal

import pytest

from src.account_repository import AccountRepository
from src.ar_item import ArItem
from src.ar_item_repository import ArItemRepository
from src.bank_account import BankAccount
from src.database import Database
from src.forecast_page import ForecastPage
from src.forecast_service import ForecastService
from src.fx_rate import FxRate
from src.fx_service import FxService
from src.mock_fx_rate_provider import MockFxRateProvider
from src.money import Money
from src.scheduled_flow import ScheduledFlow
from src.scheduled_flow_repository import ScheduledFlowRepository
from src.validation_error import ValidationError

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


@pytest.mark.req("REQ-017")
def test_default_delay_is_zero_and_matches_baseline(tmp_path):
    service = make_forecast_service(tmp_path)
    result = service.generate_forecast(AS_OF)
    assert result.collections_delay_days == 0
    base = _summary(result, "base")
    assert base.balance_30d == Money(Decimal("45370.60"), CHF)
    assert base.balance_60d == Money(Decimal("48194.20"), CHF)
    assert base.balance_90d == Money(Decimal("48194.20"), CHF)


@pytest.mark.req("REQ-017")
def test_delay_ten_shifts_ar_and_summary(tmp_path):
    service = make_forecast_service(tmp_path)
    result = service.generate_forecast(AS_OF, 10)
    assert result.collections_delay_days == 10
    receipts = service._ar_receipts_chf(AS_OF, 10)
    assert date(2026, 3, 30) in receipts
    assert date(2026, 4, 20) in receipts
    base = _summary(result, "base")
    assert base.balance_30d == Money(Decimal("27370.60"), CHF)
    assert base.balance_60d == Money(Decimal("48194.20"), CHF)
    assert base.balance_90d == Money(Decimal("48194.20"), CHF)
    assert base.collections_delay_days == 10


@pytest.mark.req("REQ-017")
def test_delay_sixty_drops_item_past_horizon(tmp_path):
    extra = [ArItem("ar-late", "Customer C", "INV-3", "CHF", Money(Decimal("1000.00"), "CHF"), date(2026, 5, 20))]
    service = make_forecast_service(tmp_path, extra_ar_items=extra)
    receipts = service._ar_receipts_chf(AS_OF, 60)
    assert date(2026, 7, 19) not in receipts
    assert date(2026, 5, 20) not in receipts
    base = _scenario(service.generate_forecast(AS_OF, 60), "base")
    assert base.balance_on(90) == Money(Decimal("48194.20"), CHF)


@pytest.mark.req("REQ-017")
def test_outflow_never_delayed_for_any_delay(tmp_path):
    service = make_forecast_service(tmp_path)
    for delay in range(0, 61, 10):
        result = service.generate_forecast(AS_OF, delay)
        for name in ("base", "optimistic", "pessimistic"):
            scenario = _scenario(result, name)
            assert scenario.balance_on(10).subtract(scenario.balance_on(9)) == Money(Decimal("-5000.00"), CHF), f"{name} delay {delay}"


@pytest.mark.req("REQ-017")
@pytest.mark.parametrize("bad_delay", [61, -1, 2.5])
def test_invalid_delay_rejected(tmp_path, bad_delay):
    service = make_forecast_service(tmp_path)
    with pytest.raises(ValidationError) as excinfo:
        service.generate_forecast(AS_OF, bad_delay)
    assert "60" in str(excinfo.value)


@pytest.mark.req("REQ-017")
@pytest.mark.parametrize("good_delay", [0, 60])
def test_boundary_delays_accepted(tmp_path, good_delay):
    service = make_forecast_service(tmp_path)
    result = service.generate_forecast(AS_OF, good_delay)
    assert result.collections_delay_days == good_delay


@pytest.mark.req("REQ-017")
def test_parse_delay_text_accepts_whole_numbers_only(tmp_path):
    service = make_forecast_service(tmp_path)
    page = ForecastPage(service)
    assert page._parse_delay_text("10") == 10
    assert page._parse_delay_text("0") == 0
    assert page._parse_delay_text("60") == 60
    assert page._parse_delay_text("2.5") is None
    assert page._parse_delay_text("abc") is None
