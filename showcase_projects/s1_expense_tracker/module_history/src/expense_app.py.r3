'''Streamlit user interface for the expense tracker.

Implements REQ-018 and hosts the views that cover REQ-001 to REQ-013.
All business rules are delegated to the ExpenseService held by the app.
'''

from __future__ import annotations

from datetime import date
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


class ExpenseApp:
    '''Streamlit page for the single-user expense tracker.

    Implements REQ-018 and delegates every rule to the ExpenseService.
    '''

    def __init__(self, service: ExpenseService) -> None:
        '''Create the app with the expense service it renders.

        Implements REQ-018.
        '''
        self.service: ExpenseService = service

    def run(self) -> None:
        '''Start the Streamlit page and load the expenses without any login.

        Implements REQ-018.
        '''
        st.set_page_config(
            page_title='Expense Tracker',
            page_icon='💰',
            layout='wide',
        )
        st.title('Expense Tracker')
        st.caption('Local single-user expense tracker. No login required.')

        self._init_session_state()
        self._render_message()

        self.render_filters()
        st.divider()
        self.render_add_form()
        st.divider()

        sort_ascending = st.checkbox(
            'Oldest first',
            key='sort_ascending',
            value=False,
        )
        self.render_expense_list(sort_ascending)
        st.divider()
        self.render_totals(st.session_state.expense_filter)

    def render_add_form(self) -> None:
        '''Show the add-expense form with date picker and category list.

        Implements REQ-001, REQ-003, REQ-004 and REQ-005.
        '''
        st.subheader('Add expense')

        try:
            categories = self.service.offered_categories()
        except DataFileError as exc:
            st.error(str(exc))
            return

        form_key = f'add_expense_form_{st.session_state.add_form_version}'
        with st.form(form_key, clear_on_submit=False):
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
        except (ValidationError, DataFileError) as exc:
            self._set_message('error', str(exc))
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
        st.subheader('Expenses')

        try:
            expenses = self.service.list_expenses(
                st.session_state.expense_filter,
                sort_ascending,
            )
        except (ValidationError, DataFileError) as exc:
            st.error(str(exc))
            return

        if not expenses:
            st.info('No expenses match the current filter.')
            return

        header = st.columns([2, 2, 2, 4, 1, 1])
        header[0].markdown('**Amount**')
        header[1].markdown('**Date**')
        header[2].markdown('**Category**')
        header[3].markdown('**Description**')
        header[4].markdown('**Edit**')
        header[5].markdown('**Delete**')

        for expense in expenses:
            columns = st.columns([2, 2, 2, 4, 1, 1])
            columns[0].write(self._format_money(expense.amount))
            columns[1].write(expense.expense_date.isoformat())
            columns[2].write(expense.category)
            columns[3].write(expense.description or '')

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
        except (ValidationError, DataFileError) as exc:
            self._set_message('error', str(exc))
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
        except (ValidationError, DataFileError) as exc:
            st.session_state.pending_delete_id = None
            self._set_message('error', str(exc))
            st.rerun()
            return

        st.session_state.pending_delete_id = None
        self._set_message('success', 'Expense deleted.')
        st.rerun()

    def render_filters(self) -> None:
        '''Show the start date, end date and category filter controls.

        Implements REQ-011 and REQ-012.
        '''
        st.subheader('Filters')

        first, second, third = st.columns(3)
        with first:
            use_date = st.checkbox('Filter by date range', key='use_date_filter')
        with second:
            st.date_input(
                'Start date',
                key='filter_start_date',
                disabled=not use_date,
            )
        with third:
            st.date_input(
                'End date',
                key='filter_end_date',
                disabled=not use_date,
            )

        try:
            categories = ['All'] + self.service.offered_categories()
        except DataFileError as exc:
            st.error(str(exc))
            return

        st.selectbox('Category', options=categories, key='filter_category')

        apply_column, clear_column = st.columns(2)
        with apply_column:
            st.button('Apply filters', on_click=self._apply_filters_clicked)
        with clear_column:
            st.button('Clear filters', on_click=self._clear_filters_clicked)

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
        st.subheader('Totals')

        try:
            total: Money = self.service.total_spending(expense_filter)
            breakdown: list[CategoryTotal] = self.service.spending_by_category(
                expense_filter
            )
        except (ValidationError, DataFileError) as exc:
            st.error(str(exc))
            return

        st.metric('Total spending', self._format_money(total))

        if not breakdown:
            st.info('No expenses match the current filter.')
            return

        st.write('Spending per category')
        for category_total in breakdown:
            st.write(
                f'{category_total.category}: '
                f'{self._format_money(category_total.total)}'
            )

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
        return f'{money.amount:.2f} {money.currency}'

    def _find_expense(self, expense_id: str) -> Expense | None:
        '''Return the stored expense with the given id, or None.

        Implements REQ-007 and REQ-008.
        '''
        try:
            expenses = self.service.load_expenses()
        except DataFileError as exc:
            st.error(str(exc))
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

        st.subheader('Edit expense')

        try:
            categories = self.service.offered_categories()
        except DataFileError as exc:
            st.error(str(exc))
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
            save_column, cancel_column = st.columns(2)
            saved = save_column.form_submit_button('Save changes')
            cancelled = cancel_column.form_submit_button('Cancel')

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

        st.warning(
            'Delete expense '
            f'{expense.expense_date.isoformat()} {expense.category} '
            f'{self._format_money(expense.amount)}?'
        )

        confirm_column, cancel_column = st.columns(2)
        with confirm_column:
            if st.button('Confirm delete', key=f'confirm_delete_{expense_id}'):
                self.handle_delete_confirm(expense_id)
        with cancel_column:
            if st.button('Cancel', key=f'cancel_delete_{expense_id}'):
                st.session_state.pending_delete_id = None
                st.rerun()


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
