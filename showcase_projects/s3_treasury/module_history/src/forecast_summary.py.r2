"""30/60/90-day balance summary of one forecast scenario with the collections delay used (REQ-010, REQ-017)."""

from __future__ import annotations

from datetime import date

from src.money import Money


class ForecastSummary:
    """The 30/60/90-day balances and their dates for one scenario together with the collections delay used, ready for the summary table (REQ-010, REQ-017)."""

    scenario_name: str
    collections_delay_days: int
    day_30: date
    day_60: date
    day_90: date
    balance_30d: Money
    balance_60d: Money
    balance_90d: Money

    def __init__(
        self,
        scenario_name: str,
        collections_delay_days: int,
        day_30: date,
        day_60: date,
        day_90: date,
        balance_30d: Money,
        balance_60d: Money,
        balance_90d: Money,
    ) -> None:
        """Create the summary of one scenario with the collections delay applied and its 30/60/90-day dates and balances (REQ-010, REQ-017)."""
        self.scenario_name = scenario_name
        self.collections_delay_days = collections_delay_days
        self.day_30 = day_30
        self.day_60 = day_60
        self.day_90 = day_90
        self.balance_30d = balance_30d
        self.balance_60d = balance_60d
        self.balance_90d = balance_90d

    def __eq__(self, other: object) -> bool:
        """Return whether both summaries describe the same scenario with the same collections delay, dates and balances (REQ-010, REQ-017)."""
        if not isinstance(other, ForecastSummary):
            return NotImplemented
        return (
            self.scenario_name == other.scenario_name
            and self.collections_delay_days == other.collections_delay_days
            and self.day_30 == other.day_30
            and self.day_60 == other.day_60
            and self.day_90 == other.day_90
            and self.balance_30d == other.balance_30d
            and self.balance_60d == other.balance_60d
            and self.balance_90d == other.balance_90d
        )

    def __repr__(self) -> str:
        """Return a readable representation of the scenario summary including the collections delay used (REQ-010, REQ-017)."""
        return (
            f"ForecastSummary(scenario_name={self.scenario_name!r}, "
            f"collections_delay_days={self.collections_delay_days!r}, "
            f"day_30={self.day_30!r}, day_60={self.day_60!r}, day_90={self.day_90!r}, "
            f"balance_30d={self.balance_30d!r}, balance_60d={self.balance_60d!r}, "
            f"balance_90d={self.balance_90d!r})"
        )
