from datetime import date

import pytest

from src.data_file_error import DataFileError
from src.expense import Expense
from src.json_expense_repository import JsonExpenseRepository
from src.money import Money


def _expense(
    expense_id="e1",
    amount="12.50",
    expense_date=date(2024, 3, 15),
    category="Food",
    description="Lunch",
):
    return Expense(
        expense_id,
        Money.from_string(amount, "CHF"),
        expense_date,
        category,
        description,
    )


@pytest.mark.req("REQ-014")
def test_expenses_survive_restart(tmp_path):
    path = tmp_path / "expenses.json"
    JsonExpenseRepository(str(path)).save_all([_expense()])

    reloaded = JsonExpenseRepository(str(path)).load_all()
    assert len(reloaded) == 1
    assert reloaded[0].amount.to_string() == "12.50 CHF"
    assert reloaded[0].expense_date == date(2024, 3, 15)
    assert reloaded[0].category == "Food"


@pytest.mark.req("REQ-014")
def test_default_file_path_is_data_expenses_json():
    assert JsonExpenseRepository().file_path == "data/expenses.json"


@pytest.mark.req("REQ-015")
def test_missing_file_starts_empty_without_error(tmp_path):
    path = tmp_path / "expenses.json"
    repo = JsonExpenseRepository(str(path))

    assert repo.load_all() == []
    assert not path.exists()


@pytest.mark.req("REQ-015")
def test_file_is_created_on_first_save(tmp_path):
    path = tmp_path / "expenses.json"
    repo = JsonExpenseRepository(str(path))

    repo.save_all(
        [
            _expense(
                amount="7.30",
                expense_date=date(2024, 3, 31),
                category="Transport",
                description="",
            )
        ]
    )

    assert path.exists()
    stored = repo.load_all()
    assert len(stored) == 1
    assert stored[0].amount.to_string() == "7.30 CHF"
    assert stored[0].category == "Transport"


@pytest.mark.req("REQ-016")
def test_corrupt_file_is_reported_and_preserved_on_load(tmp_path):
    path = tmp_path / "expenses.json"
    path.write_text("{ this is not valid json")
    before = path.read_text()

    with pytest.raises(DataFileError) as excinfo:
        JsonExpenseRepository(str(path)).load_all()

    assert str(excinfo.value)
    assert path.read_text() == before


@pytest.mark.req("REQ-016")
def test_corrupt_file_is_not_overwritten_on_save(tmp_path):
    path = tmp_path / "expenses.json"
    path.write_text("{ this is not valid json")
    before = path.read_text()

    with pytest.raises(DataFileError) as excinfo:
        JsonExpenseRepository(str(path)).save_all([_expense()])

    assert str(excinfo.value)
    assert path.read_text() == before
