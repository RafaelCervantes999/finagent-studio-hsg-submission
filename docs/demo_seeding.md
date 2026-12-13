# Demo data for generated apps (showcase previews)

A generated app opens empty. To judge its screens, preview it with realistic data created by a **seed script**:

    .venv/bin/python scripts/preview_app.py <folder with src/> --entry src/<entry>.py \
        --seed <path>/seed_demo.py [--seed-as-of 2026-12-31] [--port 8504]

`finagent/orchestrator/demo_seed.py` runs the script before the app starts:

- in a temporary copy of the app (never in the workspace: approved code and data are untouched);
- inside the same macOS sandbox as P5 tests and previews (no network, no home-folder reads, writes only in the copy);
- with the copy as working folder, so the script imports the app with `from src.<module> import ...`;
- freshly at every start; stopping the preview deletes the copy, the seeded data and anything entered.

A failing seed stops the preview with the script's output, so an app never opens half-seeded.

## Writing a seed script (any generated app)

1. **Use the app's own wiring and services**, never write the data file directly: every record then passes the
   app's validation and computations (numbering, due dates, conversions, derived statuses). Generated entry classes
   have a build method that creates the services without drawing anything (Designer rule), for example
   `app = App(); app.build_services()`.
2. **Dates relative to an as-of date**: `AS_OF = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else
   date.today()`, every date `AS_OF - timedelta(days=N)`, so aging, overdue lists and trends look the same on any
   day. `--seed-as-of` pins it.
3. **Deterministic**: fixed lists of records, no randomness, so two previews show the same figures.
4. **Cover every state and screen**: each status, each currency or category, edge cases the requirements name
   (partial payments, voids, drafts), enough rows for charts and rankings to mean something.
5. **Fictional data**: invented company names, e-mail addresses on the reserved `.example` domain.
6. **Refuse to overwrite**: exit with a message if the app already has data (ask one of its services), without
   depending on the data file's name.
7. **Print one summary line** (counts and totals), shown by the launcher.

Example: `docs/examples/demo_seed_global_ar_manager.py` (Trial #2, 11 clients, 32 rates, 35 invoices in every
status, 18 payments).

## In the Studio: P6 "Launch Populated Demo"

Once a release is approved in P6 Deployment, the deployment page offers three launches of the same approved code:

| | Launch with Saved Data | Launch Blank Application | Launch Populated Demo |
|---|---|---|---|
| Data | the records the user entered (`runtime/app/data`), kept between launches | none: an empty dataset | generated sample data |
| Where | `runtime/app` in the workspace | a temporary folder `finagent-blank-*` outside the workspace | a temporary folder `finagent-demo-*` outside the workspace |
| When stopped | the data is kept | the copy and anything entered are deleted | the copy and the sample data are deleted |
| Label | **SAVED DATA** in P6 | **BLANK** in P6 and a grey BLANK pill in the app | **DEMO** in P6 and an orange DEMO pill in the app |
| Port | from 8501 (rollback to earlier releases here) | from 8541 | from 8521 |

All three run in the OS sandbox on 127.0.0.1 only and can run side by side; Blank and Demo never read, change or
delete the saved data, and neither is a cloud publication.

**The seed is written by the Developer, not by hand** (`finagent/orchestrator/demo_data.py`). At the first demo
launch of a release, one Developer run receives the approved requirements, the design interfaces, the full source of
the entry module and the non-UI modules, and the rules above. Before anything runs:

1. **Static contract check**: imports only from `src.` (existing modules and names) and `__future__`, `datetime`,
   `decimal`, `sys`, `typing`; no `open`, `exec`, `eval`, `__import__`, dunder attributes and the like; every
   called method must exist in the app; constructor calls must match the real signatures. A failure goes back to
   the Developer inside the same run.
2. **Sandboxed dry run** in a throwaway copy: the blank app renders; the script runs through the services; data was
   stored; every page renders with the data without new errors; and **every page meant to show records is
   populated**. A page is meant to show records when, empty, it shows an empty table, a "No ... yet" message or a
   key figure at zero; it counts as populated when it gains table rows, records listed as text and buttons, other
   key figures, or loses its empty-state message. Pages without records (forms, exports) are listed as "no records
   expected" and never cause a refusal; record pages still empty are listed and the script goes back. A failure goes back to the Developer with the
   reason (3 attempts in all), then a clear error: the blank launch is never affected. The last refused script is
   kept in `runtime/demo_seed/rejected_seed.py` for diagnosis only.

The validated script is stored in `runtime/demo_seed/` (git-ignored, never in a baseline) with its SHA-256 and the
release fingerprint. Later launches and **Restart with fresh data** reuse it without an AI request; an edited
script or a new approved release is never run, it is generated again. **Generate new demo data** asks for a new
script on purpose. History records `demo_data_generated`, `demo_data_failed`, `deployment_demo_launched`,
`deployment_demo_stopped` (and failures) next to the blank launches; the release trace lists demo launches.

The manual `scripts/preview_app.py --seed` route above still works for showcase previews outside the Studio.
