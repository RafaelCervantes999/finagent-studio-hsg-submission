from datetime import date

import pytest

from src.category_catalog import CategoryCatalog
from src.expense import Expense
from src.expense_filter import ExpenseFilter
from src.expense_service import ExpenseService
from src.json_expense_repository import JsonExpenseRepository
from src.money import Money
from src.validation_error import ValidationError


def _service(tmp_path):
    repo = JsonExpenseRepository(str(tmp_path / "expenses.json"))
    return ExpenseService(repo, CategoryCatalog()), repo


def _expense(expense_date=date(2024, 3, 15), category="Food"):
    return Expense(
        "e1", Money.from_string("12.50", "CHF"), expense_date, category, ""
    )


def _three_expenses(tmp_path):
    service, _ = _service(tmp_path)
    service.add_expense("10.00", date(2024, 3, 1), "Food", "")
    service.add_expense("5.70", date(2024, 3, 15), "Food", "")
    service.add_expense("7.30", date(2024, 3, 31), "Transport", "")
    return service


@pytest.mark.req("REQ-009")
def test_total_spending_without_filter(tmp_path):
    service = _three_expenses(tmp_path)
    total = service.total_spending(ExpenseFilter(None, None, None))
    assert total.to_string() == "23.00 CHF"


@pytest.mark.req("REQ-009")
def test_total_spending_with_food_filter(tmp_path):
    service = _three_expenses(tmp_path)
    total = service.total_spending(ExpenseFilter(None, None, "Food"))
    assert total.to_string() == "15.70 CHF"


@pytest.mark.req("REQ-009")
def test_total_spending_with_transport_filter(tmp_path):
    service = _three_expenses(tmp_path)
    total = service.total_spending(ExpenseFilter(None, None, "Transport"))
    assert total.to_string() == "7.30 CHF"


@pytest.mark.req("REQ-010")
def test_spending_by_category_without_filter(tmp_path):
    service = _three_expenses(tmp_path)
    totals = {
        item.category: item.total.to_string()
        for item in service.spending_by_category(ExpenseFilter(None, None, None))
    }
    assert totals == {"Food": "15.70 CHF", "Transport": "7.30 CHF"}
    assert "Health" not in totals


@pytest.mark.req("REQ-010")
def test_spending_by_category_with_transport_filter(tmp_path):
    service = _three_expenses(tmp_path)
    totals = {
        item.category: item.total.to_string()
        for item in service.spending_by_category(
            ExpenseFilter(None, None, "Transport")
        )
    }
    assert totals == {"Transport": "7.30 CHF"}


@pytest.mark.req("REQ-011")
def test_date_range_filter_is_inclusive():
    expense_filter = ExpenseFilter(date(2024, 3, 1), date(2024, 3, 31), None)

    assert expense_filter.matches(_expense(expense_date=date(2024, 3, 1)))
    assert expense_filter.matches(_expense(expense_date=date(2024, 3, 31)))
    assert not expense_filter.matches(_expense(expense_date=date(2024, 4, 1)))


@pytest.mark.req("REQ-011")
def test_date_range_filter_lists_only_included_dates(tmp_path):
    service, _ = _service(tmp_path)
    service.add_expense("1.00", date(2024, 3, 1), "Food", "")
    service.add_expense("2.00", date(2024, 3, 31), "Food", "")
    service.add_expense("3.00", date(2024, 4, 1), "Food", "")

    listed = service.list_expenses(
        ExpenseFilter(date(2024, 3, 1), date(2024, 3, 31), None), True
    )
    assert [e.expense_date for e in listed] == [date(2024, 3, 1), date(2024, 3, 31)]


@pytest.mark.req("REQ-011")
def test_inverted_date_range_is_rejected():
    with pytest.raises(ValidationError):
        ExpenseFilter(date(2024, 4, 1), date(2024, 3, 1), None).validate_range()


@pytest.mark.req("REQ-012")
def test_category_filter_matches_only_that_category():
    expense_filter = ExpenseFilter(None, None, "Transport")

    assert expense_filter.matches(_expense(category="Transport"))
    assert not expense_filter.matches(_expense(category="Food"))


@pytest.mark.req("REQ-012")
def test_category_filter_offers_custom_categories(tmp_path):
    service, _ = _service(tmp_path)
    service.add_expense("1.00", date(2024, 3, 1), "Pets", "")

    offered = service.offered_categories()
    assert "Food" in offered
    assert "Transport" in offered
    assert "Pets" in offered


@pytest.mark.req("REQ-012")
def test_category_filter_lists_only_matching_expenses(tmp_path):
    service, _ = _service(tmp_path)
    service.add_expense("1.00", date(2024, 3, 1), "Food", "")
    service.add_expense("2.00", date(2024, 3, 2), "Transport", "")

    listed = service.list_expenses(ExpenseFilter(None, None, "Transport"), True)
    assert [e.category for e in listed] == ["Transport"]


@pytest.mark.req("REQ-013")
def test_combined_filters_drive_list_total_and_breakdown(tmp_path):
    service, _ = _service(tmp_path)
    service.add_expense("10.00", date(2024, 3, 1), "Food", "")
    service.add_expense("5.70", date(2024, 3, 15), "Food", "")
    service.add_expense("7.30", date(2024, 4, 5), "Transport", "")

    expense_filter = ExpenseFilter(date(2024, 3, 1), date(2024, 3, 31), "Food")

    listed = service.list_expenses(expense_filter, True)
    assert [e.amount.to_string() for e in listed] == ["10.00 CHF", "5.70 CHF"]

    assert service.total_spending(expense_filter).to_string() == "15.70 CHF"

    breakdown = {
        item.category: item.total.to_string()
        for item in service.spending_by_category(expense_filter)
    }
    assert breakdown == {"Food": "15.70 CHF"}
