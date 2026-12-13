'''Category catalogue for expense categories.

Implements REQ-004 and REQ-012.
'''

from __future__ import annotations

from src.expense import Expense


class CategoryCatalog:
    '''Provides the category choices offered by the application.

    The catalogue always contains the seven default categories plus every
    custom category name already used by a stored expense. Implements REQ-004
    and REQ-012.
    '''

    DEFAULT_CATEGORY_NAMES: tuple[str, ...] = (
        'Food',
        'Transport',
        'Housing',
        'Utilities',
        'Entertainment',
        'Health',
        'Other',
    )

    default_categories: list[str] = list(DEFAULT_CATEGORY_NAMES)

    def __init__(self) -> None:
        '''Create a catalogue with an independent copy of the defaults.

        Implements REQ-004.
        '''
        self.default_categories = list(type(self).default_categories)

    def offered_categories(self, expenses: list[Expense]) -> list[str]:
        '''Return the default categories followed by custom stored categories.

        Defaults keep their fixed order. Custom category names are appended in
        the order they first appear in expenses and are de-duplicated.
        Implements REQ-004 and REQ-012.
        '''
        offered = list(self.default_categories)
        seen = set(offered)

        for expense in expenses:
            category = expense.category
            if category not in seen:
                offered.append(category)
                seen.add(category)

        return offered

    def is_known(self, name: str, expenses: list[Expense]) -> bool:
        '''Return whether name is a default or already used category.

        Implements REQ-004.
        '''
        return name in self.offered_categories(expenses)
