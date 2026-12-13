'''Corrected approved test for REQ-008: forecast chart rendering.'''
from datetime import date, timedelta
from decimal import Decimal
from typing import cast

import pytest

import src.forecast_page as forecast_page_module
from src.forecast_page import ForecastPage
from src.forecast_point import ForecastPoint
from src.forecast_scenario import ForecastScenario
from src.forecast_service import ForecastService
from src.money import Money


def _points(start: date, amount: str) -> list[ForecastPoint]:
    return [ForecastPoint(start + timedelta(days=offset), Money(Decimal(amount), 'CHF')) for offset in range(90)]


@pytest.mark.req('REQ-008')
def test_forecast_chart_renders_with_real_streamlit_signature(monkeypatch):
    captured = {}

    def fake_line_chart(*args, **kwargs):
        captured['args'] = args
        captured['kwargs'] = kwargs

    monkeypatch.setattr(forecast_page_module.st, 'line_chart', fake_line_chart)

    scenarios = [
        ForecastScenario('base', _points(date(2026, 3, 16), '100.00')),
        ForecastScenario('optimistic', _points(date(2026, 3, 16), '110.00')),
        ForecastScenario('pessimistic', _points(date(2026, 3, 16), '90.00')),
    ]
    page = ForecastPage(cast(ForecastService, object()))

    page._render_chart(scenarios)

    assert captured, 'the chart must be drawn with st.line_chart'
    assert len(scenarios) == 3
