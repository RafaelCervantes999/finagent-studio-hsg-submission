"""Invoice aggregate root for the Global Accounts Receivable Manager.

Implements REQ-004, REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-011,
REQ-013, REQ-014, REQ-015, REQ-016, REQ-017, REQ-018, REQ-023, REQ-024 and
REQ-026.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from src.aging_bucket import AgingBucket
from src.currency import Currency
from src.invoice_line import InvoiceLine
from src.invoice_status import InvoiceStatus
from src.money import Money
from src.payment import Payment
from src.validation_error import ValidationError


class Invoice:
    """An invoice with its lines, payments and snapshotted issue data.

    The invoice is the aggregate root for its lines and payments. It owns the
    draft editing rules, the issue-time snapshots of payment terms, due date,
    exchange rate and CHF value, and the derived status and outstanding
    balance calculations.

    Implements REQ-004, REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-011,
    REQ-013, REQ-014, REQ-015, REQ-016, REQ-017, REQ-018, REQ-023, REQ-024 and
    REQ-026.
    """

    id: str
    number: str
    client_id: str
    currency: Currency
    issue_date: date | None
    due_date: date | None
    terms_days: int
    status: InvoiceStatus
    notes: str
    lines: list[InvoiceLine]
    payments: list[Payment]
    exchange_rate: Decimal | None
    rate_effective_date: date | None
    chf_value: Money | None

    def __init__(
        self,
        id: str,
        number: str,
        client_id: str,
        currency: Currency,
        notes: str = "",
    ) -> None:
        """Create a draft invoice (REQ-004, REQ-005, REQ-026)."""
        if not isinstance(id, str) or not id.strip():
            raise ValidationError("id", "Every invoice needs an identifier.")
        if not isinstance(number, str) or not number.strip():
            raise ValidationError("number", "Every invoice needs an invoice number.")
        if not isinstance(client_id, str) or not client_id.strip():
            raise ValidationError("client_id", "Every invoice needs a client.")
        if not isinstance(currency, Currency):
            raise ValidationError(
                "currency",
                "The invoice currency must be one of the supported currencies.",
            )
        if not isinstance(notes, str):
            raise ValidationError("notes", "Notes must be text.")
        if len(notes) > 500:
            raise ValidationError("notes", "Notes must be at most 500 characters.")

        self.id = id.strip()
        self.number = number.strip()
        self.client_id = client_id.strip()
        self.currency = currency
        self.issue_date = None
        self.due_date = None
        self.terms_days = 0
        self.status = InvoiceStatus.DRAFT
        self.notes = notes
        self.lines = []
        self.payments = []
        self.exchange_rate = None
        self.rate_effective_date = None
        self.chf_value = None

    def _require_draft(self, action: str) -> None:
        """Reject line changes on anything but a draft (REQ-007)."""
        if self.status != InvoiceStatus.DRAFT:
            raise ValidationError(
                "status",
                f"Invoice {self.number} is {self.status.value.lower()}; "
                f"{action} is only possible on a draft invoice.",
            )

    def _require_invoice_currency(self, amount: Money) -> None:
        """Reject amounts in a currency other than the invoice currency (REQ-006, REQ-014)."""
        if not isinstance(amount, Money):
            raise ValidationError("amount", "The amount must be a monetary value.")
        if amount.currency != self.currency.value:
            raise ValidationError(
                "currency",
                f"Invoice {self.number} is in {self.currency.value}; "
                f"the amount is in {amount.currency}.",
            )

    def add_line(self, quantity: Decimal, unit_price: Money) -> InvoiceLine:
        """Add a line to a draft invoice (REQ-006, REQ-007)."""
        self._require_draft("Adding a line")
        self._require_invoice_currency(unit_price)
        line = InvoiceLine(uuid.uuid4().hex, quantity, unit_price)
        self.lines.append(line)
        return line

    def update_line(
        self,
        line_id: str,
        quantity: Decimal,
        unit_price: Money,
    ) -> InvoiceLine:
        """Replace the quantity and unit price of a draft line (REQ-006, REQ-007)."""
        self._require_draft("Changing a line")
        if not isinstance(line_id, str) or not line_id.strip():
            raise ValidationError("line_id", "A line identifier is required.")
        self._require_invoice_currency(unit_price)
        for index, line in enumerate(self.lines):
            if line.id == line_id:
                updated = InvoiceLine(line.id, quantity, unit_price)
                self.lines[index] = updated
                return updated
        raise ValidationError(
            "line_id",
            f"Line {line_id} does not exist on invoice {self.number}.",
        )

    def remove_line(self, line_id: str) -> None:
        """Remove a line from a draft invoice (REQ-007)."""
        self._require_draft("Removing a line")
        if not isinstance(line_id, str) or not line_id.strip():
            raise ValidationError("line_id", "A line identifier is required.")
        for index, line in enumerate(self.lines):
            if line.id == line_id:
                del self.lines[index]
                return
        raise ValidationError(
            "line_id",
            f"Line {line_id} does not exist on invoice {self.number}.",
        )

    def compute_total(self) -> Money:
        """Sum the stored line totals (REQ-006, REQ-024)."""
        total = Money(Decimal("0.00"), self.currency.value)
        for line in self.lines:
            total = total.add(line.line_total)
        return total

    def issue(
        self,
        issue_date: date,
        terms_days: int,
        exchange_rate: Decimal,
        rate_effective_date: date,
        as_of_date: date,
    ) -> None:
        """Issue a draft invoice and snapshot terms, due date and rate (REQ-008, REQ-009, REQ-011, REQ-013)."""
        if self.status != InvoiceStatus.DRAFT:
            raise ValidationError(
                "status",
                f"Invoice {self.number} is {self.status.value.lower()} and cannot be issued again.",
            )
        if not self.lines:
            raise ValidationError(
                "lines",
                f"Invoice {self.number} needs at least one line before it can be issued.",
            )
        if not isinstance(issue_date, date):
            raise ValidationError("issue_date", "The issue date must be a calendar date.")
        if not isinstance(as_of_date, date):
            raise ValidationError("as_of_date", "The as-of date must be a calendar date.")
        if issue_date > as_of_date:
            raise ValidationError(
                "issue_date",
                f"The issue date {issue_date.isoformat()} is in the future; "
                f"an invoice cannot be issued after {as_of_date.isoformat()}.",
            )
        if not isinstance(terms_days, int) or isinstance(terms_days, bool):
            raise ValidationError(
                "terms_days",
                "The payment terms must be a whole number of days.",
            )
        if terms_days < 0:
            raise ValidationError("terms_days", "The payment terms cannot be negative.")
        if not isinstance(exchange_rate, Decimal):
            raise ValidationError(
                "exchange_rate",
                "The exchange rate must be an exact decimal value.",
            )
        if not exchange_rate.is_finite() or exchange_rate <= Decimal("0"):
            raise ValidationError(
                "exchange_rate",
                "The exchange rate must be greater than zero.",
            )
        if not isinstance(rate_effective_date, date):
            raise ValidationError(
                "rate_effective_date",
                "The rate effective date must be a calendar date.",
            )
        if rate_effective_date > issue_date:
            raise ValidationError(
                "rate_effective_date",
                f"The rate effective date {rate_effective_date.isoformat()} is after "
                f"the invoice date {issue_date.isoformat()}.",
            )

        try:
            due_date = issue_date + timedelta(days=terms_days)
        except OverflowError as exc:
            raise ValidationError(
                "terms_days",
                "The payment terms are too large to compute a due date.",
            ) from exc

        self.issue_date = issue_date
        self.terms_days = terms_days
        self.due_date = due_date
        self.exchange_rate = exchange_rate
        self.rate_effective_date = rate_effective_date
        self.chf_value = self.compute_total().convert(exchange_rate).round_half_up()
        self.status = InvoiceStatus.ISSUED

    def update_notes(self, notes: str) -> None:
        """Change the invoice notes, at most 500 characters (REQ-007, REQ-026)."""
        if not isinstance(notes, str):
            raise ValidationError("notes", "Notes must be text.")
        if len(notes) > 500:
            raise ValidationError("notes", "Notes must be at most 500 characters.")
        self.notes = notes

    def void(self) -> None:
        """Void an issued invoice that has no payments (REQ-007, REQ-023)."""
        if self.status == InvoiceStatus.VOID:
            raise ValidationError("status", f"Invoice {self.number} is already void.")
        if self.status == InvoiceStatus.DRAFT:
            raise ValidationError(
                "status",
                f"Invoice {self.number} is still a draft; only an issued invoice can be voided.",
            )
        if self.payments:
            raise ValidationError(
                "status",
                f"Invoice {self.number} has payments and cannot be voided.",
            )
        if self.status not in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID):
            raise ValidationError(
                "status",
                f"Invoice {self.number} is {self.status.value.lower()} and cannot be voided.",
            )
        self.status = InvoiceStatus.VOID

    def record_payment(
        self,
        amount: Money,
        payment_date: date,
        as_of_date: date,
    ) -> Payment:
        """Record a payment against an issued or partially paid invoice (REQ-014, REQ-015)."""
        if self.status not in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID):
            raise ValidationError(
                "status",
                f"Invoice {self.number} is {self.status.value.lower()}; "
                "payments can only be recorded on an issued or partially paid invoice.",
            )
        if not isinstance(as_of_date, date):
            raise ValidationError("as_of_date", "The as-of date must be a calendar date.")
        self._require_invoice_currency(amount)
        if self.issue_date is None:
            raise ValidationError(
                "issue_date",
                f"Invoice {self.number} has no issue date and cannot receive payments.",
            )
        payment = Payment(uuid.uuid4().hex, amount, payment_date)
        errors = payment.validate(self.issue_date, self.outstanding(), as_of_date)
        if errors:
            raise ValidationError("payment", " ".join(errors))
        self.payments.append(payment)
        self.status = self.derive_status()
        return payment

    def delete_payment(self, payment_id: str) -> None:
        """Delete a payment and derive the invoice status again (REQ-015)."""
        if not isinstance(payment_id, str) or not payment_id.strip():
            raise ValidationError("payment_id", "A payment identifier is required.")
        for index, payment in enumerate(self.payments):
            if payment.id == payment_id:
                del self.payments[index]
                self.status = self.derive_status()
                return
        raise ValidationError(
            "payment_id",
            f"Payment {payment_id} does not exist on invoice {self.number}.",
        )

    def derive_status(self) -> InvoiceStatus:
        """Derive the invoice status from its payments (REQ-015, REQ-023)."""
        if self.status == InvoiceStatus.VOID:
            return InvoiceStatus.VOID
        if self.status == InvoiceStatus.DRAFT:
            return InvoiceStatus.DRAFT
        if not self.payments:
            return InvoiceStatus.ISSUED
        total = self.compute_total()
        paid = Money(Decimal("0.00"), self.currency.value)
        for payment in self.payments:
            paid = paid.add(payment.amount)
        if paid.amount >= total.amount:
            return InvoiceStatus.PAID
        if paid.amount > Decimal("0.00"):
            return InvoiceStatus.PARTIALLY_PAID
        return InvoiceStatus.ISSUED

    def outstanding(self) -> Money:
        """Return the outstanding balance in the invoice currency (REQ-016, REQ-023)."""
        if self.status in (InvoiceStatus.DRAFT, InvoiceStatus.VOID):
            return Money(Decimal("0.00"), self.currency.value)
        total = self.compute_total()
        paid = Money(Decimal("0.00"), self.currency.value)
        for payment in self.payments:
            paid = paid.add(payment.amount)
        remaining = total.subtract(paid)
        if remaining.amount < Decimal("0.00"):
            return Money(Decimal("0.00"), self.currency.value)
        return remaining

    def outstanding_chf(self) -> Money:
        """Return the outstanding balance in CHF using the stored issue rate (REQ-016, REQ-023)."""
        if self.status in (InvoiceStatus.DRAFT, InvoiceStatus.VOID):
            return Money(Decimal("0.00"), "CHF")
        if self.exchange_rate is None:
            return Money(Decimal("0.00"), "CHF")
        return self.outstanding().convert(self.exchange_rate).round_half_up()

    def days_overdue(self, as_of_date: date) -> int:
        """Return how many days the invoice is overdue as of the given date (REQ-017)."""
        if not isinstance(as_of_date, date):
            raise ValidationError("as_of_date", "The as-of date must be a calendar date.")
        if self.status not in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID):
            return 0
        if self.due_date is None:
            return 0
        delta = (as_of_date - self.due_date).days
        if delta > 0:
            return delta
        return 0

    def aging_bucket(self, as_of_date: date) -> AgingBucket:
        """Place the invoice in exactly one aging bucket (REQ-018)."""
        days = self.days_overdue(as_of_date)
        if days <= 0:
            return AgingBucket.CURRENT
        if days <= 30:
            return AgingBucket.DAYS_1_30
        if days <= 60:
            return AgingBucket.DAYS_31_60
        if days <= 90:
            return AgingBucket.DAYS_61_90
        return AgingBucket.OVER_90

    def __str__(self) -> str:
        """Show the invoice by its business number."""
        return f"{self.number} ({self.status.value})"

    def __repr__(self) -> str:
        """Show a developer-friendly representation of the invoice."""
        return (
            f"Invoice(id={self.id!r}, number={self.number!r}, "
            f"client_id={self.client_id!r}, currency={self.currency!r}, "
            f"status={self.status!r})"
        )
