import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_support import Env
from src.currency import Currency
from src.invoice_status import InvoiceStatus
from src.money import Money
from src.payment_service import PaymentService
from src.validation_error import ValidationError


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path / "data.json")


@pytest.mark.req("REQ-014")
def test_payment_exceeding_outstanding_rejected(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    env.payment_service.record_payment(
        issued.id,
        Money(Decimal("600.00"), "EUR"),
        Currency.EUR,
        date(2026, 2, 1),
        date(2026, 2, 1),
    )
    with pytest.raises(ValidationError):
        env.payment_service.record_payment(
            issued.id,
            Money(Decimal("1000.00"), "EUR"),
            Currency.EUR,
            date(2026, 2, 2),
            date(2026, 2, 2),
        )


@pytest.mark.req("REQ-014")
def test_payment_before_issue_date_rejected(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    with pytest.raises(ValidationError):
        env.payment_service.record_payment(
            issued.id,
            Money(Decimal("100.00"), "EUR"),
            Currency.EUR,
            date(2026, 1, 9),
            date(2026, 2, 1),
        )


@pytest.mark.req("REQ-014")
def test_future_payment_date_rejected(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    with pytest.raises(ValidationError):
        env.payment_service.record_payment(
            issued.id,
            Money(Decimal("100.00"), "EUR"),
            Currency.EUR,
            date(2026, 2, 2),
            date(2026, 2, 1),
        )


@pytest.mark.req("REQ-014")
def test_payment_on_draft_rejected(env):
    client = env.client()
    draft = env.draft(client)
    with pytest.raises(ValidationError):
        env.payment_service.record_payment(
            draft.id,
            Money(Decimal("100.00"), "EUR"),
            Currency.EUR,
            date(2026, 1, 10),
            date(2026, 1, 10),
        )


@pytest.mark.req("REQ-014")
def test_partial_payment_updates_outstanding(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    env.payment_service.record_payment(
        issued.id,
        Money(Decimal("600.00"), "EUR"),
        Currency.EUR,
        date(2026, 2, 1),
        date(2026, 2, 1),
    )
    stored = env.reload(issued)
    assert stored.outstanding() == Money(Decimal("999.99"), "EUR")
    assert stored.outstanding_chf() == Money(Decimal("942.49"), "CHF")


@pytest.mark.req("REQ-015")
def test_deleting_only_payment_reverts_status_to_issued(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    payment = env.payment_service.record_payment(
        issued.id,
        Money(Decimal("1599.99"), "EUR"),
        Currency.EUR,
        date(2026, 2, 1),
        date(2026, 2, 1),
    )
    assert env.reload(issued).status == InvoiceStatus.PAID
    env.payment_service.delete_payment(issued.id, payment.id)
    assert env.reload(issued).status == InvoiceStatus.ISSUED


@pytest.mark.req("REQ-015")
def test_deleting_one_of_several_payments_keeps_partially_paid(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    first = env.payment_service.record_payment(
        issued.id,
        Money(Decimal("600.00"), "EUR"),
        Currency.EUR,
        date(2026, 2, 1),
        date(2026, 2, 1),
    )
    env.payment_service.record_payment(
        issued.id,
        Money(Decimal("300.00"), "EUR"),
        Currency.EUR,
        date(2026, 2, 2),
        date(2026, 2, 2),
    )
    env.payment_service.delete_payment(issued.id, first.id)
    stored = env.reload(issued)
    assert stored.status == InvoiceStatus.PARTIALLY_PAID
    assert stored.outstanding().amount > 0


@pytest.mark.req("REQ-015")
def test_payment_editing_is_not_offered():
    assert not hasattr(PaymentService, "update_payment")


@pytest.mark.req("REQ-016")
def test_outstanding_in_invoice_currency_and_chf(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    env.payment_service.record_payment(
        issued.id,
        Money(Decimal("600.00"), "EUR"),
        Currency.EUR,
        date(2026, 2, 1),
        date(2026, 2, 1),
    )
    stored = env.reload(issued)
    assert stored.outstanding() == Money(Decimal("999.99"), "EUR")
    assert stored.outstanding_chf() == Money(Decimal("942.49"), "CHF")
