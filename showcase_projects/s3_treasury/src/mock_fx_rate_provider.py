"""Mock FX rate provider serving fixed fixture rates for any as_of_date (REQ-005)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.fx_rate import FxRate
from src.fx_rate_provider import FxRateProvider
from src.validation_error import ValidationError

#: Date carried by the built-in fixtures; every served rate is re-stamped with the
#: as_of_date the user selected, so this value never reaches a conversion.
_FIXTURE_BASE_DATE: date = date(2026, 1, 1)

#: Name of the source recorded on every rate this provider serves (REQ-005).
_FIXTURE_SOURCE: str = "mock"


def default_fixture_rates() -> list[FxRate]:
    """Returns a new list holding the default fixture rates EUR/CHF 0.9412, USD/CHF 0.8815 and MXN/CHF 0.0440 (REQ-005).

    The fixtures are the fixed rates the default mock provider serves for any
    as_of_date the user selects; a fresh list is returned on every call so that
    callers can hold and modify their own copy.
    """
    return [
        FxRate(
            pair="EUR/CHF",
            rate=Decimal("0.9412"),
            effective_date=_FIXTURE_BASE_DATE,
            source=_FIXTURE_SOURCE,
        ),
        FxRate(
            pair="USD/CHF",
            rate=Decimal("0.8815"),
            effective_date=_FIXTURE_BASE_DATE,
            source=_FIXTURE_SOURCE,
        ),
        FxRate(
            pair="MXN/CHF",
            rate=Decimal("0.0440"),
            effective_date=_FIXTURE_BASE_DATE,
            source=_FIXTURE_SOURCE,
        ),
    ]


class MockFxRateProvider(FxRateProvider):
    """Default FX rate provider that serves fixed fixture rates for any as_of_date (REQ-005).

    The fixture table is keyed by currency pair only: a fixture rate applies to
    every as_of_date the user selects, and the rate that is returned is stamped
    with that requested as_of_date as its effective date and with the source
    'mock'. There is no fallback to another rate or another date; a pair without
    a fixture is rejected with a clear message naming the pair and the date.

    Attributes:
        fixture_rates: The fixed FxRate fixtures this provider can serve, looked
            up by their ``pair``.
    """

    def __init__(self, fixture_rates: list[FxRate] | None = None) -> None:
        """Create a provider over the given fixed fixture rates (REQ-005).

        Args:
            fixture_rates: The fixed fixtures to serve, looked up by pair. When
                omitted, the default fixtures EUR/CHF 0.9412, USD/CHF 0.8815 and
                MXN/CHF 0.0440 are used, so the running application can convert
                EUR, USD and MXN amounts on any as_of_date.
        """
        if fixture_rates is None:
            self.fixture_rates: list[FxRate] = default_fixture_rates()
        else:
            self.fixture_rates = list(fixture_rates)

    def get_rate(self, pair: str, as_of_date: date) -> FxRate:
        """Returns the fixture rate of the pair stamped with the as_of_date as effective date and source 'mock' (REQ-005).

        The fixture is looked up by pair only, so it applies to any as_of_date the
        user selects; the returned rate carries the fixture's rate, the requested
        ``as_of_date`` as its effective date and the source 'mock'.

        Args:
            pair: The currency pair written as 'BASE/QUOTE' (for example 'EUR/CHF').
            as_of_date: The date for which the effective rate is requested; it
                becomes the effective date of the returned rate.

        Returns:
            The FxRate for ``pair`` carrying the fixture rate, the requested
            ``as_of_date`` as its effective date and the source 'mock'.

        Raises:
            ValidationError: If the provider holds no fixture for the pair; the
                message names the pair and the as_of_date and no converted value
                is produced.
        """
        for fixture_rate in self.fixture_rates:
            if fixture_rate.pair == pair:
                return FxRate(
                    pair=fixture_rate.pair,
                    rate=fixture_rate.rate,
                    effective_date=as_of_date,
                    source=_FIXTURE_SOURCE,
                )
        raise ValidationError(
            "pair",
            f"No FX rate is available for {pair} on {as_of_date.isoformat()}.",
        )
