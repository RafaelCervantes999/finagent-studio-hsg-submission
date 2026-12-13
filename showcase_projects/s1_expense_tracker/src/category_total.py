'''Per-category spending total.

Implements REQ-010.
'''

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from src.money import Money


@dataclass
class CategoryTotal:
    '''Category name paired with its exact CHF total.

    Implements REQ-010.
    '''

    category: str
    total: Money = field(default_factory=lambda: Money(Decimal('0.00')))

    def __post_init__(self) -> None:
        '''Validate the category name and starting total.

        Implements REQ-010.
        '''
        if not isinstance(self.category, str):
            raise TypeError('category must be a string')
        if not self.category.strip():
            raise ValueError('category must not be empty')
        if not isinstance(self.total, Money):
            raise TypeError('total must be a Money instance')

    def add_amount(self, amount: Money) -> None:
        '''Add one expense amount to this category's running total.

        Implements REQ-010.
        '''
        self.total = self.total.add(amount)
