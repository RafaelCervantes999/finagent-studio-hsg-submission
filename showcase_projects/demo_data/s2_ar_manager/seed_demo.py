'''Demo data for the Global Accounts Receivable Manager (P6 Deployment).

Fills an empty data file with realistic clients, manual exchange rates,
invoices (draft, issued, partially paid, paid and void), payments and enough
history for the overdue list, the aging report (all buckets) and the dashboard.

Run from the application folder:
    python seed_demo_data.py [YYYY-MM-DD]
'''

from __future__ import annotations

import sys
from datetime import date, timedelta
from decimal import Decimal

from src.aging_bucket import AgingBucket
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

# Same data file the application shell uses (src/app_shell.py).
DATA_FILE_PATH = 'data/global_ar_data.json'

AS_OF = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()


def days_before(offset: int) -> date:
    '''Return the calendar date offset days before the as-of date.'''
    return AS_OF - timedelta(days=offset)


# --- Application object graph, wired exactly as AppShell._build_services does.
json_store = JsonStore(DATA_FILE_PATH)
client_repository = ClientRepository(json_store)
invoice_repository = InvoiceRepository(json_store)
exchange_rate_repository = ExchangeRateRepository(json_store)

fx_rate_service = FxRateService(exchange_rate_repository, invoice_repository)
client_service = ClientService(client_repository, invoice_repository)
invoice_service = InvoiceService(
    invoice_repository,
    client_repository,
    fx_rate_service,
)
payment_service = PaymentService(invoice_repository)
aging_service = AgingService(invoice_repository, client_repository)
dashboard_service = DashboardService(invoice_repository)

# --- Only fill an empty application.
if (
    client_service.list_clients()
    or invoice_service.list_invoices('')
    or fx_rate_service.list_rates()
):
    sys.exit('The app already has data; demo data is only added to an empty app.')


# --- Manual CHF-per-unit exchange rates spread over the last six months.
# (currency, rate, effective date)
rate_specs = [
    (Currency.EUR, Decimal('0.9380'), days_before(170)),
    (Currency.EUR, Decimal('0.9400'), days_before(95)),
    (Currency.EUR, Decimal('0.9425'), days_before(40)),
    (Currency.EUR, Decimal('0.9450'), AS_OF + timedelta(days=30)),  # future-dated, unused
    (Currency.USD, Decimal('0.8750'), days_before(170)),
    (Currency.USD, Decimal('0.8800'), days_before(60)),
    (Currency.GBP, Decimal('1.1150'), days_before(150)),
    (Currency.GBP, Decimal('1.1250'), days_before(30)),
    (Currency.JPY, Decimal('0.0058'), days_before(160)),
    (Currency.JPY, Decimal('0.0059'), days_before(20)),
]

for currency, rate, effective_date in rate_specs:
    fx_rate_service.create_rate(currency, rate, effective_date)


# --- Client profiles: every supported currency and terms from 0 to 60 days.
# (name, country, contact e-mail, billing currency, default terms in days)
client_specs = [
    ('Nordwind Handels GmbH', 'Germany', 'billing@nordwind-handels.example', Currency.EUR, 30),
    ('Lakeshore Instruments Inc.', 'United States', 'ap@lakeshore-instruments.example', Currency.USD, 45),
    ('Helvetia Präzision AG', 'Switzerland', 'rechnung@helvetia-praezision.example', Currency.CHF, 30),
    ('Albion Marine Services Ltd', 'United Kingdom', 'accounts@albion-marine.example', Currency.GBP, 60),
    ('Sakura Components K.K.', 'Japan', 'billing@sakura-components.example', Currency.JPY, 30),
    ('Vallée Lumineuse SARL', 'France', 'facturation@vallee-lumineuse.example', Currency.EUR, 15),
    ('Marisma Logística S.A.', 'Spain', 'pagos@marisma-logistica.example', Currency.EUR, 45),
    ('Cederberg Analytics AB', 'Sweden', 'invoicing@cederberg-analytics.example', Currency.EUR, 30),
    ('Aurora Bay Retail Inc.', 'Canada', 'finance@aurora-bay.example', Currency.USD, 30),
    ('Kestrel Ridge Trading Ltd', 'Ireland', 'billing@kestrel-ridge.example', Currency.EUR, 30),
    ('Pinewood Atelier GmbH', 'Austria', 'office@pinewood-atelier.example', Currency.EUR, 0),
    ('Thornbury Print Works Ltd', 'United Kingdom', 'accounts@thornbury-print.example', Currency.GBP, 30),
]

clients = {}
for name, country, email, currency, terms_days in client_specs:
    clients[name] = client_service.create_client(
        name,
        country,
        email,
        currency,
        terms_days,
    )


