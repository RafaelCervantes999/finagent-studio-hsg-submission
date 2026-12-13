'''Repository for invoices and their persisted aggregate data (REQ-003, REQ-005, REQ-006, REQ-007, REQ-012, REQ-021, REQ-022).'''

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from src.currency import Currency
from src.invoice import Invoice
from src.invoice_line import InvoiceLine
from src.invoice_status import InvoiceStatus
from src.json_store import JsonStore
from src.money import Money
from src.payment import Payment
from src.validation_error import ValidationError


class InvoiceRepository:
    '''Stores whole invoices with their lines and payments (REQ-006, REQ-021).

    The repository also hands out never-reused invoice numbers (REQ-005) and
    answers whether an exchange rate is still used by an issued invoice
    (REQ-012).
    '''

    json_store: JsonStore

    def __init__(self, json_store: JsonStore) -> None:
        '''Create a repository backed by the given JSON store (REQ-021).'''
        self.json_store = json_store

    def save(self, invoice: Invoice) -> None:
        '''Persist an invoice with all its lines and payments (REQ-006, REQ-021).'''
        if not isinstance(invoice, Invoice):
            raise ValidationError('invoice', 'Only an invoice can be saved.')
        data = self.json_store.load()
        invoices = self._read_invoice_list(data)
        serialized = self._serialize_invoice(invoice)
        replaced = False
        for index, existing in enumerate(invoices):
            if existing.get('id') == invoice.id:
                invoices[index] = serialized
                replaced = True
                break
        if not replaced:
            invoices.append(serialized)
        data['invoices'] = invoices
        data['invoice_sequence'] = max(
            self._read_sequence(data),
            self._max_number_from_serialized(invoices),
        )
        self.json_store.save(data)

    def get(self, invoice_id: str) -> Invoice:
        '''Return one invoice by its identifier (REQ-007).'''
        for invoice in self.list_all():
            if invoice.id == invoice_id:
                return invoice
        raise ValidationError('invoice_id', 'The requested invoice does not exist.')

    def list_all(self) -> list[Invoice]:
        '''Return every invoice, newest invoice number first (REQ-022).'''
        data = self.json_store.load()
        invoices = [self._deserialize_invoice(raw) for raw in self._read_invoice_list(data)]
        invoices.sort(key=self._invoice_sort_key, reverse=True)
        return invoices

    def list_by_client(self, client_id: str) -> list[Invoice]:
        '''Return the invoices of one client, newest invoice number first (REQ-003).'''
        return [invoice for invoice in self.list_all() if invoice.client_id == client_id]

    def delete(self, invoice_id: str) -> None:
        '''Delete an invoice without ever reusing its number (REQ-005, REQ-007).'''
        data = self.json_store.load()
        invoices = self._read_invoice_list(data)
        remaining = [raw for raw in invoices if raw.get('id') != invoice_id]
        if len(remaining) == len(invoices):
            raise ValidationError('invoice_id', 'The requested invoice does not exist.')
        data['invoices'] = remaining
        data['invoice_sequence'] = max(
            self._read_sequence(data),
            self._max_number_from_serialized(remaining),
        )
        self.json_store.save(data)

    def next_invoice_number(self) -> str:
        '''Reserve and return the next continuous invoice number (REQ-005).'''
        data = self.json_store.load()
        invoices = self._read_invoice_list(data)
        current = max(
            self._read_sequence(data),
            self._max_number_from_serialized(invoices),
        )
        next_number = current + 1
        data['invoices'] = invoices
        data['invoice_sequence'] = next_number
        self.json_store.save(data)
        return f'INV-{next_number:04d}'

    def count_issued_using_rate(self, currency: Currency, effective_date: date) -> int:
        '''Count issued invoices that store the given currency rate (REQ-012).'''
        if not isinstance(currency, Currency):
            raise ValidationError('currency', 'The currency must be one of the supported currencies.')
        if not isinstance(effective_date, date):
            raise ValidationError('effective_date', 'The effective date must be a calendar date.')
        count = 0
        for invoice in self.list_all():
            if invoice.status == InvoiceStatus.DRAFT:
                continue
            if invoice.currency != currency:
                continue
            if invoice.rate_effective_date != effective_date:
                continue
            count += 1
        return count

    def _read_invoice_list(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        '''Read the stored invoice entries from the JSON payload (REQ-021).'''
        raw = data.get('invoices', [])
        if raw is None:
            return []
        if not isinstance(raw, list):
            raise ValidationError(
                self.json_store.path,
                f'The data file {self.json_store.path!r} has an invalid invoice list.',
            )
        invoices: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                raise ValidationError(
                    self.json_store.path,
                    f'The data file {self.json_store.path!r} has an invalid invoice entry.',
                )
            invoices.append(item)
        return invoices

    def _read_sequence(self, data: dict[str, Any]) -> int:
        '''Read the persisted invoice number sequence (REQ-005).'''
        raw = data.get('invoice_sequence', 0)
        if isinstance(raw, bool) or not isinstance(raw, int):
            return 0
        if raw < 0:
            return 0
        return raw

    def _max_number_from_serialized(self, invoices: list[dict[str, Any]]) -> int:
        '''Return the highest invoice number present in stored entries (REQ-005).'''
        maximum = 0
        for raw in invoices:
            maximum = max(maximum, self._parse_number(raw.get('number')))
        return maximum

    def _parse_number(self, number: Any) -> int:
        '''Parse the numeric part of an invoice number (REQ-005).'''
        if not isinstance(number, str):
            return 0
        match = re.fullmatch(r'INV-(\d+)', number.strip())
        if match is None:
            return 0
        return int(match.group(1))

    def _invoice_sort_key(self, invoice: Invoice) -> tuple[int, str]:
        '''Sort invoices by their numeric invoice number (REQ-022).'''
        return (self._parse_number(invoice.number), invoice.number)

    def _serialize_invoice(self, invoice: Invoice) -> dict[str, Any]:
        '''Convert an invoice aggregate into a JSON-compatible mapping (REQ-021).'''
        return {
            'id': invoice.id,
            'number': invoice.number,
            'client_id': invoice.client_id,
            'currency': invoice.currency.value,
            'issue_date': invoice.issue_date.isoformat() if invoice.issue_date is not None else None,
            'due_date': invoice.due_date.isoformat() if invoice.due_date is not None else None,
            'terms_days': invoice.terms_days,
            'status': invoice.status.value,
            'notes': invoice.notes,
            'lines': [self._serialize_line(line) for line in invoice.lines],
            'payments': [self._serialize_payment(payment) for payment in invoice.payments],
            'exchange_rate': str(invoice.exchange_rate) if invoice.exchange_rate is not None else None,
            'rate_effective_date': invoice.rate_effective_date.isoformat() if invoice.rate_effective_date is not None else None,
            'chf_value': self._serialize_money(invoice.chf_value) if invoice.chf_value is not None else None,
        }

    def _serialize_line(self, line: InvoiceLine) -> dict[str, Any]:
        '''Convert an invoice line into a JSON-compatible mapping (REQ-006).'''
        return {
            'id': line.id,
            'quantity': str(line.quantity),
            'unit_price': self._serialize_money(line.unit_price),
            'line_total': self._serialize_money(line.line_total),
        }

    def _serialize_payment(self, payment: Payment) -> dict[str, Any]:
        '''Convert a payment into a JSON-compatible mapping (REQ-014).'''
        return {
            'id': payment.id,
            'amount': self._serialize_money(payment.amount),
            'payment_date': payment.payment_date.isoformat(),
        }

    def _serialize_money(self, money: Money) -> dict[str, str]:
        '''Convert a monetary value into a JSON-compatible mapping (REQ-024).'''
        return {'amount': str(money.amount), 'currency': money.currency}

    def _deserialize_invoice(self, raw: dict[str, Any]) -> Invoice:
        '''Rebuild an invoice aggregate from stored data (REQ-021).'''
        try:
            invoice = Invoice(
                id=str(raw['id']),
                number=str(raw['number']),
                client_id=str(raw['client_id']),
                currency=Currency(raw['currency']),
                notes=str(raw.get('notes', '')),
            )
            invoice.issue_date = self._parse_date(raw.get('issue_date'))
            invoice.due_date = self._parse_date(raw.get('due_date'))
            invoice.terms_days = int(raw.get('terms_days', 0))
            invoice.status = InvoiceStatus(raw.get('status', InvoiceStatus.DRAFT.value))
            invoice.exchange_rate = self._parse_decimal(raw.get('exchange_rate'))
            invoice.rate_effective_date = self._parse_date(raw.get('rate_effective_date'))
            invoice.chf_value = self._parse_money(raw.get('chf_value'))
            invoice.lines = [self._deserialize_line(item) for item in raw.get('lines', [])]
            invoice.payments = [self._deserialize_payment(item) for item in raw.get('payments', [])]
            return invoice
        except (KeyError, TypeError, ValueError, InvalidOperation, ValidationError) as exc:
            raise ValidationError(
                self.json_store.path,
                f'The data file {self.json_store.path!r} contains an invoice that cannot be read.',
            ) from exc

    def _deserialize_line(self, raw: dict[str, Any]) -> InvoiceLine:
        '''Rebuild an invoice line from stored data (REQ-006).'''
        unit_price = self._parse_money(raw['unit_price'])
        if unit_price is None:
            raise ValueError('missing unit price')
        line = InvoiceLine(
            str(raw['id']),
            Decimal(str(raw['quantity'])),
            unit_price,
        )
        stored_total = self._parse_money(raw.get('line_total'))
        if stored_total is not None:
            line.line_total = stored_total
        return line

    def _deserialize_payment(self, raw: dict[str, Any]) -> Payment:
        '''Rebuild a payment from stored data (REQ-014).'''
        amount = self._parse_money(raw['amount'])
        payment_date = self._parse_date(raw['payment_date'])
        if amount is None or payment_date is None:
            raise ValueError('missing payment data')
        return Payment(str(raw['id']), amount, payment_date)

    def _parse_date(self, value: Any) -> date | None:
        '''Parse an ISO date from stored data (REQ-021).'''
        if value is None or value == '':
            return None
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value))

    def _parse_decimal(self, value: Any) -> Decimal | None:
        '''Parse an exact decimal from stored data (REQ-021).'''
        if value is None or value == '':
            return None
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))

    def _parse_money(self, value: Any) -> Money | None:
        '''Parse a monetary value from stored data (REQ-024).'''
        if value is None:
            return None
        if isinstance(value, Money):
            return value
        if not isinstance(value, dict):
            raise ValueError('invalid money value')
        return Money(Decimal(str(value['amount'])), str(value['currency']))
