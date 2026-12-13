# FinAgent Studio

A multi-agent, LLM-powered software engineering environment for financial applications, together with the three
applications we built with it.

**Course:** Coding with AI, University of St. Gallen (HSG), Winter Semester 2026<br>
**Team:** Rafael Jesús Cervantes Varela, Benjamin Jie Wei Goh, Philippe-Alexandre Alarie

| | Contents | Location |
|---|---|---|
| Environment | FinAgent Studio: Streamlit interface, orchestrator, five agents, test suite | `app.py`, `finagent/`, `tests/` |
| S1 | Personal Expense Tracker | `showcase_projects/s1_expense_tracker/` |
| S2 | Global Accounts Receivable Manager | `showcase_projects/s2_ar_manager/` |
| S3 | Corporate Treasury Dashboard | `showcase_projects/s3_treasury/` |

All three applications can be inspected, tested and launched from a fresh clone **without an API key and without
any paid model call** (see [Quick start](#2-quick-start)).

---

## 1. What FinAgent Studio is and why we built it

AI coding assistants write code quickly, but in finance code alone is not enough. A financial application also needs
requirements someone signed off, a design that matches the code, tests tied to each requirement and a record of
every change. With an assistant alone, most of that evidence is lost.

FinAgent Studio keeps the developer in control and keeps that evidence. You describe a financial application in a
few sentences. Five specialised agents take it through seven phases, and **you review and approve every artifact
before the next phase starts**. Each approval is committed to the project's own git repository, so every version can
be compared, traced and restored.

### The five agents

| Agent | Responsibility |
|---|---|
| Requirements Analyst | Turns the idea into numbered requirements (`REQ-###`) with acceptance criteria, worked examples and clarifying questions |
| Designer | Builds the UML model (use cases, classes, sequence, activity, architecture, deployment) and revises it from your comments |
| Developer | Writes one module per design class, then the deployment package |
| Tester | Writes pytest tests tagged with the requirement they verify, runs them in a sandbox and diagnoses failures |
| Change Coordinator | Analyses the impact of a change request and re-runs only the affected phases |

An orchestrator routes all work. Agents never call each other directly and never run shell commands. Each agent
chooses from a fixed list of tools and must return a result that passes a schema check.

### The seven phases

| Phase | Output | Your decision |
|---|---|---|
| P1 Requirements | Numbered requirements; you can also edit, add or remove requirements yourself | approve / reject with comment / discard |
| P2 Design | UML model rendered with PlantUML; "Why?" on any element; targeted change requests | approve / reject / discard |
| P3 Design refinement | Revised model with validation, requirement coverage, and approved and proposed diagrams side by side | approve / reject / discard |
| P4 Code | One module per class, reviewed one by one and checked against the design | accept each module, then approve the code |
| P5 Testing | Requirement-tagged tests run in the sandbox, with a coverage matrix per requirement | approve after a test run |
| P6 Deployment | Run script, dependencies and README; local launch (saved data, blank or populated demo); export package | approve the deployment |
| P7 Maintenance | Change requests, impact analysis, re-runs of the affected phases, drift repair, baseline restore | each re-run is reviewed in its own phase |

The interface shows P2 and P3 as one entry, "Design & Refinement".

### The approval process

- Each artifact moves through `DRAFT → IN_REVIEW → APPROVED`. It becomes `STALE` when an approved input changes and
  `FAILED` when a run fails.
- A phase cannot start before its inputs are approved. Agents write only to a staging area, so a failed or
  interrupted run never overwrites an approved artifact.
- **Approve** moves the staged files into place, records their hashes and commits a git tag `baseline-N`.
  **Reject** keeps the approved version. **Discard** drops a pending revision.
- Approving an upstream artifact marks everything downstream `STALE`. P7 shows what to re-run and in which order.
- Hand edits are detected (hash drift) and can be accepted, regenerated or restored from a baseline.
- The Traceability view follows every requirement to its diagrams, code, tests and deployment.

More detail: [docs/architecture.md](docs/architecture.md) and the design document
[docs/FinAgent_Studio_Master_Blueprint_v2.0.pdf](docs/FinAgent_Studio_Master_Blueprint_v2.0.pdf).

![FinAgent Studio, Deployment phase of S3, running from a fresh clone](docs/screenshots/studio_deployment.png)

*FinAgent Studio running from a fresh clone of this repository in replay mode. S3 is selected, every phase is
approved (baseline-44), and release v9 is running with saved data.*

---

## 2. Quick start

You need **macOS**, **Python 3.13** (`brew install python@3.13`) and **git**. PlantUML is optional
(`brew install plantuml`): with it, Studio renders the UML diagrams; without it, Studio shows their source.

```bash
git clone https://github.com/RafaelCervantes999/finagent-studio-hsg-submission.git
cd finagent-studio-hsg-submission

scripts/setup.sh                  # creates .venv (Studio) and .runner-venv (runs generated apps), then runs a preflight check
scripts/restore_showcases.sh      # restores S1, S2 and S3 into workspaces/ (git-ignored)

FINAGENT_LLM_MODE=replay .venv/bin/python -m streamlit run app.py
```

Open the address Streamlit prints (by default `http://localhost:8501`).

In replay mode Studio answers only from recorded model responses and never contacts the model provider. **No API
key is needed** to inspect, test or launch the three applications. Anything that would need a new model call stops
with a clear message, and nothing is billed.

You can safely run `scripts/restore_showcases.sh` again: it skips any application already in `workspaces/`. To
restore one from scratch, delete its folder under `workspaces/` and run the script again.

### Inspect, test and launch an application

1. Choose the application in the workspace selector (top right): *Personal Expense Tracker*, *Global Accounts
   Receivable Manager* or *Corporate Treasury Dashboard*.
2. Use the phases in the left sidebar to inspect its approved artifacts: **Requirements**, **Design & Refinement**
   (UML), **Code**, **Testing**, **Deployment** and **Maintenance** (change requests, baselines, versions).
3. **Testing → Run tests** runs the application's approved tests in the sandbox. This makes no AI request.
4. **Deployment → Launch with Saved Data** starts the approved release locally and shows its address
   (`http://127.0.0.1:85xx`). Open it with `127.0.0.1`, not `localhost`. This makes no AI request.

A freshly restored application starts empty. To load fictional demo data, first launch the application once with
**Launch with Saved Data**. Then run its seed script from the repository root:

```bash
# S1 Personal Expense Tracker
(cd workspaces/s1_expense_tracker/runtime/app && PYTHONPATH=. ../../../../.runner-venv/bin/python ../../../../showcase_projects/demo_data/s1_expense_tracker/seed_demo.py)

# S2 Global Accounts Receivable Manager
(cd workspaces/s2_ar_manager/runtime/app && PYTHONPATH=. ../../../../.runner-venv/bin/python ../../../../showcase_projects/demo_data/s2_ar_manager/seed_demo.py)

# S3 Corporate Treasury Dashboard
(cd workspaces/s3_treasury/runtime/app && ../../../../.runner-venv/bin/python ../../../../showcase_projects/demo_data/s3_treasury/seed_s3.py)
```

Then refresh the application's browser tab. The scripts write through the application's own services, so its
validation applies. A script stops without changes if the application already holds data. See
[showcase_projects/demo_data/README.md](showcase_projects/demo_data/README.md).

---

## 3. Showcase applications

Each showcase folder is an export of a FinAgent Studio workspace at its latest approved baseline:

| Path in the showcase folder | Contents |
|---|---|
| `requirements.md`, `requirements.json` | Approved requirements (P1) |
| `design/` | UML model (`model.json`), behaviour diagrams, design rationale (P2/P3) |
| `src/` | Generated source code (P4) |
| `tests/`, `test_runs/` | Requirement-tagged pytest tests and recorded test runs (P5) |
| `deploy/`, `deploy_runs/` | Deployment package (`run.sh`, `requirements.txt`, README) and launch records (P6) |
| `changes.jsonl`, `events.jsonl` | Maintenance change requests, and the full log of agent steps and approvals (P7) |
| `module_history/` | Earlier versions of modules that were replaced |
| `history.bundle` | The workspace's complete git history: one commit and one `baseline-N` tag per approval |
| `SHOWCASE.md` | Summary: artifact versions, baselines, last test run |

Exports never include credentials, runtime data or unapproved files, and the exporter refuses to run if it finds a
credential.

After restoring, you can browse an application's full history:

```bash
git -C workspaces/s3_treasury log --oneline --decorate
git -C workspaces/s3_treasury tag            # baseline-1 ... baseline-44
```

### S1: Personal Expense Tracker

A local, single-user tracker for personal expenses in CHF. You add, edit and delete expenses with an amount, date,
category (default or custom) and optional description. You can filter by date range and category, and see the total
and the totals per category. Data is stored in a local JSON file; a missing or corrupt file is handled safely.

- **Location:** `showcase_projects/s1_expense_tracker/` (restored to `workspaces/s1_expense_tracker/`)
- **State:** baseline-16 (requirements v3, design v4, code v5, tests v2, deployment v5). The history includes a
  maintenance request that was rolled back through a baseline restore, followed by later releases.
- **Requirements and tests:** 18 requirements; 45 tests, every requirement covered
- **Entry point:** `src/expense_app.py` (deployment: `deploy/streamlit_app.py`)

![S1 Personal Expense Tracker with fictional demo data, launched from a fresh clone](docs/screenshots/s1_expense_tracker.png)

### S2: Global Accounts Receivable Manager

A multi-currency receivables application for a small company. It manages clients, invoices with line items (draft,
issued, partially paid, paid, void), payments and manually maintained exchange rates. It provides an overdue list,
an aging report in CHF with a CSV export, and a dashboard. All amounts use exact decimal arithmetic.

- **Location:** `showcase_projects/s2_ar_manager/` (restored to `workspaces/s2_ar_manager/`)
- **State:** baseline-9 (requirements v1, design v2, code v2, tests v1, deployment v2)
- **Requirements and tests:** 27 requirements; 74 tests, every requirement covered
- **Entry point:** `src/app_shell.py` (deployment: `deploy/streamlit_app.py`)

![S2 Global Accounts Receivable Manager with fictional demo data, launched from a fresh clone](docs/screenshots/s2_ar_manager.png)

### S3: Corporate Treasury Dashboard

A treasury dashboard for a company with bank accounts in several currencies. It shows the cash position per account
and per currency converted to CHF, flags stale balances, and manages scheduled cash flows. It imports the
receivables schedule from CSV with a per-row report. Finally, it produces a 90-day daily cash forecast in CHF with
three collection scenarios (base, optimistic, pessimistic) and a 30/60/90-day summary. The "collections delay"
assumption (REQ-017) was added after the first release through the P7 maintenance workflow. Data is stored in
SQLite.

- **Location:** `showcase_projects/s3_treasury/` (restored to `workspaces/s3_treasury/`)
- **State:** baseline-44, release v9 (requirements v5, design v5, code v17, tests v19, deployment v9). This is the
  showcase with the most maintenance: requirement changes, design revisions and a UI redesign, each re-approved
  phase by phase.
- **Requirements and tests:** 17 requirements; 149 tests, every requirement covered
- **Entry point:** `src/app.py` (deployment: `deploy/streamlit_app.py`)

![S3 Corporate Treasury Dashboard with fictional demo data, launched from a fresh clone](docs/screenshots/s3_treasury.png)

The three screenshots were taken from applications launched with **Deployment → Launch with Saved Data** in a fresh
clone of this repository, after the seed scripts had loaded fictional data. They show what the interfaces look like.
The evidence that the applications work is the test runs and launches in [Section 4](#4-testing-and-verification).

### Running a generated application outside Studio

Each application also contains the deployment package that the Developer agent wrote in P6 (`deploy/run.sh`,
`deploy/requirements.txt`, `deploy/README.md`). The verified way to run the applications is through Studio as
described above, because Studio launches exactly the approved release, inside the sandbox.

---

## 4. Testing and verification

### FinAgent Studio test suite

```bash
.venv/bin/python -m pytest -q
```

The suite needs no network and no API key: it uses scripted model answers. Tests that run generated code use
`.runner-venv`, and the UML rendering tests use PlantUML. Two tests are skipped by design in a fresh clone. One
checks the local `.env` file, which a fresh clone does not have. The other is a real read-only GitHub check that
only runs when explicitly enabled. GitHub Actions also runs the suite on Ubuntu with Python 3.13
(`.github/workflows/tests.yml`).

### Fresh-clone verification (13 December 2026)

We cloned this repository into an empty folder and followed the [Quick start](#2-quick-start) with no API key in
the environment:

| Check | Result |
|---|---|
| `scripts/setup.sh` | completed; every preflight check OK |
| `scripts/restore_showcases.sh` | S1 at baseline-16, S2 at baseline-9, S3 at baseline-44, with complete change logs |
| Workspace selector | lists all three applications; each opens with every phase approved |
| Testing → Run tests, S1 | 45 passed; 18/18 requirements covered |
| Testing → Run tests, S2 | 74 passed; 27/27 requirements covered |
| Testing → Run tests, S3 | 149 passed; 17/17 requirements covered |
| Deployment → Launch with Saved Data | S1, S2 and S3 each started and served its interface on `127.0.0.1` |
| Seed scripts | S1: 35 expenses; S2: 12 clients, 29 invoices; S3: 5 accounts, 10 scheduled flows, 8 invoices |
| Full test suite (`pytest -q`) | **1389 passed, 2 skipped** (the two by-design skips above), 0 failed |
| Model calls and cost | none; replay mode, no API key set |

---

## 5. Configuration (optional)

Live AI work (creating a new application, running the agents, maintenance requests) needs an
[OpenRouter](https://openrouter.ai) API key:

```bash
cp .env.example .env        # set OPENROUTER_API_KEY in .env; .env is git-ignored and never committed
.venv/bin/python -m streamlit run app.py
```

| Setting | Meaning |
|---|---|
| `OPENROUTER_API_KEY` | OpenRouter key (live and record modes only) |
| `FINAGENT_LLM_MODE` | `live` (default); `record` (live, and every answer is stored in the workspace's `llm_cache/`); `replay` (answers only from that cache, no key needed) |
| `FINAGENT_MODEL`, `FINAGENT_MAX_TOKENS` | Leave unset to use the defaults (`deepseek/deepseek-v4.1-flash-1017`, 131,072 tokens) |
| `FINAGENT_WORKSPACES_DIR` | Where workspaces are stored; default `workspaces/` (git-ignored) |
| `FINAGENT_RUNNER_PYTHON` | Another interpreter for generated code instead of `.runner-venv` |

`scripts/preflight.py` lists what is ready and gives the fix for anything missing. It reports whether a key is set,
never the key itself.

### Safety

- Generated code runs only in a sandbox (`sandbox-exec` on macOS): no internet, no reading of the home folder, writes
  only to its own run folder, and no API keys in its environment.
- Agents cannot run shell commands. Generated code that imports process, network-server or dynamic-code modules is
  refused before review.
- Nothing is published without the developer's explicit confirmation in P6.

---

## 6. Known limitations

- **macOS for full isolation.** The operating-system sandbox uses macOS `sandbox-exec`. On other systems, generated
  code runs in a temporary copy with a minimal environment only, reported as "process" isolation. The Studio test
  suite also passes on Ubuntu (GitHub Actions); the showcase walkthrough was verified on macOS.
- **Python 3.13** is required; `scripts/setup.sh` checks for it.
- **PlantUML is optional.** Without it, P2/P3 show the PlantUML source instead of rendered diagrams.
- **New AI work needs a key.** Without an OpenRouter key, run Studio in replay mode. Inspecting, testing and
  launching the showcases work; generating, revising or maintaining an application does not.
- **"Launch Populated Demo" (P6) needs one AI request**, in which the Developer writes the demo data. Without a key,
  use **Launch with Saved Data** and the seed scripts in `showcase_projects/demo_data/`.
- **Restored logs.** The importer restores the logs as they were at the last baseline.
  `scripts/restore_showcases.sh` then copies the complete exported logs, so maintenance requests recorded after the
  last baseline appear with their final status.
- **The applications are prototypes**, not production systems: single-user, local, data in JSON or SQLite files, no
  authentication. S2 uses manually entered exchange rates; S3 uses fixed mock FX rates.
- **Only the latest baseline is unpacked.** Earlier versions are in each application's git history
  (`history.bundle`, restored as `workspaces/<app>/.git`).
- **The demo data is fictional.** All company names, clients and amounts were invented for the demonstration.

---

## 7. Repository layout

```
app.py                       Streamlit interface of FinAgent Studio
finagent/agents/             agent definitions, prompts, runner (JSON action protocol)
finagent/llm/                gateway to OpenRouter (live / record / replay), cache, usage log
finagent/artifacts/          workspace, manifest (artifact states), requirements and design models, git baselines
finagent/orchestrator/       phases, checks, test runs, deployment, maintenance, traceability, showcase export/import
finagent/ui/                 interface views
scripts/setup.sh             one-command setup (.venv, .runner-venv, preflight)
scripts/restore_showcases.sh restores S1, S2 and S3 into workspaces/
scripts/showcase.py          export or import a workspace as a showcase
scripts/preview_app.py       preview a generated application outside Studio (developer tool)
showcase_projects/           S1, S2, S3 and their fictional demo data
docs/                        design document, architecture, roadmap audit, development logs, screenshots
tests/                       test suite of FinAgent Studio
```

This repository is a submission snapshot of our private development repository (commit `cef4bbb`,
12 December 2026), published with a fresh git history. The development logs
([docs/devlog_rafael.md](docs/devlog_rafael.md), [docs/devlog_teammate.md](docs/devlog_teammate.md)) record how the
work progressed. Each application's complete history is in its `history.bundle`.
