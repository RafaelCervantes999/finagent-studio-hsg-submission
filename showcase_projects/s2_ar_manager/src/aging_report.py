"""Aging report of the Global Accounts Receivable Manager.

Collects one aging line per outstanding invoice together with the CHF
total per aging bucket, so the report view can render the buckets and the
CSV export can append one total row per bucket.

Implements REQ-018 and REQ-019.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.aging_bucket import AgingBucket
from src.aging_row import AgingRow
from src.invoice import Invoice
from src.invoice_status import InvoiceStatus
from src.money import Money
from src.validation_error import ValidationError


class AgingReport:
    """The bucketed aging lines of one as-of date and their CHF totals.

    An aging report is built by adding every issued or partially paid invoice
    once; every line lands in exactly one bucket and the bucket totals hold
    the CHF outstanding per bucket.

    Implements REQ-018 and REQ-019.
    """

    as_of_date: date
    rows: list[AgingRow]
    bucket_totals: dict[AgingBucket, Money]

    def __init__(self, as_of_date: date) -> None:
        """Create an empty aging report for the given as-of date (REQ-018).

        Args:
            as_of_date: Calendar date the report is computed for.
        """
        if not isinstance(as_of_date, date):
            raise ValidationError(
                'as_of_date',
                'The as-of date of the aging report must be a calendar date.',
            )
        self.as_of_date = as_of_date
        self.rows = []
        self.bucket_totals = {
            bucket: self._zero_chf() for bucket in AgingBucket
        }

    @staticmethod
    def _zero_chf() -> Money:
        """Return a zero CHF amount used to start bucket totals (REQ-019)."""
        return Money(Decimal('0.00'), 'CHF')

    def add_invoice(self, invoice: Invoice, client_name: str) -> None:
        """Add the invoice to the report if it still carries an open balance (REQ-018).

        Draft, paid and void invoices are not reported. Every reported invoice
        is placed in exactly one bucket of the report's as-of date; an invoice
        due on the as-of date is current.

        Args:
            invoice: The invoice to age.
            client_name: Name of the client the invoice is billed to.
        """
        if not isinstance(invoice, Invoice):
            raise ValidationError(
                'invoice',
                'The aging report can only contain invoices.',
            )
        if not isinstance(client_name, str) or not client_name.strip():
            raise ValidationError(
                'client_name',
                f'A client name is required for invoice {invoice.number}.',
            )

        if invoice.status not in (
            InvoiceStatus.ISSUED,
            InvoiceStatus.PARTIALLY_PAID,
        ):
            return

        if any(row.invoice_number == invoice.number for row in self.rows):
            raise ValidationError(
                'invoice',
                f'Invoice {invoice.number} is already on this aging report.',
            )

        if invoice.due_date is None:
            raise ValidationError(
                'due_date',
                f'Invoice {invoice.number} has no due date and cannot be aged.',
            )

        bucket = invoice.aging_bucket(self.as_of_date)
        row = AgingRow(
            invoice_number=invoice.number,
            client_name=client_name,
            currency=invoice.currency,
            outstanding=invoice.outstanding(),
            outstanding_chf=invoice.outstanding_chf(),
            due_date=invoice.due_date,
            days_overdue=invoice.days_overdue(self.as_of_date),
            bucket=bucket,
        )
        self.rows.append(row)
        self.bucket_totals[bucket] = self.bucket_totals[bucket].add(
            row.outstanding_chf
        )

    def total_for_bucket(self, bucket: AgingBucket) -> Money:
        """Return the CHF outstanding total of one bucket (REQ-019).

        Args:
            bucket: The aging bucket whose total is requested.
        """
        if not isinstance(bucket, AgingBucket):
            raise ValidationError(
                'bucket',
                'The bucket must be one of the aging buckets.',
            )
        return self.bucket_totals.get(bucket, self._zero_chf())

    def total_chf(self) -> Money:
        """Return the CHF outstanding total over all buckets (REQ-019)."""
        total = self._zero_chf()
        for row in self.rows:
            total = total.add(row.outstanding_chf)
        return total

    def __str__(self) -> str:
        """Show the report the way it is presented to the user (REQ-018)."""
        return (
            f'Aging report as of {self.as_of_date.isoformat()}: '
            f'{len(self.rows)} invoice(s), {self.total_chf()} outstanding'
        )

    def __repr__(self) -> str:
        """Show a developer-friendly representation of the report (REQ-018)."""
        return (
            'AgingReport('
            f'as_of_date={self.as_of_date!r}, '
            f'rows={self.rows!r}'
            ')'
        )
