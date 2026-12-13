'''Exchange rate domain object (REQ-010, REQ-011, REQ-012).

An exchange rate stores the manual CHF-per-unit rate for a foreign currency
and the date from which it applies. Invoices snapshot the selected rate when
issued, so later rate changes do not alter issued invoices.
'''

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.currency import Currency


class ExchangeRate:
    '''A manual CHF-per-unit exchange rate effective from a given date.

    Implements REQ-010, REQ-011 and REQ-012.
    '''

    id: str
    currency: Currency
    rate: Decimal
    effective_date: date

    def __init__(
        self,
        id: str,
        currency: Currency,
        rate: Decimal,
        effective_date: date,
    ) -> None:
        '''Create an exchange rate record.

        Implements REQ-010.
        '''
        self.id = id
        self.currency = currency
        self.rate = rate
        self.effective_date = effective_date

    def validate(self) -> list[str]:
        '''Return the rule violations for this exchange rate.

        Implements REQ-010. The returned messages are suitable for display to
        the user and do not contain requirement identifiers.
        '''
        errors: list[str] = []

        if not isinstance(self.currency, Currency):
            errors.append('Select a supported currency.')

        if not isinstance(self.rate, Decimal):
            errors.append('Enter the rate as a decimal number.')
        elif not self.rate.is_finite():
            errors.append('Enter a finite rate.')
        else:
            if self.rate <= Decimal('0'):
                errors.append('The rate must be greater than zero.')

            exponent = self.rate.as_tuple().exponent
            decimal_places = 0 if exponent >= 0 else -exponent
            if decimal_places > 6:
                errors.append('The rate may have at most 6 decimal places.')

            if self.currency is Currency.CHF and self.rate != Decimal('1'):
                errors.append('The CHF to CHF rate is fixed at 1.')

        if not isinstance(self.effective_date, date):
            errors.append('Enter an effective date.')

        return errors
