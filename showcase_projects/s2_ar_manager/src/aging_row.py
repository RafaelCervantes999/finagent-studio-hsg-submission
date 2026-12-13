"""One line of the accounts receivable aging report.

Each row carries exactly the eight columns the aging CSV export must
contain: invoice number, client, currency, outstanding in the invoice
currency, outstanding in CHF, due date, days overdue and bucket.

Implements REQ-018 and REQ-019.
"""

from __future__ import annotations

from datetime import date

from src.aging_bucket import AgingBucket
from src.currency import Currency
from src.money import Money
from src.validation_error import ValidationError


class AgingRow:
    """A single aging report line for one outstanding invoice (REQ-018, REQ-019).

    The row is an immutable-by-convention value object: it is built once by
    the aging service and then rendered in the report and in the CSV export.
    """

    invoice_number: str
    client_name: str
    currency: Currency
    outstanding: Money
    outstanding_chf: Money
    due_date: date
    days_overdue: int
    bucket: AgingBucket

    def __init__(
        self,
        invoice_number: str,
        client_name: str,
        currency: Currency,
        outstanding: Money,
        outstanding_chf: Money,
        due_date: date,
        days_overdue: int,
        bucket: AgingBucket,
    ) -> None:
        """Create one aging report line (REQ-018, REQ-019).

        Args:
            invoice_number: Business identifier of the invoice, e.g. INV-0001.
            client_name: Name of the client the invoice is billed to.
            currency: Currency the invoice is denominated in.
            outstanding: Open amount in the invoice currency.
            outstanding_chf: Open amount converted to CHF.
            due_date: Payment due date of the invoice.
            days_overdue: Days between the due date and the as-of date.
            bucket: Aging bucket the open amount falls into.
        """
        if not isinstance(invoice_number, str) or not invoice_number.strip():
            raise ValidationError(
                'invoice_number',
                'An invoice number is required for every aging report line.',
            )
        if not isinstance(client_name, str) or not client_name.strip():
            raise ValidationError(
                'client_name',
                'A client name is required for every aging report line.',
            )
        if not isinstance(currency, Currency):
            raise ValidationError(
                'currency',
                'The invoice currency must be one of the supported currencies.',
            )
        if not isinstance(outstanding, Money):
            raise ValidationError(
                'outstanding',
                'The outstanding amount must be a monetary value.',
            )
        if outstanding.currency != currency.value:
            raise ValidationError(
                'outstanding',
                f'The outstanding amount of invoice {invoice_number.strip()} '
                f'must be in {currency.value}, not in {outstanding.currency}.',
            )
        if not isinstance(outstanding_chf, Money):
            raise ValidationError(
                'outstanding_chf',
                'The outstanding amount in CHF must be a monetary value.',
            )
        if outstanding_chf.currency != Currency.CHF.value:
            raise ValidationError(
                'outstanding_chf',
                f'The CHF outstanding amount of invoice {invoice_number.strip()} '
                f'must be in CHF, not in {outstanding_chf.currency}.',
            )
        if not isinstance(due_date, date):
            raise ValidationError(
                'due_date',
                f'The due date of invoice {invoice_number.strip()} must be a date.',
            )
        if isinstance(days_overdue, bool) or not isinstance(days_overdue, int):
            raise ValidationError(
                'days_overdue',
                f'The days overdue of invoice {invoice_number.strip()} '
                'must be a whole number of days.',
            )
        if not isinstance(bucket, AgingBucket):
            raise ValidationError(
                'bucket',
                f'The aging bucket of invoice {invoice_number.strip()} '
                'must be one of the aging buckets.',
            )

        self.invoice_number = invoice_number.strip()
        self.client_name = client_name.strip()
        self.currency = currency
        self.outstanding = outstanding
        self.outstanding_chf = outstanding_chf
        self.due_date = due_date
        self.days_overdue = days_overdue
        self.bucket = bucket

    def __eq__(self, other: object) -> bool:
        """Compare two aging report lines by all eight columns (REQ-018)."""
        if not isinstance(other, AgingRow):
            return NotImplemented
        return (
            self.invoice_number == other.invoice_number
            and self.client_name == other.client_name
            and self.currency == other.currency
            and self.outstanding == other.outstanding
            and self.outstanding_chf == other.outstanding_chf
            and self.due_date == other.due_date
            and self.days_overdue == other.days_overdue
            and self.bucket == other.bucket
        )

    def __hash__(self) -> int:
        """Hash an aging report line by all eight columns (REQ-018)."""
        return hash(
            (
                self.invoice_number,
                self.client_name,
                self.currency,
                self.outstanding,
                self.outstanding_chf,
                self.due_date,
                self.days_overdue,
                self.bucket,
            )
        )

    def __str__(self) -> str:
        """Show the line the way the report presents it to the user (REQ-018)."""
        return (
            f'{self.invoice_number} - {self.client_name}: '
            f'{self.outstanding} ({self.outstanding_chf} in CHF), '
            f'due {self.due_date.isoformat()}, '
            f'{self.days_overdue} days overdue, {self.bucket.value}'
        )

    def __repr__(self) -> str:
        """Show a developer-friendly representation of the line (REQ-018)."""
        return (
            'AgingRow('
            f'invoice_number={self.invoice_number!r}, '
            f'client_name={self.client_name!r}, '
            f'currency={self.currency!r}, '
            f'outstanding={self.outstanding!r}, '
            f'outstanding_chf={self.outstanding_chf!r}, '
            f'due_date={self.due_date!r}, '
            f'days_overdue={self.days_overdue!r}, '
            f'bucket={self.bucket!r}'
            ')'
        )
