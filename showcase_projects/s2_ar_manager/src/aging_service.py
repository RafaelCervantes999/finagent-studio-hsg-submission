"""Aging service for the Global Accounts Receivable Manager.

Implements REQ-017, REQ-018 and REQ-019.
"""

from __future__ import annotations

import csv
import io
from datetime import date

from src.aging_bucket import AgingBucket
from src.aging_report import AgingReport
from src.client_repository import ClientRepository
from src.invoice import Invoice
from src.invoice_repository import InvoiceRepository
from src.invoice_status import InvoiceStatus
from src.money import Money
from src.validation_error import ValidationError


_BUCKET_LABELS: dict[AgingBucket, str] = {
    AgingBucket.CURRENT: "Current",
    AgingBucket.DAYS_1_30: "1-30",
    AgingBucket.DAYS_31_60: "31-60",
    AgingBucket.DAYS_61_90: "61-90",
    AgingBucket.OVER_90: "Over 90",
}


class AgingService:
    """Builds overdue lists, aging reports and CSV exports for an as-of date.

    Implements REQ-017, REQ-018 and REQ-019.
    """

    invoice_repository: InvoiceRepository
    client_repository: ClientRepository

    def __init__(
        self,
        invoice_repository: InvoiceRepository,
        client_repository: ClientRepository,
    ) -> None:
        """Create the aging service with its invoice and client repositories.

        Implements REQ-017, REQ-018 and REQ-019.
        """
        self.invoice_repository = invoice_repository
        self.client_repository = client_repository

    def list_overdue(self, as_of_date: date) -> list[Invoice]:
        """Return every overdue issued or partially paid invoice (REQ-017).

        The invoices are sorted by days overdue descending. An invoice due on
        the as-of date is not overdue.

        Args:
            as_of_date: Calendar date the overdue list is computed for.
        """
        self._validate_as_of_date(as_of_date)
        overdue: list[Invoice] = []
        for invoice in self.invoice_repository.list_all():
            if invoice.status not in (
                InvoiceStatus.ISSUED,
                InvoiceStatus.PARTIALLY_PAID,
            ):
                continue
            if invoice.days_overdue(as_of_date) > 0:
                overdue.append(invoice)
        overdue.sort(
            key=lambda invoice: (
                -invoice.days_overdue(as_of_date),
                invoice.number,
            )
        )
        return overdue

    def build_aging_report(self, as_of_date: date) -> AgingReport:
        """Build the bucketed aging report for the as-of date (REQ-018).

        Every issued or partially paid invoice is placed in exactly one bucket
        by its CHF outstanding. Draft, paid and void invoices are excluded.

        Args:
            as_of_date: Calendar date the aging report is computed for.
        """
        self._validate_as_of_date(as_of_date)
        report = AgingReport(as_of_date)
        client_names = self._client_names()
        for invoice in self.invoice_repository.list_all():
            if invoice.status not in (
                InvoiceStatus.ISSUED,
                InvoiceStatus.PARTIALLY_PAID,
            ):
                continue
            client_name = self._client_name_for(invoice, client_names)
            report.add_invoice(invoice, client_name)
        return report

    def export_csv(self, as_of_date: date) -> str:
        """Return the aging report as CSV text for the as-of date (REQ-019).

        The CSV has the eight aging columns followed by one total row per
        aging bucket.

        Args:
            as_of_date: Calendar date the aging report is computed for.
        """
        self._validate_as_of_date(as_of_date)
        report = self.build_aging_report(as_of_date)
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(
            [
                "Invoice number",
                "Client",
                "Currency",
                "Outstanding",
                "Outstanding CHF",
                "Due date",
                "Days overdue",
                "Bucket",
            ]
        )
        for row in report.rows:
            writer.writerow(
                [
                    row.invoice_number,
                    row.client_name,
                    row.currency.value,
                    self._format_money(row.outstanding),
                    self._format_money(row.outstanding_chf),
                    row.due_date.isoformat(),
                    str(row.days_overdue),
                    self._bucket_label(row.bucket),
                ]
            )
        for bucket in AgingBucket:
            total = report.total_for_bucket(bucket)
            writer.writerow(
                [
                    "Total",
                    "",
                    "CHF",
                    "",
                    self._format_money(total),
                    "",
                    "",
                    self._bucket_label(bucket),
                ]
            )
        return buffer.getvalue()

    def _client_names(self) -> dict[str, str]:
        """Return the stored client names by client identifier (REQ-018)."""
        return {
            client.id: client.name
            for client in self.client_repository.list_all()
        }

    @staticmethod
    def _client_name_for(
        invoice: Invoice,
        client_names: dict[str, str],
    ) -> str:
        """Return the client name of an invoice or raise a clear error (REQ-018)."""
        name = client_names.get(invoice.client_id)
        if name is None:
            raise ValidationError(
                "client_id",
                f"Invoice {invoice.number} belongs to a client that could not be found.",
            )
        return name

    @staticmethod
    def _validate_as_of_date(as_of_date: date) -> None:
        """Reject a missing or non-date as-of date (REQ-017, REQ-018, REQ-019)."""
        if not isinstance(as_of_date, date):
            raise ValidationError(
                "as_of_date",
                "The as-of date must be a calendar date.",
            )

    @staticmethod
    def _format_money(money: Money) -> str:
        """Format a monetary amount for the CSV export (REQ-019)."""
        return f"{money.amount:.2f}"

    @staticmethod
    def _bucket_label(bucket: AgingBucket) -> str:
        """Return the user-facing label of an aging bucket (REQ-018, REQ-019)."""
        return _BUCKET_LABELS[bucket]
