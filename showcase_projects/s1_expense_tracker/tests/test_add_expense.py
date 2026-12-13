from datetime import date

import pytest

from src.category_catalog import CategoryCatalog
from src.expense_service import ExpenseService
from src.json_expense_repository import JsonExpenseRepository
from src.validation_error import ValidationError


def _service(tmp_path):
    repo = JsonExpenseRepository(str(tmp_path / "expenses.json"))
    return ExpenseService(repo, CategoryCatalog()), repo


@pytest.mark.req("REQ-001")
def test_add_expense_stores_amount_date_category_description(tmp_path):
    service, repo = _service(tmp_path)
    expense = service.add_expense("12.50", date(2024, 3, 15), "Food", "Lunch")

    assert expense.amount.to_string() == "12.50 CHF"
    assert expense.expense_date == date(2024, 3, 15)
    assert expense.category == "Food"
    assert expense.description == "Lunch"

    stored = repo.load_all()
    assert len(stored) == 1
    assert stored[0].amount.to_string() == "12.50 CHF"
    assert stored[0].expense_date == date(2024, 3, 15)
    assert stored[0].category == "Food"
    assert stored[0].description == "Lunch"


@pytest.mark.req("REQ-001")
def test_added_expense_is_visible_when_list_is_reopened(tmp_path):
    service, _ = _service(tmp_path)
    service.add_expense("12.50", date(2024, 3, 15), "Food", "Lunch")

    reloaded = service.load_expenses()
    assert len(reloaded) == 1
    assert reloaded[0].amount.to_string() == "12.50 CHF"
    assert reloaded[0].expense_date == date(2024, 3, 15)
    assert reloaded[0].category == "Food"
    assert reloaded[0].description == "Lunch"


@pytest.mark.req("REQ-002")
def test_add_expense_normalises_one_decimal_amount(tmp_path):
    service, repo = _service(tmp_path)
    service.add_expense("12.5", date(2024, 3, 15), "Food", "Lunch")
    assert repo.load_all()[0].amount.to_string() == "12.50 CHF"


@pytest.mark.req("REQ-002")
def test_add_expense_rejects_three_decimals(tmp_path):
    service, repo = _service(tmp_path)
    with pytest.raises(ValidationError):
        service.add_expense("12.555", date(2024, 3, 15), "Food", "Lunch")
    assert repo.load_all() == []


@pytest.mark.req("REQ-002")
def test_add_expense_rejects_zero_and_negative(tmp_path):
    service, repo = _service(tmp_path)
    for bad in ("0.00", "-5.00"):
        with pytest.raises(ValidationError):
            service.add_expense(bad, date(2024, 3, 15), "Food", "Lunch")
    assert repo.load_all() == []


@pytest.mark.req("REQ-003")
def test_add_expense_keeps_picked_date(tmp_path):
    service, repo = _service(tmp_path)
    service.add_expense("12.50", date(2024, 3, 15), "Food", "Lunch")
    assert repo.load_all()[0].expense_date == date(2024, 3, 15)


@pytest.mark.req("REQ-003")
def test_add_expense_accepts_future_date(tmp_path):
    service, repo = _service(tmp_path)
    service.add_expense("12.50", date(2024, 12, 31), "Food", "Future")
    assert repo.load_all()[0].expense_date == date(2024, 12, 31)


@pytest.mark.req("REQ-004")
def test_offered_categories_are_defaults_plus_stored_custom(tmp_path):
    service, _ = _service(tmp_path)
    service.add_expense("1.00", date(2024, 3, 1), "Pets", "")

    assert service.offered_categories() == [
        "Food",
        "Transport",
        "Housing",
        "Utilities",
        "Entertainment",
        "Health",
        "Other",
        "Pets",
    ]


@pytest.mark.req("REQ-004")
def test_new_custom_category_is_offered_next_time(tmp_path):
    service, repo = _service(tmp_path)
    service.add_expense("1.00", date(2024, 3, 1), "Gifts", "")

    assert repo.load_all()[0].category == "Gifts"
    assert "Gifts" in service.offered_categories()


@pytest.mark.req("REQ-005")
def test_expense_can_be_saved_without_description(tmp_path):
    service, repo = _service(tmp_path)
    service.add_expense("7.30", date(2024, 3, 31), "Transport", "")
    assert repo.load_all()[0].description == ""
