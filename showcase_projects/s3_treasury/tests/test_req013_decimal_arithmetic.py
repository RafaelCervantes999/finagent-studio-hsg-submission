from datetime import date
from decimal import Decimal

import pytest

from src.fx_rate import FxRate
from src.fx_service import FxService
from src.mock_fx_rate_provider import MockFxRateProvider
from src.money import Money


@pytest.mark.req('REQ-013')
def test_total_cash_is_exact_decimal():
    amounts = [
        Money(Decimal('12500.00'), 'CHF'),
        Money(Decimal('7529.60'), 'CHF'),
        Money(Decimal('4407.50'), 'CHF'),
    ]

    total = amounts[0].add(amounts[1]).add(amounts[2])

    assert total == Money(Decimal('24437.10'), 'CHF')
    assert isinstance(total.amount, Decimal)
    assert total.amount == Decimal('24437.10')


@pytest.mark.req('REQ-013')
def test_round_to_cents_uses_half_up():
    assert Money(Decimal('1.005'), 'CHF').round_to_cents() == Money(
        Decimal('1.01'), 'CHF'
    )


@pytest.mark.req('REQ-013')
def test_conversion_rounds_only_computed_result_and_keeps_rate_and_amount_exact():
    rate = Decimal('0.941234')
    provider = MockFxRateProvider(
        [FxRate('EUR/CHF', rate, date(2026, 3, 15), 'mock')]
    )
    service = FxService(provider)
    amount = Money(Decimal('8000.00'), 'EUR')

    result = service.convert(amount, date(2026, 3, 15))

    assert result.rate == rate
    assert result.effective_date == date(2026, 3, 15)
    assert result.amount_chf.currency == 'CHF'
    assert result.amount_chf.amount.as_tuple().exponent == -2
    assert amount.amount == Decimal('8000.00')
    assert amount.currency == 'EUR'
