"""Load the S3 Treasury Dashboard presentation data through the app's own services, as a treasurer would type it.

Run it in the folder of the running app (the one holding treasury.db and src/), see README.md:
    python seed_s3.py            # dates relative to today
    python seed_s3.py 2026-12-10 # dates relative to another day
It refuses to run when accounts already exist, so nothing is ever loaded twice.
--sim (development only): print the forecast at 0 and 30 days collection delay as well."""
import csv, sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, ".")
args = [a for a in sys.argv[1:] if not a.startswith("--")]
as_of = date.fromisoformat(args[0]) if args else date.today()
sim = "--sim" in sys.argv
import src.app as appmod
from src.app import App

d = lambda n: (as_of + timedelta(days=n)).isoformat()
HERE = Path(__file__).resolve().parent

svc = App.build_services(App.__new__(App))
if sim:   # the fixed app ships these rates; the unfixed one has none
    from src.fx_rate import FxRate
    from src.mock_fx_rate_provider import MockFxRateProvider
    from decimal import Decimal
    import inspect
    params = list(inspect.signature(FxRate).parameters)
    rates = [FxRate(**dict(zip(params, (p, Decimal(r), as_of, "mock")))) for p, r in
             (("EUR/CHF", "0.9412"), ("USD/CHF", "0.8815"), ("MXN/CHF", "0.0440"))]
    svc["fx_service"].provider = MockFxRateProvider(rates) if hasattr(svc["fx_service"], "provider") else None
    for name in ("cash_position_service", "forecast_service"):
        s = svc[name]
        for attr in vars(s):
            if attr.endswith("fx_service"):
                getattr(s, attr).__dict__.update({k: MockFxRateProvider(rates) for k in vars(getattr(s, attr))
                                                  if "provider" in k})

A = svc["account_service"]
if A.list_accounts():
    sys.exit("This app already holds accounts: the demo data is loaded once, into an empty app (see README.md).")
accounts = {
    "ops": A.create_account("Operating account", "Alpine Cantonal Bank", "CHF", "175000.00", d(0)),
    "pay": A.create_account("Payroll account", "Alpine Cantonal Bank", "CHF", "42000.00", d(0)),
    "eur": A.create_account("EUR collections", "Rhine Commerce Bank", "EUR", "96500.00", d(-1)),
    "usd": A.create_account("USD treasury", "Atlantic Trust", "USD", "58200.00", d(-2)),
    "mxn": A.create_account("Mexico operations", "Banco del Valle", "MXN", "1250000.00", d(-12)),  # stale (>7 days)
}
ident = lambda acc: getattr(acc, "account_id", None) or getattr(acc, "id")
F = svc["flow_service"]
flows = [("Office rent", "ops", "CHF", "18000.00", 1, "outflow"), ("Office rent", "ops", "CHF", "18000.00", 31, "outflow"),
         ("Office rent", "ops", "CHF", "18000.00", 61, "outflow"),
         ("Payroll", "pay", "CHF", "165000.00", 25, "outflow"), ("Payroll", "pay", "CHF", "165000.00", 55, "outflow"),
         ("Payroll", "pay", "CHF", "165000.00", 85, "outflow"),
         ("Supplier payment (Lyon)", "eur", "EUR", "48000.00", 20, "outflow"),
         ("Loan repayment", "usd", "USD", "30000.00", 45, "outflow"),
         ("Supplier payment (Monterrey)", "mxn", "MXN", "600000.00", 35, "outflow"),
         ("Innovation grant", "eur", "EUR", "12000.00", 70, "inflow")]
for desc, acc, cur, amt, day, direction in flows:
    F.record_flow(desc, ident(accounts[acc]), cur, amt, d(day), direction)

header = ["customer", "invoice id", "currency", "amount", "expected receipt date"]
clean = [("Nordwerk GmbH", "INV-2041", "EUR", "84000.00", d(12)), ("Lakeside Robotics", "INV-2042", "USD", "62000.00", d(18)),
         ("Matterhorn Clinics", "INV-2043", "CHF", "71500.00", d(22)), ("Bodensee Logistik", "INV-2044", "EUR", "39500.00", d(40)),
         ("Pacific Instruments", "INV-2045", "USD", "47000.00", d(50)), ("Grupo Sierra", "INV-2046", "MXN", "980000.00", d(58)),
         ("Jura Medical", "INV-2047", "CHF", "53000.00", d(66)), ("Nordwerk GmbH", "INV-2048", "EUR", "45000.00", d(78))]
import tempfile
with tempfile.TemporaryDirectory() as folder:      # the invoices go in through the app's own CSV import
    path = Path(folder) / "ar_schedule.csv"
    with open(path, "w", newline="") as handle:
        csv.writer(handle).writerows([header, *clean])
    report = svc["ar_import_service"].import_csv(str(path))
print(f"Loaded {len(accounts)} accounts, {len(flows)} scheduled flows and {report.imported_count} invoices "
      f"(as of {as_of.isoformat()}). Refresh the browser.")
if sim:
    fs = svc["forecast_service"]
    for delay in (0, 30):
        r = fs.generate_forecast(as_of, delay) if "collections_delay_days" in str(__import__("inspect").signature(fs.generate_forecast)) else fs.generate_forecast(as_of)
        for sc in r.scenarios:
            low = min(sc.points, key=lambda p: p.balance_chf.amount)
            print(f"delay {delay:>2} {sc.name:<12} day30 {sc.points[29].balance_chf.amount:>12} day90 {sc.points[-1].balance_chf.amount:>12}  low {low.balance_chf.amount:>12} on {low.point_date}")
