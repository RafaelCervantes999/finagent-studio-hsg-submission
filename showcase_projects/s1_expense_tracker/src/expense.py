'''Expense entity.

Implements REQ-001, REQ-003, REQ-005, REQ-007 and REQ-014.
'''

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from src.money import Money


@dataclass
class Expense:
    '''A single expense entry.

    Implements REQ-001, REQ-003, REQ-005, REQ-007 and REQ-014.
    '''

    expense_id: str
    amount: Money
    expense_date: date
    category: str
    description: str = ''

    def __post_init__(self) -> None:
        '''Validate the initial field values.

        Implements REQ-001, REQ-003 and REQ-005.
        '''
        if not isinstance(self.expense_id, str):
            raise TypeError('expense_id must be a string')
        self.description = self._validated_description(
            self.amount, self.expense_date, self.category, self.description
        )

    def update_details(
        self,
        amount: Money,
        expense_date: date,
        category: str,
        description: str,
    ) -> None:
        '''Replace the editable details of the expense.

        Validation happens before any field is changed so that a rejected edit
        leaves the stored expense untouched. Implements REQ-001, REQ-005 and
        REQ-007.
        '''
        normalised_description = self._validated_description(
            amount, expense_date, category, description
        )
        self.amount = amount
        self.expense_date = expense_date
        self.category = category
        self.description = normalised_description

    def to_record(self) -> dict[str, object]:
        '''Return a JSON-ready representation of the expense.

        The amount is stored as a two-decimal string and the date as an ISO
        date string. Implements REQ-014.
        '''
        return {
            'expense_id': self.expense_id,
            'amount': f'{self.amount.amount:.2f}',
            'currency': self.amount.currency,
            'expense_date': self.expense_date.isoformat(),
            'category': self.category,
            'description': self.description,
        }

    @classmethod
    def from_record(cls, record: dict[str, object]) -> Expense:
        '''Rebuild an expense from a stored JSON record.

        Implements REQ-014.
        '''
        if not isinstance(record, dict):
            raise TypeError('record must be a dictionary')

        expense_id = record['expense_id']
        if not isinstance(expense_id, str):
            raise TypeError('expense_id must be a string')

        category = record['category']
        if not isinstance(category, str):
            raise TypeError('category must be a string')

        description = record.get('description', '')
        if description is None:
            description = ''
        if not isinstance(description, str):
            raise TypeError('description must be a string')

        currency = record.get('currency', 'CHF')
        if not isinstance(currency, str):
            raise TypeError('currency must be a string')

        amount_value = record['amount']
        if isinstance(amount_value, str):
            text = amount_value.strip()
            upper_text = text.upper()
            if upper_text.endswith(' CHF'):
                text = text[:-4].strip()
            elif upper_text.endswith('CHF'):
                text = text[:-3].strip()
            try:
                amount_decimal = Decimal(text)
            except InvalidOperation as exc:
                raise ValueError('amount must be a valid decimal number') from exc
        elif isinstance(amount_value, Decimal):
            amount_decimal = amount_value
        else:
            raise TypeError('amount must be a string or Decimal')

        date_value = record.get('expense_date')
        if date_value is None:
            date_value = record.get('date')
        if date_value is None:
            raise KeyError('expense_date')
        if isinstance(date_value, date):
            expense_date = date_value
        elif isinstance(date_value, str):
            expense_date = date.fromisoformat(date_value)
        else:
            raise TypeError('expense_date must be an ISO date string')

        return cls(
            expense_id=expense_id,
            amount=Money(amount_decimal, currency),
            expense_date=expense_date,
            category=category,
            description=description,
        )

    @staticmethod
    def _validated_description(
        amount: Money,
        expense_date: date,
        category: str,
        description: str | None,
    ) -> str:
        '''Validate editable fields and return the normalised description.

        Implements REQ-001, REQ-003, REQ-005 and REQ-007.
        '''
        if not isinstance(amount, Money):
            raise TypeError('amount must be a Money instance')
        if not isinstance(expense_date, date):
            raise TypeError('expense_date must be a date')
        if not isinstance(category, str):
            raise TypeError('category must be a string')
        if not category.strip():
            raise ValueError('category must not be empty')
        if description is None:
            return ''
        if not isinstance(description, str):
            raise TypeError('description must be a string')
        return description
