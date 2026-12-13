from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.app import App
from src.bank_account import BankAccount
from src.forecast_service import ForecastService
from src.fx_service import FxService
from src.money import Money
from src.validation_error import ValidationError


ARBITRARY_AS_OF_DATE = date(2026, 4, 1)


def _service(services, service_type, app=None):
    for value in services.values():
        if isinstance(value, service_type):
            return value
    if app is not None:
        for attr in ('account_service', 'flow_service', 'ar_import_service', 'cash_position_service', 'forecast_service'):
            value = getattr(app, attr, None)
            if isinstance(value, service_type):
                return value
            if value is not None:
                for nested_attr in ('account_repository', 'flow_repository', 'ar_item_repository', 'fx_service'):
                    nested = getattr(value, nested_attr, None)
                    if isinstance(nested, service_type):
                        return nested
    raise AssertionError(f'{service_type.__name__} is not exposed by App.build_services()')


def _fx_service_from_app():
    app = App()
    services = app.build_services()
    for value in services.values():
        if isinstance(value, FxService):
            return value
    cash_position_service = services.get('cash_position_service')
    if cash_position_service is None:
        cash_position_service = app.cash_position_service
    return cash_position_service.fx_service


@pytest.mark.req('REQ-005')
@pytest.mark.req('REQ-006')
@pytest.mark.parametrize(
    ('amount', 'expected_chf', 'pair', 'rate'),
    [
        (Money(Decimal('8000.00'), 'EUR'), Money(Decimal('7529.60'), 'CHF'), 'EUR/CHF', Decimal('0.9412')),
        (Money(Decimal('5000.00'), 'USD'), Money(Decimal('4407.50'), 'CHF'), 'USD/CHF', Decimal('0.8815')),
        (Money(Decimal('1000.00'), 'MXN'), Money(Decimal('44.00'), 'CHF'), 'MXN/CHF', Decimal('0.0440')),
    ],
)
def test_default_mock_provider_converts_fixture_currencies_for_any_as_of_date(
    amount,
    expected_chf,
    pair,
    rate,
):
    fx_service = _fx_service_from_app()

    result = fx_service.convert(amount, ARBITRARY_AS_OF_DATE)

    assert result.amount_chf == expected_chf
    assert result.pair == pair
    assert result.rate == rate
    assert result.effective_date == ARBITRARY_AS_OF_DATE
    assert result.source == 'mock'


@pytest.mark.req('REQ-005')
def test_default_mock_provider_reports_missing_fixture_rate_with_pair_and_date():
    fx_service = _fx_service_from_app()

    with pytest.raises(ValidationError) as exc_info:
        fx_service.convert(Money(Decimal('100.00'), 'GBP'), ARBITRARY_AS_OF_DATE)

    message = str(exc_info.value)
    assert 'GBP/CHF' in message
    assert ARBITRARY_AS_OF_DATE.isoformat() in message


@pytest.mark.req('REQ-008')
def test_forecast_with_non_chf_account_uses_default_mock_fixture_rates(monkeypatch):
    app = App()
    services = app.build_services()
    forecast_service = _service(services, ForecastService, app)
    account = BankAccount(
        account_id='test-fx-fixture-eur-account',
        name='EUR fixture account',
        bank='Test Bank',
        currency='EUR',
        balance=Money(Decimal('8000.00'), 'EUR'),
        balance_date=date(2026, 3, 15),
    )
    monkeypatch.setattr(forecast_service.account_repository, 'find_all', lambda: [account])
    monkeypatch.setattr(forecast_service.ar_item_repository, 'find_all', lambda: [])
    monkeypatch.setattr(forecast_service.flow_repository, 'find_all', lambda: [])

    result = forecast_service.generate_forecast(ARBITRARY_AS_OF_DATE)

    assert result.as_of_date == ARBITRARY_AS_OF_DATE
    assert len(result.scenarios) == 3
