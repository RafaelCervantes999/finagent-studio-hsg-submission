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
from src.aging_service import AgingService
from src.currency import Currency
from src.money import Money


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path / "data.json")


@pytest.mark.req("REQ-017")
def test_overdue_list_sorted_by_days_overdue_descending(env):
    env.two_overdue_invoices()
    overdue = env.aging_service.list_overdue(date(2026, 3, 15))
    assert [invoice.number for invoice in overdue] == ["INV-0001", "INV-0002"]
    assert overdue[0].days_overdue(date(2026, 3, 15)) == 34
    assert overdue[1].days_overdue(date(2026, 3, 15)) == 14
    assert overdue[0].outstanding() == Money(Decimal("999.99"), "EUR")
    assert overdue[0].outstanding_chf() == Money(Decimal("942.49"), "CHF")


@pytest.mark.req("REQ-017")
def test_invoice_due_on_as_of_date_is_not_overdue(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    client = env.client()
    env.issued_eur_invoice(client)
    assert env.aging_service.list_overdue(date(2026, 2, 9)) == []


@pytest.mark.req("REQ-018")
def test_aging_report_places_invoice_in_31_60_bucket(env):
    env.two_overdue_invoices()
    report = env.aging_service.build_aging_report(date(2026, 3, 15))
    rows = [row for row in report.rows if row.invoice_number == "INV-0001"]
    assert len(rows) == 1
    assert "31-60" in AgingService._bucket_label(rows[0].bucket)
    assert rows[0].outstanding_chf == Money(Decimal("942.49"), "CHF")
    assert rows[0].days_overdue == 34


@pytest.mark.req("REQ-018")
def test_aging_report_due_on_as_of_is_current(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    client = env.client()
    invoice = env.issued_eur_invoice(client)
    report = env.aging_service.build_aging_report(date(2026, 2, 9))
    rows = [row for row in report.rows if row.invoice_number == invoice.number]
    assert len(rows) == 1
    assert "current" in AgingService._bucket_label(rows[0].bucket).lower()


@pytest.mark.req("REQ-018")
def test_aging_report_excludes_draft_paid_void(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    acme = env.client(name="Acme GmbH")
    env.draft(acme, date(2026, 1, 10), date(2026, 1, 10))
    paid = env.issued_eur_invoice(acme, date(2026, 1, 10), date(2026, 1, 10))
    env.payment_service.record_payment(
        paid.id,
        Money(Decimal("1599.99"), "EUR"),
        Currency.EUR,
        date(2026, 2, 1),
        date(2026, 2, 1),
    )
    voided = env.issued_eur_invoice(acme, date(2026, 1, 10), date(2026, 1, 10))
    env.invoice_service.void_invoice(voided.id)
    report = env.aging_service.build_aging_report(date(2026, 3, 15))
    assert report.rows == []


@pytest.mark.req("REQ-019")
def test_aging_csv_has_eight_columns_and_bucket_totals(env):
    env.two_overdue_invoices()
    csv_text = env.aging_service.export_csv(date(2026, 3, 15))
    lines = [line for line in csv_text.strip().splitlines() if line]
    header = lines[0]
    assert len(header.split(",")) == 8
    assert "INV-0001" in csv_text
    assert "INV-0002" in csv_text
    assert len(lines) == 1 + 2 + 5


@pytest.mark.req("REQ-020")
def test_dashboard_totals_match_open_invoices(env):
    env.two_overdue_invoices()
    summary = env.dashboard_service.build_dashboard(date(2026, 3, 15))
    assert summary.as_of_date == date(2026, 3, 15)
    assert summary.total_receivables_chf.currency == "CHF"
    invoices = env.invoice_repository.list_all()
    expected_chf = Money(Decimal("0.00"), "CHF")
    expected_eur = Money(Decimal("0.00"), "EUR")
    for invoice in invoices:
        expected_chf = expected_chf.add(invoice.outstanding_chf())
        expected_eur = expected_eur.add(invoice.outstanding())
    assert summary.total_receivables_chf == expected_chf
    assert summary.totals_by_currency["EUR"] == expected_eur
    assert "EUR" in summary.receivables_by_currency


@pytest.mark.req("REQ-020")
def test_dashboard_and_aging_share_the_as_of_date(env):
    env.two_overdue_invoices()
    as_of = date(2026, 3, 15)
    report = env.aging_service.build_aging_report(as_of)
    summary = env.dashboard_service.build_dashboard(as_of)
    assert report.as_of_date == as_of
    assert summary.as_of_date == as_of


@pytest.mark.req("REQ-020")
def test_seq_uc10_dashboard_totals(env):
    inv1, inv2 = env.two_overdue_invoices()
    summary = env.dashboard_service.build_dashboard(date(2026, 3, 15))
    assert summary.as_of_date == date(2026, 3, 15)
    assert inv1.client_id in summary.receivables_by_client
    assert inv2.client_id in summary.receivables_by_client
    assert "Acme GmbH" not in summary.receivables_by_client
    assert "EUR" in summary.receivables_by_currency
    assert "EUR" in summary.totals_by_currency
    assert summary.total_receivables_chf.currency == "CHF"


@pytest.mark.req("REQ-023")
def test_void_invoice_excluded_from_aging_and_dashboard(env):
    env.eur_rate("0.9425", date(2026, 1, 1))
    client = env.client()
    issued = env.issued_eur_invoice(client)
    env.invoice_service.void_invoice(issued.id)
    report = env.aging_service.build_aging_report(date(2026, 3, 15))
    assert report.rows == []
    summary = env.dashboard_service.build_dashboard(date(2026, 3, 15))
    assert summary.total_receivables_chf.amount == Decimal("0.00")
