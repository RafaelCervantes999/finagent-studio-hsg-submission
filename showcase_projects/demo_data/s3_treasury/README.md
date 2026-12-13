# S3 Treasury Dashboard: presentation data

`seed_s3.py` loads a fictional Swiss company into the S3 app through the app's own services, the same way a
treasurer would enter it. Dates are relative to the day you run it, so the story works on any presentation day.

| What | Data |
|---|---|
| Bank accounts | 5 in CHF, EUR, USD and MXN; the Mexico balance is 12 days old (stale-balance warning) |
| Scheduled flows | Monthly payroll and rent, supplier payments in EUR and MXN, a USD loan repayment, an EUR grant |
| Customer invoices | 8 invoices over the 90 days, imported through the app's CSV import |

## Load it (once, into an empty app)

1. Restore S3 if you don't have it yet (from the repository root):
   `.venv/bin/python scripts/showcase.py import showcase_projects/s3_treasury --slug s3_treasury`
2. Start FinAgent Studio, open **Corporate Treasury Dashboard** → **P6** → **Launch app** (saved data).
3. In a terminal, from the repository root:
   ```bash
   cd workspaces/s3_treasury/runtime/app
   ../../../../.runner-venv/bin/python ../../../../showcase_projects/demo_data/s3_treasury/seed_s3.py
   ```
4. Open the address P6 shows (for example `http://127.0.0.1:8501`; use `127.0.0.1`, not `localhost`) or refresh
   its tab.

The script stops without changing anything if the app already holds accounts. Load the data on the day you present:
the dates count from the day it runs, and loaded a day early, one rent payment drops out of the 90 days and the
delay-30 dip below zero disappears.

## The 60-second demo

1. **Cash positions:** cash in 4 currencies, all shown in CHF with the FX rate used. Point out the stale Mexico
   balance.
2. **Forecast, collections delay 0:** three scenarios over 90 days. Base ends around CHF 158k, pessimistic around
   CHF 95k.
3. **Forecast, collections delay 30:** the pessimistic line dips **below zero just before the March payroll**. If
   customers pay a month late, payroll is at risk. The delay input was added after the first release, through
   FinAgent's P7 maintenance workflow.
