"""Streamlit page that draws the 90-day three-scenario forecast chart, the 30/60/90-day summary and the collections-delay assumption (REQ-008, REQ-010, REQ-016, REQ-017)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import streamlit as st

from src.forecast_result import ForecastResult
from src.forecast_scenario import ForecastScenario
from src.forecast_service import ForecastService
from src.forecast_summary import ForecastSummary
from src.validation_error import ValidationError

SCENARIO_ORDER: list[str] = ["base", "optimistic", "pessimistic"]
SCENARIO_LABELS: dict[str, str] = {
    "base": "Base",
    "optimistic": "Optimistic",
    "pessimistic": "Pessimistic",
}

DELAY_INPUT_LABEL: str = "Collections delay (whole days, 0 to 60)"
DELAY_INPUT_ERROR: str = (
    "Please enter the collections delay as a whole number of days from 0 to 60."
)

_STORED_DELAY_KEY: str = "forecast_page_delay"
_FORM_VERSION_KEY: str = "forecast_page_delay_form_version"
_MESSAGE_KEY: str = "forecast_page_message"

#: Fixed colour per scenario (colour-vision-safe), the same on cards, chart and table.
_SCENARIO_COLORS: dict[str, str] = {
    "base": "#0072B2",
    "optimistic": "#009E73",
    "pessimistic": "#D55E00",
}
_OTHER_COLOR: str = "#64748B"
#: One-click collections-delay presets; each one goes through the same validation as the typed value.
_DELAY_PRESETS: list[int] = [0, 15, 30, 45, 60]


class ForecastPage:
    """Page that draws the three-scenario 90-day forecast chart, the 30/60/90-day summary table and the collections-delay input (REQ-008, REQ-010, REQ-016, REQ-017)."""

    forecast_service: ForecastService

    def __init__(self, forecast_service: ForecastService) -> None:
        """Create the forecast page with the service that generates the forecast (REQ-008, REQ-010, REQ-016, REQ-017). Returns None."""
        self.forecast_service = forecast_service

    def render(self, result: ForecastResult) -> None:
        """Draw the collections-delay input, the three-scenario chart, the 30/60/90-day summary table and the delay used with the summary (REQ-008, REQ-010, REQ-016, REQ-017). Returns None.

        The page draws the forecast result it is given, unless the treasurer has
        already applied a collections delay on this page; in that case the forecast is
        regenerated with the applied delay so chart and summary always agree with the
        delay shown with them. Every amount is already in CHF, so the page only formats
        and never converts.
        """
        st.markdown(
            '<div class="ct-title">90-Day Cash Forecast</div>'
            '<div class="ct-sub">Projected daily cash balance in CHF for the 90 days after '
            f"{result.as_of_date.isoformat()}, for the base, optimistic and pessimistic AR collection "
            "scenarios.</div>",
            unsafe_allow_html=True,
        )
        self._show_kept_message()

        effective = self._effective_result(result)

        if not effective.scenarios and not effective.summaries:
            self._render_empty(
                "No forecast data yet",
                "No forecast data yet. Add bank accounts and scheduled flows, "
                "or import AR items, then set the collections delay.",
            )
            self._render_delay_form(effective)
            return

        if self._all_balances_zero(effective):
            self._render_empty(
                "Nothing to project yet",
                "The projected balances are all zero. Add bank accounts and "
                "scheduled flows, or import AR items, to see the 90-day forecast.",
            )
            self._render_delay_form(effective)
            return

        summaries = self._ordered_summaries(effective.summaries)
        scenarios = self._ordered_scenarios(effective.scenarios)

        self._render_delay_form(effective)
        self._render_key_figures(summaries)
        self._render_liquidity_watch(scenarios)
        self._render_chart(scenarios)
        self._render_summary_table(effective, summaries)

    def _effective_result(self, result: ForecastResult) -> ForecastResult:
        """Returns the forecast regenerated from the collections delay kept in session state when it differs from the given result, otherwise the given result (REQ-017).

        When the stored delay can no longer produce a forecast, for example because a
        currency has no FX rate on the as_of_date, the stored delay is dropped, the
        clear reason is shown and the result the caller passed in is returned, so the
        page keeps drawing the forecast that is currently valid.
        """
        stored = st.session_state.get(_STORED_DELAY_KEY)
        if isinstance(stored, bool) or not isinstance(stored, int):
            return result
        if stored == result.collections_delay_days:
            return result
        try:
            return self.forecast_service.generate_forecast(result.as_of_date, stored)
        except ValidationError as error:
            st.session_state.pop(_STORED_DELAY_KEY, None)
            st.error(error.message)
            return result

    def _render_key_figures(self, summaries: list[ForecastSummary]) -> None:
        """Draw the 90-day balance of each scenario as a key figure with its change since day 30 (REQ-010, REQ-016). Returns None."""
        if not summaries:
            return

        columns = st.columns(len(summaries))
        for index, summary in enumerate(summaries):
            change = summary.balance_90d.amount - summary.balance_30d.amount
            color = self._color(summary.scenario_name)
            arrow, tone = ("▲", "#047857") if change >= 0 else ("▼", "#B91C1C")
            with columns[index]:
                st.markdown(
                    f'<div class="ct-kpi" style="border-top:4px solid {color}">'
                    f'<div class="ct-kpi-label"><span class="ct-dot" style="background:{color}"></span>&nbsp; '
                    f"{self._label(summary.scenario_name)} balance at 90 days</div>"
                    f'<div class="ct-kpi-value">{summary.balance_90d.amount:,.2f}<span class="ct-kpi-unit">CHF</span></div>'
                    f'<div class="ct-kpi-foot"><span style="color:{tone};font-weight:700">{arrow} {abs(change):,.2f} CHF</span>'
                    " vs 30 days</div>"
                    f'<div class="ct-kpi-foot">30 days {summary.balance_30d.amount:,.2f} · '
                    f"60 days {summary.balance_60d.amount:,.2f}</div></div>",
                    unsafe_allow_html=True,
                )

    def _render_chart(self, scenarios: list[ForecastScenario]) -> None:
        """Draw the daily CHF balance of the forecast scenarios as one line chart over the horizon, with the dates in ascending order (REQ-008, REQ-016). Returns None.

        The chart data is a plain dict of lists: an 'index' key holding the ascending
        forecast dates plus one key per scenario holding its daily CHF balances, drawn
        unchanged with st.line_chart for that index and those scenario labels.
        """
        st.markdown(
            '<div class="ct-section">Daily Cash Balance by Scenario</div>'
            '<div class="ct-section-sub">Projected closing balance per day in CHF; hover the lines for exact '
            "values.</div>",
            unsafe_allow_html=True,
        )
        if not scenarios:
            st.info("There is no scenario series to chart yet.")
            return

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

        series_by_name: dict[str, dict[date, Decimal]] = {
            scenario.name: {
                point.point_date: point.balance_chf.amount for point in scenario.points
            }
            for scenario in scenarios
        }

        chart_data: dict[str, list[Any]] = {"index": list(days)}
        y_labels: list[str] = []
        colors: list[str] = []
        for scenario in scenarios:
            label = self._label(scenario.name)
            if label in chart_data:
                continue
            balances = series_by_name[scenario.name]
            values: list[float | None] = []
            for day in days:
                amount = balances.get(day)
                values.append(None if amount is None else float(amount))
            chart_data[label] = values
            y_labels.append(label)
            colors.append(self._color(scenario.name))

        if not y_labels:
            st.info("There is no scenario series to chart yet.")
            return

        st.line_chart(
            chart_data,
            x="index",
            y=y_labels,
            x_label="Date",
            y_label="Balance (CHF)",
            color=colors,
            height=380,
        )

    def _render_summary_table(
        self,
        result: ForecastResult,
        summaries: list[ForecastSummary],
    ) -> None:
        """Draw the 30/60/90-day balances of every scenario as a table with the horizon dates and the collections delay used (REQ-010, REQ-016, REQ-017). Returns None."""
        st.markdown(
            '<div class="ct-section">30/60/90-Day Summary</div>'
            '<div class="ct-section-sub">Projected balance of every scenario at each horizon, '
            f'<span class="ct-badge ct-badge-navy">collections delay {result.collections_delay_days} days</span></div>',
            unsafe_allow_html=True,
        )

        if not summaries:
            st.info(
                "No summary available yet. Add bank accounts and scheduled flows, "
                "or import AR items, to generate the 90-day forecast."
            )
            return

        first_summary = summaries[0]
        st.markdown(
            '<div class="ct-cols">'
            f'<span class="ct-chip">As of {result.as_of_date.isoformat()}</span>'
            f'<span class="ct-chip">30 days = {first_summary.day_30.isoformat()}</span>'
            f'<span class="ct-chip">60 days = {first_summary.day_60.isoformat()}</span>'
            f'<span class="ct-chip">90 days = {first_summary.day_90.isoformat()}</span></div>',
            unsafe_allow_html=True,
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

    def _render_delay_form(self, result: ForecastResult) -> None:
        """Draw the collections-delay input in whole days from 0 to 60 and apply the accepted delay to the forecast (REQ-017). Returns None.

        A value that is not a whole number of days from 0 to 60 is rejected with a
        message naming the allowed range, is neither rounded nor stored, and the delay
        that is already in effect stays in effect; the input returns to that value.
        """
        version = self._form_version()
        applied = result.collections_delay_days

        with st.container(key="ct_panel_delay"):
            st.markdown(
                '<div class="ct-section">Collections Delay Assumption '
                f'<span class="ct-badge ct-badge-info">applied: {applied} days</span></div>'
                '<div class="ct-section-sub">Shifts every AR receipt later by the chosen number of whole days. '
                "Scheduled flows keep their dates.</div>",
                unsafe_allow_html=True,
            )
            typed, presets = st.columns([4, 6], gap="medium")
            with typed:
                with st.form("forecast_collections_delay_form"):
                    field, button = st.columns([3, 1.3], vertical_alignment="bottom")
                    delay_text = field.text_input(
                        DELAY_INPUT_LABEL,
                        value=str(applied),
                        help=(
                            "Enter a whole number of days from 0 to 60. The default 0 "
                            "keeps the current forecast."
                        ),
                        key=f"forecast_delay_input_{version}",
                    )
                    submitted = button.form_submit_button(
                        "Apply delay", type="primary", width="stretch"
                    )
            with presets:
                st.markdown(
                    '<div class="ct-kpi-label" style="margin:2px 0 10px 0">Quick scenarios</div>',
                    unsafe_allow_html=True,
                )
                chosen: int | None = None
                for column, days in zip(st.columns(len(_DELAY_PRESETS)), _DELAY_PRESETS):
                    label = "On time" if days == 0 else f"+{days} days"
                    if column.button(
                        label,
                        key=f"forecast_delay_preset_{days}",
                        type="primary" if days == applied else "secondary",
                        width="stretch",
                        help=f"Apply a collections delay of {days} days.",
                    ):
                        chosen = days

        if chosen is not None:
            self._apply_delay(result, chosen, version)
            return

        if not submitted:
            return

        delay = self._parse_delay_text(delay_text)
        if delay is None:
            self._reject_delay(DELAY_INPUT_ERROR)
            return

        self._apply_delay(result, delay, version)

    def _apply_delay(self, result: ForecastResult, delay: int, version: int) -> None:
        """Regenerate the forecast with an accepted delay, keep it and redraw, or reject it with the reason (REQ-017). Returns None."""
        try:
            forecast_result = self.forecast_service.generate_forecast(
                result.as_of_date, delay
            )
        except ValidationError as error:
            self._reject_delay(error.message)
            return

        st.session_state[_STORED_DELAY_KEY] = forecast_result.collections_delay_days
        st.session_state[_FORM_VERSION_KEY] = version + 1
        st.session_state[_MESSAGE_KEY] = (
            "success",
            "Forecast updated with collections delay "
            f"{forecast_result.collections_delay_days} days.",
        )
        st.rerun()

    def _reject_delay(self, message: str) -> None:
        """Keep the rejection message and reset the delay input to the last valid value (REQ-017). Returns None."""
        st.session_state[_FORM_VERSION_KEY] = self._form_version() + 1
        st.session_state[_MESSAGE_KEY] = ("error", message)
        st.rerun()

    def _form_version(self) -> int:
        """Returns the form version used to reset the delay input after an apply or a rejection (REQ-017)."""
        version = st.session_state.get(_FORM_VERSION_KEY, 0)
        if isinstance(version, bool) or not isinstance(version, int):
            return 0
        return version

    def _parse_delay_text(self, text: str) -> int | None:
        """Returns the whole number of days typed by the treasurer, or None when the text is not a whole number (REQ-017)."""
        cleaned = text.strip()
        if cleaned == "":
            return None
        digits = cleaned[1:] if cleaned[0] in "+-" else cleaned
        if not digits.isdigit():
            return None
        try:
            return int(cleaned)
        except ValueError:
            return None

    def _ordered_scenarios(
        self, scenarios: list[ForecastScenario]
    ) -> list[ForecastScenario]:
        """Returns the scenario series, base first, then optimistic and pessimistic, followed by any other scenario (REQ-008, REQ-016)."""
        by_name: dict[str, ForecastScenario] = {
            scenario.name: scenario for scenario in scenarios
        }
        ordered: list[ForecastScenario] = []
        seen: set[str] = set()
        for name in SCENARIO_ORDER:
            scenario = by_name.get(name)
            if scenario is not None:
                ordered.append(scenario)
                seen.add(name)
        for scenario in scenarios:
            if scenario.name not in seen:
                ordered.append(scenario)
                seen.add(scenario.name)
        return ordered

    def _ordered_summaries(
        self, summaries: list[ForecastSummary]
    ) -> list[ForecastSummary]:
        """Returns the summaries, base first, then optimistic and pessimistic, followed by any other scenario (REQ-010, REQ-016)."""
        by_name: dict[str, ForecastSummary] = {
            summary.scenario_name: summary for summary in summaries
        }
        ordered: list[ForecastSummary] = []
        seen: set[str] = set()
        for name in SCENARIO_ORDER:
            summary = by_name.get(name)
            if summary is not None:
                ordered.append(summary)
                seen.add(name)
        for summary in summaries:
            if summary.scenario_name not in seen:
                ordered.append(summary)
                seen.add(summary.scenario_name)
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

    def _lowest_balance(self, scenarios: list[ForecastScenario]) -> Decimal | None:
        """Returns the lowest projected CHF balance across all points of all scenarios, or None when there is no point (REQ-008)."""
        lowest: Decimal | None = None
        for scenario in scenarios:
            for point in scenario.points:
                amount = point.balance_chf.amount
                if lowest is None or amount < lowest:
                    lowest = amount
        return lowest

    def _render_liquidity_watch(self, scenarios: list[ForecastScenario]) -> None:
        """Draw the lowest projected balance of every scenario and flag a projected funding gap (REQ-008). Returns None."""
        lows: list[tuple[ForecastScenario, Decimal, date]] = []
        for scenario in scenarios:
            if not scenario.points:
                continue
            point = min(scenario.points, key=lambda p: (p.balance_chf.amount, p.point_date))
            lows.append((scenario, point.balance_chf.amount, point.point_date))
        if not lows:
            return
        lowest = self._lowest_balance(scenarios)
        if lowest is not None and lowest < Decimal("0"):
            gaps = [
                f"<b>{self._label(scenario.name)}</b> falls to {amount:,.2f} CHF on {day.isoformat()}"
                for scenario, amount, day in lows
                if amount < 0
            ]
            st.markdown(
                '<div class="ct-alert ct-alert-crit"><div class="ct-alert-icon">!</div><div>'
                '<div class="ct-alert-title">Projected funding gap</div>'
                f'<div class="ct-alert-body">The lowest projected balance is {lowest:,.2f} CHF; '
                f"a negative balance marks a projected funding gap. {'; '.join(gaps)}.</div></div></div>",
                unsafe_allow_html=True,
            )
        items = []
        for scenario, amount, day in lows:
            badge = (
                '<span class="ct-badge ct-badge-crit">Funding gap</span>'
                if amount < 0
                else '<span class="ct-badge ct-badge-good">Stays positive</span>'
            )
            items.append(
                f'<div class="ct-kv"><span><span class="ct-dot" style="background:{self._color(scenario.name)}">'
                f"</span>&nbsp; {self._label(scenario.name)} · lowest on {day.isoformat()}</span>"
                f"<span><b>{amount:,.2f} CHF</b>&nbsp; {badge}</span></div>"
            )
        with st.container(key="ct_panel_liquidity"):
            st.markdown(
                '<div class="ct-section">Liquidity watch</div>'
                '<div class="ct-section-sub">Lowest projected balance of each scenario over the 90 days.</div>'
                + "".join(items),
                unsafe_allow_html=True,
            )

    def _render_empty(self, title: str, text: str) -> None:
        """Draw a friendly empty state that says what to add first (REQ-016). Returns None."""
        st.markdown(
            '<div class="ct-empty"><div class="ct-empty-icon">↗</div>'
            f'<div class="ct-empty-title">{title}</div>{text}</div>',
            unsafe_allow_html=True,
        )
        st.write("")

    def _color(self, scenario_name: str) -> str:
        """Returns the fixed colour of a scenario (REQ-016)."""
        return _SCENARIO_COLORS.get(scenario_name, _OTHER_COLOR)

    def _label(self, scenario_name: str) -> str:
        """Returns the readable chart and table label of a scenario name (REQ-016)."""
        known = SCENARIO_LABELS.get(scenario_name)
        if known is not None:
            return known
        return scenario_name.capitalize()

    def _show_kept_message(self) -> None:
        """Show the success or error message kept in session state after the last action, then clear it (REQ-016). Returns None."""
        message = st.session_state.pop(_MESSAGE_KEY, None)
        if message is None:
            return
        kind, text = message
        if kind == "success":
            st.success(text)
        elif kind == "error":
            st.error(text)
        else:
            st.info(text)
