from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, Mock

import pytest

from src.account_repository import AccountRepository
from src.account_service import AccountService
from src.app import App
from src.ar_import_page import ArImportPage
from src.ar_import_service import ArImportService
from src.ar_item_repository import ArItemRepository
from src.bank_account import BankAccount
from src.cash_position_service import CashPositionService
from src.database import Database
from src.forecast_page import ForecastPage
from src.forecast_point import ForecastPoint
from src.forecast_result import ForecastResult
from src.forecast_scenario import ForecastScenario
from src.forecast_service import ForecastService
from src.forecast_summary import ForecastSummary
from src.fx_rate import FxRate
from src.fx_service import FxService
from src.mock_fx_rate_provider import MockFxRateProvider
from src.money import Money
from src.scheduled_flow_repository import ScheduledFlowRepository
from src.scheduled_flow_service import ScheduledFlowService
from src.value_parser import ValueParser


def _make_forecast_result() -> ForecastResult:
    as_of_date = date(2026, 3, 15)
    points = [
        ForecastPoint(
            as_of_date + timedelta(days=offset), Money(Decimal('100.00'), 'CHF')
        )
        for offset in range(90)
    ]
    scenarios = [
        ForecastScenario('base', points),
        ForecastScenario('optimistic', points),
        ForecastScenario('pessimistic', points),
    ]
    summaries = [
        ForecastSummary(
            'base',
            date(2026, 4, 14),
            date(2026, 5, 14),
            date(2026, 6, 13),
            Money(Decimal('45370.60'), 'CHF'),
            Money(Decimal('48194.20'), 'CHF'),
            Money(Decimal('48194.20'), 'CHF'),
        ),
        ForecastSummary(
            'optimistic',
            date(2026, 4, 14),
            date(2026, 5, 14),
            date(2026, 6, 13),
            Money(Decimal('0.00'), 'CHF'),
            Money(Decimal('0.00'), 'CHF'),
            Money(Decimal('51075.70'), 'CHF'),
        ),
        ForecastSummary(
            'pessimistic',
            date(2026, 4, 14),
            date(2026, 5, 14),
            date(2026, 6, 13),
            Money(Decimal('0.00'), 'CHF'),
            Money(Decimal('0.00'), 'CHF'),
            Money(Decimal('43871.95'), 'CHF'),
        ),
    ]
    return ForecastResult(as_of_date, scenarios, summaries)


