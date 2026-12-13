"""FX conversion service turning amounts into CHF equivalents with provenance (REQ-005, REQ-006)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.conversion_result import ConversionResult
from src.fx_rate import FxRate
from src.fx_rate_provider import FxRateProvider
from src.money import Money
from src.validation_error import ValidationError

_BASE_CURRENCY = "CHF"


class FxService:
    """Service that converts amounts to CHF using the effective FX rate and records provenance (REQ-005, REQ-006).

    The service never holds rates itself: it asks its FxRateProvider for the rate that is
    effective on the requested as_of_date, so the same conversion path works for the
    default fixture provider (whose rates apply to every date the user selects) and for a
    future live feed. Amounts already held in CHF are passed through unchanged and are
    marked with the source 'base'.
    """

    rate_provider: FxRateProvider

    def __init__(self, rate_provider: FxRateProvider) -> None:
        """Create the service with the provider that supplies FX rates (REQ-005)."""
        self.rate_provider = rate_provider

    def convert(self, amount: Money, as_of_date: date) -> ConversionResult:
        """Returns the CHF equivalent rounded half-up to 2 decimals together with its pair, rate, effective date and source (REQ-005, REQ-006).

        An amount already held in CHF is returned unchanged, with the pair 'CHF/CHF',
        rate 1, the requested as_of_date as effective date and the source 'base'.
        Any other amount is multiplied by the rate effective on ``as_of_date`` and the
        computed product is rounded half-up to 2 decimals; the pair, rate, effective
        date and source of that rate are recorded with the converted value.

        Args:
            amount: The monetary amount to convert.
            as_of_date: The date for which the effective rate is used.

        Returns:
            The ConversionResult holding the CHF equivalent and its provenance.

        Raises:
            ValidationError: If no rate is available for the amount's currency on
                as_of_date; the message names the pair and the as_of_date and no
                converted value is produced.
        """
        if amount.currency == _BASE_CURRENCY:
            return ConversionResult(
                amount_chf=amount,
                pair=f"{_BASE_CURRENCY}/{_BASE_CURRENCY}",
                rate=Decimal("1"),
                effective_date=as_of_date,
                source="base",
            )
        pair = f"{amount.currency}/{_BASE_CURRENCY}"
        rate = self.get_rate(pair, as_of_date)
        converted = amount.multiply(rate.rate).round_to_cents()
        return ConversionResult(
            amount_chf=Money(converted.amount, _BASE_CURRENCY),
            pair=rate.pair,
            rate=rate.rate,
            effective_date=rate.effective_date,
            source=rate.source,
        )

    def get_rate(self, pair: str, as_of_date: date) -> FxRate:
        """Returns the rate effective on the as_of_date for the pair (REQ-005).

        The rate is obtained from the configured provider, which stamps the requested
        ``as_of_date`` as the effective date and names its source, so every conversion
        records the pair, the rate, the effective date and the source.

        Args:
            pair: The currency pair written as 'BASE/QUOTE' (for example 'EUR/CHF').
            as_of_date: The date for which the effective rate is requested.

        Returns:
            The FxRate effective on ``as_of_date`` for ``pair``.

        Raises:
            ValidationError: If no rate is available for the pair on that date;
                the message names the pair and the as_of_date.
        """
        try:
            return self.rate_provider.get_rate(pair, as_of_date)
        except ValidationError as error:
            raise ValidationError(
                error.field or "pair",
                f"No FX rate is available for {pair} on {as_of_date.isoformat()}.",
            ) from error
