"""Regression test for maintenance request #5 (bug005).

Bug: the Forecast page crashed in the running app with
``TypeError: VegaChartsMixin.line_chart() got an unexpected keyword argument 'sort'``
because ``ForecastPage._render_chart`` called ``st.line_chart(..., sort=False)``,
which the pinned Streamlit does not accept.

This test reproduces the crash by calling the real ``ForecastPage._render_chart``
with three scenario series and validating the captured ``st.line_chart`` call
against the *real* pinned Streamlit signature via
``inspect.signature(st.line_chart).bind(...)``. It fails on the buggy code with
the TypeError about the unexpected keyword ``sort`` and passes once the call is
fixed. It also asserts that the three scenario lines are drawn with dates in
ascending order.
"""

from __future__ import annotations

import inspect
from datetime import date, timedelta
from decimal import Decimal

import pandas as pd
import pytest
import streamlit as st

from src.forecast_page import ForecastPage
from src.forecast_point import ForecastPoint
from src.forecast_scenario import ForecastScenario
from src.money import Money


def _make_scenario(name: str, start: date, days: int, base: Decimal) -> ForecastScenario:
    points = [
        ForecastPoint(
            point_date=start + timedelta(days=i),
            balance_chf=Money(base + Decimal(i), "CHF"),
        )
        for i in range(days)
    ]
    return ForecastScenario(name, points)


def _three_scenarios() -> list[ForecastScenario]:
    start = date(2026, 3, 16)
    return [
        _make_scenario("base", start, 90, Decimal("24437.10")),
        _make_scenario("optimistic", start, 90, Decimal("25000.00")),
        _make_scenario("pessimistic", start, 90, Decimal("23000.00")),
    ]


def _chart_data(args, kwargs):
    if "data" in kwargs:
        return kwargs["data"]
    if args:
        return args[0]
    return None


def _looks_like_dates(values) -> bool:
    return bool(values) and all(isinstance(value, date) for value in values)


def _series_count_and_dates(data):
    if isinstance(data, pd.DataFrame):
        if _looks_like_dates(list(data.index)):
            return data.shape[1], list(data.index)
        for column in data.columns:
            if _looks_like_dates(list(data[column])):
                return data.shape[1] - 1, list(data[column])
        return data.shape[1], list(data.index)
    if isinstance(data, dict):
        index = data.get("index")
        series = {key: value for key, value in data.items() if key != "index"}
        if index is not None:
            return len(series), list(index)
        return len(series), None
    raise AssertionError(f"unexpected chart data type: {type(data)!r}")


@pytest.mark.req("REQ-016")
@pytest.mark.req("REQ-008")
def test_forecast_chart_call_is_accepted_by_pinned_streamlit():
    scenarios = _three_scenarios()
    page = ForecastPage(forecast_service=None)

    real_line_chart = st.line_chart
    real_signature = inspect.signature(real_line_chart)
    calls: list[tuple[tuple, dict]] = []

    def recorder(*args, **kwargs):
        calls.append((args, kwargs))

    st.line_chart = recorder
    try:
        page._render_chart(scenarios)
    finally:
        st.line_chart = real_line_chart

    assert calls, "ForecastPage._render_chart did not call st.line_chart"

    args, kwargs = calls[0]

    # Reproduces the crash: on the buggy code this raises
    # TypeError: ... got an unexpected keyword argument 'sort'
    real_signature.bind(*args, **kwargs)

    # The chart must draw the three scenario lines with dates in ascending order.
    data = _chart_data(args, kwargs)
    assert data is not None, "st.line_chart was called without any data"

    series_count, dates = _series_count_and_dates(data)
    assert series_count == 3, f"expected 3 scenario lines, got {series_count}"

    assert dates is not None, "chart data does not carry the forecast dates"
    assert len(dates) == 90, f"expected 90 daily points, got {len(dates)}"
    assert dates == sorted(dates), "chart dates are not in ascending order"
