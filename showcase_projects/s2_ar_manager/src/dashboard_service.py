'''Dashboard aggregation service for the Global Accounts Receivable Manager.

Implements REQ-020 (dashboard totals, overdue amounts and currencies).
'''

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.dashboard_summary import DashboardSummary
from src.invoice import Invoice
from src.invoice_repository import InvoiceRepository
from src.invoice_status import InvoiceStatus
from src.money import Money
from src.validation_error import ValidationError


class DashboardService:
    '''Builds dashboard summaries for a chosen as-of date (REQ-020).'''

    invoice_repository: InvoiceRepository

    def __init__(self, invoice_repository: InvoiceRepository) -> None:
        '''Create the service with the invoice repository it reads from (REQ-020).'''
        self.invoice_repository = invoice_repository

    def build_dashboard(self, as_of_date: date) -> DashboardSummary:
        '''Aggregate receivables and overdue amounts for the given date (REQ-020).'''
        if not isinstance(as_of_date, date):
            raise ValidationError('as_of_date', 'The dashboard date must be a calendar date.')

        total_receivables_chf = Money(Decimal('0'), 'CHF')
        overdue_chf = Money(Decimal('0'), 'CHF')
        overdue_by_currency: dict[str, Money] = {}
        receivables_by_client: dict[str, Money] = {}
        receivables_by_currency: dict[str, Money] = {}
        totals_by_currency: dict[str, Money] = {}

        for invoice in self.invoice_repository.list_all():
            if not self._counts_as_receivable(invoice):
                continue

            outstanding = invoice.outstanding()
            if outstanding.is_zero():
                continue

            outstanding_chf = invoice.outstanding_chf()
            currency_key = invoice.currency.value

            total_receivables_chf = total_receivables_chf.add(outstanding_chf)
            self._add_to(receivables_by_client, invoice.client_id, outstanding_chf)
            self._add_to(receivables_by_currency, currency_key, outstanding_chf)
            self._add_to(totals_by_currency, currency_key, outstanding)

            if invoice.days_overdue(as_of_date) > 0:
                overdue_chf = overdue_chf.add(outstanding_chf)
                self._add_to(overdue_by_currency, currency_key, outstanding)

        return DashboardSummary(
            as_of_date=as_of_date,
            total_receivables_chf=total_receivables_chf,
            overdue_chf=overdue_chf,
            overdue_by_currency=overdue_by_currency,
            receivables_by_client=receivables_by_client,
            receivables_by_currency=receivables_by_currency,
            totals_by_currency=totals_by_currency,
        )

    def _counts_as_receivable(self, invoice: Invoice) -> bool:
        '''Return whether an invoice can carry an outstanding receivable (REQ-020).'''
        return invoice.status in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID)

    def _add_to(self, totals: dict[str, Money], key: str, amount: Money) -> None:
        '''Add an amount to a currency or client total, creating it when needed (REQ-020).'''
        existing = totals.get(key)
        if existing is None:
            totals[key] = amount
        else:
            totals[key] = existing.add(amount)
