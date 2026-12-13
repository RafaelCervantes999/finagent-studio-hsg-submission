"""Mock FX rate provider serving fixed fixture rates (REQ-005)."""

from __future__ import annotations

from datetime import date

from src.fx_rate import FxRate
from src.fx_rate_provider import FxRateProvider
from src.validation_error import ValidationError


class MockFxRateProvider(FxRateProvider):
    """Default FX rate provider that serves fixed fixture rates (REQ-005).

    The provider only returns a rate whose effective date is exactly the
    requested as_of_date; it never falls back to an earlier rate.

    Attributes:
        fixture_rates: The fixed FxRate fixtures this provider can serve.
    """

    def __init__(self, fixture_rates: list[FxRate] | None = None) -> None:
        """Create a provider over the given fixed fixture rates (REQ-005)."""
        self.fixture_rates: list[FxRate] = list(fixture_rates) if fixture_rates is not None else []

    def get_rate(self, pair: str, as_of_date: date) -> FxRate:
        """Returns the fixed fixture rate effective on the as_of_date for the pair (REQ-005).

        Args:
            pair: The currency pair written as 'BASE/QUOTE' (for example 'EUR/CHF').
            as_of_date: The date for which the effective rate is requested.

        Returns:
            The FxRate effective on ``as_of_date`` for ``pair``, carrying the
            rate, its effective date and the name of the source that supplied it.

        Raises:
            ValidationError: If no fixture rate exists for the pair on that date;
                the message names the pair and the as_of_date.
        """
        for fixture_rate in self.fixture_rates:
            if fixture_rate.pair == pair and fixture_rate.effective_date == as_of_date:
                return fixture_rate
        raise ValidationError(
            "pair",
            f"No FX rate is available for {pair} on {as_of_date.isoformat()}.",
        )
