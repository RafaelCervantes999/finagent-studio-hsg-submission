'''Repository interface for expense persistence.

This module defines the persistence boundary used by the service layer so that
no upper layer depends on the concrete JSON file format. Concrete storage
backends (for example the JSON file repository) realise this interface.

Implements REQ-014, REQ-015 and REQ-016.
'''

from __future__ import annotations

from abc import ABC, abstractmethod

from src.expense import Expense


class ExpenseRepository(ABC):
    '''Persistence boundary for the full list of expenses.

    Implementations must read every stored expense and write the complete
    expense list back to their storage medium. A missing storage medium is
    treated as an empty list, while an unreadable or corrupt storage medium
    must be reported through ``DataFileError`` and must never be overwritten.

    Implements REQ-014, REQ-015 and REQ-016.
    '''

    @abstractmethod
    def load_all(self) -> list[Expense]:
        '''Read all stored expenses.

        Returns an empty list when no storage medium exists yet, so that the
        application starts empty without showing an error. Raises
        ``DataFileError`` when the storage medium exists but cannot be read or
        parsed.

        Implements REQ-014, REQ-015 and REQ-016.
        '''
        raise NotImplementedError(
            'ExpenseRepository.load_all must be implemented by a concrete repository'
        )

    @abstractmethod
    def save_all(self, expenses: list[Expense]) -> None:
        '''Write the full expense list.

        Creates the storage medium when it does not exist yet and replaces its
        content with the given expenses otherwise. Raises ``DataFileError``
        when the existing storage medium is unreadable or corrupt, in which
        case the stored content is left unchanged.

        Implements REQ-014, REQ-015 and REQ-016.
        '''
        raise NotImplementedError(
            'ExpenseRepository.save_all must be implemented by a concrete repository'
        )
