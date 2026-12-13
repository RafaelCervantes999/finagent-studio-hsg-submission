'''JSON file repository for expense persistence.

Implements REQ-014, REQ-015 and REQ-016.
'''

from __future__ import annotations

import json
from pathlib import Path

from src.data_file_error import DataFileError
from src.expense import Expense
from src.expense_repository import ExpenseRepository


class JsonExpenseRepository(ExpenseRepository):
    '''Persist expenses in a JSON file.

    Implements REQ-014, REQ-015 and REQ-016.
    '''

    file_path: str

    def __init__(self, file_path: str = 'data/expenses.json') -> None:
        '''Create a repository bound to the given JSON file path.

        Implements REQ-014.
        '''
        if isinstance(file_path, Path):
            file_path = str(file_path)
        if not isinstance(file_path, str):
            raise TypeError('file_path must be a string')
        if not file_path.strip():
            raise ValueError('file_path must not be empty')
        self.file_path = file_path

    def load_all(self) -> list[Expense]:
        '''Read all expenses from the JSON file.

        Returns an empty list when the file does not exist. Raises
        DataFileError when the file exists but cannot be read or parsed.
        Implements REQ-014, REQ-015 and REQ-016.
        '''
        path = Path(self.file_path)
        if not path.exists():
            return []

        try:
            text = path.read_text(encoding='utf-8')
        except OSError as exc:
            raise DataFileError(
                f'Could not read expense data file {self.file_path}: {exc}',
                self.file_path,
            ) from exc

        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise DataFileError(
                f'Expense data file {self.file_path} contains invalid JSON: {exc}',
                self.file_path,
            ) from exc

        if isinstance(raw, dict):
            raw = raw.get('expenses')
            if raw is None:
                raise DataFileError(
                    f'Expense data file {self.file_path} must contain a list of expenses',
                    self.file_path,
                )

        if not isinstance(raw, list):
            raise DataFileError(
                f'Expense data file {self.file_path} must contain a list of expenses',
                self.file_path,
            )

        expenses: list[Expense] = []
        for index, record in enumerate(raw):
            try:
                expenses.append(Expense.from_record(record))
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise DataFileError(
                    f'Expense data file {self.file_path} is corrupt at entry {index}: {exc}',
                    self.file_path,
                ) from exc
        return expenses

    def save_all(self, expenses: list[Expense]) -> None:
        '''Write all expenses to the JSON file.

        Creates the data folder and file when needed. Refuses to overwrite an
        existing unreadable or corrupt file and raises DataFileError instead.
        Implements REQ-014, REQ-015 and REQ-016.
        '''
        if not isinstance(expenses, list):
            raise TypeError('expenses must be a list')
        for expense in expenses:
            if not isinstance(expense, Expense):
                raise TypeError('expenses must contain only Expense instances')

        path = Path(self.file_path)
        if path.exists():
            self.load_all()

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            records = [expense.to_record() for expense in expenses]
            text = json.dumps(records, indent=2, ensure_ascii=False)
            path.write_text(text, encoding='utf-8')
        except OSError as exc:
            raise DataFileError(
                f'Could not write expense data file {self.file_path}: {exc}',
                self.file_path,
            ) from exc
