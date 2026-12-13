"""Exchange rate provider interface (REQ-011).

This module defines the abstraction the invoice service depends on when it
needs the exchange rate that applies to a currency on a given date. Because
the invoice service only talks to this interface, rate lookup can be replaced
by a test double or by a different production source without touching the
invoice logic.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from src.currency import Currency
from src.exchange_rate import ExchangeRate


class RateProvider(ABC):
    """Interface for selecting the exchange rate that applies on a date.

    Implements REQ-011. Implementations return the latest exchange rate for a
    currency whose effective date is on or before the requested date, so that
    an invoice can snapshot that rate when it is issued.
    """

    @abstractmethod
    def get_rate(self, currency: Currency, as_of_date: date) -> ExchangeRate:
        """Return the rate that applies to ``currency`` on ``as_of_date``.

        Implements REQ-011. The returned rate is the latest one for the given
        currency whose effective date is on or before ``as_of_date``. When no
        such rate exists, the implementation reports the missing rate as a
        rejected input instead of returning a substitute value.
        """
        raise NotImplementedError(
            'A rate provider must implement the rate lookup.'
        )
