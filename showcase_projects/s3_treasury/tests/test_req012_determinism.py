'''Tests for REQ-012: deterministic rule-based forecast.'''
from datetime import date
from decimal import Decimal
from pathlib import Path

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


def _money(text: str, currency: str) -> Money:
    return Money(Decimal(text), currency)


def _service(tmp_path) -> ForecastService:
    database = Database(str(tmp_path / 'forecast.db'))
    database.initialize_schema()
    account_repository = AccountRepository(database)
    ar_repository = ArItemRepository(database)
    flow_repository = ScheduledFlowRepository(database)
    account_repository.save(BankAccount('acc-chf', 'Operating CHF', 'Bank A', 'CHF', _money('9974.90', 'CHF'), AS_OF))
    account_repository.save(BankAccount('acc-usd', 'Operating USD', 'Bank A', 'USD', _money('10000.00', 'USD'), AS_OF))
    account_repository.save(BankAccount('acc-eur', 'Operating EUR', 'Bank B', 'EUR', _money('6000.00', 'EUR'), AS_OF))
    ar_repository.save_many([
        ArItem('ar-usd', 'Customer USD', 'INV-1', 'USD', _money('10000.00', 'USD'), date(2026, 3, 20)),
        ArItem('ar-chf', 'Customer CHF', 'INV-2', 'CHF', _money('20000.00', 'CHF'), date(2026, 4, 10)),
    ])
    flow_repository.save(ScheduledFlow('flow-out', 'Supplier payment', 'acc-chf', 'CHF', _money('5000.00', 'CHF'), date(2026, 3, 25), 'outflow'))
    flow_repository.save(ScheduledFlow('flow-in', 'Customer prepayment', 'acc-eur', 'EUR', _money('3000.00', 'EUR'), date(2026, 5, 1), 'inflow'))
    provider = MockFxRateProvider([
        FxRate('USD/CHF', Decimal('0.8815'), AS_OF, 'mock'),
        FxRate('EUR/CHF', Decimal('0.9412'), AS_OF, 'mock'),
        FxRate('CHF/CHF', Decimal('1'), AS_OF, 'mock'),
    ])
    return ForecastService(account_repository, ar_repository, flow_repository, FxService(provider))


@pytest.mark.req('REQ-012')
def test_two_runs_produce_identical_series_and_summaries(tmp_path):
    service = _service(tmp_path)

    first = service.generate_forecast(AS_OF, 10)
    second = service.generate_forecast(AS_OF, 10)

    assert first.as_of_date == second.as_of_date
    assert first.collections_delay_days == second.collections_delay_days
    assert [scenario.name for scenario in first.scenarios] == [scenario.name for scenario in second.scenarios]
    for first_scenario, second_scenario in zip(first.scenarios, second.scenarios):
        assert [(point.point_date, point.balance_chf) for point in first_scenario.points] == [(point.point_date, point.balance_chf) for point in second_scenario.points]

    assert len(first.summaries) == len(second.summaries)
    for first_summary, second_summary in zip(first.summaries, second.summaries):
        assert first_summary.scenario_name == second_summary.scenario_name
        assert first_summary.collections_delay_days == second_summary.collections_delay_days
        assert first_summary.day_30 == second_summary.day_30
        assert first_summary.day_60 == second_summary.day_60
        assert first_summary.day_90 == second_summary.day_90
        assert first_summary.balance_30d == second_summary.balance_30d
        assert first_summary.balance_60d == second_summary.balance_60d
        assert first_summary.balance_90d == second_summary.balance_90d


@pytest.mark.req('REQ-012')
def test_forecast_component_has_no_model_or_random_dependency():
    root = Path(__file__).resolve().parents[1]
    modules = [
        'src/forecast_service.py',
        'src/forecast_scenario.py',
        'src/forecast_point.py',
        'src/forecast_summary.py',
        'src/forecast_result.py',
    ]
    forbidden = [
        'import random',
        'from random',
        'numpy.random',
        'sklearn',
        'torch',
        'tensorflow',
        'openai',
        'anthropic',
        'xgboost',
        'lightgbm',
        'statsmodels',
    ]

    for module in modules:
        source = (root / module).read_text(encoding='utf-8').lower()
        for token in forbidden:
            assert token not in source, module + ' must not depend on ' + token
