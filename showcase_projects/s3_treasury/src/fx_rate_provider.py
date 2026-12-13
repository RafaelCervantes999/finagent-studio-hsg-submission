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

    The contract is deliberately date-tolerant: a provider may hold a fixed
    table of fixture rates that apply to every date the user selects (as the
    default mock provider does), or it may look rates up per date. Either way
    the returned FxRate carries the requested ``as_of_date`` as its
    ``effective_date`` and names the source that supplied the rate, so every
    conversion records the pair, the rate, the effective date and the source
    (REQ-005).
    """

    @abstractmethod
    def get_rate(self, pair: str, as_of_date: date) -> FxRate:
        """Return the rate effective on the as_of_date for the pair (REQ-005).

        The rate applies to the requested ``as_of_date`` even when the provider
        holds a fixed fixture table rather than a dated rate history: the
        returned FxRate then carries the fixture rate, the requested
        ``as_of_date`` as its ``effective_date`` and the provider's source name
        (for example 'mock').

        Args:
            pair: The currency pair written as 'BASE/QUOTE' (for example
                'EUR/CHF').
            as_of_date: The date for which the effective rate is requested;
                it becomes the ``effective_date`` of the returned rate.

        Returns:
            The FxRate effective on ``as_of_date`` for ``pair``, carrying the
            rate, the requested ``as_of_date`` as its effective date and the
            name of the source that supplied it.

        Raises:
            ValidationError: If the provider has no rate for the pair; the
                message names the pair and the as_of_date (for example
                'No FX rate is available for GBP/CHF on 2026-03-15.') and no
                converted value is produced.
        """
        raise NotImplementedError(
            "This FX rate provider does not supply rates; use a concrete provider."
        )
