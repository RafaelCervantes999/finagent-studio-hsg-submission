'''Tests for REQ-017: collections-delay assumption for the forecast.'''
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
CHF = 'CHF'


def _money(text: str, currency: str) -> Money:
    return Money(Decimal(text), currency)


def _accounts() -> list[BankAccount]:
    return [
        BankAccount('acc-chf', 'Operating CHF', 'Bank A', 'CHF', _money('9974.90', 'CHF'), AS_OF),
        BankAccount('acc-usd', 'Operating USD', 'Bank A', 'USD', _money('10000.00', 'USD'), AS_OF),
        BankAccount('acc-eur', 'Operating EUR', 'Bank B', 'EUR', _money('6000.00', 'EUR'), AS_OF),
    ]


def _ar_items() -> list[ArItem]:
    return [
        ArItem('ar-usd', 'Customer USD', 'INV-1', 'USD', _money('10000.00', 'USD'), date(2026, 3, 20)),
        ArItem('ar-chf', 'Customer CHF', 'INV-2', 'CHF', _money('20000.00', 'CHF'), date(2026, 4, 10)),
    ]


def _flows() -> list[ScheduledFlow]:
    return [
        ScheduledFlow('flow-out', 'Supplier payment', 'acc-chf', 'CHF', _money('5000.00', 'CHF'), date(2026, 3, 25), 'outflow'),
        ScheduledFlow('flow-in', 'Customer prepayment', 'acc-eur', 'EUR', _money('3000.00', 'EUR'), date(2026, 5, 1), 'inflow'),
    ]


def _service(tmp_path, accounts=None, ar_items=None, flows=None) -> ForecastService:
    database = Database(str(tmp_path / 'forecast.db'))
    database.initialize_schema()
    account_repository = AccountRepository(database)
    ar_repository = ArItemRepository(database)
    flow_repository = ScheduledFlowRepository(database)
    for account in (_accounts() if accounts is None else accounts):
        account_repository.save(account)
    ar_repository.save_many(_ar_items() if ar_items is None else ar_items)
    for flow in (_flows() if flows is None else flows):
        flow_repository.save(flow)
    provider = MockFxRateProvider([
        FxRate('USD/CHF', Decimal('0.8815'), AS_OF, 'mock'),
        FxRate('EUR/CHF', Decimal('0.9412'), AS_OF, 'mock'),
        FxRate('CHF/CHF', Decimal('1'), AS_OF, 'mock'),
    ])
    return ForecastService(account_repository, ar_repository, flow_repository, FxService(provider))


def _scenario(result, name: str):
    return next(scenario for scenario in result.scenarios if scenario.name.lower() == name)


def _summary(result, name: str):
    return next(summary for summary in result.summaries if summary.scenario_name.lower() == name)


@pytest.mark.req('REQ-017')
def test_default_delay_is_zero_and_matches_baseline(tmp_path):
    result = _service(tmp_path).generate_forecast(AS_OF)

    assert result.collections_delay_days == 0
    base = _summary(result, 'base')
    assert base.collections_delay_days == 0
    assert base.balance_30d == _money('45370.60', CHF)
    assert base.balance_60d == _money('48194.20', CHF)
    assert base.balance_90d == _money('48194.20', CHF)


@pytest.mark.req('REQ-017')
def test_delay_10_shifts_ar_receipts_and_summary(tmp_path):
    result = _service(tmp_path).generate_forecast(AS_OF, 10)

    assert result.collections_delay_days == 10
    base = _scenario(result, 'base')
    assert base.balance_on(15).subtract(base.balance_on(14)) == _money('7933.50', CHF)
    assert base.balance_on(36).subtract(base.balance_on(35)) == _money('18000.00', CHF)

    summary = _summary(result, 'base')
    assert summary.collections_delay_days == 10
    assert summary.balance_30d == _money('27370.60', CHF)
    assert summary.balance_60d == _money('48194.20', CHF)
    assert summary.balance_90d == _money('48194.20', CHF)
    assert summary.day_30 == date(2026, 4, 14)
    assert summary.day_60 == date(2026, 5, 14)
    assert summary.day_90 == date(2026, 6, 13)


@pytest.mark.req('REQ-017')
def test_delay_60_shifts_ar_receipts_and_summary(tmp_path):
    result = _service(tmp_path).generate_forecast(AS_OF, 60)

    assert result.collections_delay_days == 60
    base = _scenario(result, 'base')
    assert base.balance_on(65).subtract(base.balance_on(64)) == _money('7933.50', CHF)
    assert base.balance_on(86).subtract(base.balance_on(85)) == _money('18000.00', CHF)

    summary = _summary(result, 'base')
    assert summary.collections_delay_days == 60
    assert summary.balance_30d == _money('19437.10', CHF)
    assert summary.balance_60d == _money('22260.70', CHF)
    assert summary.balance_90d == _money('48194.20', CHF)


@pytest.mark.req('REQ-017')
def test_ar_item_shifted_past_horizon_is_excluded(tmp_path):
    late_item = ArItem('ar-late', 'Late customer', 'INV-9', 'CHF', _money('1000.00', 'CHF'), date(2026, 5, 20))
    service = _service(tmp_path, ar_items=[late_item], flows=[])

    result = service.generate_forecast(AS_OF, 60)

    for name in ('base', 'optimistic', 'pessimistic'):
        scenario = _scenario(result, name)
        assert scenario.balance_on(90) == _money('24437.10', CHF)


@pytest.mark.req('REQ-017')
@pytest.mark.parametrize('delay', [0, 10, 30, 60])
def test_scheduled_outflow_is_never_delayed(tmp_path, delay):
    result = _service(tmp_path).generate_forecast(AS_OF, delay)

    for name in ('base', 'optimistic', 'pessimistic'):
        scenario = _scenario(result, name)
        assert scenario.balance_on(10).subtract(scenario.balance_on(9)) == _money('-5000.00', CHF)


@pytest.mark.req('REQ-017')
@pytest.mark.parametrize('delay', [61, -1, 2.5])
def test_invalid_collections_delay_is_rejected(tmp_path, delay):
    service = _service(tmp_path)

    with pytest.raises(ValidationError):
        service.generate_forecast(AS_OF, delay)
    with pytest.raises(ValidationError):
        service._ar_receipts_chf(AS_OF, delay)


@pytest.mark.req('REQ-017')
def test_delay_text_parsing_accepts_only_whole_numbers(tmp_path):
    page = ForecastPage(_service(tmp_path))

    assert page._parse_delay_text('10') == 10
    assert page._parse_delay_text('0') == 0
    assert page._parse_delay_text('2.5') is None
    assert page._parse_delay_text('abc') is None
