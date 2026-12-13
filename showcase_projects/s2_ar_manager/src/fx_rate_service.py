'''Exchange rate service (REQ-010, REQ-011, REQ-012).

This module provides the application's only rate provider. It maintains
manual CHF-per-unit exchange rates and selects the latest rate that applies
to an invoice date.
'''

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from src.currency import Currency
from src.exchange_rate import ExchangeRate
from src.exchange_rate_repository import ExchangeRateRepository
from src.invoice_repository import InvoiceRepository
from src.rate_provider import RateProvider
from src.validation_error import ValidationError


class FxRateService(RateProvider):
    '''Maintains exchange rates and resolves the rate for a date.

    Implements REQ-010, REQ-011 and REQ-012.
    '''

    exchange_rate_repository: ExchangeRateRepository
    invoice_repository: InvoiceRepository

    def __init__(
        self,
        exchange_rate_repository: ExchangeRateRepository,
        invoice_repository: InvoiceRepository,
    ) -> None:
        '''Create the service with its repositories (REQ-010, REQ-011, REQ-012).'''
        self.exchange_rate_repository = exchange_rate_repository
        self.invoice_repository = invoice_repository

    def get_rate(self, currency: Currency, as_of_date: date) -> ExchangeRate:
        '''Return the rate that applies to the currency on the date (REQ-011).

        CHF is fixed at 1, so a CHF lookup always succeeds without requiring a
        stored CHF rate. For every other currency the latest stored rate whose
        effective date is on or before as_of_date is returned.
        '''
        if not isinstance(currency, Currency):
            raise ValidationError('currency', 'Select a supported currency.')
        if not isinstance(as_of_date, date):
            raise ValidationError('as_of_date', 'Enter a valid date.')

        if currency is Currency.CHF:
            return ExchangeRate(
                id='CHF-FIXED',
                currency=Currency.CHF,
                rate=Decimal('1'),
                effective_date=as_of_date,
            )

        return self.exchange_rate_repository.find_latest_on_or_before(
            currency,
            as_of_date,
        )

    def list_rates(self) -> list[ExchangeRate]:
        '''Return every stored exchange rate (REQ-010).'''
        return self.exchange_rate_repository.list_all()

    def create_rate(
        self,
        currency: Currency,
        rate: Decimal,
        effective_date: date,
    ) -> ExchangeRate:
        '''Create a new exchange rate (REQ-010).

        The rate must be greater than zero with at most six decimal places.
        At most one rate may exist per currency and effective date. Future
        effective dates are accepted.
        '''
        exchange_rate = ExchangeRate(
            id=uuid.uuid4().hex,
            currency=currency,
            rate=rate,
            effective_date=effective_date,
        )
        self._validate_rate(exchange_rate)

        if self.exchange_rate_repository.exists(currency, effective_date, ''):
            raise ValidationError(
                'effective_date',
                'A rate for '
                + currency.value
                + ' effective '
                + effective_date.isoformat()
                + ' already exists.',
            )

        self.exchange_rate_repository.save(exchange_rate)
        return exchange_rate

    def update_rate(
        self,
        rate_id: str,
        rate: Decimal,
        effective_date: date,
    ) -> ExchangeRate:
        '''Edit an exchange rate that no issued invoice uses (REQ-012).

        The currency of an existing rate cannot be changed through this
        operation. Editing is rejected when an issued invoice stores the
        rate's currency and effective date.
        '''
        existing = self.exchange_rate_repository.get(rate_id)

        if self.is_rate_in_use(existing.currency, existing.effective_date):
            raise ValidationError(
                'rate_id',
                'The '
                + existing.currency.value
                + ' rate effective '
                + existing.effective_date.isoformat()
                + ' is used by an issued invoice and cannot be changed.',
            )

        updated = ExchangeRate(
            id=existing.id,
            currency=existing.currency,
            rate=rate,
            effective_date=effective_date,
        )
        self._validate_rate(updated)

        if self.exchange_rate_repository.exists(
            existing.currency,
            effective_date,
            existing.id,
        ):
            raise ValidationError(
                'effective_date',
                'A rate for '
                + existing.currency.value
                + ' effective '
                + effective_date.isoformat()
                + ' already exists.',
            )

        self.exchange_rate_repository.save(updated)
        return updated

    def delete_rate(self, rate_id: str) -> None:
        '''Delete an exchange rate that no issued invoice uses (REQ-012).'''
        existing = self.exchange_rate_repository.get(rate_id)

        if self.is_rate_in_use(existing.currency, existing.effective_date):
            raise ValidationError(
                'rate_id',
                'The '
                + existing.currency.value
                + ' rate effective '
                + existing.effective_date.isoformat()
                + ' is used by an issued invoice and cannot be deleted.',
            )

        self.exchange_rate_repository.delete(rate_id)

    def is_rate_in_use(self, currency: Currency, effective_date: date) -> bool:
        '''Return whether an issued invoice stores the rate (REQ-012).'''
        if not isinstance(currency, Currency):
            raise ValidationError('currency', 'Select a supported currency.')
        if not isinstance(effective_date, date):
            raise ValidationError('effective_date', 'Enter an effective date.')

        return (
            self.invoice_repository.count_issued_using_rate(
                currency,
                effective_date,
            )
            > 0
        )

    def _validate_rate(self, exchange_rate: ExchangeRate) -> None:
        '''Raise a validation error when the rate violates its rules (REQ-010).'''
        errors = exchange_rate.validate()
        if errors:
            raise ValidationError('rate', ' '.join(errors))
