'''Tests for REQ-010: 30/60/90-day summary with the collections delay used.'''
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


def _service(tmp_path) -> ForecastService:
    database = Database(str(tmp_path / 'forecast.db'))
    database.initialize_schema()
    account_repository = AccountRepository(database)
    ar_repository = ArItemRepository(database)
    flow_repository = ScheduledFlowRepository(database)
    for account in _accounts():
        account_repository.save(account)
    ar_repository.save_many(_ar_items())
    for flow in _flows():
        flow_repository.save(flow)
    provider = MockFxRateProvider([
        FxRate('USD/CHF', Decimal('0.8815'), AS_OF, 'mock'),
        FxRate('EUR/CHF', Decimal('0.9412'), AS_OF, 'mock'),
        FxRate('CHF/CHF', Decimal('1'), AS_OF, 'mock'),
    ])
    return ForecastService(account_repository, ar_repository, flow_repository, FxService(provider))


def _summary(result, name: str):
    return next(summary for summary in result.summaries if summary.scenario_name.lower() == name)


@pytest.mark.req('REQ-010')
def test_base_summary_without_delay(tmp_path):
    result = _service(tmp_path).generate_forecast(AS_OF, 0)

    base = _summary(result, 'base')
    assert base.balance_30d == _money('45370.60', CHF)
    assert base.balance_60d == _money('48194.20', CHF)
    assert base.balance_90d == _money('48194.20', CHF)
    assert base.day_30 == date(2026, 4, 14)
    assert base.day_60 == date(2026, 5, 14)
    assert base.day_90 == date(2026, 6, 13)


@pytest.mark.req('REQ-010')
def test_base_summary_with_delay_10(tmp_path):
    result = _service(tmp_path).generate_forecast(AS_OF, 10)

    base = _summary(result, 'base')
    assert base.collections_delay_days == 10
    assert base.balance_30d == _money('27370.60', CHF)
    assert base.balance_60d == _money('48194.20', CHF)
    assert base.balance_90d == _money('48194.20', CHF)
    assert base.day_30 == date(2026, 4, 14)
    assert base.day_60 == date(2026, 5, 14)
    assert base.day_90 == date(2026, 6, 13)


@pytest.mark.req('REQ-010')
def test_base_summary_with_delay_60(tmp_path):
    result = _service(tmp_path).generate_forecast(AS_OF, 60)

    base = _summary(result, 'base')
    assert base.collections_delay_days == 60
    assert base.balance_30d == _money('19437.10', CHF)
    assert base.balance_60d == _money('22260.70', CHF)
    assert base.balance_90d == _money('48194.20', CHF)


@pytest.mark.req('REQ-010')
def test_optimistic_and_pessimistic_90d_balances(tmp_path):
    result = _service(tmp_path).generate_forecast(AS_OF, 0)

    assert _summary(result, 'optimistic').balance_90d == _money('51075.70', CHF)
    assert _summary(result, 'pessimistic').balance_90d == _money('43871.95', CHF)


@pytest.mark.req('REQ-010')
def test_summarize_carries_the_delay_used(tmp_path):
    service = _service(tmp_path)
    result = service.generate_forecast(AS_OF, 10)
    base = next(scenario for scenario in result.scenarios if scenario.name.lower() == 'base')

    summary = service.summarize(base, AS_OF, 10)

    assert summary.scenario_name.lower() == 'base'
    assert summary.collections_delay_days == 10
    assert summary.balance_30d == _money('27370.60', CHF)
    assert summary.balance_90d == _money('48194.20', CHF)
