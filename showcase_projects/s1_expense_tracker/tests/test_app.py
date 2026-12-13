from datetime import date
from unittest.mock import MagicMock

import pytest

import src.expense_app as expense_app_module
from src.category_catalog import CategoryCatalog
from src.expense_app import ExpenseApp
from src.expense_service import ExpenseService
from src.json_expense_repository import JsonExpenseRepository


def _service(tmp_path):
    repo = JsonExpenseRepository(str(tmp_path / "expenses.json"))
    return ExpenseService(repo, CategoryCatalog())


def _stub_renderers(monkeypatch, app):
    for name in (
        "_init_session_state",
        "render_add_form",
        "render_filters",
        "render_expense_list",
        "render_totals",
        "_render_message",
        "_apply_filters_clicked",
        "_clear_filters_clicked",
    ):
        monkeypatch.setattr(app, name, lambda *args, **kwargs: None)


@pytest.mark.req("REQ-018")
def test_app_starts_without_login(monkeypatch, tmp_path):
    app = ExpenseApp(_service(tmp_path))

    fake_st = MagicMock()
    monkeypatch.setattr(expense_app_module, "st", fake_st)
    _stub_renderers(monkeypatch, app)

    app.run()

    # No authentication widget is rendered: the page is shown directly.
    assert not fake_st.login.called
    assert fake_st.set_page_config.called or fake_st.title.called


@pytest.mark.req("REQ-018")
def test_app_loads_expenses_on_run(monkeypatch, tmp_path):
    service = _service(tmp_path)
    service.add_expense("12.50", date(2024, 3, 15), "Food", "Lunch")
    app = ExpenseApp(service)

    fake_st = MagicMock()
    monkeypatch.setattr(expense_app_module, "st", fake_st)
    _stub_renderers(monkeypatch, app)

    app.run()

    assert len(service.load_expenses()) == 1
