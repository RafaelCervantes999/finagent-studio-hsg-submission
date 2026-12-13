"""Payment entity of the Global Accounts Receivable Manager.

Implements REQ-014 (recording payments against an invoice, partial payments,
rejecting overpayments and out-of-window payment dates) and REQ-015 (payments
are never edited, only deleted, and the invoice status is derived from them).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.money import Money
from src.validation_error import ValidationError


class Payment:
    """A payment recorded against exactly one invoice (REQ-014, REQ-015).

    Attributes:
        id: The business identifier of the payment.
        amount: The paid amount, in the currency of its invoice.
        payment_date: The day the payment was made.
    """

    id: str
    amount: Money
    payment_date: date

    def __init__(self, id: str, amount: Money, payment_date: date) -> None:
        """Create a payment value object (REQ-014)."""
        if not isinstance(id, str) or not id.strip():
            raise ValidationError(
                'id',
                'Every payment needs an identifier.',
            )
        if not isinstance(amount, Money):
            raise ValidationError(
                'amount',
                'The payment amount must be a monetary value.',
            )
        if not isinstance(payment_date, date):
            raise ValidationError(
                'payment_date',
                'The payment date must be a calendar date.',
            )
        self.id = id.strip()
        self.amount = amount
        self.payment_date = payment_date

    def validate(
        self,
        invoice_issue_date: date,
        outstanding: Money,
        as_of_date: date,
    ) -> list[str]:
        """Return every reason this payment cannot be recorded (REQ-014, REQ-015).

        Args:
            invoice_issue_date: The issue date of the invoice being paid.
            outstanding: The amount still open on that invoice.
            as_of_date: The day the payment is recorded; no payment may lie
                after it.

        Returns:
            A list of user-facing messages; empty when the payment is valid.
        """
        errors: list[str] = []

        if self.amount.currency != outstanding.currency:
            errors.append(
                f'The payment is in {self.amount.currency} but the invoice is '
                f'in {outstanding.currency}; a payment must use the invoice '
                'currency.'
            )
            return errors

        if self.amount.amount <= Decimal('0.00'):
            errors.append(
                f'The payment amount {self.amount} must be greater than zero.'
            )

        if self.amount.amount > outstanding.amount:
            errors.append(
                f'The payment amount {self.amount} exceeds the outstanding '
                f'balance of {outstanding}.'
            )

        if self.payment_date < invoice_issue_date:
            errors.append(
                f'The payment date {self.payment_date.isoformat()} is before '
                f'the invoice issue date {invoice_issue_date.isoformat()}.'
            )

        if self.payment_date > as_of_date:
            errors.append(
                f'The payment date {self.payment_date.isoformat()} is in the '
                f'future; a payment cannot be dated after '
                f'{as_of_date.isoformat()}.'
            )

        return errors

    def __eq__(self, other: object) -> bool:
        """Compare payments by identifier, amount and date (REQ-015)."""
        if not isinstance(other, Payment):
            return NotImplemented
        return (
            self.id == other.id
            and self.amount == other.amount
            and self.payment_date == other.payment_date
        )

    def __hash__(self) -> int:
        """Hash a payment by identifier, amount and date (REQ-015)."""
        return hash((self.id, self.amount, self.payment_date))

    def __str__(self) -> str:
        """Show the payment as amount and date for the user (REQ-014)."""
        return f'{self.amount} on {self.payment_date.isoformat()}'

    def __repr__(self) -> str:
        """Show a developer-friendly representation of the payment."""
        return (
            f'Payment(id={self.id!r}, amount={self.amount!r}, '
            f'payment_date={self.payment_date!r})'
        )
