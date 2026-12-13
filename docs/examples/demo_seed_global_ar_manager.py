"""Demo data for the Global Accounts Receivable Manager showcase.

Creates a realistic, fictional receivables book through the app's own services, so every record passes the same
validation and computations as data entered on screen (invoice numbers, due dates, rate snapshots, CHF values,
derived statuses). Nothing is written to the data file directly.

Run by the preview launcher in its sandboxed temporary copy (working folder = the copy):
    .venv/bin/python scripts/preview_app.py <demo folder> --entry src/app_shell.py --seed <demo folder>/seed/seed_demo.py

Dates are relative to the as-of date (today, or YYYY-MM-DD as the first argument), so the overdue list and the
aging buckets look the same whichever day the preview starts. Client names and e-mail domains (.example) are
fictional.
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from decimal import Decimal

from src.app_shell import AppShell
from src.currency import Currency
from src.invoice_status import InvoiceStatus
from src.money import Money

AS_OF = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()

# name, country, accounts-payable e-mail, billing currency, payment terms (days)
CLIENTS = {
    "alpine": ("Alpine Precision Instruments AG", "Switzerland", "accounts.payable@alpine-precision.example", "CHF", 30),
    "rheinwerk": ("Rheinwerk Logistik GmbH", "Germany", "kreditoren@rheinwerk-logistik.example", "EUR", 30),
    "lumiere": ("Lumière Cosmétiques SA", "France", "comptabilite@lumiere-cosmetiques.example", "EUR", 45),
    "hudson": ("Hudson Ridge Analytics Inc.", "United States", "ap@hudsonridge-analytics.example", "USD", 30),
    "pacific": ("Pacific Crest Trading LLC", "United States", "payables@pacificcrest-trading.example", "USD", 60),
    "thames": ("Thames Valley Engineering Ltd", "United Kingdom", "finance@thamesvalley-eng.example", "GBP", 30),
    "highland": ("Highland Renewables plc", "United Kingdom", "ap@highland-renewables.example", "GBP", 45),
    "kansai": ("Kansai Motion Robotics K.K.", "Japan", "keiri@kansai-motion.example", "JPY", 60),
    "ceresio": ("Lago Ceresio Hospitality SA", "Switzerland", "contabilita@lagoceresio-hotels.example", "CHF", 20),
    "iberia": ("Iberia Solar Componentes S.L.", "Spain", "pagos@iberiasolar.example", "EUR", 90),
    "maple": ("Maple Harbour Medical Ltd", "Canada", "accountspayable@mapleharbour-medical.example", "USD", 45),
}

# CHF per 1 unit, one rate per month (oldest first); the newest months are used
RATES = {
    "EUR": ["0.9412", "0.9385", "0.9352", "0.9318", "0.9344", "0.9296", "0.9271", "0.9302", "0.9287"],
    "USD": ["0.8188", "0.8124", "0.8067", "0.7985", "0.8032", "0.8110", "0.8076", "0.8041", "0.7998"],
    "GBP": ["1.0956", "1.0912", "1.0868", "1.0795", "1.0834", "1.0761", "1.0702", "1.0748", "1.0723"],
    "JPY": ["0.005547", "0.005512", "0.005468", "0.005431", "0.005487", "0.005405", "0.005372", "0.005398",
            "0.005361"],
}

# client, issued N days before the as-of date, lines (quantity, unit price), notes, outcome
#   outcome: "open" | "void" | "draft" | list of payments (N days before the as-of date, amount or "rest")
INVOICES = [
    ("alpine", 200, [("1", "18500.00"), ("12", "500.00")], "Annual calibration contract, metrology lab", [(175, "rest")]),
    ("rheinwerk", 190, [("150", "125.00")], "Warehouse slotting optimisation, 150 consulting hours", [(162, "rest")]),
    ("kansai", 182, [("4", "800000.00")], "Servo controller firmware licences, 4 production lines", [(130, "rest")]),
    ("pacific", 175, [("1", "30000.00"), ("80", "150.00")], "Trade compliance platform, set-up and onboarding",
     [(120, "16800.00")]),
    ("iberia", 168, [("2", "14500.00"), ("1", "7400.00")], "Inverter test benches, delivery and installation", "open"),
    ("thames", 160, [("64", "200.00")], "Structural review, Reading depot extension", [(128, "rest")]),
    ("hudson", 152, [("1", "9600.00")], "Issued in error (duplicate of a purchase order); voided", "void"),
    ("lumiere", 150, [("1", "21300.00"), ("40", "150.00")], "Packaging line audit and follow-up workshops",
     [(120, "13650.00"), (101, "rest")]),
    ("ceresio", 140, [("1", "6200.00"), ("1", "1650.00")], "Corporate event hosting, catering supplement", "open"),
    ("highland", 135, [("1", "18000.00"), ("24", "150.00")], "Grid connection study, phase 1", [(85, "9000.00")]),
    ("maple", 128, [("3", "5300.00")], "Sterilisation monitoring sensors, quarterly supply", [(95, "rest")]),
    ("alpine", 120, [("2", "15600.00")], "Laser interferometer service kits", [(92, "rest")]),
    ("kansai", 110, [("1", "3850000.00"), ("1", "1000000.00")], "Robot cell integration, milestone 2",
     [(40, "2000000.00")]),
    ("rheinwerk", 100, [("112", "127.50")], "Route planning analytics, October retainer", "open"),
    ("pacific", 95, [("1", "27500.00")], "Customs data feed, annual subscription", "open"),
    ("hudson", 90, [("76", "150.00")], "Churn model refresh, 76 analyst hours", [(62, "rest")]),
    ("thames", 84, [("1", "12750.00"), ("21", "200.00")], "Bridge bearing inspection, Kingston", [(50, "6000.00")]),
    ("iberia", 80, [("1", "8900.00")], "Duplicate of an earlier delivery invoice; voided", "void"),
    ("lumiere", 75, [("1", "16240.00"), ("1", "3400.00")], "Retail display prototypes and freight", "open"),
    ("alpine", 70, [("8", "2300.00")], "On-site calibration days, Q3", "open"),
    ("maple", 62, [("1", "22750.00")], "Imaging software maintenance, year 2", [(20, "10000.00")]),
    ("ceresio", 55, [("1", "5420.00")], "Board retreat accommodation", [(38, "rest")]),
    ("highland", 50, [("1", "13200.00")], "Turbine foundation survey", "open"),
    ("rheinwerk", 45, [("1", "19500.00"), ("40", "135.00")], "Cross-dock automation design and workshops",
     [(10, "12000.00")]),
    ("kansai", 40, [("3", "920000.00")], "Vision inspection modules", "open"),
    ("hudson", 35, [("55", "150.00")], "Dashboard development, 55 hours", "open"),
    ("pacific", 28, [("1", "19300.00")], "Supplier risk screening, annual licence", [(12, "rest")]),
    ("iberia", 24, [("4", "10450.00")], "Panel efficiency test series, four sites", "open"),
    ("alpine", 18, [("1", "26750.00")], "Coordinate measuring machine overhaul", "open"),
    ("thames", 14, [("45", "210.00")], "Fatigue assessment, crane girders", "open"),
    ("lumiere", 10, [("1", "15600.00")], "Shelf-life study, winter range", [(3, "5000.00")]),
    ("maple", 6, [("2", "6990.00")], "Infusion pump calibration rigs", "open"),
    ("highland", 4, [("1", "11800.00"), ("10", "150.00")], "Grid connection study, phase 2 (awaiting PO number)",
     "draft"),
    ("rheinwerk", 2, [("96", "127.50")], "Route planning analytics, November retainer", "draft"),
    ("ceresio", 1, [("1", "4380.00")], "Year-end client dinner, to be confirmed", "draft"),
]


def months_back(day: date, count: int) -> list[date]:
    """The first day of the `count` months ending with the month of `day`, oldest first."""
    firsts, current = [], day.replace(day=1)
    for _ in range(count):
        firsts.append(current)
        current = (current - timedelta(days=1)).replace(day=1)
    return firsts[::-1]


def main() -> None:
    app = AppShell()                          # the same wiring as the running app, without drawing anything
    build = getattr(app, "build_services", None) or getattr(app, "_build_services", None)
    if build is not None:                     # older entry classes build on demand instead of in __init__
        build()
    clients, invoices, fx = app.client_service, app.invoice_service, app.fx_rate_service
    if clients.list_clients():
        sys.exit("The app already has data; the demo seed only fills an empty app.")

    client_ids = {key: clients.create_client(name, country, email, Currency(currency), terms).id
                  for key, (name, country, email, currency, terms) in CLIENTS.items()}

    oldest_issue = AS_OF - timedelta(days=max(days for _, days, *_ in INVOICES))
    months = 1                                # enough monthly rates to cover the oldest invoice
    while months_back(AS_OF, months)[0] > oldest_issue:
        months += 1
    if months > min(len(values) for values in RATES.values()):
        sys.exit("Not enough monthly rates for the oldest invoice; extend RATES.")
    for currency, values in RATES.items():
        for first, value in zip(months_back(AS_OF, months), values[-months:]):
            fx.create_rate(Currency(currency), Decimal(value), first)

    for client, days, lines, notes, outcome in INVOICES:
        issue_date = AS_OF - timedelta(days=days)
        draft = invoices.create_draft(client_ids[client], issue_date, AS_OF)
        currency = draft.currency
        for quantity, price in lines:
            invoices.add_line(draft.id, Decimal(quantity), Money(Decimal(price), currency.value))
        invoices.update_notes(draft.id, notes)
        if outcome == "draft":
            continue
        invoices.issue_invoice(draft.id, issue_date, AS_OF)
        if outcome == "void":
            invoices.void_invoice(draft.id)
        elif isinstance(outcome, list):
            for paid_days, amount in outcome:
                open_amount = invoices.get_invoice(draft.id).outstanding()
                paid = open_amount if amount == "rest" else Money(Decimal(amount), currency.value)
                app.payment_service.record_payment(draft.id, paid, currency, AS_OF - timedelta(days=paid_days), AS_OF)

    stored = app.invoice_repository.list_all()
    by_status = {status.name.lower().replace("_", " "): sum(1 for i in stored if i.status == status)
                 for status in InvoiceStatus}
    open_chf = sum((i.outstanding_chf().amount for i in stored
                    if i.status in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID)), Decimal("0"))
    print(f"Seeded as of {AS_OF.isoformat()}: {len(client_ids)} clients, {len(fx.list_rates())} exchange rates, "
          f"{len(stored)} invoices ({', '.join(f'{n} {s}' for s, n in by_status.items() if n)}), "
          f"{sum(len(i.payments) for i in stored)} payments, open receivables CHF {open_chf:,.2f}")


if __name__ == "__main__":
    main()
