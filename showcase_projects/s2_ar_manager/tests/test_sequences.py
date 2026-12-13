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


@pytest.mark.req("REQ-001")
def test_seq_uc01_create_and_update_client(env):
    created = env.client_service.create_client(
        "Acme GmbH", "Germany", "billing@acme.de", Currency.EUR, 30
    )
    assert created.name == "Acme GmbH"
    updated = env.client_service.update_client(
        created.id, "Acme GmbH", "Germany", "billing@acme.de", Currency.EUR, 45
    )
    assert updated.default_terms_days == 45
    assert env.client_service.get_client(created.id).default_terms_days == 45


@pytest.mark.req("REQ-003")
def test_seq_uc02_delete_client_checks_invoices(env):
    with_invoice = env.client(name="Acme GmbH")
    env.draft(with_invoice)
    with pytest.raises(ValidationError):
        env.client_service.delete_client(with_invoice.id)
    without_invoice = env.client(
        name="Beta Ltd", country="United Kingdom", email="billing@beta.co.uk"
    )
    env.client_service.delete_client(without_invoice.id)
    remaining = [client.name for client in env.client_service.list_clients()]
    assert remaining == ["Acme GmbH"]


@pytest.mark.req("REQ-006")
def test_seq_uc03_draft_lines_add_and_update(env):
    client = env.client()
    draft = env.invoice_service.create_draft(
        client.id, date(2026, 1, 10), date(2026, 1, 10)
    )
    assert draft.number == "INV-0001"
    env.invoice_service.add_line(
        draft.id, Decimal("10"), Money(Decimal("150.00"), "EUR")
    )
    stored = env.reload(draft)
    line_id = stored.lines[0].id
    env.invoice_service.update_line(
        draft.id, line_id, Decimal("2"), Money(Decimal("150.00"), "EUR")
    )
    updated = env.reload(draft)
    assert updated.lines[0].line_total == Money(Decimal("300.00"), "EUR")
    assert updated.compute_total() == Money(Decimal("300.00"), "EUR")


@pytest.mark.req("REQ-009")
def test_seq_uc04_issue_invoice(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    client = env.client(terms=30)
    draft = env.draft(client)
    env.add_line(draft)
    issued = env.issue(draft)
    assert issued.status == InvoiceStatus.ISSUED
    assert issued.terms_days == 30
    assert issued.due_date == date(2026, 2, 9)
    assert issued.exchange_rate == Decimal("0.9425")


@pytest.mark.req("REQ-007")
def test_seq_uc05_void_invoice(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    env.invoice_service.void_invoice(issued.id)
    stored = env.reload(issued)
    assert stored.status == InvoiceStatus.VOID
    assert stored.outstanding().amount == Decimal("0.00")


@pytest.mark.req("REQ-010")
def test_seq_uc06_create_and_delete_rate(env):
    rate = env.fx_rate_service.create_rate(
        Currency.EUR, Decimal("0.9425"), date(2026, 1, 1)
    )
    assert rate.rate == Decimal("0.9425")
    env.fx_rate_service.delete_rate(rate.id)
    assert env.fx_rate_service.list_rates() == []


@pytest.mark.req("REQ-014")
def test_seq_uc07_record_and_delete_payment(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    issued = env.issued_eur_invoice()
    payment = env.payment_service.record_payment(
        issued.id,
        Money(Decimal("600.00"), "EUR"),
        Currency.EUR,
        date(2026, 2, 1),
        date(2026, 2, 1),
    )
    assert env.reload(issued).outstanding() == Money(Decimal("999.99"), "EUR")
    env.payment_service.delete_payment(issued.id, payment.id)
    stored = env.reload(issued)
    assert stored.status == InvoiceStatus.ISSUED
    assert stored.outstanding() == Money(Decimal("1599.99"), "EUR")


@pytest.mark.req("REQ-017")
def test_seq_uc08_overdue_list(env):
    env.two_overdue_invoices()
    overdue = env.aging_service.list_overdue(date(2026, 3, 15))
    assert len(overdue) == 2
    assert overdue[0].number == "INV-0001"
    assert overdue[0].days_overdue(date(2026, 3, 15)) == 34


@pytest.mark.req("REQ-019")
def test_seq_uc09_aging_report_and_csv(env):
    env.two_overdue_invoices()
    report = env.aging_service.build_aging_report(date(2026, 3, 15))
    assert len(report.rows) == 2
    csv_text = env.aging_service.export_csv(date(2026, 3, 15))
    assert "INV-0001" in csv_text
    assert "INV-0002" in csv_text
