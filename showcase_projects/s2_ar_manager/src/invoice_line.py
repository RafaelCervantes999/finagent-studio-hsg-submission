'''Invoice line value object for the Global Accounts Receivable Manager.

Implements REQ-006 (line items and invoice total) and REQ-024 (exact decimal
arithmetic).
'''

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from src.money import Money
from src.validation_error import ValidationError


class InvoiceLine:
    '''A single invoice line with a stored rounded line total (REQ-006, REQ-024).'''

    id: str
    quantity: Decimal
    unit_price: Money
    line_total: Money

    def __init__(self, id: str, quantity: Decimal, unit_price: Money) -> None:
        '''Create an invoice line and store its rounded line total (REQ-006, REQ-024).'''
        if not isinstance(id, str) or not id.strip():
            raise ValidationError(
                'id',
                'Line identifier is required.',
            )
        if not isinstance(quantity, Decimal):
            raise ValidationError(
                'quantity',
                'Quantity must be an exact decimal value.',
            )
        if not quantity.is_finite():
            raise ValidationError(
                'quantity',
                'Quantity must be a finite decimal value.',
            )
        if quantity <= Decimal('0'):
            raise ValidationError(
                'quantity',
                'Quantity must be greater than zero.',
            )
        try:
            rounded_quantity = quantity.quantize(
                Decimal('0.01'),
                rounding=ROUND_HALF_UP,
            )
        except InvalidOperation as exc:
            raise ValidationError(
                'quantity',
                'Quantity is too large to store with 2 decimals.',
            ) from exc
        if rounded_quantity != quantity:
            raise ValidationError(
                'quantity',
                'Quantity must have at most 2 decimal places.',
            )
        if not isinstance(unit_price, Money):
            raise ValidationError(
                'unit_price',
                'Unit price must be a monetary value.',
            )
        if unit_price.amount <= Decimal('0.00'):
            raise ValidationError(
                'unit_price',
                'Unit price must be greater than zero.',
            )

        self.id = id.strip()
        self.quantity = quantity
        self.unit_price = unit_price
        self.line_total = self.compute_line_total()

    def compute_line_total(self) -> Money:
        '''Compute the line total as quantity times unit price, rounded half-up (REQ-006, REQ-024).'''
        return self.unit_price.multiply(self.quantity).round_half_up()
