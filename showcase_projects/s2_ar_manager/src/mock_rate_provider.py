"""Deterministic exchange rate provider used by automated tests (REQ-011).

This module provides a test double for the rate provider interface. It is
never used by the running application: the application always resolves rates
through the exchange rate service backed by the exchange rate repository.
Because the double is stateless, it answers every lookup from a fixed table of
mock CHF-per-unit rates and reports the requested date as the effective date,
so the returned rate always applies to the requested invoice date.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.currency import Currency
from src.exchange_rate import ExchangeRate
from src.rate_provider import RateProvider
from src.validation_error import ValidationError

_MOCK_RATES: dict[Currency, Decimal] = {
    Currency.CHF: Decimal('1'),
    Currency.EUR: Decimal('0.9400'),
    Currency.USD: Decimal('0.8800'),
    Currency.GBP: Decimal('1.1200'),
    Currency.JPY: Decimal('0.0059'),
}


class MockRateProvider(RateProvider):
    """Stateless rate provider returning fixed mock rates (REQ-011).

    Implements REQ-011. The double returns, for every supported currency, a
    fixed CHF-per-unit rate whose effective date equals the requested date, so
    the rate is always effective on or before the invoice date. CHF is fixed at
    1, matching the production rule. The class holds no state, which keeps the
    automated tests independent of any stored data file.
    """

    def get_rate(self, currency: Currency, as_of_date: date) -> ExchangeRate:
        """Return the mock rate for the currency on the given date (REQ-011).

        Implements REQ-011. The returned rate carries the requested date as its
        effective date, so it is always the latest rate effective on or before
        that date. Unsupported input is reported as a rejected input instead of
        being silently replaced by a substitute value.

        Raises:
            ValidationError: when the currency is not a supported currency or
                the date is not a valid date.
        """
        if not isinstance(currency, Currency):
            raise ValidationError('currency', 'Select a supported currency.')
        if not isinstance(as_of_date, date):
            raise ValidationError('as_of_date', 'Enter a valid date.')

        rate = _MOCK_RATES.get(currency)
        if rate is None:
            raise ValidationError(
                'currency',
                'No exchange rate is available for ' + currency.value + '.',
            )

        return ExchangeRate(
            id='MOCK-' + currency.value,
            currency=currency,
            rate=rate,
            effective_date=as_of_date,
        )
