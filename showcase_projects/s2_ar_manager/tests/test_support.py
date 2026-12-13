import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.aging_service import AgingService
from src.client_repository import ClientRepository
from src.client_service import ClientService
from src.currency import Currency
from src.dashboard_service import DashboardService
from src.exchange_rate_repository import ExchangeRateRepository
from src.fx_rate_service import FxRateService
from src.invoice_repository import InvoiceRepository
from src.invoice_service import InvoiceService
from src.json_store import JsonStore
from src.money import Money
from src.payment_service import PaymentService


class Env:
    """A wired application over one temporary JSON data file."""

    def __init__(self, path):
        self.path = Path(path)
        self.store = JsonStore(str(self.path))
        self.client_repository = ClientRepository(self.store)
        self.invoice_repository = InvoiceRepository(self.store)
        self.exchange_rate_repository = ExchangeRateRepository(self.store)
        self.client_service = ClientService(self.client_repository, self.invoice_repository)
        self.fx_rate_service = FxRateService(self.exchange_rate_repository, self.invoice_repository)
        self.invoice_service = InvoiceService(
            self.invoice_repository, self.client_repository, self.fx_rate_service
        )
        self.payment_service = PaymentService(self.invoice_repository)
        self.aging_service = AgingService(self.invoice_repository, self.client_repository)
        self.dashboard_service = DashboardService(self.invoice_repository)

    # --- setup helpers -------------------------------------------------

    def client(
        self,
        name="Acme GmbH",
        country="Germany",
        email="billing@acme.de",
        currency=Currency.EUR,
        terms=30,
    ):
        return self.client_service.create_client(name, country, email, currency, terms)

    def eur_rate(self, rate="0.9425", effective=date(2026, 1, 1)):
        return self.fx_rate_service.create_rate(Currency.EUR, Decimal(rate), effective)

    def draft(self, client, issue_date=date(2026, 1, 10), as_of=date(2026, 1, 10)):
        return self.invoice_service.create_draft(client.id, issue_date, as_of)

    def add_line(self, invoice, quantity="10", price="150.00", currency="EUR"):
        return self.invoice_service.add_line(
            invoice.id, Decimal(quantity), Money(Decimal(price), currency)
        )

    def issue(self, invoice, issue_date=date(2026, 1, 10), as_of=date(2026, 1, 10)):
        self.invoice_service.issue_invoice(invoice.id, issue_date, as_of)
        return self.invoice_service.get_invoice(invoice.id)

    def reload(self, invoice):
        return self.invoice_service.get_invoice(invoice.id)

    def issued_eur_invoice(
        self, client=None, issue_date=date(2026, 1, 10), as_of=date(2026, 1, 10)
    ):
        """Issue the worked-example invoice: 10 x 150.00 + 1 x 99.99 = 1599.99 EUR."""
        if client is None:
            client = self.client()
        draft = self.draft(client, issue_date, as_of)
        self.invoice_service.add_line(
            draft.id, Decimal("10"), Money(Decimal("150.00"), "EUR")
        )
        self.invoice_service.add_line(
            draft.id, Decimal("1"), Money(Decimal("99.99"), "EUR")
        )
        return self.issue(draft, issue_date, as_of)

    def two_overdue_invoices(self):
        """INV-0001 due 2026-02-09 (999.99 EUR open) and INV-0002 due 2026-03-01 (500.00 EUR open)."""
        self.eur_rate("0.9425", date(2026, 1, 1))
        acme = self.client(name="Acme GmbH")
        inv1 = self.issued_eur_invoice(acme, date(2026, 1, 10), date(2026, 1, 10))
        self.payment_service.record_payment(
            inv1.id,
            Money(Decimal("600.00"), "EUR"),
            Currency.EUR,
            date(2026, 2, 1),
            date(2026, 2, 1),
        )
        beta = self.client(
            name="Beta Ltd",
            country="United Kingdom",
            email="billing@beta.co.uk",
        )
        draft2 = self.draft(beta, date(2026, 1, 30), date(2026, 1, 30))
        self.invoice_service.add_line(
            draft2.id, Decimal("5"), Money(Decimal("100.00"), "EUR")
        )
        inv2 = self.issue(draft2, date(2026, 1, 30), date(2026, 1, 30))
        return inv1, inv2


@pytest.mark.req("REQ-024")
def test_money_conversion_uses_exact_decimals():
    converted = Money(Decimal("1599.99"), "EUR").convert(Decimal("0.9425"))
    assert converted == Money(Decimal("1507.99"), "CHF")
    assert converted.amount == Decimal("1507.99")
