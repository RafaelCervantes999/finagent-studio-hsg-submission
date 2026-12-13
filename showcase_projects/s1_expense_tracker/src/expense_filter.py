'''Expense filter value object.

Implements REQ-011, REQ-012 and REQ-013.
'''

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from src.expense import Expense
from src.validation_error import ValidationError


@dataclass
class ExpenseFilter:
    '''Inclusive date-range and category filter.

    A single filter object is shared by the expense list, the total spending
    and the per-category breakdown so that all three are computed from the
    same filtered set. Implements REQ-011, REQ-012 and REQ-013.
    '''

    start_date: date | None = None
    end_date: date | None = None
    category: str | None = None

    def __post_init__(self) -> None:
        '''Type-check and normalise the filter criteria.

        A blank category is treated as "no category filter". The date range
        itself is not checked here; call validate_range for that.
        Implements REQ-011 and REQ-012.
        '''
        if self.start_date is not None and not isinstance(self.start_date, date):
            raise TypeError('start_date must be a date or None')
        if self.end_date is not None and not isinstance(self.end_date, date):
            raise TypeError('end_date must be a date or None')
        if self.category is not None:
            if not isinstance(self.category, str):
                raise TypeError('category must be a string or None')
            stripped_category = self.category.strip()
            self.category = stripped_category if stripped_category else None

    def matches(self, expense: Expense) -> bool:
        '''Return True when the expense satisfies every active criterion.

        The start date and the end date are both inclusive; a criterion that
        is not set does not restrict the result. Implements REQ-011, REQ-012
        and REQ-013.
        '''
        if not isinstance(expense, Expense):
            raise TypeError('expense must be an Expense instance')

        if self.start_date is not None and expense.expense_date < self.start_date:
            return False
        if self.end_date is not None and expense.expense_date > self.end_date:
            return False
        if self.category is not None and expense.category != self.category:
            return False
        return True

    def validate_range(self) -> None:
        '''Raise a ValidationError when start_date is later than end_date.

        Implements REQ-011.
        '''
        if self.start_date is not None and self.end_date is not None:
            if self.start_date > self.end_date:
                raise ValidationError(
                    'start_date '
                    f'{self.start_date.isoformat()} must not be later than '
                    f'end_date {self.end_date.isoformat()}'
                )

    def is_active(self) -> bool:
        '''Return True when at least one filter criterion is set.

        Implements REQ-013.
        '''
        return (
            self.start_date is not None
            or self.end_date is not None
            or self.category is not None
        )
