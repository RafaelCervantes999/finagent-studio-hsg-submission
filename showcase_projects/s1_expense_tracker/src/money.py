'''CHF money value object.

Implements REQ-002, REQ-009 and REQ-017.
'''

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext

from src.validation_error import ValidationError

CHF: str = 'CHF'
_ZERO: Decimal = Decimal('0')


def _normalise(amount: Decimal) -> Decimal:
    '''Return the amount rewritten with exactly two decimal places.

    The value is never rounded: callers must already have rejected amounts
    with more than two decimals. Implements REQ-002.
    '''
    if amount == _ZERO:
        return Decimal('0.00')

    sign, digits, exponent = amount.as_tuple()
    if not isinstance(exponent, int):
        raise ValueError('Amount must be a finite decimal number')

    padding = exponent + 2
    if padding > 0:
        digits = digits + (0,) * padding

    return Decimal((sign, digits, -2))


@dataclass(frozen=True)
class Money:
    '''Exact CHF amount with at most two decimal places.

    Zero is a valid amount so that the total of an empty expense list or of an
    empty filter result can be represented as 0.00 CHF. Negative amounts and
    amounts with more than two decimals are rejected. Implements REQ-002,
    REQ-009 and REQ-017.
    '''

    amount: Decimal
    currency: str = CHF

    def __post_init__(self) -> None:
        '''Validate and normalise the amount and the currency.

        Guards the internal invariants of the value object, so it raises the
        built-in ValueError/TypeError; user-facing input is validated by
        from_string, which raises ValidationError. Implements REQ-002 and
        REQ-017.
        '''
        if not isinstance(self.amount, Decimal):
            raise TypeError('amount must be a Decimal')
        if not self.amount.is_finite():
            raise ValueError('Amount must be a finite decimal number')

        exponent = self.amount.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            raise ValueError('Amount must have at most 2 decimals')
        if self.amount < _ZERO:
            raise ValueError('Amount must not be negative')

        if not isinstance(self.currency, str):
            raise TypeError('currency must be a string')
        if self.currency != CHF:
            raise ValueError('Only CHF is supported')

        object.__setattr__(self, 'amount', _normalise(self.amount))

    @classmethod
    def from_string(cls, value: str, currency: str) -> Money:
        '''Parse a CHF amount entered by the user.

        Rejects non-positive amounts, amounts with more than two decimals and
        non-CHF currencies with a ValidationError; accepted amounts are
        normalised to two decimals without rounding. Implements REQ-002 and
        REQ-017.
        '''
        if not isinstance(value, str):
            raise TypeError('value must be a string')
        if not isinstance(currency, str):
            raise TypeError('currency must be a string')

        normalised_currency = currency.strip().upper()
        if normalised_currency != CHF:
            raise ValidationError('Only CHF is supported')

        text = value.strip()
        if not text:
            raise ValidationError('Amount must be a valid decimal number')

        try:
            amount = Decimal(text)
        except InvalidOperation as exc:
            raise ValidationError(
                'Amount must be a valid decimal number'
            ) from exc

        if not amount.is_finite():
            raise ValidationError('Amount must be a valid decimal number')

        exponent = amount.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            raise ValidationError('Amount must have at most 2 decimals')
        if amount <= _ZERO:
            raise ValidationError('Amount must be greater than zero')

        return cls(amount, normalised_currency)

    def to_string(self) -> str:
        '''Render the amount with exactly two decimals and the CHF suffix.

        Implements REQ-002 and REQ-017.
        '''
        return f'{self.amount:.2f} CHF'

    def add(self, other: Money) -> Money:
        '''Return the exact sum of two CHF amounts.

        Implements REQ-009.
        '''
        if not isinstance(other, Money):
            raise TypeError('other must be a Money instance')
        if self.currency != other.currency:
            raise ValueError('Cannot add Money with different currencies')

        with localcontext() as ctx:
            ctx.prec = max(
                self.amount.adjusted(),
                other.amount.adjusted(),
                len(self.amount.as_tuple().digits),
                len(other.amount.as_tuple().digits),
            ) + 5
            total = self.amount + other.amount

        return Money(total, self.currency)

    def is_positive(self) -> bool:
        '''Return True when the amount is greater than zero.

        Implements REQ-002.
        '''
        return self.amount > _ZERO

    def __str__(self) -> str:
        '''Return the display representation of the amount.'''
        return self.to_string()
