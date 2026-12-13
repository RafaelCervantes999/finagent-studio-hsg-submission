"""REQ-012: deterministic rule-based forecast."""

import ast
import inspect
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.account_repository import AccountRepository
from src.ar_item import ArItem
from src.ar_item_repository import ArItemRepository
from src.bank_account import BankAccount
from src.database import Database
from src.forecast_service import ForecastService
from src.fx_rate import FxRate
from src.fx_service import FxService
from src.mock_fx_rate_provider import MockFxRateProvider
from src.money import Money
from src.scheduled_flow import ScheduledFlow
from src.scheduled_flow_repository import ScheduledFlowRepository

AS_OF = date(2026, 3, 15)


def make_services(tmp_path):
    db = Database(str(tmp_path / "test.db"))
    db.initialize_schema()
    account_repo = AccountRepository(db)
    ar_repo = ArItemRepository(db)
    flow_repo = ScheduledFlowRepository(db)
    fx_service = FxService(
        MockFxRateProvider(
            [
                FxRate("USD/CHF", Decimal("0.8815"), AS_OF, "test"),
                FxRate("EUR/CHF", Decimal("0.9412"), AS_OF, "test"),
                FxRate("CHF/CHF", Decimal("1"), AS_OF, "test"),
            ]
        )
    )
    forecast_service = ForecastService(account_repo, ar_repo, flow_repo, fx_service)
    return account_repo, ar_repo, flow_repo, forecast_service


def add_account(repo, account_id="acc-1", currency="CHF", amount="0.00"):
    account = BankAccount(
        account_id=account_id,
        name="Main",
        bank="Bank",
        currency=currency,
        balance=Money(Decimal(amount), currency),
        balance_date=AS_OF,
    )
    repo.save(account)
    return account


def add_ar_item(repo, ar_item_id, currency, amount, receipt_date):
    item = ArItem(
        ar_item_id=ar_item_id,
        customer="Customer",
        invoice_id="INV-" + ar_item_id,
        currency=currency,
        amount=Money(Decimal(amount), currency),
        expected_receipt_date=receipt_date,
    )
    repo.save_many([item])
    return item


def add_flow(repo, flow_id, currency, amount, flow_date, direction):
    flow = ScheduledFlow(
        flow_id=flow_id,
        description="Flow " + flow_id,
        account_id="acc-1",
        currency=currency,
        amount=Money(Decimal(amount), currency),
        flow_date=flow_date,
        direction=direction,
    )
    repo.save(flow)
    return flow


def seed_full_example(account_repo, ar_repo, flow_repo):
    add_account(account_repo, amount="24437.10")
    add_ar_item(ar_repo, "ar-usd", "USD", "10000.00", date(2026, 3, 20))
    add_ar_item(ar_repo, "ar-chf", "CHF", "20000.00", date(2026, 4, 10))
    add_flow(flow_repo, "flow-eur", "EUR", "3000.00", date(2026, 5, 1), "inflow")
    add_flow(flow_repo, "flow-chf", "CHF", "5000.00", date(2026, 3, 25), "outflow")


@pytest.mark.req("REQ-012")
def test_forecast_is_deterministic_for_identical_inputs(tmp_path):
    account_repo, ar_repo, flow_repo, forecast_service = make_services(tmp_path)
    seed_full_example(account_repo, ar_repo, flow_repo)

    first = forecast_service.generate_forecast(AS_OF)
    second = forecast_service.generate_forecast(AS_OF)

    first_series = [
        (scenario.name, [(point.point_date, point.balance_chf) for point in scenario.points])
        for scenario in first.scenarios
    ]
    second_series = [
        (scenario.name, [(point.point_date, point.balance_chf) for point in scenario.points])
        for scenario in second.scenarios
    ]

    assert first.as_of_date == second.as_of_date
    assert first_series == second_series
    assert len(first.scenarios) == len(second.scenarios)
    for first_scenario, second_scenario in zip(first.scenarios, second.scenarios):
        assert first_scenario.name == second_scenario.name
        assert len(first_scenario.points) == len(second_scenario.points)
        for first_point, second_point in zip(first_scenario.points, second_scenario.points):
            assert first_point.point_date == second_point.point_date
            assert first_point.balance_chf == second_point.balance_chf
    assert first.summaries == second.summaries


@pytest.mark.req("REQ-012")
def test_forecast_service_has_no_model_or_random_dependency():
    source_path = inspect.getsourcefile(ForecastService)
    assert source_path is not None
    source = Path(source_path).read_text(encoding="utf-8")
    tree = ast.parse(source)

    forbidden_modules = {
        "random",
        "numpy.random",
        "sklearn",
        "tensorflow",
        "torch",
        "statsmodels",
        "prophet",
        "xgboost",
        "lightgbm",
        "keras",
        "transformers",
    }

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name not in forbidden_modules
                assert not any(alias.name.startswith(name + ".") for name in forbidden_modules)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            assert module not in forbidden_modules
            assert not any(module.startswith(name + ".") for name in forbidden_modules)
            for alias in node.names:
                assert alias.name not in forbidden_modules
                assert not any(alias.name.startswith(name + ".") for name in forbidden_modules)
        elif isinstance(node, ast.Name):
            assert node.id != "random"
        elif isinstance(node, ast.Attribute):
            assert node.attr != "random"
