import pytest

from src.money import Money
from src.validation_error import ValidationError


@pytest.mark.req("REQ-002")
def test_amount_with_one_decimal_is_normalised_to_two():
    # Worked example: entered "12.5" -> stored "12.50" CHF, no rounding.
    money = Money.from_string("12.5", "CHF")
    assert money.to_string() == "12.50 CHF"
    assert money.currency == "CHF"


@pytest.mark.req("REQ-002")
def test_amount_with_two_decimals_is_kept_exactly():
    assert Money.from_string("12.50", "CHF").to_string() == "12.50 CHF"


@pytest.mark.req("REQ-002")
def test_amount_with_more_than_two_decimals_is_rejected():
    # Worked example: entered "12.555" -> rejected, reason "more than 2 decimals".
    with pytest.raises(ValidationError) as excinfo:
        Money.from_string("12.555", "CHF")
    assert str(excinfo.value)


@pytest.mark.req("REQ-002")
def test_zero_amount_is_rejected():
    with pytest.raises(ValidationError) as excinfo:
        Money.from_string("0.00", "CHF")
    assert str(excinfo.value)


@pytest.mark.req("REQ-002")
def test_negative_amount_is_rejected():
    with pytest.raises(ValidationError) as excinfo:
        Money.from_string("-5.00", "CHF")
    assert str(excinfo.value)


@pytest.mark.req("REQ-002")
def test_is_positive():
    assert Money.from_string("12.50", "CHF").is_positive() is True


@pytest.mark.req("REQ-009")
def test_add_is_exact():
    total = Money.from_string("10.00", "CHF").add(Money.from_string("5.70", "CHF"))
    assert total.to_string() == "15.70 CHF"


@pytest.mark.req("REQ-017")
def test_amounts_are_chf_only():
    money = Money.from_string("12.50", "CHF")
    assert money.currency == "CHF"
    assert money.to_string() == "12.50 CHF"
    with pytest.raises(ValidationError):
        Money.from_string("12.50", "USD")
