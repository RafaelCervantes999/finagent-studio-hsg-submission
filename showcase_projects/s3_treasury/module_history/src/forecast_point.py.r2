"""One daily point of a CHF forecast series (REQ-008, REQ-017)."""

from __future__ import annotations

from datetime import date

from src.money import Money


class ForecastPoint:
    """One daily point of a forecast series in CHF (REQ-008, REQ-017)."""

    point_date: date
    balance_chf: Money

    def __init__(self, point_date: date, balance_chf: Money) -> None:
        """Create a forecast point for a single day with its projected CHF balance (REQ-008, REQ-017).

        The point records one day of the 90-day horizon and the projected closing
        balance in CHF for that day. The collections-delay assumption of REQ-017 is
        already applied by the forecast service before the point is created, so the
        point itself only carries the resulting daily value.
        """
        self.point_date = point_date
        self.balance_chf = balance_chf
