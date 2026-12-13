"""FX rate provider interface for the treasury dashboard (REQ-005)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from src.fx_rate import FxRate


class FxRateProvider(ABC):
    """Interface for a source of FX rates (REQ-005).

    Implementations supply the rate that is effective on a given date for a
    currency pair, so that the conversion services never depend on where the
    rates come from and a real FX source can replace the mock later.
    """

    @abstractmethod
    def get_rate(self, pair: str, as_of_date: date) -> FxRate:
        """Return the rate effective on the as_of_date for the pair (REQ-005).

        Args:
            pair: The currency pair written as 'BASE/QUOTE' (for example 'EUR/CHF').
            as_of_date: The date for which the effective rate is requested.

        Returns:
            The FxRate effective on ``as_of_date`` for ``pair``, carrying the
            rate, its effective date and the name of the source that supplied it.

        Raises:
            ValidationError: If no rate is available for the pair on that date;
                the message names the pair and the as_of_date.
        """
        raise NotImplementedError(
            "This FX rate provider does not supply rates; use a concrete provider."
        )
