'''Corrected approved test for REQ-016: dashboard forecast section composition.'''
from datetime import date, timedelta
from decimal import Decimal
from typing import cast

import pytest

from src.forecast_page import ForecastPage
from src.forecast_point import ForecastPoint
from src.forecast_result import ForecastResult
from src.forecast_scenario import ForecastScenario
from src.forecast_service import ForecastService
from src.forecast_summary import ForecastSummary
from src.money import Money

AS_OF = date(2026, 3, 15)
CHF = 'CHF'


def _money(text: str) -> Money:
    return Money(Decimal(text), CHF)


def _points() -> list[ForecastPoint]:
    return [ForecastPoint(date(2026, 3, 16) + timedelta(days=offset), _money('100.00')) for offset in range(90)]


def _make_forecast_result() -> ForecastResult:
    scenarios = [
        ForecastScenario('base', _points()),
        ForecastScenario('optimistic', _points()),
        ForecastScenario('pessimistic', _points()),
    ]
    summaries = [
        ForecastSummary('base', 0, date(2026, 4, 14), date(2026, 5, 14), date(2026, 6, 13), _money('45370.60'), _money('48194.20'), _money('48194.20')),
        ForecastSummary('optimistic', 0, date(2026, 4, 14), date(2026, 5, 14), date(2026, 6, 13), _money('45370.60'), _money('48194.20'), _money('51075.70')),
        ForecastSummary('pessimistic', 0, date(2026, 4, 14), date(2026, 5, 14), date(2026, 6, 13), _money('45370.60'), _money('48194.20'), _money('43871.95')),
    ]
    return ForecastResult(AS_OF, 0, scenarios, summaries)


@pytest.mark.req('REQ-016')
def test_forecast_page_draws_three_scenarios_and_summary_values(monkeypatch):
    result = _make_forecast_result()
    page = ForecastPage(cast(ForecastService, object()))
    captured = {}

    monkeypatch.setattr(page, '_effective_result', lambda forecast_result: forecast_result)
    monkeypatch.setattr(page, '_render_delay_form', lambda forecast_result: captured.setdefault('delay_form', forecast_result))
    monkeypatch.setattr(page, '_render_key_figures', lambda summaries: captured.setdefault('key_figures', summaries))
    monkeypatch.setattr(page, '_render_chart', lambda scenarios: captured.setdefault('chart', scenarios))
    monkeypatch.setattr(page, '_render_summary_table', lambda forecast_result, summaries: captured.setdefault('summary_table', (forecast_result, summaries)))
    monkeypatch.setattr(page, '_show_kept_message', lambda: None)

    page.render(result)

    assert [scenario.name for scenario in captured['chart']] == ['base', 'optimistic', 'pessimistic']
    summaries = captured['summary_table'][1]
    assert [summary.scenario_name for summary in summaries] == ['base', 'optimistic', 'pessimistic']
    assert summaries[0].balance_30d == _money('45370.60')
    assert summaries[0].balance_60d == _money('48194.20')
    assert summaries[0].balance_90d == _money('48194.20')
    assert summaries[1].balance_90d == _money('51075.70')
    assert summaries[2].balance_90d == _money('43871.95')
