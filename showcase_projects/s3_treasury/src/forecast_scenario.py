"""Forecast scenario holding one AR collection assumption and its daily CHF points (REQ-008, REQ-009, REQ-010)."""

from __future__ import annotations

from src.forecast_point import ForecastPoint
from src.money import Money
from src.validation_error import ValidationError


class ForecastScenario:
    """One AR collection scenario with its 90 daily CHF forecast points (REQ-008, REQ-009)."""

    name: str
    points: list[ForecastPoint]

    def __init__(self, name: str, points: list[ForecastPoint]) -> None:
        """Create a named scenario from its daily forecast points (REQ-008, REQ-009).

        The points already reflect the collections-delay assumption of REQ-017: the
        forecast service shifts every AR receipt date later before the scenario
        collection percentage is applied and drops items that fall past the 90-day
        horizon, so the scenario itself only stores the resulting daily CHF balances.
        Scheduled flows keep their undelayed dates in every scenario, and every AR
        amount reaching this class has already been converted to CHF by the FX
        service, so the stored balances are always CHF amounts.
        """
        self.name = name
        self.points = points

    def balance_on(self, day_offset: int) -> Money:
        """Returns the forecast balance in CHF at day_offset days after the as_of_date (REQ-008, REQ-010).

        day_offset counts days after the as_of_date, so 1 is the first forecast day
        and the horizon length equals the number of stored points. A day outside that
        range is rejected with a message instead of being clamped to the nearest day.
        """
        if not isinstance(day_offset, int) or isinstance(day_offset, bool):
            raise ValidationError(
                "day_offset",
                "Please choose a whole number of days for the forecast.",
            )
        if not self.points:
            raise ValidationError(
                "day_offset",
                "The forecast has no daily points yet.",
            )
        if day_offset < 1 or day_offset > len(self.points):
            raise ValidationError(
                "day_offset",
                f"Please choose a forecast day between 1 and {len(self.points)}.",
            )
        return self.points[day_offset - 1].balance_chf

    def __eq__(self, other: object) -> bool:
        """Return whether both scenarios carry the same name and the same daily balances (REQ-009).

        The comparison is by value: each stored point is compared through its date and
        its CHF balance, so two runs of the same rule-based arithmetic produce equal
        scenarios even though they hold distinct point objects.
        """
        if not isinstance(other, ForecastScenario):
            return NotImplemented
        if self.name != other.name:
            return False
        if len(self.points) != len(other.points):
            return False
        for own_point, other_point in zip(self.points, other.points):
            if own_point.point_date != other_point.point_date:
                return False
            if own_point.balance_chf != other_point.balance_chf:
                return False
        return True

    def __repr__(self) -> str:
        """Return a readable representation of the scenario and its daily points (REQ-009)."""
        return (
            f"ForecastScenario(name={self.name!r}, "
            f"points={len(self.points)} daily points)"
        )