# --- Invoices.
# (client, issue offset in days before AS_OF, lines as (quantity, unit price),
#  payments as (amount, payment offset), mode)
# mode: 'issue' (issued, payments optional), 'paid' (issued and fully paid),
#       'void' (issued without payments and then voided), 'draft' (left as draft)
invoice_specs = [
    # Over 90 days overdue.
    ('Nordwind Handels GmbH', 160, [('12', '145.00')], [], 'issue'),
    ('Lakeshore Instruments Inc.', 165, [('8', '420.00')], [('1000.00', 140)], 'issue'),
    ('Sakura Components K.K.', 135, [('40', '3200.00')], [], 'issue'),
    ('Vallée Lumineuse SARL', 120, [('2.5', '480.00')], [('300.00', 100)], 'issue'),
    # 61-90 days overdue.
    ('Albion Marine Services Ltd', 140, [('6', '210.50')], [], 'issue'),
    ('Marisma Logística S.A.', 110, [('5', '320.00')], [], 'issue'),
    # 31-60 days overdue.
    ('Cederberg Analytics AB', 90, [('1', '1850.00'), ('4', '95.00')], [], 'issue'),
    ('Aurora Bay Retail Inc.', 85, [('10', '132.40')], [('500.00', 70)], 'issue'),
    ('Kestrel Ridge Trading Ltd', 75, [('3', '740.00')], [], 'issue'),
    ('Pinewood Atelier GmbH', 45, [('7', '260.00')], [], 'issue'),
    # 1-30 days overdue.
    ('Lakeshore Instruments Inc.', 58, [('4', '615.00')], [], 'issue'),
    ('Sakura Components K.K.', 50, [('15', '4500.00')], [('20000.00', 40), ('5000.00', 25)], 'issue'),
    ('Cederberg Analytics AB', 38, [('2', '1350.00')], [], 'issue'),
    ('Kestrel Ridge Trading Ltd', 35, [('5.5', '180.00')], [], 'issue'),
    ('Pinewood Atelier GmbH', 3, [('2', '640.00')], [], 'issue'),
    # Current (not yet due) issued and partially paid invoices.
    ('Albion Marine Services Ltd', 55, [('2', '890.00')], [], 'issue'),
    ('Marisma Logística S.A.', 42, [('12', '88.50')], [], 'issue'),
    ('Albion Marine Services Ltd', 28, [('1', '3400.00')], [], 'issue'),
    ('Helvetia Präzision AG', 25, [('2', '1890.00')], [('1000.00', 20)], 'issue'),
    ('Sakura Components K.K.', 18, [('25', '2800.00')], [], 'issue'),
    ('Aurora Bay Retail Inc.', 12, [('3', '449.99')], [('400.00', 10)], 'issue'),
    ('Marisma Logística S.A.', 8, [('9', '145.75')], [], 'issue'),
    ('Nordwind Handels GmbH', 6, [('10', '150.00'), ('1', '99.99')], [('600.00', 4)], 'issue'),
    # Paid invoices (excluded from the aging report and dashboard).
    ('Helvetia Präzision AG', 150, [('3', '1250.00')], [('3750.00', 140)], 'paid'),
    ('Nordwind Handels GmbH', 70, [('2', '980.00')], [('1960.00', 50)], 'paid'),
    ('Nordwind Handels GmbH', 15, [('4', '512.25')], [('2049.00', 5)], 'paid'),
    # Void invoice (kept visible with status void, outstanding 0.00).
    ('Vallée Lumineuse SARL', 10, [('6', '275.00')], [], 'void'),
    # Drafts (editable, never aged, never on the dashboard).
    ('Kestrel Ridge Trading Ltd', 2, [('3', '420.00')], [], 'draft'),
    ('Lakeshore Instruments Inc.', 1, [('2', '780.00')], [], 'draft'),
]

for client_name, issue_offset, line_specs, payment_specs, mode in invoice_specs:
    client = clients[client_name]
    currency = client.billing_currency
    issue_date = days_before(issue_offset)

    invoice = invoice_service.create_draft(client.id, issue_date, AS_OF)

    for quantity_text, price_text in line_specs:
        invoice_service.add_line(
            invoice.id,
            Decimal(quantity_text),
            Money(Decimal(price_text), currency.value),
        )

    if mode == 'draft':
        continue

    invoice_service.issue_invoice(invoice.id, issue_date, AS_OF)

    for amount_text, payment_offset in payment_specs:
        payment_service.record_payment(
            invoice.id,
            Money(Decimal(amount_text), currency.value),
            currency,
            days_before(payment_offset),
            AS_OF,
        )

    if mode == 'void':
        invoice_service.void_invoice(invoice.id)


# --- Summary of what the demo shows.
invoices = invoice_service.list_invoices('')
status_counts: dict[str, int] = {}
for invoice in invoices:
    status_counts[invoice.status.value] = status_counts.get(invoice.status.value, 0) + 1
payment_count = sum(len(invoice.payments) for invoice in invoices)

dashboard = dashboard_service.build_dashboard(AS_OF)
aging_report = aging_service.build_aging_report(AS_OF)
overdue = aging_service.list_overdue(AS_OF)

status_text = ', '.join(
    f'{status}={count}' for status, count in sorted(status_counts.items())
)
bucket_text = ', '.join(
    f'{bucket.value}={aging_report.total_for_bucket(bucket)}'
    for bucket in AgingBucket
)

print(
    f'Demo data as of {AS_OF.isoformat()}: '
    f'{len(client_specs)} clients, {len(rate_specs)} exchange rates, '
    f'{len(invoices)} invoices ({status_text}), {payment_count} payments; '
    f'{len(overdue)} overdue invoices, aging rows {len(aging_report.rows)} '
    f'[{bucket_text}]; total receivables {dashboard.total_receivables_chf}, '
    f'overdue {dashboard.overdue_chf}, aging CSV file aging_{AS_OF.isoformat()}.csv'
)
