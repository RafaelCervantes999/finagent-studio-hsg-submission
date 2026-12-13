"""Streamlit page that draws the 90-day three-scenario forecast chart and the 30/60/90-day summary table (REQ-008, REQ-010, REQ-016)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import streamlit as st

from src.forecast_result import ForecastResult
from src.forecast_scenario import ForecastScenario
from src.forecast_service import ForecastService
from src.forecast_summary import ForecastSummary

SCENARIO_ORDER: list[str] = ["base", "optimistic", "pessimistic"]
SCENARIO_LABELS: dict[str, str] = {
    "base": "Base",
    "optimistic": "Optimistic",
    "pessimistic": "Pessimistic",
}


class ForecastPage:
    """Page that draws the three-scenario 90-day forecast chart and the 30/60/90-day summary table (REQ-008, REQ-010, REQ-016)."""

    forecast_service: ForecastService

    def __init__(self, forecast_service: ForecastService) -> None:
        """Create the forecast page with the service that generates the forecast (REQ-008, REQ-010, REQ-016). Returns None."""
        self.forecast_service = forecast_service

    def render(self, result: ForecastResult) -> None:
        """Draw the three-scenario chart and the 30/60/90-day summary table for the given forecast result (REQ-008, REQ-010, REQ-016). Returns None."""
        st.header("90-Day Cash Forecast")
        st.caption(
            f"Projected daily cash balance in CHF from {result.as_of_date.isoformat()}, "
            "for the base, optimistic and pessimistic AR collection scenarios."
        )
        self._show_kept_message()

        summaries_by_name: dict[str, Any] = {
            summary.scenario_name: summary for summary in result.summaries
        }
        scenarios_by_name: dict[str, Any] = {
            scenario.name: scenario for scenario in result.scenarios
        }

        if not summaries_by_name and not scenarios_by_name:
            st.info(
                "No forecast data available yet. Add bank accounts and scheduled flows, "
                "or import AR items, to generate the 90-day forecast."
            )
            return

        if self._all_balances_zero(result):
            st.info(
                "No cash position or scheduled flows yet. Add bank accounts and scheduled flows, "
                "or import AR items, to see the 90-day forecast."
            )
            return

        self._render_key_figures(summaries_by_name)
        self._render_chart(scenarios_by_name)
        self._render_summary_table(result, summaries_by_name)

    def _render_key_figures(self, summaries_by_name: dict[str, Any]) -> None:
        """Draw the 90-day balance of each scenario as a key figure with its change since day 30 (REQ-010, REQ-016). Returns None."""
        summaries = self._ordered_summaries(summaries_by_name)
        if not summaries:
            return

        columns = st.columns(len(summaries))
        for index, summary in enumerate(summaries):
            change = summary.balance_90d.amount - summary.balance_30d.amount
            with columns[index]:
                st.metric(
                    label=f"{self._label(summary.scenario_name)} balance at 90 days (CHF)",
                    value=summary.balance_90d.amount,
                    delta=f"{change:,.2f} CHF vs 30 days",
                    delta_color="off",
                    delta_arrow="off",
                    border=True,
                    format="%,.2f",
                )

    def _render_chart(self, scenarios_by_name: dict[str, Any]) -> None:
        """Draw the daily CHF balance of the forecast scenarios as one line chart over the horizon, with the rows in ascending date order (REQ-008, REQ-016). Returns None."""
        scenarios = self._ordered_scenarios(scenarios_by_name)
        if not scenarios:
            st.info("There is no scenario series to chart yet.")
            return

        y_columns: list[str] = [self._label(scenario.name) for scenario in scenarios]
        series: dict[str, dict[date, Decimal]] = {
            scenario.name: {
                point.point_date: point.balance_chf.amount for point in scenario.points
            }
            for scenario in scenarios
        }

        days: list[date] = sorted(
            {
                point.point_date
                for scenario in scenarios
                for point in scenario.points
            }
        )
        if not days:
            st.info("There is no scenario series to chart yet.")
            return

        chart_rows: list[dict[str, Any]] = []
        for day in days:
            row: dict[str, Any] = {"Date": day}
            for scenario in scenarios:
                amount = series[scenario.name].get(day)
                row[self._label(scenario.name)] = None if amount is None else float(amount)
            chart_rows.append(row)

        st.line_chart(
            chart_rows,
            x="Date",
            y=y_columns,
            x_label="Date",
            y_label="Balance (CHF)",
        )

    def _render_summary_table(
        self,
        result: ForecastResult,
        summaries_by_name: dict[str, Any],
    ) -> None:
        """Draw the 30/60/90-day balances of every scenario as a table with the horizon dates (REQ-010, REQ-016). Returns None."""
        st.subheader("30/60/90-Day Summary")
        summaries = self._ordered_summaries(summaries_by_name)
        if not summaries:
            st.info(
                "No summary available yet. Add bank accounts and scheduled flows, "
                "or import AR items, to generate the 90-day forecast."
            )
            return

        first_summary = summaries[0]
        st.caption(
            f"As of {result.as_of_date.isoformat()}: "
            f"30 days = {first_summary.day_30.isoformat()}, "
            f"60 days = {first_summary.day_60.isoformat()}, "
            f"90 days = {first_summary.day_90.isoformat()}"
        )

        table_rows: list[dict[str, Any]] = []
        for summary in summaries:
            table_rows.append(
                {
                    "Scenario": self._label(summary.scenario_name),
                    "30 days (CHF)": summary.balance_30d.amount,
                    "60 days (CHF)": summary.balance_60d.amount,
                    "90 days (CHF)": summary.balance_90d.amount,
                }
            )

        st.dataframe(
            table_rows,
            hide_index=True,
            width="stretch",
            column_config={
                "30 days (CHF)": st.column_config.NumberColumn(format="%,.2f"),
                "60 days (CHF)": st.column_config.NumberColumn(format="%,.2f"),
                "90 days (CHF)": st.column_config.NumberColumn(format="%,.2f"),
            },
        )

    def _ordered_scenarios(
        self, scenarios_by_name: dict[str, Any]
    ) -> list[ForecastScenario]:
        """Returns the scenario series, base first, then optimistic and pessimistic, followed by any other scenario (REQ-008, REQ-016)."""
        ordered: list[ForecastScenario] = []
        used: set[str] = set()
        for name in SCENARIO_ORDER:
            scenario = scenarios_by_name.get(name)
            if isinstance(scenario, ForecastScenario):
                ordered.append(scenario)
                used.add(name)
        for name, scenario in scenarios_by_name.items():
            if name in used or not isinstance(scenario, ForecastScenario):
                continue
            ordered.append(scenario)
        return ordered

    def _ordered_summaries(
        self, summaries_by_name: dict[str, Any]
    ) -> list[ForecastSummary]:
        """Returns the summaries, base first, then optimistic and pessimistic, followed by any other scenario (REQ-010, REQ-016)."""
        ordered: list[ForecastSummary] = []
        used: set[str] = set()
        for name in SCENARIO_ORDER:
            summary = summaries_by_name.get(name)
            if isinstance(summary, ForecastSummary):
                ordered.append(summary)
                used.add(name)
        for name, summary in summaries_by_name.items():
            if name in used or not isinstance(summary, ForecastSummary):
                continue
            ordered.append(summary)
        return ordered

    def _all_balances_zero(self, result: ForecastResult) -> bool:
        """Returns True when the forecast has at least one point and every projected balance is exactly zero (REQ-008, REQ-016)."""
        has_point = False
        for scenario in result.scenarios:
            for point in scenario.points:
                has_point = True
                if point.balance_chf.amount != Decimal("0"):
                    return False
        return has_point

    def _label(self, scenario_name: str) -> str:
        """Returns the readable chart and table label of a scenario name (REQ-016)."""
        known = SCENARIO_LABELS.get(scenario_name)
        if known is not None:
            return known
        return scenario_name.capitalize()

    def _show_kept_message(self) -> None:
        """Show the success or error message kept in session state after the last action, then clear it (REQ-016). Returns None."""
        message = st.session_state.pop("forecast_page_message", None)
        if message is None:
            return
        kind, text = message
        if kind == "success":
            st.success(text)
        elif kind == "error":
            st.error(text)
        else:
            st.info(text)
