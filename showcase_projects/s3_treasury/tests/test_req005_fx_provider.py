'''Tests for REQ-005: FX provider interface with fixed fixture rates valid for any as_of_date.'''

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.app import App
from src.conversion_result import ConversionResult
from src.fx_rate import FxRate
from src.fx_rate_provider import FxRateProvider
from src.fx_service import FxService
from src.mock_fx_rate_provider import MockFxRateProvider, default_fixture_rates
from src.money import Money
from src.validation_error import ValidationError

APP_PATH = Path(__file__).resolve().parents[1] / 'src' / 'app.py'


def _service() -> FxService:
    '''Build the FX service over the default mock provider, as the app wires it.'''
    return FxService(MockFxRateProvider())


@pytest.mark.req('REQ-005')
def test_fx_service_uses_rate_effective_on_as_of_date() -> None:
    '''The mock provider serves one fixed fixture per pair for any requested date.'''
    fixed_fixture = FxRate('EUR/CHF', Decimal('0.9412'), date(2020, 1, 1), 'mock')
    service = FxService(MockFxRateProvider([fixed_fixture]))
    result = service.convert(Money(Decimal('8000.00'), 'EUR'), date(2026, 3, 15))
    assert result.pair == 'EUR/CHF'
    assert result.rate == Decimal('0.9412')
    assert result.effective_date == date(2026, 3, 15)
    assert result.source == 'mock'
    assert result.amount_chf.amount == Decimal('7529.60')


@pytest.mark.req('REQ-005')
def test_eur_conversion_uses_fixture_rate_for_requested_date() -> None:
    result = _service().convert(Money(Decimal('8000.00'), 'EUR'), date(2026, 3, 15))
    assert isinstance(result, ConversionResult)
    assert result.pair == 'EUR/CHF'
    assert result.rate == Decimal('0.9412')
    assert result.effective_date == date(2026, 3, 15)
    assert result.source == 'mock'
    assert result.amount_chf.currency == 'CHF'
    assert result.amount_chf.amount == Decimal('7529.60')


@pytest.mark.req('REQ-005')
def test_usd_conversion_uses_fixture_rate_for_arbitrary_date() -> None:
    result = _service().convert(Money(Decimal('5000.00'), 'USD'), date(2027, 11, 4))
    assert result.pair == 'USD/CHF'
    assert result.rate == Decimal('0.8815')
    assert result.effective_date == date(2027, 11, 4)
    assert result.source == 'mock'
    assert result.amount_chf.amount == Decimal('4407.50')


@pytest.mark.req('REQ-005')
def test_mxn_conversion_uses_fixture_rate() -> None:
    result = _service().convert(Money(Decimal('10000.00'), 'MXN'), date(2026, 3, 15))
    assert result.pair == 'MXN/CHF'
    assert result.rate == Decimal('0.0440')
    assert result.effective_date == date(2026, 3, 15)
    assert result.source == 'mock'
    assert result.amount_chf.amount == Decimal('440.00')


@pytest.mark.req('REQ-005')
def test_mxn_small_amount_conversion() -> None:
    result = _service().convert(Money(Decimal('2500.00'), 'MXN'), date(2026, 3, 15))
    assert result.rate == Decimal('0.0440')
    assert result.effective_date == date(2026, 3, 15)
    assert result.source == 'mock'
    assert result.amount_chf.amount == Decimal('110.00')


@pytest.mark.req('REQ-005')
def test_missing_fixture_raises_naming_pair_and_date() -> None:
    with pytest.raises(ValidationError) as exc_info:
        _service().convert(Money(Decimal('100.00'), 'GBP'), date(2026, 3, 15))
    message = str(exc_info.value)
    assert 'GBP/CHF' in message
    assert '2026-03-15' in message


@pytest.mark.req('REQ-005')
def test_fx_service_get_rate_stamps_requested_date_and_source() -> None:
    rate = _service().get_rate('USD/CHF', date(2031, 5, 6))
    assert isinstance(rate, FxRate)
    assert rate.pair == 'USD/CHF'
    assert rate.rate == Decimal('0.8815')
    assert rate.effective_date == date(2031, 5, 6)
    assert rate.source == 'mock'


@pytest.mark.req('REQ-005')
def test_mock_provider_implements_provider_interface() -> None:
    assert isinstance(MockFxRateProvider(), FxRateProvider)


@pytest.mark.req('REQ-005')
def test_default_fixture_rates_hold_three_pairs() -> None:
    rates = {rate.pair: rate.rate for rate in default_fixture_rates()}
    assert rates['EUR/CHF'] == Decimal('0.9412')
    assert rates['USD/CHF'] == Decimal('0.8815')
    assert rates['MXN/CHF'] == Decimal('0.0440')


@pytest.mark.req('REQ-005')
def test_app_build_services_wires_mock_provider_for_all_fixtures(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    services = App().build_services()
    fx_service = next(value for value in services.values() if isinstance(value, FxService))
    assert isinstance(fx_service.rate_provider, MockFxRateProvider)

    as_of = date(2027, 11, 4)
    eur = fx_service.convert(Money(Decimal('8000.00'), 'EUR'), as_of)
    usd = fx_service.convert(Money(Decimal('5000.00'), 'USD'), as_of)
    mxn = fx_service.convert(Money(Decimal('10000.00'), 'MXN'), as_of)

    assert (eur.pair, eur.rate, eur.effective_date, eur.source) == (
        'EUR/CHF',
        Decimal('0.9412'),
        as_of,
        'mock',
    )
    assert (usd.pair, usd.rate, usd.effective_date, usd.source) == (
        'USD/CHF',
        Decimal('0.8815'),
        as_of,
        'mock',
    )
    assert (mxn.pair, mxn.rate, mxn.effective_date, mxn.source) == (
        'MXN/CHF',
        Decimal('0.0440'),
        as_of,
        'mock',
    )
    assert eur.amount_chf.amount == Decimal('7529.60')
    assert usd.amount_chf.amount == Decimal('4407.50')
    assert mxn.amount_chf.amount == Decimal('440.00')


@pytest.mark.req('REQ-016')
def test_app_smoke_dashboard_opens_and_reacts_to_user_input(monkeypatch, tmp_path) -> None:
    '''Run the real Streamlit app without a browser and change the as_of_date like a user.'''
    monkeypatch.chdir(tmp_path)
    app = AppTest.from_file(str(APP_PATH), default_timeout=30).run()
    assert not app.exception

    date_inputs = list(app.date_input) or list(app.sidebar.date_input)
    if date_inputs:
        date_inputs[0].set_value(date(2026, 3, 15))
        app.run()
    else:
        assert len(app.button) > 0, 'expected an interactive widget on the dashboard'
        app.button[0].click()
        app.run()
    assert not app.exception
