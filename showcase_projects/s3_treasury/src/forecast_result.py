"""Forecast result bundling the collections delay, the three scenario series and their 30/60/90-day summaries (REQ-008, REQ-010, REQ-016, REQ-017)."""

from __future__ import annotations

from datetime import date

from src.forecast_scenario import ForecastScenario
from src.forecast_summary import ForecastSummary


class ForecastResult:
    """The single object the forecast page draws: the collections delay used, three scenario series and their summaries (REQ-008, REQ-010, REQ-016, REQ-017)."""

    as_of_date: date
    collections_delay_days: int
    scenarios: list[ForecastScenario]
    summaries: list[ForecastSummary]

    def __init__(
        self,
        as_of_date: date,
        collections_delay_days: int,
        scenarios: list[ForecastScenario],
        summaries: list[ForecastSummary],
    ) -> None:
        """Create the forecast result for as_of_date from the collections delay used, its scenario series and their summaries (REQ-008, REQ-010, REQ-016, REQ-017).

        The collections delay is the assumption the treasurer entered on the Forecast
        page: every AR item's expected receipt date was shifted later by that many
        whole days before the scenario collection percentages were applied, and items
        shifted past the 90-day horizon were dropped. Scheduled flows were never
        delayed. The delay is carried here so the page can show it with the
        30/60/90-day summary.

        Every amount reaching this class has already been converted to CHF by the FX
        service, so the scenario points and the summary balances are always CHF
        amounts; this class only bundles them for the forecast page and performs no
        conversion of its own.
        """
        self.as_of_date = as_of_date
        self.collections_delay_days = collections_delay_days
        self.scenarios = scenarios
        self.summaries = summaries

    def __eq__(self, other: object) -> bool:
        """Return whether both results share the as_of_date, the collections delay, the same scenario series and the same summaries (REQ-008, REQ-010, REQ-016, REQ-017)."""
        if not isinstance(other, ForecastResult):
            return NotImplemented
        return (
            self.as_of_date == other.as_of_date
            and self.collections_delay_days == other.collections_delay_days
            and self.scenarios == other.scenarios
            and self.summaries == other.summaries
        )

    def __repr__(self) -> str:
        """Return a readable representation of the forecast result including the collections delay used (REQ-008, REQ-010, REQ-016, REQ-017)."""
        return (
            f"ForecastResult(as_of_date={self.as_of_date!r}, "
            f"collections_delay_days={self.collections_delay_days!r}, "
            f"scenarios={self.scenarios!r}, summaries={self.summaries!r})"
        )
