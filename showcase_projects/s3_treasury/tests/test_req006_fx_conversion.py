"""Tests for REQ-006: CHF conversion with recorded provenance."""

from datetime import date
from decimal import Decimal

import pytest

from src.conversion_result import ConversionResult
from src.fx_rate import FxRate
from src.fx_service import FxService
from src.mock_fx_rate_provider import MockFxRateProvider
from src.money import Money

AS_OF_DATE = date(2026, 3, 15)


def _eur_chf_rate() -> FxRate:
    return FxRate(
        pair="EUR/CHF",
        rate=Decimal("0.9412"),
        effective_date=AS_OF_DATE,
        source="mock",
    )


def _usd_chf_rate() -> FxRate:
    return FxRate(
        pair="USD/CHF",
        rate=Decimal("0.8815"),
        effective_date=AS_OF_DATE,
        source="mock",
    )


def _service_with(rates: list[FxRate]) -> FxService:
    return FxService(MockFxRateProvider(rates))


@pytest.mark.req("REQ-006")
def test_eur_conversion_returns_worked_example_chf_equivalent():
    service = _service_with([_eur_chf_rate()])

    result = service.convert(Money(Decimal("8000.00"), "EUR"), AS_OF_DATE)

    assert isinstance(result, ConversionResult)
    assert result.amount_chf == Money(Decimal("7529.60"), "CHF")


@pytest.mark.req("REQ-006")
def test_eur_conversion_records_pair_rate_effective_date_and_source():
    service = _service_with([_eur_chf_rate()])

    result = service.convert(Money(Decimal("8000.00"), "EUR"), AS_OF_DATE)

    assert result.pair == "EUR/CHF"
    assert result.rate == Decimal("0.9412")
    assert result.effective_date == AS_OF_DATE
    assert result.source == "mock"


@pytest.mark.req("REQ-006")
def test_usd_conversion_returns_worked_example_chf_equivalent():
    service = _service_with([_usd_chf_rate()])

    result = service.convert(Money(Decimal("5000.00"), "USD"), AS_OF_DATE)

    assert result.amount_chf == Money(Decimal("4407.50"), "CHF")


@pytest.mark.req("REQ-006")
def test_usd_conversion_records_pair_rate_effective_date_and_source():
    service = _service_with([_usd_chf_rate()])

    result = service.convert(Money(Decimal("5000.00"), "USD"), AS_OF_DATE)

    assert result.pair == "USD/CHF"
    assert result.rate == Decimal("0.8815")
    assert result.effective_date == AS_OF_DATE
    assert result.source == "mock"


@pytest.mark.req("REQ-006")
def test_chf_amount_is_unchanged_and_provenance_source_is_base():
    service = _service_with([])

    result = service.convert(Money(Decimal("12500.00"), "CHF"), AS_OF_DATE)

    assert result.amount_chf == Money(Decimal("12500.00"), "CHF")
    assert result.source == "base"
