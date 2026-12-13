'''Streamlit user interface for the expense tracker.

Implements REQ-018 and hosts the views that cover REQ-001 to REQ-013.
All business rules are delegated to the ExpenseService held by the app.
'''

from __future__ import annotations

import html
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import streamlit as st

from src.category_catalog import CategoryCatalog
from src.category_total import CategoryTotal
from src.data_file_error import DataFileError
from src.expense import Expense
from src.expense_filter import ExpenseFilter
from src.expense_service import ExpenseService
from src.json_expense_repository import JsonExpenseRepository
from src.money import Money
from src.validation_error import ValidationError

BAR_COLOR = '#EF4444'


class ExpenseApp:
    '''Streamlit page for the single-user expense tracker.

    Implements REQ-018 and delegates every rule to the ExpenseService.
    '''

    def __init__(self, service: ExpenseService) -> None:
        '''Create the app with the expense service it renders.

        The private ``_data_error`` attribute holds the message of an
        unreadable data file so that it is reported once at the top of the
        page instead of once per section. Implements REQ-018.
        '''
        self.service: ExpenseService = service
        self._data_error: str | None = None

    def run(self) -> None:
        '''Start the Streamlit page and load the expenses without any login.

        The data file is read once at the top of the page. When it cannot be
        read, its message is shown here and the sections below skip their
        content instead of repeating the same error. Implements REQ-018.
        '''
        st.set_page_config(
            page_title='Personal Expense Tracker',
            page_icon='💰',
            layout='wide',
        )

        self._inject_css()
        self._init_session_state()
        self._check_data_file()
        self._render_header()
        self._render_message()

        self.render_filters()
        self.render_totals(st.session_state.expense_filter)

        columns = st.columns([1, 2], gap='large')
        with columns[0]:
            self.render_add_form()
        with columns[1]:
            if self._data_error is None:
                with st.container(border=True):
                    st.markdown(
                        '<p class="pet-card-title">Transactions</p>',
                        unsafe_allow_html=True,
                    )
                    sort_ascending = st.checkbox(
                        'Oldest first',
                        key='sort_ascending',
                        value=False,
                    )
                    self.render_expense_list(sort_ascending)

    def render_add_form(self) -> None:
        '''Show the add-expense form with date picker and category list.

        Implements REQ-001, REQ-003, REQ-004 and REQ-005.
        '''
        if self._data_error is not None:
            return

        with st.container(border=True):
            st.markdown(
                '<p class="pet-card-title">Add expense</p>',
                unsafe_allow_html=True,
            )

            try:
                categories = self.service.offered_categories()
            except DataFileError:
                return

            form_key = f'add_expense_form_{st.session_state.add_form_version}'
            with st.form(form_key, clear_on_submit=False, border=False):
                amount_text = st.text_input('Amount (CHF)', placeholder='12.50')
                expense_date = st.date_input('Date')
                category = st.selectbox('Category', options=categories)
                custom_category = st.text_input(
                    'Or type a new category',
                    placeholder='e.g. Gifts',
                )
                description = st.text_input('Description (optional)')
                submitted = st.form_submit_button('Add expense')

            if submitted:
                typed_category = custom_category.strip()
                final_category = typed_category if typed_category else category
                self.handle_add_submit(
                    amount_text,
                    expense_date,
                    final_category,
                    description,
                )

    def handle_add_submit(
        self,
        amount_text: str,
        expense_date: date,
        category: str,
        description: str,
    ) -> None:
        '''Forward the submitted form values to the service and show errors.

        Implements REQ-001 and REQ-002.
        '''
        try:
            self.service.add_expense(
                amount_text,
                expense_date,
                category,
                description,
            )
        except ValidationError as exc:
            self._set_message('error', str(exc))
            st.rerun()
            return
        except DataFileError:
            st.rerun()
            return

        st.session_state.add_form_version += 1
        self._set_message('success', 'Expense added.')
        st.rerun()

    def render_expense_list(self, sort_ascending: bool) -> None:
        '''Show amount, date, category and description sorted by date.

        The list is newest first by default; ticking the sort checkbox
        switches it to oldest first. Implements REQ-006.
        '''
        if self._data_error is not None:
            return

        try:
            expenses = self.service.list_expenses(
                st.session_state.expense_filter,
                sort_ascending,
            )
        except ValidationError as exc:
            st.error(str(exc))
            return
        except DataFileError:
            return

        if not expenses:
            st.info(
                'No expenses match the current filter yet. '
                'Add your first expense on the left to see it here.'
            )
            return

        header = st.columns([1.1, 1.1, 2.2, 1.3, 0.85, 0.95], gap='small')
        header[0].markdown(
            '<span class="pet-col-head">Date</span>',
            unsafe_allow_html=True,
        )
        header[1].markdown(
            '<span class="pet-col-head">Category</span>',
            unsafe_allow_html=True,
        )
        header[2].markdown(
            '<span class="pet-col-head">Description</span>',
            unsafe_allow_html=True,
        )
        header[3].markdown(
            '<div class="pet-col-head" style="text-align:right">'
            'Amount (CHF)</div>',
            unsafe_allow_html=True,
        )
        header[4].markdown(
            '<span class="pet-col-head">Edit</span>',
            unsafe_allow_html=True,
        )
        header[5].markdown(
            '<span class="pet-col-head">Delete</span>',
            unsafe_allow_html=True,
        )

        for expense in expenses:
            columns = st.columns([1.1, 1.1, 2.2, 1.3, 0.85, 0.95], gap='small')
            columns[0].markdown(
                f'<div class="pet-cell">{expense.expense_date.isoformat()}</div>',
                unsafe_allow_html=True,
            )
            columns[1].markdown(
                f'<span class="pet-pill">{html.escape(expense.category)}</span>',
                unsafe_allow_html=True,
            )
            description_text = (
                html.escape(expense.description)
                if expense.description
                else '—'
            )
            columns[2].markdown(
                f'<div class="pet-cell">{description_text}</div>',
                unsafe_allow_html=True,
            )
            columns[3].markdown(
                f'<div class="pet-amount">'
                f'{expense.amount.amount:,.2f} CHF</div>',
                unsafe_allow_html=True,
            )

            if columns[4].button('Edit', key=f'edit_{expense.expense_id}'):
                st.session_state.edit_expense_id = expense.expense_id
                st.rerun()
            if columns[5].button('Delete', key=f'delete_{expense.expense_id}'):
                self.handle_delete_request(expense.expense_id)

        edit_expense_id = st.session_state.get('edit_expense_id')
        if edit_expense_id:
            self._render_edit_form(edit_expense_id)

        pending_delete_id = st.session_state.get('pending_delete_id')
        if pending_delete_id:
            self._render_delete_confirmation(pending_delete_id)

    def handle_edit_submit(
        self,
        expense_id: str,
        amount_text: str,
        expense_date: date,
        category: str,
        description: str,
    ) -> None:
        '''Forward an edited expense to the service and show any error.

        Implements REQ-007.
        '''
        try:
            self.service.edit_expense(
                expense_id,
                amount_text,
                expense_date,
                category,
                description,
            )
        except ValidationError as exc:
            self._set_message('error', str(exc))
            st.rerun()
            return
        except DataFileError:
            st.rerun()
            return

        st.session_state.edit_expense_id = None
        self._set_message('success', 'Expense updated.')
        st.rerun()

    def handle_delete_request(self, expense_id: str) -> None:
        '''Ask the user to confirm the deletion.

        Implements REQ-008.
        '''
        st.session_state.pending_delete_id = expense_id
        st.rerun()

    def handle_delete_confirm(self, expense_id: str) -> None:
        '''Delete the expense after confirmation.

        Implements REQ-008.
        '''
        try:
            self.service.delete_expense(expense_id)
        except ValidationError as exc:
            st.session_state.pending_delete_id = None
            self._set_message('error', str(exc))
            st.rerun()
            return
        except DataFileError:
            st.session_state.pending_delete_id = None
            st.rerun()
            return

        st.session_state.pending_delete_id = None
        self._set_message('success', 'Expense deleted.')
        st.rerun()

    def render_filters(self) -> None:
        '''Show the start date, end date and category filter controls.

        Implements REQ-011 and REQ-012.
        '''
        if self._data_error is not None:
            return

        with st.container(border=True):
            st.markdown(
                '<p class="pet-card-title">Filters</p>',
                unsafe_allow_html=True,
            )

            columns = st.columns([1.3, 1, 1, 1.3, 0.8, 0.8], gap='small')
            with columns[0]:
                use_date = st.checkbox(
                    'Filter by date range',
                    key='use_date_filter',
                )
            with columns[1]:
                st.date_input(
                    'Start date',
                    key='filter_start_date',
                    disabled=not use_date,
                )
            with columns[2]:
                st.date_input(
                    'End date',
                    key='filter_end_date',
                    disabled=not use_date,
                )

            try:
                categories = ['All'] + self.service.offered_categories()
            except DataFileError:
                return

            with columns[3]:
                st.selectbox(
                    'Category',
                    options=categories,
                    key='filter_category',
                )
            with columns[4]:
                st.button(
                    'Apply filters',
                    on_click=self._apply_filters_clicked,
                )
            with columns[5]:
                st.button(
                    'Clear filters',
                    on_click=self._clear_filters_clicked,
                )

    def handle_filter_change(
        self,
        start_date: date,
        end_date: date,
        category: str,
    ) -> None:
        '''Validate the range and refresh list, total and breakdown.

        Implements REQ-011, REQ-012 and REQ-013.
        '''
        use_date = bool(st.session_state.get('use_date_filter', False))
        filter_start = start_date if use_date else None
        filter_end = end_date if use_date else None
        filter_category = None if category == 'All' else category

        expense_filter = ExpenseFilter(
            start_date=filter_start,
            end_date=filter_end,
            category=filter_category,
        )

        try:
            expense_filter.validate_range()
        except ValidationError as exc:
            self._set_message('error', str(exc))
            st.rerun()
            return

        st.session_state.expense_filter = expense_filter
        self._set_message('success', 'Filters applied.')

    def render_totals(self, expense_filter: ExpenseFilter) -> None:
        '''Show the total spending and the per-category breakdown.

        Implements REQ-009 and REQ-010.
        '''
        if self._data_error is not None:
            return

        try:
            total: Money = self.service.total_spending(expense_filter)
            breakdown: list[CategoryTotal] = self.service.spending_by_category(
                expense_filter
            )
            expenses: list[Expense] = self.service.list_expenses(
                expense_filter,
                True,
            )
        except ValidationError as exc:
            st.error(str(exc))
            return
        except DataFileError:
            return

        count = len(expenses)

        kpi_columns = st.columns(4, gap='medium')
        with kpi_columns[0]:
            st.metric(
                'Total spending (CHF)',
                total.amount,
                format='%,.2f',
                border=True,
            )
        with kpi_columns[1]:
            st.metric('Number of expenses', count, border=True)
        with kpi_columns[2]:
            if count:
                average = (total.amount / Decimal(count)).quantize(
                    Decimal('0.01'),
                    rounding=ROUND_HALF_UP,
                )
                st.metric(
                    'Average per expense (CHF)',
                    average,
                    format='%,.2f',
                    border=True,
                )
            else:
                st.metric('Average per expense (CHF)', '—', border=True)
        with kpi_columns[3]:
            if breakdown:
                top_total = max(
                    breakdown,
                    key=lambda item: item.total.amount,
                )
                st.metric(
                    f'Top category · {top_total.total.amount:,.2f} CHF',
                    top_total.category,
                    border=True,
                )
            else:
                st.metric('Top category', '—', border=True)

        chart_columns = st.columns(2, gap='medium')
        with chart_columns[0]:
            st.markdown(
                '<p class="pet-card-title">Spending by category</p>',
                unsafe_allow_html=True,
            )
            if len(breakdown) >= 2:
                category_rows = [
                    {
                        'category': item.category,
                        'amount': float(item.total.amount),
                    }
                    for item in sorted(
                        breakdown,
                        key=lambda entry: entry.total.amount,
                        reverse=True,
                    )
                ]
                category_spec = {
                    'height': 260,
                    'padding': {
                        'left': 4,
                        'right': 24,
                        'top': 4,
                        'bottom': 4,
                    },
                    'data': {'values': category_rows},
                    'mark': {
                        'type': 'bar',
                        'color': BAR_COLOR,
                        'cornerRadiusEnd': 4,
                    },
                    'encoding': {
                        'y': {
                            'field': 'category',
                            'type': 'nominal',
                            'sort': '-x',
                            'title': None,
                            'axis': {'labelLimit': 160},
                        },
                        'x': {
                            'field': 'amount',
                            'type': 'quantitative',
                            'title': 'CHF',
                            'axis': {'format': ',.0f'},
                        },
                    },
                }
                st.vega_lite_chart(spec=category_spec, width='stretch')
            elif breakdown:
                only_total = breakdown[0]
                st.info(
                    f'All spending is in {only_total.category}: '
                    f'{only_total.total.amount:,.2f} CHF.'
                )
            else:
                st.info('No expenses match the current filter.')

        with chart_columns[1]:
            st.markdown(
                '<p class="pet-card-title">Spending by month</p>',
                unsafe_allow_html=True,
            )
            monthly: dict[str, Decimal] = {}
            for expense in expenses:
                month_key = expense.expense_date.strftime('%Y-%m')
                monthly[month_key] = (
                    monthly.get(month_key, Decimal('0.00'))
                    + expense.amount.amount
                )

            if len(monthly) >= 2:
                month_rows = [
                    {'month': month, 'amount': float(amount)}
                    for month, amount in sorted(monthly.items())
                ]
                month_spec = {
                    'height': 260,
                    'data': {'values': month_rows},
                    'mark': {
                        'type': 'bar',
                        'color': BAR_COLOR,
                        'cornerRadiusEnd': 4,
                    },
                    'encoding': {
                        'x': {
                            'field': 'month',
                            'type': 'nominal',
                            'title': None,
                            'axis': {'labelAngle': 0},
                        },
                        'y': {
                            'field': 'amount',
                            'type': 'quantitative',
                            'title': 'CHF',
                            'axis': {'format': ',.2f'},
                        },
                    },
                }
                st.vega_lite_chart(spec=month_spec, width='stretch')
            elif monthly:
                only_month, only_amount = next(iter(monthly.items()))
                st.info(
                    f'All spending falls in {only_month}: '
                    f'{only_amount:,.2f} CHF.'
                )
            else:
                st.info('No expenses match the current filter.')

        st.markdown(
            '<p class="pet-card-title">Spending per category</p>',
            unsafe_allow_html=True,
        )
        if breakdown:
            rows = [
                {
                    'Category': item.category,
                    'Total (CHF)': item.total.amount,
                }
                for item in sorted(
                    breakdown,
                    key=lambda entry: entry.total.amount,
                    reverse=True,
                )
            ]
            st.dataframe(
                rows,
                hide_index=True,
                width='stretch',
                column_config={
                    'Total (CHF)': st.column_config.NumberColumn(
                        format='%,.2f'
                    )
                },
            )
        else:
            st.info('No expenses match the current filter.')

    def _apply_filters_clicked(self) -> None:
        '''Read the filter widgets and apply them through the handler.

        Implements REQ-011, REQ-012 and REQ-013.
        '''
        raw_start = st.session_state.get('filter_start_date')
        raw_end = st.session_state.get('filter_end_date')
        category = st.session_state.get('filter_category', 'All')

        start_date = raw_start if isinstance(raw_start, date) else date.min
        end_date = raw_end if isinstance(raw_end, date) else date.max

        self.handle_filter_change(start_date, end_date, category)

    def _clear_filters_clicked(self) -> None:
        '''Reset the filter controls and the active filter.

        Implements REQ-011, REQ-012 and REQ-013.
        '''
        st.session_state.expense_filter = ExpenseFilter()
        st.session_state.use_date_filter = False
        st.session_state.filter_category = 'All'
        self._set_message('success', 'Filters cleared.')

    def _check_data_file(self) -> None:
        '''Read the data file once and remember any read error.

        The message is rendered once at the top of the page by run(); the
        sections then skip their content instead of repeating it.
        Implements REQ-018.
        '''
        self._data_error = None
        try:
            self.service.load_expenses()
        except DataFileError as exc:
            self._data_error = str(exc)

        if self._data_error is not None:
            st.error(self._data_error)

    def _init_session_state(self) -> None:
        '''Initialise the non-widget session state keys used by the app.

        Implements REQ-018.
        '''
        if 'expense_filter' not in st.session_state:
            st.session_state.expense_filter = ExpenseFilter()
        if 'pending_delete_id' not in st.session_state:
            st.session_state.pending_delete_id = None
        if 'edit_expense_id' not in st.session_state:
            st.session_state.edit_expense_id = None
        if 'message' not in st.session_state:
            st.session_state.message = None
        if 'add_form_version' not in st.session_state:
            st.session_state.add_form_version = 0

    def _set_message(self, kind: str, text: str) -> None:
        '''Store a one-shot status message in the session state.

        Implements REQ-018.
        '''
        st.session_state.message = (kind, text)

    def _render_message(self) -> None:
        '''Render and clear the one-shot status message.

        Implements REQ-018.
        '''
        message = st.session_state.get('message')
        if not message:
            return

        kind, text = message
        if kind == 'error':
            st.error(text)
        elif kind == 'success':
            st.success(text)
        else:
            st.info(text)
        st.session_state.message = None

    def _format_money(self, money: Money) -> str:
        '''Format a Money value as an amount with its currency.

        Implements REQ-001, REQ-009 and REQ-010.
        '''
        return f'{money.amount:,.2f} {money.currency}'

    def _find_expense(self, expense_id: str) -> Expense | None:
        '''Return the stored expense with the given id, or None.

        Implements REQ-007 and REQ-008.
        '''
        try:
            expenses = self.service.load_expenses()
        except DataFileError:
            return None

        for expense in expenses:
            if expense.expense_id == expense_id:
                return expense
        return None

    def _render_edit_form(self, expense_id: str) -> None:
        '''Render the edit form for the given expense.

        Implements REQ-007.
        '''
        expense = self._find_expense(expense_id)
        if expense is None:
            st.session_state.edit_expense_id = None
            return

        with st.container(border=True):
            st.markdown(
                '<p class="pet-card-title">Edit expense</p>',
                unsafe_allow_html=True,
            )

            try:
                categories = self.service.offered_categories()
            except DataFileError:
                return

            if expense.category not in categories:
                categories = categories + [expense.category]
            category_index = categories.index(expense.category)

            with st.form(f'edit_expense_form_{expense_id}'):
                amount_text = st.text_input(
                    'Amount (CHF)',
                    value=str(expense.amount.amount),
                )
                expense_date = st.date_input('Date', value=expense.expense_date)
                category = st.selectbox(
                    'Category',
                    options=categories,
                    index=category_index,
                )
                custom_category = st.text_input('Or type a new category')
                description = st.text_input(
                    'Description (optional)',
                    value=expense.description,
                )
                buttons = st.columns(2)
                saved = buttons[0].form_submit_button('Save changes')
                cancelled = buttons[1].form_submit_button('Cancel')

            if saved:
                typed_category = custom_category.strip()
                final_category = typed_category if typed_category else category
                self.handle_edit_submit(
                    expense_id,
                    amount_text,
                    expense_date,
                    final_category,
                    description,
                )
            elif cancelled:
                st.session_state.edit_expense_id = None
                st.rerun()

    def _render_delete_confirmation(self, expense_id: str) -> None:
        '''Render the confirmation prompt for a deletion request.

        Implements REQ-008.
        '''
        expense = self._find_expense(expense_id)
        if expense is None:
            st.session_state.pending_delete_id = None
            return

        with st.container(border=True):
            st.warning(
                'Delete expense '
                f'{expense.expense_date.isoformat()} {expense.category} '
                f'{self._format_money(expense.amount)}?'
            )

            columns = st.columns(2)
            if columns[0].button(
                'Confirm delete',
                key=f'confirm_delete_{expense_id}',
            ):
                self.handle_delete_confirm(expense_id)
            if columns[1].button('Cancel', key=f'cancel_delete_{expense_id}'):
                st.session_state.pending_delete_id = None
                st.rerun()

    def _render_header(self) -> None:
        '''Render the navy header band with the wallet logo and the title.

        Implements REQ-018.
        '''
        st.markdown(
            '<div class="pet-header">'
            '<div class="pet-header-inner">'
            '<svg class="pet-logo" width="42" height="42" viewBox="0 0 24 24" '
            'fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
            '<rect x="2.5" y="6" width="19" height="13" rx="3" fill="#10B981"/>'
            '<path d="M2.5 9.5h19" stroke="#0F172A" stroke-width="1.6"/>'
            '<circle cx="17.5" cy="14.5" r="1.6" fill="#0F172A"/>'
            '</svg>'
            '<div>'
            '<div class="pet-title">Personal Expense Tracker</div>'
            '<p class="pet-caption">Local single-user expense tracker. '
            'No login required.</p>'
            '</div>'
            '</div>'
            '</div>',
            unsafe_allow_html=True,
        )

    def _inject_css(self) -> None:
        '''Inject the single dashboard style block of the page.

        Implements REQ-018.
        '''
        st.markdown(
            '<style>'
            '.stApp { background: #F5F7FA; }'
            '.block-container { padding-top: 3.5rem; padding-bottom: 2rem; '
            'max-width: 1400px; }'
            '.pet-header { background: #0F172A; border-radius: 12px; '
            'padding: 1.1rem 1.4rem; margin-bottom: 1rem; '
            'box-shadow: 0 8px 24px rgba(15, 23, 42, 0.18); }'
            '.pet-header-inner { display: flex; align-items: center; '
            'gap: 0.9rem; }'
            '.pet-logo { flex: 0 0 auto; }'
            '.pet-title { color: #FFFFFF; font-size: 1.55rem; '
            'font-weight: 700; margin: 0; letter-spacing: -0.01em; }'
            '.pet-caption { color: #CBD5E1; font-size: 0.85rem; '
            'margin: 0.15rem 0 0 0; }'
            '.pet-card-title { color: #0F172A; font-size: 1rem; '
            'font-weight: 700; margin: 0 0 0.6rem 0; }'
            'div[data-testid="stMetric"] { background: #FFFFFF; '
            'border: 1px solid #E2E8F0; border-radius: 12px; '
            'box-shadow: 0 4px 14px rgba(15, 23, 42, 0.06); '
            'padding: 0.9rem 1rem; }'
            'div[data-testid="stMetricLabel"] p { color: #64748B; '
            'font-size: 0.78rem; font-weight: 600; '
            'text-transform: uppercase; letter-spacing: 0.04em; }'
            'div[data-testid="stMetricValue"] { color: #0F172A; }'
            'div[data-testid="stVerticalBlockBorderWrapper"] { '
            'background: #FFFFFF; border-radius: 12px; '
            'border: 1px solid #E2E8F0; '
            'box-shadow: 0 4px 14px rgba(15, 23, 42, 0.06); }'
            '.pet-pill { display: inline-block; '
            'background: rgba(16, 185, 129, 0.12); color: #047857; '
            'border: 1px solid rgba(16, 185, 129, 0.35); '
            'border-radius: 999px; padding: 0.1rem 0.6rem; '
            'font-size: 0.78rem; font-weight: 600; '
            'white-space: nowrap; }'
            '.pet-cell { color: #334155; font-size: 0.88rem; '
            'padding-top: 0.25rem; }'
            '.pet-amount { color: #0F172A; font-size: 0.92rem; '
            'font-weight: 700; text-align: right; padding-top: 0.25rem; }'
            '.pet-col-head { color: #64748B; font-size: 0.72rem; '
            'font-weight: 700; text-transform: uppercase; '
            'letter-spacing: 0.05em; }'
            '.stButton > button { border-radius: 8px; }'
            '</style>',
            unsafe_allow_html=True,
        )


def main() -> None:
    '''Build the app dependencies and start the Streamlit page.

    The data file lives in the project folder (the parent folder of src/),
    so the app can be started from the project folder with
    ``python -m streamlit run src/expense_app.py``. Implements REQ-018.
    '''
    data_file = Path(__file__).resolve().parent.parent / 'data' / 'expenses.json'
    repository = JsonExpenseRepository(str(data_file))
    catalog = CategoryCatalog()
    service = ExpenseService(repository, catalog)
    app = ExpenseApp(service)
    app.run()


if __name__ == '__main__':
    main()
