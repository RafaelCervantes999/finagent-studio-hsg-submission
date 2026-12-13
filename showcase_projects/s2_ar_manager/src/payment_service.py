"""Payment service for the Global Accounts Receivable Manager.

Implements REQ-014 (recording payments), REQ-015 (deleting payments and
deriving invoice status) and REQ-016 (outstanding balance through the invoice
aggregate).
"""

from __future__ import annotations

from datetime import date

from src.currency import Currency
from src.invoice import Invoice
from src.invoice_repository import InvoiceRepository
from src.money import Money
from src.payment import Payment
from src.validation_error import ValidationError


class PaymentService:
    """Application service for recording and deleting invoice payments.

    Implements REQ-014, REQ-015 and REQ-016.
    """

    invoice_repository: InvoiceRepository

    def __init__(self, invoice_repository: InvoiceRepository) -> None:
        """Create the service with the invoice repository it works through (REQ-014)."""
        if not isinstance(invoice_repository, InvoiceRepository):
            raise ValidationError(
                "invoice_repository",
                "The payment service needs an invoice repository.",
            )
        self.invoice_repository = invoice_repository

    def record_payment(
        self,
        invoice_id: str,
        amount: Money,
        currency: Currency,
        payment_date: date,
        as_of_date: date,
    ) -> Payment:
        """Record a payment against an issued or partially paid invoice (REQ-014).

        The payment must use the invoice currency, may be partial, and may not
        exceed the outstanding balance or fall outside the invoice issue date
        and the as-of date.
        """
        if not isinstance(invoice_id, str) or not invoice_id.strip():
            raise ValidationError("invoice_id", "An invoice identifier is required.")
        if not isinstance(amount, Money):
            raise ValidationError("amount", "The payment amount must be a monetary value.")
        if not isinstance(currency, Currency):
            raise ValidationError(
                "currency",
                "The payment currency must be one of the supported currencies.",
            )
        if not isinstance(payment_date, date):
            raise ValidationError("payment_date", "The payment date must be a calendar date.")
        if not isinstance(as_of_date, date):
            raise ValidationError("as_of_date", "The as-of date must be a calendar date.")

        invoice = self.invoice_repository.get(invoice_id)

        if invoice.currency != currency:
            raise ValidationError(
                "currency",
                f"Invoice {invoice.number} is in {invoice.currency.value}; "
                f"a payment must use the invoice currency {invoice.currency.value}.",
            )
        if amount.currency != currency.value:
            raise ValidationError(
                "currency",
                f"The payment amount is in {amount.currency} but the selected "
                f"currency is {currency.value}.",
            )

        payment = invoice.record_payment(amount, payment_date, as_of_date)
        self.invoice_repository.save(invoice)
        return payment

    def delete_payment(self, invoice_id: str, payment_id: str) -> Invoice:
        """Delete a payment and return the invoice with its derived status (REQ-015).

        Editing a payment is never offered; only deletion is available.
        """
        if not isinstance(invoice_id, str) or not invoice_id.strip():
            raise ValidationError("invoice_id", "An invoice identifier is required.")
        if not isinstance(payment_id, str) or not payment_id.strip():
            raise ValidationError("payment_id", "A payment identifier is required.")

        invoice = self.invoice_repository.get(invoice_id)
        invoice.delete_payment(payment_id)
        self.invoice_repository.save(invoice)
        return invoice
