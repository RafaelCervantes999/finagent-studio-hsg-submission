'''Tests for REQ-009: three AR collection scenarios with the collections delay.'''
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


@pytest.mark.req('REQ-009')
def test_three_scenarios_collect_90_100_75_percent_on_shifted_date(tmp_path):
    result = _service(tmp_path).generate_forecast(AS_OF, 10)

    expected = {
        'base': '7933.50',
        'optimistic': '8815.00',
        'pessimistic': '6611.25',
    }
    for name, amount in expected.items():
        scenario = _scenario(result, name)
        assert scenario.balance_on(15).subtract(scenario.balance_on(14)) == _money(amount, CHF)
        assert scenario.balance_on(14).subtract(scenario.balance_on(13)) == _money('0.00', CHF)


@pytest.mark.req('REQ-009')
def test_scheduled_flows_unchanged_in_all_scenarios(tmp_path):
    result = _service(tmp_path).generate_forecast(AS_OF, 10)

    for name in ('base', 'optimistic', 'pessimistic'):
        scenario = _scenario(result, name)
        assert scenario.balance_on(10).subtract(scenario.balance_on(9)) == _money('-5000.00', CHF)
        assert scenario.balance_on(47).subtract(scenario.balance_on(46)) == _money('2823.60', CHF)


@pytest.mark.req('REQ-009')
def test_past_horizon_item_collected_in_no_scenario(tmp_path):
    late_item = ArItem('ar-late', 'Late customer', 'INV-9', 'CHF', _money('1000.00', 'CHF'), date(2026, 5, 20))
    service = _service(tmp_path, ar_items=[late_item], flows=[])

    result = service.generate_forecast(AS_OF, 60)

    for name in ('base', 'optimistic', 'pessimistic'):
        scenario = _scenario(result, name)
        assert scenario.balance_on(90) == _money('24437.10', CHF)
