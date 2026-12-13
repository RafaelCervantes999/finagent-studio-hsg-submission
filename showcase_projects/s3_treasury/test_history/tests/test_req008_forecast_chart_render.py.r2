"""Regression test for maintenance request #1: the Forecast page crash.

The Forecast page used to call ``st.line_chart(..., sort=False)``. Streamlit
1.67 has no ``sort`` argument on ``st.line_chart``, so opening the Forecast
section raised ``TypeError`` and the 30/60/90-day chart never rendered
(REQ-008, REQ-009, REQ-016).

The existing tests replaced Streamlit with a permissive ``MagicMock`` that
accepted any argument, so they could not catch this. This test draws the chart
through the real Streamlit 1.67 signature instead: it fails on the buggy code
and passes once the unsupported ``sort`` argument is gone.
"""
from __future__ import annotations

import inspect
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
import streamlit as st

from src.forecast_page import ForecastPage
from src.forecast_point import ForecastPoint
from src.forecast_scenario import ForecastScenario
from src.money import Money

SCENARIO_NAMES = ("base", "optimistic", "pessimistic")


def _make_scenario(name: str, opening: Decimal) -> ForecastScenario:
    """Build a 90-day scenario whose CHF balance rises by one unit per day."""
    start = date(2026, 3, 16)
    points = [
        ForecastPoint(
            start + timedelta(days=offset),
            Money(opening + Decimal(offset), "CHF"),
        )
        for offset in range(90)
    ]
    return ForecastScenario(name, points)


def _assert_ascending_dates(data: object) -> None:
    """Assert the chart data carries its dates in ascending order when readable."""
    index = getattr(data, "index", None)
    if index is not None:
        values = list(index)
        if values and all(isinstance(value, date) for value in values):
            assert values == sorted(values), "forecast dates are not in ascending order"
            return

    columns = getattr(data, "columns", None)
    if columns is not None:
        for column in columns:
            if str(column).lower() in ("date", "day", "point_date"):
                series = list(data[column])
                if series and all(isinstance(value, date) for value in series):
                    assert series == sorted(series), "forecast dates are not in ascending order"
                    return


@pytest.mark.req("REQ-008")
@pytest.mark.req("REQ-009")
@pytest.mark.req("REQ-016")
def test_forecast_chart_renders_with_real_streamlit_signature(monkeypatch):
    scenarios_by_name = {
        "base": _make_scenario("base", Decimal("24437.10")),
        "optimistic": _make_scenario("optimistic", Decimal("25000.00")),
        "pessimistic": _make_scenario("pessimistic", Decimal("23000.00")),
    }

    real_signature = inspect.signature(st.line_chart)
    calls: list[tuple[tuple, dict]] = []

    def validating_line_chart(*args, **kwargs):
        # Bind against the real Streamlit 1.67 signature. An unsupported
        # keyword such as ``sort`` raises TypeError exactly like the real call,
        # which is the crash this regression test guards against.
        real_signature.bind(*args, **kwargs)
        calls.append((args, kwargs))
        return None

    monkeypatch.setattr(st, "line_chart", validating_line_chart)

    page = ForecastPage(forecast_service=MagicMock())
    page._render_chart(scenarios_by_name)

    assert calls, "the forecast chart was never drawn"

    drawn = " ".join(repr(args) + " " + repr(kwargs) for args, kwargs in calls).lower()
    for name in SCENARIO_NAMES:
        assert name in drawn, f"scenario {name!r} is missing from the chart data"

    for args, kwargs in calls:
        data = args[0] if args else kwargs.get("data")
        # Read the chart dates without touching a plain list's built-in
        # ``.index`` method: a list of row dicts is checked row by row, while
        # pandas input is read through its real Index or its date column.
        dates: list[date] = []
        if isinstance(data, list):
            for row in data:
                if not isinstance(row, dict):
                    continue
                for key, value in row.items():
                    if str(key).lower() in ("date", "day", "point_date") and isinstance(value, date):
                        dates.append(value)
                        break
        else:
            index = getattr(data, "index", None)
            if index is not None and not callable(index):
                try:
                    values = list(index)
                except TypeError:
                    values = []
                if values and all(isinstance(value, date) for value in values):
                    dates = values
            if not dates:
                columns = getattr(data, "columns", None)
                if columns is not None:
                    for column in columns:
                        if str(column).lower() in ("date", "day", "point_date"):
                            series = list(data[column])
                            if series and all(isinstance(value, date) for value in series):
                                dates = series
                                break
        if dates:
            assert dates == sorted(dates), "forecast dates are not in ascending order"
