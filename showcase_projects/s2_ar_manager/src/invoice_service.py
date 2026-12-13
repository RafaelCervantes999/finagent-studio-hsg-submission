'''Invoice service for the Global Accounts Receivable Manager.

Implements REQ-004, REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-011,
REQ-022, REQ-023 and REQ-026 by coordinating invoice drafts, line editing,
issuing with rate and terms snapshots, voiding and list search.
'''

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from src.client_repository import ClientRepository
from src.invoice import Invoice
from src.invoice_repository import InvoiceRepository
from src.invoice_status import InvoiceStatus
from src.money import Money
from src.rate_provider import RateProvider
from src.validation_error import ValidationError


class InvoiceService:
    '''Coordinates invoice draft editing, issuing, voiding and listing.

    Implements REQ-004, REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-011,
    REQ-022, REQ-023 and REQ-026.
    '''

    invoice_repository: InvoiceRepository
    client_repository: ClientRepository
    rate_provider: RateProvider

    def __init__(
        self,
        invoice_repository: InvoiceRepository,
        client_repository: ClientRepository,
        rate_provider: RateProvider,
    ) -> None:
        '''Create the service with its repositories and rate provider.

        Implements REQ-004, REQ-005, REQ-006, REQ-007, REQ-008, REQ-009,
        REQ-011, REQ-022, REQ-023 and REQ-026.
        '''
        self.invoice_repository = invoice_repository
        self.client_repository = client_repository
        self.rate_provider = rate_provider

    def create_draft(
        self,
        client_id: str,
        issue_date: date,
        as_of_date: date,
    ) -> Invoice:
        '''Create and persist a numbered draft for a client.

        Implements REQ-004, REQ-005 and REQ-008. The draft takes the client's
        billing currency at creation time; payment terms are not snapshotted
        until the invoice is issued.
        '''
        client = self.client_repository.get(client_id)
        self._validate_issue_date(issue_date, as_of_date)
        invoice = Invoice(
            id=uuid.uuid4().hex,
            number=self.invoice_repository.next_invoice_number(),
            client_id=client.id,
            currency=client.billing_currency,
        )
        invoice.issue_date = issue_date
        self.invoice_repository.save(invoice)
        return invoice

    def get_invoice(self, invoice_id: str) -> Invoice:
        '''Return one invoice by its identifier.

        Implements REQ-007.
        '''
        return self.invoice_repository.get(invoice_id)

    def add_line(
        self,
        invoice_id: str,
        quantity: Decimal,
        unit_price: Money,
    ) -> Invoice:
        '''Add a line to a draft invoice and persist the result.

        Implements REQ-006.
        '''
        invoice = self.invoice_repository.get(invoice_id)
        invoice.add_line(quantity, unit_price)
        self.invoice_repository.save(invoice)
        return invoice

    def update_line(
        self,
        invoice_id: str,
        line_id: str,
        quantity: Decimal,
        unit_price: Money,
    ) -> Invoice:
        '''Change a line on a draft invoice and persist the result.

        Implements REQ-007.
        '''
        invoice = self.invoice_repository.get(invoice_id)
        invoice.update_line(line_id, quantity, unit_price)
        self.invoice_repository.save(invoice)
        return invoice

    def remove_line(self, invoice_id: str, line_id: str) -> Invoice:
        '''Remove a line from a draft invoice and persist the result.

        Implements REQ-007.
        '''
        invoice = self.invoice_repository.get(invoice_id)
        invoice.remove_line(line_id)
        self.invoice_repository.save(invoice)
        return invoice

    def update_notes(self, invoice_id: str, notes: str) -> Invoice:
        '''Change the notes of an invoice and persist the result.

        Implements REQ-007 and REQ-026.
        '''
        invoice = self.invoice_repository.get(invoice_id)
        invoice.update_notes(notes)
        self.invoice_repository.save(invoice)
        return invoice

    def delete_draft(self, invoice_id: str) -> None:
        '''Delete a draft invoice without reusing its number.

        Implements REQ-005 and REQ-007.
        '''
        invoice = self.invoice_repository.get(invoice_id)
        if invoice.status != InvoiceStatus.DRAFT:
            raise ValidationError(
                'status',
                f'Invoice {invoice.number} is {invoice.status.value.lower()}; '
                'only a draft invoice can be deleted.',
            )
        self.invoice_repository.delete(invoice_id)

    def issue_invoice(
        self,
        invoice_id: str,
        issue_date: date,
        as_of_date: date,
    ) -> Invoice:
        '''Issue a draft invoice with terms, due date and rate snapshots.

        Implements REQ-004, REQ-008, REQ-009 and REQ-011.
        '''
        invoice = self.invoice_repository.get(invoice_id)
        if invoice.status != InvoiceStatus.DRAFT:
            raise ValidationError(
                'status',
                f'Invoice {invoice.number} is {invoice.status.value.lower()} '
                'and cannot be issued again.',
            )
        if not invoice.lines:
            raise ValidationError(
                'lines',
                f'Invoice {invoice.number} needs at least one line before it can be issued.',
            )
        self._validate_issue_date(issue_date, as_of_date)
        client = self.client_repository.get(invoice.client_id)
        rate = self.rate_provider.get_rate(invoice.currency, issue_date)
        invoice.issue(
            issue_date=issue_date,
            terms_days=client.default_terms_days,
            exchange_rate=rate.rate,
            rate_effective_date=rate.effective_date,
            as_of_date=as_of_date,
        )
        self.invoice_repository.save(invoice)
        return invoice

    def void_invoice(self, invoice_id: str) -> Invoice:
        '''Void an issued invoice that has no payments and persist the result.

        Implements REQ-007 and REQ-023.
        '''
        invoice = self.invoice_repository.get(invoice_id)
        invoice.void()
        self.invoice_repository.save(invoice)
        return invoice

    def list_invoices(self, search: str) -> list[Invoice]:
        '''List invoices filtered by client name or invoice number.

        Implements REQ-022. The result is ordered newest invoice number first.
        '''
        if search is None:
            search = ''
        if not isinstance(search, str):
            raise ValidationError('search', 'The search text must be text.')
        term = search.strip().casefold()
        invoices = self.invoice_repository.list_all()
        if term:
            client_names = {
                client.id: client.name
                for client in self.client_repository.list_all()
            }
            invoices = [
                invoice
                for invoice in invoices
                if term in invoice.number.casefold()
                or term in client_names.get(invoice.client_id, '').casefold()
            ]
        invoices = sorted(
            invoices,
            key=self._invoice_number_value,
            reverse=True,
        )
        return invoices

    def _validate_issue_date(self, issue_date: date, as_of_date: date) -> None:
        '''Reject a missing or future issue date.

        Implements REQ-008.
        '''
        if not isinstance(issue_date, date):
            raise ValidationError(
                'issue_date',
                'The issue date must be a calendar date.',
            )
        if not isinstance(as_of_date, date):
            raise ValidationError(
                'as_of_date',
                'The as-of date must be a calendar date.',
            )
        if issue_date > as_of_date:
            raise ValidationError(
                'issue_date',
                f'The issue date {issue_date.isoformat()} is in the future; '
                f'an invoice cannot have an issue date after {as_of_date.isoformat()}.',
            )

    def _invoice_number_value(self, invoice: Invoice) -> int:
        '''Return the numeric part of an invoice number for sorting.

        Implements REQ-022.
        '''
        number = invoice.number
        if number.startswith('INV-'):
            suffix = number[4:]
            if suffix.isdigit():
                return int(suffix)
        return 0
