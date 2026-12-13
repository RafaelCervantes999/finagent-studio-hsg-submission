'''Payment screen for the Global Accounts Receivable Manager.

Implements REQ-014 (recording payments), REQ-015 (deleting payments and
derived status) and REQ-016 (outstanding balances in invoice currency and CHF).
'''

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

import streamlit as st

from src.currency import Currency
from src.invoice import Invoice
from src.invoice_status import InvoiceStatus
from src.money import Money
from src.payment import Payment
from src.payment_service import PaymentService
from src.validation_error import ValidationError


class PaymentView:
    '''Payment screen that records and deletes payments.

    Implements REQ-014, REQ-015 and REQ-016.
    '''

    payment_service: PaymentService
    as_of_date: date | None

    def __init__(self, payment_service: PaymentService) -> None:
        '''Create the payment screen with its payment service (REQ-014).'''
        if not isinstance(payment_service, PaymentService):
            raise ValidationError(
                'payment_service',
                'The payment screen needs a payment service.',
            )
        self.payment_service = payment_service
        self.as_of_date = None

    def render(self, as_of_date: date) -> None:
        '''Render the payment page (REQ-014, REQ-015, REQ-016).'''
        self.as_of_date = as_of_date

        st.header('Payments')
        st.caption('Record and delete payments against issued invoices, and review outstanding balances.')

        flash = st.session_state.pop('payment_view_flash', None)
        if flash is not None:
            kind, message = flash
            if kind == 'success':
                st.success(message)
            else:
                st.error(message)

        invoices = self.payment_service.invoice_repository.list_all()
        rows = self._outstanding_rows(invoices)

        st.subheader('Outstanding balances')
        if rows:
            st.dataframe(rows, hide_index=True, width='stretch')
        else:
            st.info('No issued invoices yet. Issue an invoice before recording payments.')

        record_tab, delete_tab = st.tabs(['Record payment', 'Delete payment'])

        with record_tab:
            self._render_record_payment(invoices, as_of_date)

        with delete_tab:
            self._render_delete_payment(invoices)

    def submit_payment(self, invoice_id: str, amount: Money, payment_date: date) -> None:
        '''Record a payment and keep the outcome for the next render (REQ-014).'''
        try:
            as_of_date = self._require_as_of_date()
            invoice = self.payment_service.invoice_repository.get(invoice_id)
            self.payment_service.record_payment(
                invoice_id,
                amount,
                invoice.currency,
                payment_date,
                as_of_date,
            )
            self._flash(
                'success',
                f'Payment of {amount} recorded against invoice {invoice.number}.',
            )
        except ValidationError as exc:
            self._flash('error', exc.message)
        st.rerun()

    def delete_payment(self, invoice_id: str, payment_id: str) -> None:
        '''Delete a payment and keep the outcome for the next render (REQ-015).'''
        try:
            invoice = self.payment_service.delete_payment(invoice_id, payment_id)
            status = invoice.status.name.replace('_', ' ').title()
            self._flash(
                'success',
                f'Payment deleted from invoice {invoice.number}; the invoice is now {status}.',
            )
        except ValidationError as exc:
            self._flash('error', exc.message)
        st.rerun()

    def _render_record_payment(self, invoices: list[Invoice], as_of_date: date) -> None:
        '''Render the record-payment form (REQ-014).'''
        open_invoices = [
            invoice
            for invoice in invoices
            if invoice.status in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID)
            and invoice.outstanding().amount > Decimal('0.00')
        ]
        if not open_invoices:
            st.info('No invoice is open for payment. Issue an invoice first.')
            return

        selected = st.selectbox(
            'Invoice',
            options=open_invoices,
            format_func=lambda invoice: f'{invoice.number} - {invoice.outstanding()} outstanding',
            key='payment_record_invoice',
        )

        issue_date = selected.issue_date
        if issue_date is not None and issue_date <= as_of_date:
            min_date = issue_date
            default_date = issue_date
        else:
            min_date = None
            default_date = as_of_date

        with st.form('payment_record_form'):
            amount_text = st.text_input(
                'Amount',
                placeholder=f'For example 600.00 {selected.currency.value}',
                key=f'payment_record_amount_{selected.number}',
            )
            payment_date = st.date_input(
                'Payment date',
                value=default_date,
                min_value=min_date,
                max_value=as_of_date,
                key=f'payment_record_date_{selected.number}',
            )
            submitted = st.form_submit_button('Record payment')

        if submitted:
            try:
                amount = self._parse_amount(amount_text, selected.currency)
            except ValidationError as exc:
                self._flash('error', exc.message)
                st.rerun()
            self.submit_payment(selected.id, amount, payment_date)

    def _render_delete_payment(self, invoices: list[Invoice]) -> None:
        '''Render the delete-payment form (REQ-015).'''
        invoices_with_payments = [
            invoice for invoice in invoices if invoice.payments
        ]
        if not invoices_with_payments:
            st.info('No payments have been recorded yet.')
            return

        def format_invoice(invoice: Invoice) -> str:
            status = invoice.status.name.replace('_', ' ').title()
            return f'{invoice.number} - {status}'

        selected = st.selectbox(
            'Invoice',
            options=invoices_with_payments,
            format_func=format_invoice,
            key='payment_delete_invoice',
        )

        if not selected.payments:
            st.info('This invoice has no payments.')
            return

        labels = self._payment_labels(selected.payments)

        with st.form('payment_delete_form'):
            payment = st.selectbox(
                'Payment',
                options=selected.payments,
                format_func=lambda item: labels[item.id],
                key=f'payment_delete_choice_{selected.number}',
            )
            confirmed = st.checkbox(
                'I confirm that I want to delete this payment.',
                key=f'payment_delete_confirmed_{selected.number}',
            )
            submitted = st.form_submit_button('Delete payment')

        if submitted:
            if not confirmed:
                self._flash('error', 'Please confirm that you want to delete the payment.')
                st.rerun()
            self.delete_payment(selected.id, payment.id)

    def _parse_amount(self, text: str, currency: Currency) -> Money:
        '''Parse the typed amount into Money in the invoice currency (REQ-014).'''
        if not text or not text.strip():
            raise ValidationError('amount', 'Enter the payment amount.')
        try:
            value = Decimal(text.strip())
        except InvalidOperation as exc:
            raise ValidationError(
                'amount',
                'Enter the payment amount as a number, for example 600.00.',
            ) from exc
        if not value.is_finite():
            raise ValidationError('amount', 'Enter a finite payment amount.')
        return Money(value, currency.value)

    def _outstanding_rows(self, invoices: list[Invoice]) -> list[dict[str, str]]:
        '''Build the outstanding balance table rows (REQ-016).'''
        rows: list[dict[str, str]] = []
        for invoice in invoices:
            if invoice.status not in (
                InvoiceStatus.ISSUED,
                InvoiceStatus.PARTIALLY_PAID,
                InvoiceStatus.PAID,
            ):
                continue
            if invoice.exchange_rate is None:
                continue
            rows.append(
                {
                    'Invoice': invoice.number,
                    'Status': invoice.status.name.replace('_', ' ').title(),
                    'Issue date': invoice.issue_date.isoformat() if invoice.issue_date else '',
                    'Due date': invoice.due_date.isoformat() if invoice.due_date else '',
                    'Outstanding': str(invoice.outstanding()),
                    'Outstanding (CHF)': str(invoice.outstanding_chf()),
                }
            )
        return rows

    def _payment_labels(self, payments: list[Payment]) -> dict[str, str]:
        '''Build readable payment labels without exposing internal identifiers (REQ-015).'''
        labels: dict[str, str] = {}
        counts: dict[str, int] = {}
        ordered = sorted(payments, key=lambda payment: (payment.payment_date, payment.amount.amount))
        for payment in ordered:
            base = f'{payment.amount} on {payment.payment_date.isoformat()}'
            counts[base] = counts.get(base, 0) + 1
            if counts[base] == 1:
                labels[payment.id] = base
            else:
                labels[payment.id] = f'{base} ({counts[base]})'
        return labels

    def _require_as_of_date(self) -> date:
        '''Return the as-of date supplied by the page caller (REQ-014).'''
        if self.as_of_date is None:
            raise ValidationError(
                'as_of_date',
                'The as-of date is required to record a payment.',
            )
        return self.as_of_date

    def _flash(self, kind: str, message: str) -> None:
        '''Keep a success or error message for the next render.'''
        st.session_state['payment_view_flash'] = (kind, message)
