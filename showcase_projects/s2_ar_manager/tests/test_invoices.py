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
from src.validation_error import ValidationError


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path / "data.json")


@pytest.mark.req("REQ-005")
def test_first_draft_is_numbered_inv_0001(env):
    client = env.client()
    draft = env.draft(client)
    assert draft.number == "INV-0001"


@pytest.mark.req("REQ-005")
def test_number_is_not_reused_after_draft_deletion(env):
    client = env.client()
    first = env.draft(client)
    assert first.number == "INV-0001"
    env.invoice_service.delete_draft(first.id)
    second = env.draft(client)
    assert second.number == "INV-0002"


@pytest.mark.req("REQ-006")
def test_line_total_is_stored_rounded(env):
    client = env.client()
    draft = env.draft(client)
    env.invoice_service.add_line(
        draft.id, Decimal("2.5"), Money(Decimal("100.00"), "EUR")
    )
    stored = env.reload(draft)
    assert stored.lines[0].line_total == Money(Decimal("250.00"), "EUR")


@pytest.mark.req("REQ-006")
def test_zero_quantity_or_zero_price_rejected(env):
    client = env.client()
    draft = env.draft(client)
    with pytest.raises(ValidationError):
        env.invoice_service.add_line(
            draft.id, Decimal("0"), Money(Decimal("100.00"), "EUR")
        )
    with pytest.raises(ValidationError):
        env.invoice_service.add_line(
            draft.id, Decimal("1"), Money(Decimal("0.00"), "EUR")
        )


@pytest.mark.req("REQ-006")
def test_issue_without_lines_rejected(env):
    client = env.client()
    env.eur_rate("0.9425", date(2026, 1, 1))
    draft = env.draft(client)
    with pytest.raises(ValidationError):
        env.invoice_service.issue_invoice(draft.id, date(2026, 1, 10), date(2026, 1, 10))


@pytest.mark.req("REQ-006")
def test_invoice_total_worked_example(env):
    client = env.client()
    draft = env.draft(client)
    env.invoice_service.add_line(
        draft.id, Decimal("10"), Money(Decimal("150.00"), "EUR")
    )
    env.invoice_service.add_line(
        draft.id, Decimal("1"), Money(Decimal("99.99"), "EUR")
    )
    stored = env.reload(draft)
    assert stored.lines[0].line_total == Money(Decimal("1500.00"), "EUR")
    assert stored.lines[1].line_total == Money(Decimal("99.99"), "EUR")
    assert stored.compute_total() == Money(Decimal("1599.99"), "EUR")


@pytest.mark.req("REQ-007")
def test_issued_invoice_line_change_rejected(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    with pytest.raises(ValidationError):
        env.invoice_service.add_line(
            issued.id, Decimal("1"), Money(Decimal("10.00"), "EUR")
        )


@pytest.mark.req("REQ-007")
def test_void_issued_invoice_and_no_reissue(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    env.invoice_service.void_invoice(issued.id)
    stored = env.reload(issued)
    assert stored.status == InvoiceStatus.VOID
    with pytest.raises(ValidationError):
        env.invoice_service.issue_invoice(issued.id, date(2026, 1, 10), date(2026, 1, 10))


@pytest.mark.req("REQ-007")
def test_void_with_payment_rejected(env):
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
        env.invoice_service.void_invoice(issued.id)


@pytest.mark.req("REQ-007")
def test_notes_over_500_characters_rejected(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    with pytest.raises(ValidationError):
        env.invoice_service.update_notes(issued.id, "x" * 501)


@pytest.mark.req("REQ-008")
def test_future_issue_date_rejected(env):
    client = env.client()
    env.eur_rate("0.9425", date(2026, 1, 1))
    draft = env.draft(client)
    env.add_line(draft)
    with pytest.raises(ValidationError):
        env.invoice_service.issue_invoice(draft.id, date(2026, 1, 11), date(2026, 1, 10))


@pytest.mark.req("REQ-008")
def test_past_issue_date_accepted(env):
    client = env.client()
    draft = env.invoice_service.create_draft(
        client.id, date(2025, 12, 1), date(2026, 1, 10)
    )
    assert draft.issue_date == date(2025, 12, 1)


@pytest.mark.req("REQ-008")
def test_issue_date_defaults_to_as_of_date(env):
    client = env.client()
    draft = env.invoice_service.create_draft(
        client.id, date(2026, 1, 10), date(2026, 1, 10)
    )
    assert draft.issue_date == date(2026, 1, 10)


@pytest.mark.req("REQ-009")
def test_terms_snapshot_and_due_date(env):
    client = env.client(terms=30)
    env.eur_rate("0.9425", date(2026, 1, 1))
    draft = env.draft(client)
    env.add_line(draft)
    issued = env.issue(draft)
    assert issued.terms_days == 30
    assert issued.due_date == date(2026, 2, 9)


@pytest.mark.req("REQ-013")
def test_issued_invoice_chf_value(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    assert issued.chf_value == Money(Decimal("1507.99"), "CHF")


@pytest.mark.req("REQ-022")
def test_invoice_list_is_newest_number_first(env):
    client = env.client()
    for _ in range(5):
        env.draft(client)
    numbers = [invoice.number for invoice in env.invoice_service.list_invoices("")]
    assert numbers == ["INV-0005", "INV-0004", "INV-0003", "INV-0002", "INV-0001"]


@pytest.mark.req("REQ-022")
def test_invoice_search_by_client_name(env):
    acme = env.client(name="Acme GmbH")
    beta = env.client(name="Beta Ltd", country="United Kingdom", email="billing@beta.co.uk")
    env.draft(acme)
    env.draft(beta)
    found = env.invoice_service.list_invoices("acme")
    assert len(found) == 1
    assert found[0].client_id == acme.id


@pytest.mark.req("REQ-023")
def test_void_invoice_keeps_value_and_zero_outstanding(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    assert issued.chf_value == Money(Decimal("1507.99"), "CHF")
    env.invoice_service.void_invoice(issued.id)
    stored = env.reload(issued)
    assert stored.status == InvoiceStatus.VOID
    assert stored.chf_value == Money(Decimal("1507.99"), "CHF")
    assert stored.outstanding().amount == Decimal("0.00")


@pytest.mark.req("REQ-025")
def test_jpy_amounts_keep_two_decimals(env):
    client = env.client(
        name="Tokyo KK",
        country="Japan",
        email="billing@tokyo.jp",
        currency=Currency.JPY,
        terms=30,
    )
    draft = env.draft(client)
    env.invoice_service.add_line(
        draft.id, Decimal("1"), Money(Decimal("1000.00"), "JPY")
    )
    stored = env.reload(draft)
    assert stored.lines[0].line_total == Money(Decimal("1000.00"), "JPY")
    assert str(stored.lines[0].line_total.amount) == "1000.00"


@pytest.mark.req("REQ-026")
def test_notes_of_500_characters_are_saved(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    notes = "x" * 500
    env.invoice_service.update_notes(issued.id, notes)
    assert env.reload(issued).notes == notes
