'''Application service for expense use cases.

Implements REQ-001 to REQ-016.
'''

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

from src.category_catalog import CategoryCatalog
from src.category_total import CategoryTotal
from src.expense import Expense
from src.expense_filter import ExpenseFilter
from src.expense_repository import ExpenseRepository
from src.money import Money
from src.validation_error import ValidationError


class ExpenseService:
    '''Application service coordinating validation, filtering and persistence.

    Implements REQ-001 to REQ-016.
    '''

    def __init__(self, repository: ExpenseRepository, catalog: CategoryCatalog) -> None:
        '''Create the service with its repository and category catalogue.

        Implements REQ-004, REQ-014 and REQ-015.
        '''
        self.repository: ExpenseRepository = repository
        self.catalog: CategoryCatalog = catalog

    def add_expense(
        self,
        amount_text: str,
        expense_date: date,
        category: str,
        description: str,
    ) -> Expense:
        '''Validate the amount, build the expense and persist the list.

        Implements REQ-001, REQ-002, REQ-003, REQ-004 and REQ-005.
        '''
        amount = self._parse_amount(amount_text)
        expenses = self.load_expenses()
        expense_id = self._new_expense_id(expenses)

        try:
            expense = Expense(
                expense_id=expense_id,
                amount=amount,
                expense_date=expense_date,
                category=category,
                description=description,
            )
        except (TypeError, ValueError) as exc:
            raise ValidationError(str(exc)) from exc

        expenses.append(expense)
        self.repository.save_all(expenses)
        return expense

    def edit_expense(
        self,
        expense_id: str,
        amount_text: str,
        expense_date: date,
        category: str,
        description: str,
    ) -> Expense:
        '''Apply add-time validation to an existing expense and persist it.

        Implements REQ-007.
        '''
        expenses = self.load_expenses()
        expense = self._find_expense(expenses, expense_id)
        amount = self._parse_amount(amount_text)

        try:
            expense.update_details(amount, expense_date, category, description)
        except (TypeError, ValueError) as exc:
            raise ValidationError(str(exc)) from exc

        self.repository.save_all(expenses)
        return expense

    def delete_expense(self, expense_id: str) -> None:
        '''Remove a confirmed expense and persist the list.

        Implements REQ-008.
        '''
        expenses = self.load_expenses()
        expense = self._find_expense(expenses, expense_id)
        expenses.remove(expense)
        self.repository.save_all(expenses)

    def list_expenses(
        self,
        expense_filter: ExpenseFilter,
        sort_ascending: bool,
    ) -> list[Expense]:
        '''Return the filtered expenses sorted by date.

        Implements REQ-006 and REQ-013.
        '''
        if not isinstance(sort_ascending, bool):
            raise TypeError('sort_ascending must be a bool')

        matching = self._matching_expenses(expense_filter)
        return sorted(
            matching,
            key=lambda expense: expense.expense_date,
            reverse=not sort_ascending,
        )

    def total_spending(self, expense_filter: ExpenseFilter) -> Money:
        '''Return the exact CHF sum over the filtered expenses.

        Implements REQ-009 and REQ-013.
        '''
        total = Money(Decimal('0.00'))
        for expense in self._matching_expenses(expense_filter):
            total = total.add(expense.amount)
        return total

    def spending_by_category(
        self,
        expense_filter: ExpenseFilter,
    ) -> list[CategoryTotal]:
        '''Return per-category exact totals, omitting empty categories.

        Implements REQ-010 and REQ-013.
        '''
        totals: dict[str, CategoryTotal] = {}

        for expense in self._matching_expenses(expense_filter):
            category_total = totals.get(expense.category)
            if category_total is None:
                category_total = CategoryTotal(expense.category)
                totals[expense.category] = category_total
            category_total.add_amount(expense.amount)

        return list(totals.values())

    def offered_categories(self) -> list[str]:
        '''Return defaults plus custom categories present in stored data.

        Implements REQ-004 and REQ-012.
        '''
        return self.catalog.offered_categories(self.load_expenses())

    def load_expenses(self) -> list[Expense]:
        '''Load stored expenses, empty when missing and DataFileError when corrupt.

        Implements REQ-014, REQ-015 and REQ-016.
        '''
        return list(self.repository.load_all())

    @staticmethod
    def _parse_amount(amount_text: str) -> Money:
        '''Parse and validate a user-entered CHF amount.

        Implements REQ-002.
        '''
        if not isinstance(amount_text, str):
            raise ValidationError('Amount must be a valid decimal number')

        try:
            return Money.from_string(amount_text, 'CHF')
        except (TypeError, ValueError) as exc:
            raise ValidationError(str(exc)) from exc

    @staticmethod
    def _new_expense_id(expenses: list[Expense]) -> str:
        '''Return an expense id that is not already used.

        Implements REQ-001.
        '''
        existing_ids = {expense.expense_id for expense in expenses}

        while True:
            candidate = uuid4().hex
            if candidate not in existing_ids:
                return candidate

    @staticmethod
    def _find_expense(expenses: list[Expense], expense_id: str) -> Expense:
        '''Return the expense with the given id or raise ValidationError.

        Implements REQ-007 and REQ-008.
        '''
        if not isinstance(expense_id, str):
            raise ValidationError('expense_id must be a string')

        for expense in expenses:
            if expense.expense_id == expense_id:
                return expense

        raise ValidationError(f'No expense found with id {expense_id}')

    @staticmethod
    def _validated_filter(expense_filter: ExpenseFilter) -> ExpenseFilter:
        '''Validate the filter type and its date range.

        Implements REQ-011 and REQ-013.
        '''
        if expense_filter is None:
            expense_filter = ExpenseFilter()

        if not isinstance(expense_filter, ExpenseFilter):
            raise TypeError('expense_filter must be an ExpenseFilter instance')

        expense_filter.validate_range()
        return expense_filter

    def _matching_expenses(self, expense_filter: ExpenseFilter) -> list[Expense]:
        '''Return the stored expenses matching the validated filter.

        Implements REQ-011, REQ-012 and REQ-013.
        '''
        filter_obj = self._validated_filter(expense_filter)
        return [
            expense
            for expense in self.load_expenses()
            if filter_obj.matches(expense)
        ]
