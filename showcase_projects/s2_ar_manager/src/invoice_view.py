"""Invoice screen for the Global Accounts Receivable Manager.

Implements REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-022, REQ-023
and REQ-026: the searchable newest-first invoice list, numbered draft
creation, line adding, changing and removing, notes, issuing with issue-date
validation and payment-terms snapshots, deleting drafts and voiding of
unpaid issued invoices.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

import streamlit as st

from src.client import Client
from src.invoice import Invoice
from src.invoice_service import InvoiceService
from src.invoice_status import InvoiceStatus
from src.money import Money
from src.validation_error import ValidationError


_STATUS_LABELS: dict[InvoiceStatus, str] = {
    InvoiceStatus.DRAFT: 'Draft',
    InvoiceStatus.ISSUED: 'Issued',
    InvoiceStatus.PARTIALLY_PAID: 'Partially paid',
    InvoiceStatus.PAID: 'Paid',
    InvoiceStatus.VOID: 'Void',
}


def _money_text(money: Money) -> str:
    """Show an amount with two decimals and its currency.

    Implements REQ-006 and REQ-023.
    """
    return f'{money.amount:.2f} {money.currency}'


def _status_text(invoice: Invoice) -> str:
    """Show the invoice status in the user's language.

    Implements REQ-007 and REQ-023.
    """
    return _STATUS_LABELS.get(invoice.status, invoice.status.value)


class InvoiceView:
    """Invoice screen for drafts, lines, notes, issuing, voiding and listing.

    Implements REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-022, REQ-023
    and REQ-026.

    Attributes:
        invoice_service: The service that owns every invoice rule.
    """

    invoice_service: InvoiceService
    _as_of_date: date | None

    _MESSAGE_KEY = 'invoice_view_message'
    _AS_OF_KEY = 'invoice_view_as_of_date'
    _SELECTED_KEY = 'invoice_view_selected_number'

    def __init__(
        self,
        invoice_service: InvoiceService,
        as_of_date: date | None = None,
    ) -> None:
        """Create the invoice screen for the given service.

        Implements REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-022,
        REQ-023 and REQ-026. When the caller does not supply an as-of date,
        the page offers its own date input at the top.
        """
        self.invoice_service = invoice_service
        self._as_of_date = as_of_date

    def render_invoice_list(self, search: str) -> None:
        """Render the invoice page: search, list, draft form and details.

        Implements REQ-022 together with REQ-005, REQ-006, REQ-007, REQ-008,
        REQ-009, REQ-023 and REQ-026.
        """
        st.header('Invoices')
        st.caption(
            'Create draft invoices, add and change their lines, issue or void '
            'them, and search the list by client name or invoice number.'
        )
        self._show_message()
        as_of = self._resolve_as_of_date()

        search_text: str = st.text_input(
            'Search invoices',
            value=search if isinstance(search, str) else '',
            key='invoice_view_search',
            placeholder='Client name or invoice number, for example Acme or INV-0003',
        )

        invoices: list[Invoice]
        try:
            invoices = self.invoice_service.list_invoices(search_text)
        except ValidationError as exc:
            st.error(exc.message)
            invoices = []

        clients: list[Client] = self.invoice_service.client_repository.list_all()
        clients_by_id: dict[str, Client] = {
            client.id: client for client in clients
        }

        st.subheader('Invoice list')
        self._render_invoice_table(invoices, clients_by_id)
        if not invoices:
            st.info(
                'No invoices match this search yet. Create a draft invoice '
                'below, or clear the search to see every invoice.'
            )

        st.subheader('New draft invoice')
        self._render_draft_form(clients, as_of)

        if not invoices:
            return
        st.subheader('Invoice details')
        invoice = self._choose_invoice(invoices, clients_by_id)
        if invoice is None:
            return
        self._render_detail(
            invoice,
            clients_by_id.get(invoice.client_id),
            as_of,
        )

    def _resolve_as_of_date(self) -> date | None:
        """Return the as-of date, offering a picker when none was provided.

        Implements REQ-008.
        """
        if self._as_of_date is not None:
            return self._as_of_date
        picked = st.date_input(
            'As of date',
            key=self._AS_OF_KEY,
            help=(
                'No invoice can be created or issued for a date after this one. '
                'The input starts at today.'
            ),
        )
        if isinstance(picked, date):
            return picked
        return None

    def _render_invoice_table(
        self,
        invoices: list[Invoice],
        clients_by_id: dict[str, Client],
    ) -> None:
        """Render the invoice list, newest invoice number first.

        Implements REQ-022 and REQ-023.
        """
        rows: list[dict[str, object]] = []
        for invoice in invoices:
            client = clients_by_id.get(invoice.client_id)
            rows.append(
                {
                    'Invoice': invoice.number,
                    'Client': (
                        client.name if client is not None else 'Unknown client'
                    ),
                    'Status': _status_text(invoice),
                    'Currency': invoice.currency.value,
                    'Issue date': (
                        invoice.issue_date.isoformat()
                        if invoice.issue_date is not None
                        else '-'
                    ),
                    'Due date': (
                        invoice.due_date.isoformat()
                        if invoice.due_date is not None
                        else '-'
                    ),
                    'Payment terms': (
                        f'{invoice.terms_days} days'
                        if invoice.status != InvoiceStatus.DRAFT
                        else '-'
                    ),
                    'Total': _money_text(invoice.compute_total()),
                    'Outstanding': _money_text(invoice.outstanding()),
                    'Stored CHF value': (
                        _money_text(invoice.chf_value)
                        if invoice.chf_value is not None
                        else '-'
                    ),
                    'Outstanding (CHF)': _money_text(invoice.outstanding_chf()),
                }
            )
        if rows:
            st.dataframe(rows, hide_index=True, width='stretch')

    def _choose_invoice(
        self,
        invoices: list[Invoice],
        clients_by_id: dict[str, Client],
    ) -> Invoice | None:
        """Let the user pick one invoice by its number and client name.

        Implements REQ-022.
        """
        numbers: list[str] = [invoice.number for invoice in invoices]
        self._drop_stale_selection(self._SELECTED_KEY, numbers)
        labels: dict[str, str] = {}
        for invoice in invoices:
            client = clients_by_id.get(invoice.client_id)
            name = client.name if client is not None else 'Unknown client'
            labels[invoice.number] = f'{invoice.number} - {name}'
        chosen = st.selectbox(
            'Invoice',
            options=numbers,
            format_func=lambda number: labels.get(number, number),
            key=self._SELECTED_KEY,
        )
        for invoice in invoices:
            if invoice.number == chosen:
                return invoice
        return None

    def _render_detail(
        self,
        invoice: Invoice,
        client: Client | None,
        as_of: date | None,
    ) -> None:
        """Render one selected invoice with its lines, notes and actions.

        Implements REQ-006, REQ-007, REQ-008, REQ-009, REQ-023 and REQ-026.
        """
        self._render_summary(invoice, client)
        self._render_lines(invoice)
        if invoice.status == InvoiceStatus.DRAFT:
            self._render_line_forms(invoice)
            self._render_issue_form(invoice, as_of)
            self._render_delete_form(invoice)
        self._render_notes_form(invoice)
        if invoice.status in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID):
            self._render_void_form(invoice)

    def _render_summary(self, invoice: Invoice, client: Client | None) -> None:
        """Render the key figures and the header data of one invoice.

        Implements REQ-007, REQ-008, REQ-009 and REQ-023.
        """
        columns = st.columns(4)
        columns[0].metric('Status', _status_text(invoice))
        columns[1].metric('Invoice total', _money_text(invoice.compute_total()))
        columns[2].metric('Outstanding', _money_text(invoice.outstanding()))
        columns[3].metric(
            'Outstanding (CHF)',
            _money_text(invoice.outstanding_chf()),
        )

        details: dict[str, str] = {
            'Client': client.name if client is not None else 'Unknown client',
            'Currency': invoice.currency.value,
            'Issue date': (
                invoice.issue_date.isoformat()
                if invoice.issue_date is not None
                else 'Not issued yet'
            ),
            'Due date': (
                invoice.due_date.isoformat()
                if invoice.due_date is not None
                else 'Not issued yet'
            ),
            'Payment terms': (
                f'{invoice.terms_days} days'
                if invoice.status != InvoiceStatus.DRAFT
                else 'Not fixed yet'
            ),
            'Stored CHF value': (
                _money_text(invoice.chf_value)
                if invoice.chf_value is not None
                else 'Not issued yet'
            ),
            'Exchange rate': (
                f'{invoice.exchange_rate} CHF per {invoice.currency.value}, '
                f'effective {invoice.rate_effective_date.isoformat()}'
                if invoice.exchange_rate is not None
                and invoice.rate_effective_date is not None
                else 'Not fixed yet'
            ),
        }
        for label, value in details.items():
            st.write(f'**{label}:** {value}')

    def _render_lines(self, invoice: Invoice) -> None:
        """Render the lines of one invoice with their stored totals.

        Implements REQ-006.
        """
        st.markdown('**Lines**')
        if not invoice.lines:
            st.info(
                'This invoice has no lines yet. Add at least one line before '
                'issuing it.'
            )
            return
        rows: list[dict[str, object]] = []
        for index, line in enumerate(invoice.lines):
            rows.append(
                {
                    'Line': f'Line {index + 1}',
                    'Quantity': f'{line.quantity}',
                    'Unit price': _money_text(line.unit_price),
                    'Line total': _money_text(line.line_total),
                }
            )
        st.dataframe(rows, hide_index=True, width='stretch')

    def _render_line_forms(self, invoice: Invoice) -> None:
        """Render the forms that add, change and remove draft lines.

        Implements REQ-006 and REQ-007.
        """
        currency = invoice.currency.value

        with st.form(key=f'invoice_add_line_form_{invoice.number}'):
            quantity_text = st.text_input(
                'Quantity',
                value='1',
                key=f'invoice_add_line_quantity_{invoice.number}',
                help='More than zero, with at most 2 decimals.',
            )
            price_text = st.text_input(
                'Unit price',
                value='0.00',
                key=f'invoice_add_line_price_{invoice.number}',
                help=f'More than zero, with 2 decimals, in {currency}.',
            )
            add_submitted = st.form_submit_button('Add line')
        if add_submitted:
            try:
                quantity = self._parse_decimal(
                    'quantity',
                    quantity_text,
                    'Quantity',
                )
                amount = self._parse_decimal(
                    'unit_price',
                    price_text,
                    'Unit price',
                )
                unit_price = Money(amount, currency)
            except ValidationError as exc:
                self._fail(exc)
                return
            self.submit_line(invoice.id, quantity, unit_price)

        if not invoice.lines:
            return

        line_labels: list[str] = [
            f'Line {index + 1}' for index in range(len(invoice.lines))
        ]
        line_ids: dict[str, str] = {
            f'Line {index + 1}': line.id
            for index, line in enumerate(invoice.lines)
        }

        update_key = f'invoice_edit_line_choice_{invoice.number}'
        self._drop_stale_selection(update_key, line_labels)
        with st.form(key=f'invoice_edit_line_form_{invoice.number}'):
            chosen_line = st.selectbox(
                'Line to change',
                options=line_labels,
                key=update_key,
            )
            new_quantity_text = st.text_input(
                'New quantity',
                value='1',
                key=f'invoice_edit_line_quantity_{invoice.number}',
                help='More than zero, with at most 2 decimals.',
            )
            new_price_text = st.text_input(
                'New unit price',
                value='0.00',
                key=f'invoice_edit_line_price_{invoice.number}',
                help=f'More than zero, with 2 decimals, in {currency}.',
            )
            update_submitted = st.form_submit_button('Update line')
        if update_submitted:
            try:
                new_quantity = self._parse_decimal(
                    'quantity',
                    new_quantity_text,
                    'New quantity',
                )
                new_amount = self._parse_decimal(
                    'unit_price',
                    new_price_text,
                    'New unit price',
                )
                new_unit_price = Money(new_amount, currency)
            except ValidationError as exc:
                self._fail(exc)
                return
            self.submit_line_update(
                invoice.id,
                line_ids[chosen_line],
                new_quantity,
                new_unit_price,
            )

        remove_key = f'invoice_remove_line_choice_{invoice.number}'
        self._drop_stale_selection(remove_key, line_labels)
        with st.form(key=f'invoice_remove_line_form_{invoice.number}'):
            removed_line = st.selectbox(
                'Line to remove',
                options=line_labels,
                key=remove_key,
            )
            remove_submitted = st.form_submit_button('Remove line')
        if remove_submitted:
            self._remove_line(invoice.id, line_ids[removed_line])

    def _render_issue_form(self, invoice: Invoice, as_of: date | None) -> None:
        """Render the form that issues a draft invoice.

        Implements REQ-008 and REQ-009.
        """
        with st.form(key=f'invoice_issue_form_{invoice.number}'):
            issue_date = st.date_input(
                'Issue date',
                value=as_of,
                key=f'invoice_issue_date_{invoice.number}',
                help='A past date is allowed, a future date is not.',
            )
            submitted = st.form_submit_button('Issue invoice')
        if submitted:
            self.submit_issue(invoice.id, issue_date)

    def _render_notes_form(self, invoice: Invoice) -> None:
        """Render the form that saves the invoice notes.

        Implements REQ-007 and REQ-026.
        """
        with st.form(key=f'invoice_notes_form_{invoice.number}'):
            notes = st.text_area(
                'Notes',
                value=invoice.notes,
                key=f'invoice_notes_text_{invoice.number}',
                help='At most 500 characters.',
            )
            submitted = st.form_submit_button('Save notes')
        if submitted:
            self.submit_notes(invoice.id, notes)

    def _render_delete_form(self, invoice: Invoice) -> None:
        """Render the confirmed action that deletes a draft invoice.

        Implements REQ-005 and REQ-007.
        """
        with st.form(key=f'invoice_delete_form_{invoice.number}'):
            confirmed = st.checkbox(
                f'I confirm that draft invoice {invoice.number} should be deleted.',
                key=f'invoice_delete_confirm_{invoice.number}',
            )
            submitted = st.form_submit_button('Delete draft')
        if not submitted:
            return
        if not confirmed:
            self._fail_message(
                'Tick the confirmation before deleting the draft invoice.'
            )
            return
        self._delete_draft(invoice.id)

    def _render_void_form(self, invoice: Invoice) -> None:
        """Render the confirmed action that voids an issued invoice.

        Implements REQ-007 and REQ-023.
        """
        with st.form(key=f'invoice_void_form_{invoice.number}'):
            confirmed = st.checkbox(
                f'I confirm that invoice {invoice.number} should be voided.',
                key=f'invoice_void_confirm_{invoice.number}',
            )
            submitted = st.form_submit_button('Void invoice')
        if not submitted:
            return
        if not confirmed:
            self._fail_message('Tick the confirmation before voiding the invoice.')
            return
        self.submit_void(invoice.id)

    def _render_draft_form(
        self,
        clients: list[Client],
        as_of: date | None,
    ) -> None:
        """Render the form that creates a numbered draft invoice.

        Implements REQ-005 and REQ-008.
        """
        if not clients:
            st.info(
                'No clients yet. Add a client on the Clients page before '
                'creating a draft invoice.'
            )
            return
        labels: dict[str, str] = {
            client.id: f'{client.name} ({client.billing_currency.value})'
            for client in clients
        }
        client_ids: list[str] = [client.id for client in clients]
        self._drop_stale_selection('invoice_new_draft_client', client_ids)
        with st.form(key='invoice_new_draft_form'):
            client_id = st.selectbox(
                'Client',
                options=client_ids,
                format_func=lambda value: labels[value],
                key='invoice_new_draft_client',
            )
            issue_date = st.date_input(
                'Issue date',
                value=as_of,
                key='invoice_new_draft_issue_date',
                help='A past date is allowed, a future date is not.',
            )
            submitted = st.form_submit_button('Create draft')
        if submitted:
            self.submit_draft(client_id, issue_date)

    def submit_draft(self, client_id: str, issue_date: date) -> None:
        """Create a numbered draft invoice for the chosen client.

        Implements REQ-005 and REQ-008.
        """
        as_of = self._require_as_of_date(
            'Choose the as-of date above before creating a draft invoice.'
        )
        if as_of is None:
            return
        try:
            invoice = self.invoice_service.create_draft(
                client_id,
                issue_date,
                as_of,
            )
        except ValidationError as exc:
            self._fail(exc)
        else:
            self._set_message(
                'success',
                f'Draft invoice {invoice.number} was created.',
            )
            st.rerun()

    def submit_line(
        self,
        invoice_id: str,
        quantity: Decimal,
        unit_price: Money,
    ) -> None:
        """Add a line to a draft invoice.

        Implements REQ-006.
        """
        try:
            invoice = self.invoice_service.add_line(
                invoice_id,
                quantity,
                unit_price,
            )
        except ValidationError as exc:
            self._fail(exc)
        else:
            self._set_message(
                'success',
                f'A line was added to invoice {invoice.number}; the invoice '
                f'total is now {_money_text(invoice.compute_total())}.',
            )
            st.rerun()

    def submit_line_update(
        self,
        invoice_id: str,
        line_id: str,
        quantity: Decimal,
        unit_price: Money,
    ) -> None:
        """Change the quantity and unit price of a draft line.

        Implements REQ-007.
        """
        try:
            invoice = self.invoice_service.update_line(
                invoice_id,
                line_id,
                quantity,
                unit_price,
            )
        except ValidationError as exc:
            self._fail(exc)
        else:
            self._set_message(
                'success',
                f'A line of invoice {invoice.number} was changed; the invoice '
                f'total is now {_money_text(invoice.compute_total())}.',
            )
            st.rerun()

    def submit_issue(self, invoice_id: str, issue_date: date) -> None:
        """Issue a draft invoice with its terms, due date and rate snapshots.

        Implements REQ-008 and REQ-009.
        """
        as_of = self._require_as_of_date(
            'Choose the as-of date above before issuing an invoice.'
        )
        if as_of is None:
            return
        try:
            invoice = self.invoice_service.issue_invoice(
                invoice_id,
                issue_date,
                as_of,
            )
        except ValidationError as exc:
            self._fail(exc)
        else:
            due_date = (
                invoice.due_date.isoformat()
                if invoice.due_date is not None
                else 'not set'
            )
            stored_value = (
                _money_text(invoice.chf_value)
                if invoice.chf_value is not None
                else 'not set'
            )
            self._set_message(
                'success',
                f'Invoice {invoice.number} was issued with payment terms of '
                f'{invoice.terms_days} days, due date {due_date} and a stored '
                f'value of {stored_value}.',
            )
            st.rerun()

    def submit_notes(self, invoice_id: str, notes: str) -> None:
        """Save the notes of an invoice, at most 500 characters.

        Implements REQ-007 and REQ-026.
        """
        try:
            invoice = self.invoice_service.update_notes(invoice_id, notes)
        except ValidationError as exc:
            self._fail(exc)
        else:
            self._set_message(
                'success',
                f'The notes of invoice {invoice.number} were saved.',
            )
            st.rerun()

    def submit_void(self, invoice_id: str) -> None:
        """Void an issued invoice that has no payments.

        Implements REQ-007 and REQ-023.
        """
        try:
            invoice = self.invoice_service.void_invoice(invoice_id)
        except ValidationError as exc:
            self._fail(exc)
        else:
            stored_value = (
                _money_text(invoice.chf_value)
                if invoice.chf_value is not None
                else 'not set'
            )
            self._set_message(
                'success',
                f'Invoice {invoice.number} is now void; it stays in the list with '
                f'its stored value of {stored_value} and an outstanding balance '
                'of 0.00.',
            )
            st.rerun()

    def _delete_draft(self, invoice_id: str) -> None:
        """Delete a draft invoice without reusing its number.

        Implements REQ-005 and REQ-007.
        """
        try:
            invoice = self.invoice_service.get_invoice(invoice_id)
            number = invoice.number
            self.invoice_service.delete_draft(invoice_id)
        except ValidationError as exc:
            self._fail(exc)
        else:
            self._set_message(
                'success',
                f'Draft invoice {number} was deleted; its number will not be '
                'used again.',
            )
            st.rerun()

    def _remove_line(self, invoice_id: str, line_id: str) -> None:
        """Remove a line from a draft invoice.

        Implements REQ-006 and REQ-007.
        """
        try:
            invoice = self.invoice_service.remove_line(invoice_id, line_id)
        except ValidationError as exc:
            self._fail(exc)
        else:
            self._set_message(
                'success',
                f'A line was removed from invoice {invoice.number}; the invoice '
                f'total is now {_money_text(invoice.compute_total())}.',
            )
            st.rerun()

    def _require_as_of_date(self, message: str) -> date | None:
        """Return the as-of date or report that it must be chosen first.

        Implements REQ-008.
        """
        if self._as_of_date is not None:
            return self._as_of_date
        stored = st.session_state.get(self._AS_OF_KEY)
        if isinstance(stored, date):
            return stored
        self._fail_message(message)
        return None

    def _drop_stale_selection(self, key: str, options: list[str]) -> None:
        """Clear a stored widget choice that is no longer among the options.

        Implements REQ-022 together with REQ-006 and REQ-007, so that a list
        changing after an action never leaves an invalid choice behind.
        """
        if key in st.session_state and st.session_state[key] not in options:
            del st.session_state[key]

    def _parse_decimal(self, field: str, text: str, label: str) -> Decimal:
        """Parse a typed quantity or amount into an exact decimal.

        Implements REQ-006 and REQ-024.
        """
        if text is None or not str(text).strip():
            raise ValidationError(field, f'{label} is required.')
        try:
            value = Decimal(str(text).strip())
        except InvalidOperation as exc:
            raise ValidationError(
                field,
                f'{label} must be a number, for example 2.5 or 100.00.',
            ) from exc
        if not value.is_finite():
            raise ValidationError(field, f'{label} must be a finite number.')
        return value

    def _set_message(self, level: str, text: str) -> None:
        """Keep a success or error message for the next page run.

        Implements REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-023 and
        REQ-026.
        """
        st.session_state[self._MESSAGE_KEY] = (level, text)

    def _show_message(self) -> None:
        """Show the kept message of the previous action at the top of the page.

        Implements REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-023 and
        REQ-026.
        """
        message = st.session_state.pop(self._MESSAGE_KEY, None)
        if not message:
            return
        level, text = message
        if level == 'error':
            st.error(text)
        else:
            st.success(text)

    def _fail(self, error: ValidationError) -> None:
        """Keep a validation message and rerun the page to show it.

        Implements REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-023 and
        REQ-026.
        """
        self._set_message('error', error.message)
        st.rerun()

    def _fail_message(self, text: str) -> None:
        """Keep an error message and rerun the page to show it.

        Implements REQ-005, REQ-007 and REQ-023.
        """
        self._set_message('error', text)
        st.rerun()
