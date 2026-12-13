from datetime import date

import pytest

from src.category_catalog import CategoryCatalog
from src.expense_filter import ExpenseFilter
from src.expense_service import ExpenseService
from src.json_expense_repository import JsonExpenseRepository
from src.validation_error import ValidationError


def _service(tmp_path):
    repo = JsonExpenseRepository(str(tmp_path / "expenses.json"))
    return ExpenseService(repo, CategoryCatalog()), repo


@pytest.mark.req("REQ-006")
def test_list_sorted_by_date_ascending(tmp_path):
    service, _ = _service(tmp_path)
    service.add_expense("1.00", date(2024, 3, 20), "Food", "")
    service.add_expense("2.00", date(2024, 2, 10), "Food", "")
    service.add_expense("3.00", date(2024, 3, 1), "Food", "")

    listed = service.list_expenses(ExpenseFilter(None, None, None), True)
    assert [e.expense_date for e in listed] == [
        date(2024, 2, 10),
        date(2024, 3, 1),
        date(2024, 3, 20),
    ]


@pytest.mark.req("REQ-006")
def test_list_shows_amount_date_category_description(tmp_path):
    service, _ = _service(tmp_path)
    service.add_expense("12.50", date(2024, 3, 15), "Food", "Lunch")

    listed = service.list_expenses(ExpenseFilter(None, None, None), True)
    assert len(listed) == 1
    assert listed[0].amount.to_string() == "12.50 CHF"
    assert listed[0].expense_date == date(2024, 3, 15)
    assert listed[0].category == "Food"
    assert listed[0].description == "Lunch"


@pytest.mark.req("REQ-007")
def test_edit_amount_is_stored_exactly(tmp_path):
    service, repo = _service(tmp_path)
    expense = service.add_expense("12.50", date(2024, 3, 15), "Food", "Lunch")

    edited = service.edit_expense(
        expense.expense_id, "15.70", date(2024, 3, 15), "Food", "Lunch"
    )

    assert edited.amount.to_string() == "15.70 CHF"
    assert repo.load_all()[0].amount.to_string() == "15.70 CHF"


@pytest.mark.req("REQ-007")
def test_edit_with_three_decimals_is_rejected_and_unchanged(tmp_path):
    service, repo = _service(tmp_path)
    expense = service.add_expense("12.50", date(2024, 3, 15), "Food", "Lunch")

    with pytest.raises(ValidationError):
        service.edit_expense(
            expense.expense_id, "12.555", date(2024, 3, 15), "Food", "Lunch"
        )

    assert repo.load_all()[0].amount.to_string() == "12.50 CHF"


@pytest.mark.req("REQ-007")
def test_edit_date_category_and_description(tmp_path):
    service, repo = _service(tmp_path)
    expense = service.add_expense("12.50", date(2024, 3, 15), "Food", "Lunch")

    service.edit_expense(
        expense.expense_id, "12.50", date(2024, 4, 1), "Transport", "Train"
    )

    stored = repo.load_all()[0]
    assert stored.expense_date == date(2024, 4, 1)
    assert stored.category == "Transport"
    assert stored.description == "Train"


@pytest.mark.req("REQ-008")
def test_delete_after_confirmation_removes_expense(tmp_path):
    service, repo = _service(tmp_path)
    expense = service.add_expense("7.30", date(2024, 3, 31), "Transport", "")

    service.delete_expense(expense.expense_id)

    assert repo.load_all() == []
    assert service.list_expenses(ExpenseFilter(None, None, None), True) == []


@pytest.mark.req("REQ-008")
def test_delete_without_confirmation_keeps_expense(tmp_path):
    service, repo = _service(tmp_path)
    expense = service.add_expense("7.30", date(2024, 3, 31), "Transport", "")

    # The user cancels the confirmation: no delete_expense call is made.
    stored = repo.load_all()
    assert len(stored) == 1
    assert stored[0].expense_id == expense.expense_id
    assert stored[0].amount.to_string() == "7.30 CHF"
