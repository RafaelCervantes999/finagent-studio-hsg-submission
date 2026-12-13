"""Streamlit dashboard smoke test and forecast-page helpers (REQ-016)."""
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.account_repository import AccountRepository
from src.ar_item import ArItem
from src.ar_item_repository import ArItemRepository
from src.bank_account import BankAccount
from src.database import Database
from src.forecast_page import ForecastPage
from src.forecast_point import ForecastPoint
from src.forecast_result import ForecastResult
from src.forecast_scenario import ForecastScenario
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


@pytest.mark.req("REQ-016")
def test_dashboard_smoke_and_select_as_of_date():
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "src/app.py"), default_timeout=30)
    app.run()
    assert not app.exception

    date_inputs = list(app.date_input) + list(app.sidebar.date_input)
    if date_inputs:
        date_inputs[0].set_value(date(2026, 3, 15))
        app.run()
        assert not app.exception
    else:
        buttons = list(app.button) + list(app.sidebar.button)
        assert buttons, "dashboard exposes no interactive widget to drive"
        buttons[0].click()
        app.run()
        assert not app.exception


@pytest.mark.req("REQ-016")
def test_ordered_scenarios_base_first(tmp_path):
    service = make_forecast_service(tmp_path)
    page = ForecastPage(service)
    result = service.generate_forecast(AS_OF, 0)
    shuffled = list(reversed(result.scenarios))
    ordered = page._ordered_scenarios(shuffled)
    assert [s.name.lower() for s in ordered] == ["base", "optimistic", "pessimistic"]


@pytest.mark.req("REQ-016")
def test_ordered_summaries_base_first(tmp_path):
    service = make_forecast_service(tmp_path)
    page = ForecastPage(service)
    result = service.generate_forecast(AS_OF, 0)
    shuffled = list(reversed(result.summaries))
    ordered = page._ordered_summaries(shuffled)
    assert [s.scenario_name.lower() for s in ordered] == ["base", "optimistic", "pessimistic"]


@pytest.mark.req("REQ-016")
def test_all_balances_zero_detects_zero_series(tmp_path):
    service = make_forecast_service(tmp_path)
    page = ForecastPage(service)
    zero_scenario = ForecastScenario("base", [ForecastPoint(date(2026, 3, 16), Money(Decimal("0.00"), CHF))])
    zero_result = ForecastResult(AS_OF, 0, [zero_scenario], [])
    assert page._all_balances_zero(zero_result)
    assert not page._all_balances_zero(service.generate_forecast(AS_OF, 0))


@pytest.mark.req("REQ-016")
def test_forecast_result_has_three_scenarios_and_summaries(tmp_path):
    service = make_forecast_service(tmp_path)
    result = service.generate_forecast(AS_OF, 0)
    assert len(result.scenarios) == 3
    assert len(result.summaries) == 3
    assert {s.name.lower() for s in result.scenarios} == {"base", "optimistic", "pessimistic"}


@pytest.mark.req("REQ-016")
def test_label_is_readable_string(tmp_path):
    service = make_forecast_service(tmp_path)
    page = ForecastPage(service)
    for name in ("base", "optimistic", "pessimistic"):
        label = page._label(name)
        assert isinstance(label, str)
        assert label.strip() != ""
