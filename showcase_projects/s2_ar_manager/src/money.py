'''Exact monetary value object for the Global Accounts Receivable Manager.

Implements REQ-024 (exact decimal arithmetic), REQ-025 (money storage precision)
and supports REQ-006, REQ-013 and REQ-016 calculations.
'''

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from src.validation_error import ValidationError

_TWO_PLACES = Decimal('0.01')


class Money:
    '''An exact monetary amount with its currency (REQ-024, REQ-025).'''

    amount: Decimal
    currency: str

    def __init__(self, amount: Decimal, currency: str) -> None:
        '''Create a monetary value stored with 2 decimals (REQ-025).

        An amount entered with more than 2 decimals is rejected, never rounded
        silently (REQ-006, REQ-025).
        '''
        if not isinstance(amount, Decimal):
            raise ValidationError(
                'amount',
                'Amount must be an exact decimal value.',
            )
        if not amount.is_finite():
            raise ValidationError(
                'amount',
                'Amount must be a finite decimal value.',
            )
        if not isinstance(currency, str) or not currency.strip():
            raise ValidationError(
                'currency',
                'Currency is required.',
            )
        try:
            quantized = amount.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
        except InvalidOperation as exc:
            raise ValidationError(
                'amount',
                'Amount is too large to store with 2 decimals.',
            ) from exc
        if quantized != amount:
            raise ValidationError(
                'amount',
                'Amount must not have more than 2 decimals.',
            )
        self.amount = quantized
        self.currency = currency.strip().upper()

    def add(self, other: Money) -> Money:
        '''Add another amount in the same currency, rounded half-up (REQ-006).'''
        if not isinstance(other, Money):
            raise ValidationError(
                'other',
                'The other amount must be a monetary value.',
            )
        if self.currency != other.currency:
            raise ValidationError(
                'currency',
                f'Cannot add amounts in {self.currency} and {other.currency}; '
                'both amounts must use the same currency.',
            )
        return Money(self._rounded(self.amount + other.amount), self.currency)

    def subtract(self, other: Money) -> Money:
        '''Subtract another amount in the same currency, rounded half-up (REQ-016).'''
        if not isinstance(other, Money):
            raise ValidationError(
                'other',
                'The other amount must be a monetary value.',
            )
        if self.currency != other.currency:
            raise ValidationError(
                'currency',
                f'Cannot subtract amounts in {self.currency} and {other.currency}; '
                'both amounts must use the same currency.',
            )
        return Money(self._rounded(self.amount - other.amount), self.currency)

    def multiply(self, factor: Decimal) -> Money:
        '''Multiply by an exact decimal factor, rounded half-up (REQ-013, REQ-024).'''
        if not isinstance(factor, Decimal):
            raise ValidationError(
                'factor',
                'The multiplier must be an exact decimal value.',
            )
        if not factor.is_finite():
            raise ValidationError(
                'factor',
                'The multiplier must be a finite decimal value.',
            )
        return Money(self._rounded(self.amount * factor), self.currency)

    def convert(self, rate: Decimal) -> Money:
        '''Convert this amount to CHF at the given rate, rounded half-up (REQ-013, REQ-016).'''
        if not isinstance(rate, Decimal):
            raise ValidationError(
                'rate',
                'The exchange rate must be an exact decimal value.',
            )
        if not rate.is_finite():
            raise ValidationError(
                'rate',
                'The exchange rate must be a finite decimal value.',
            )
        return Money(self._rounded(self.amount * rate), 'CHF')

    def round_half_up(self) -> Money:
        '''Return this amount rounded half-up to 2 decimals (REQ-024).'''
        return Money(self._rounded(self.amount), self.currency)

    def is_zero(self) -> bool:
        '''Return whether the amount is zero (REQ-015).'''
        return self.amount == Decimal('0.00')

    def _rounded(self, amount: Decimal) -> Decimal:
        '''Round a computed amount half-up to 2 decimals (REQ-024).'''
        if not amount.is_finite():
            raise ValidationError(
                'amount',
                'The computed amount must be a finite decimal value.',
            )
        try:
            return amount.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
        except InvalidOperation as exc:
            raise ValidationError(
                'amount',
                'The computed amount is too large to store with 2 decimals.',
            ) from exc

    def __eq__(self, other: object) -> bool:
        '''Compare monetary values by amount and currency.'''
        if not isinstance(other, Money):
            return NotImplemented
        return self.amount == other.amount and self.currency == other.currency

    def __hash__(self) -> int:
        '''Hash monetary values by amount and currency.'''
        return hash((self.amount, self.currency))

    def __str__(self) -> str:
        '''Show the amount with its currency.'''
        return f'{self.amount:.2f} {self.currency}'

    def __repr__(self) -> str:
        '''Show a developer-friendly representation.'''
        return f'Money(amount={self.amount!r}, currency={self.currency!r})'
