# Demo data for the showcase applications

A freshly restored application starts empty. These scripts fill it with **fictional** data for a demonstration.
Every record is created through the application's own services, so its validation applies. No data file is written
directly. Each script stops without changing anything if the application already holds data. Dates count back from
the day you run the script, so the data always looks current.

| Application | Script | Data |
|---|---|---|
| S1 Personal Expense Tracker | `s1_expense_tracker/seed_demo.py` | 35 expenses in CHF spread over about six months, in 9 categories |
| S2 Global Accounts Receivable Manager | `s2_ar_manager/seed_demo.py` | 12 fictional clients (`.example` addresses), manual exchange rates, 29 invoices in 5 currencies (draft, issued, partially paid, paid, void), payments; every aging bucket is filled |
| S3 Corporate Treasury Dashboard | `s3_treasury/seed_s3.py` | 5 bank accounts in CHF, EUR, USD and MXN (one stale balance), 10 scheduled flows, 8 customer invoices imported through the app's CSV import; see [s3_treasury/README.md](s3_treasury/README.md) |

S1 and S2 were written by FinAgent Studio's Developer agent during a "Launch Populated Demo" run in P6. They are
copied here so the data can be loaded without an AI request. S3's script was written by the team.

## Load the data

1. Restore the applications and start Studio (repository [README](../../README.md), Quick start).
2. In Studio, select the application and click **Deployment → Launch with Saved Data**.
3. From the repository root, run the application's script inside its runtime folder:

```bash
(cd workspaces/s1_expense_tracker/runtime/app && PYTHONPATH=. ../../../../.runner-venv/bin/python ../../../../showcase_projects/demo_data/s1_expense_tracker/seed_demo.py)
(cd workspaces/s2_ar_manager/runtime/app && PYTHONPATH=. ../../../../.runner-venv/bin/python ../../../../showcase_projects/demo_data/s2_ar_manager/seed_demo.py)
(cd workspaces/s3_treasury/runtime/app && ../../../../.runner-venv/bin/python ../../../../showcase_projects/demo_data/s3_treasury/seed_s3.py)
```

4. Refresh the application's browser tab (the address Studio shows, for example `http://127.0.0.1:8513`).

`PYTHONPATH=.` lets the S1 and S2 scripts import the application's `src` package. The S3 script sets up its own
import path.