@pytest.mark.req('REQ-016')
def test_app_builds_all_dashboard_services(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    app = App()
    services = app.build_services()

    assert any(isinstance(value, CashPositionService) for value in services.values())
    assert any(isinstance(value, AccountService) for value in services.values())
    assert any(isinstance(value, ScheduledFlowService) for value in services.values())
    assert any(isinstance(value, ArImportService) for value in services.values())
    assert any(isinstance(value, ForecastService) for value in services.values())


@pytest.mark.req('REQ-016')
def test_select_as_of_date_returns_user_selection(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    app = App()
    mock_st = MagicMock()
    mock_st.date_input.return_value = date(2026, 3, 15)
    mock_st.sidebar.date_input.return_value = date(2026, 3, 15)
    monkeypatch.setattr('src.app.st', mock_st)

    assert app.select_as_of_date() == date(2026, 3, 15)


@pytest.mark.req('REQ-016')
def test_forecast_page_draws_three_scenarios_and_summary_values(monkeypatch):
    page = ForecastPage(forecast_service=Mock())
    result = _make_forecast_result()
    captured = {}

    def fake_chart(self, scenarios_by_name):
        captured['scenarios'] = scenarios_by_name

    def fake_summary(self, result_arg, summaries_by_name):
        captured['summaries'] = summaries_by_name

    monkeypatch.setattr(ForecastPage, '_render_chart', fake_chart)
    monkeypatch.setattr(ForecastPage, '_render_summary_table', fake_summary)
    monkeypatch.setattr(
        ForecastPage, '_render_key_figures', lambda self, summaries: None
    )
    monkeypatch.setattr(ForecastPage, '_show_kept_message', lambda self: None)
    monkeypatch.setattr(
        ForecastPage, '_all_balances_zero', lambda self, result_arg: False
    )
    monkeypatch.setattr('src.forecast_page.st', MagicMock())

    page.render(result)

    assert set(captured['scenarios']) == {'base', 'optimistic', 'pessimistic'}
    summaries = captured['summaries']
    assert summaries['base'].balance_30d == Money(Decimal('45370.60'), 'CHF')
    assert summaries['base'].balance_60d == Money(Decimal('48194.20'), 'CHF')
    assert summaries['base'].balance_90d == Money(Decimal('48194.20'), 'CHF')
    assert summaries['optimistic'].balance_90d == Money(Decimal('51075.70'), 'CHF')
    assert summaries['pessimistic'].balance_90d == Money(Decimal('43871.95'), 'CHF')


@pytest.mark.req('REQ-016')
def test_ar_import_page_returns_per_row_report_with_rejected_row(monkeypatch, tmp_path):
    database = Database(str(tmp_path / 'treasury.db'))
    database.initialize_schema()
    service = ArImportService(ArItemRepository(database), ValueParser())
    page = ArImportPage(service)
    csv_path = tmp_path / 'ar.csv'
    csv_path.write_text(
        'customer,invoice_id,currency,amount,expected_receipt_date\n'
        'Acme,INV-1,CHF,1000.00,2026-04-01\n'
        'Beta,INV-2,CHF,not-a-number,2026-04-02\n',
        encoding='utf-8',
    )

    report = page.import_csv(str(csv_path))

    assert report.imported_count == 1
    assert len(report.rejected_rows) == 1
    assert report.rejected_rows[0].row_number == 3
    assert report.rejected_rows[0].reason

    mock_st = MagicMock()
    mock_st.session_state.pop.return_value = None
    mock_st.columns.return_value = (MagicMock(), MagicMock())
    mock_st.form_submit_button.return_value = False
    monkeypatch.setattr('src.ar_import_page.st', mock_st)
    page.render(report)
    assert mock_st.method_calls


@pytest.mark.req('REQ-016')
def test_forecast_service_produces_three_scenarios_and_summaries(tmp_path):
    database = Database(str(tmp_path / 'treasury.db'))
    database.initialize_schema()
    account_repository = AccountRepository(database)
    account_repository.save(
        BankAccount(
            account_id='acc-1',
            name='Operating',
            bank='Bank',
            currency='CHF',
            balance=Money(Decimal('10000.00'), 'CHF'),
            balance_date=date(2026, 3, 15),
        )
    )
    provider = MockFxRateProvider(
        [FxRate('CHF/CHF', Decimal('1.0'), date(2026, 3, 15), 'mock')]
    )
    service = ForecastService(
        account_repository,
        ArItemRepository(database),
        ScheduledFlowRepository(database),
        FxService(provider),
    )

    result = service.generate_forecast(date(2026, 3, 15))

    assert len(result.scenarios) == 3
    assert {scenario.name for scenario in result.scenarios} == {
        'base',
        'optimistic',
        'pessimistic',
    }
    assert len(result.summaries) == 3


@pytest.mark.req('REQ-016')
def test_app_run_reaches_all_dashboard_sections(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    app = App()
    monkeypatch.setattr(App, 'select_as_of_date', lambda self: date(2026, 3, 15))
    mock_st = MagicMock()
    monkeypatch.setattr('src.app.st', mock_st)

    page_classes = {}
    for name in [
        'CashPositionPage',
        'AccountPage',
        'ScheduledFlowPage',
        'ArImportPage',
        'ForecastPage',
    ]:
        mock_class = MagicMock()
        page_classes[name] = mock_class
        monkeypatch.setattr(f'src.app.{name}', mock_class)

    app.run()

    for name, mock_class in page_classes.items():
        assert mock_class.called, f'{name} was not constructed'
        assert mock_class.return_value.render.called, f'{name}.render was not called'
