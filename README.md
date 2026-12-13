# FinAgent Studio

Multi-agent, LLM-powered software engineering environment for financial applications.
Coding with AI, University of St. Gallen, Winter Semester 2026.

You describe a financial application in a few sentences. Five agents (Requirements Analyst, Designer, Developer,
Tester, Change Coordinator) take it through seven phases, and you review and approve every artifact before the next
phase starts:

| Phase | What you get |
|---|---|
| P1 Requirements | numbered requirements with acceptance criteria and worked examples; clarifying questions; edit, add or remove a requirement yourself |
| P2 Design | UML model: use cases, classes, sequence and activity diagrams, architecture and deployment, rendered in the interface; ask why an element is there, or request a change to one element |
| P3 Design refinement | the design revised from your comments, with validation and requirement coverage; proposed and approved diagrams side by side; discard a revision to go back to the approved design |
| P4 Code | one module per design class, generated and reviewed one by one, checked against the design |
| P5 Testing | pytest tests tagged with their requirement, written in batches of related requirements for larger apps, run in a sandbox, failures diagnosed |
| P6 Deployment | run script, dependencies, settings template and README; launch locally with saved data, blank or with generated demo data; export package; optional GitHub publication |
| P7 Maintenance | change requests with impact analysis, re-running only the affected phases; drift detection and repair; baseline restore |

Every approval is a git commit (`baseline-N`) in the project's own workspace, so every change can be compared and
undone. The Traceability tab follows each requirement to its diagrams, code, tests and deployment.

Architecture and design decisions: [docs/architecture.md](docs/architecture.md) and
[docs/FinAgent_Studio_Master_Blueprint_v2.0.pdf](docs/FinAgent_Studio_Master_Blueprint_v2.0.pdf).

## Setup (macOS)

On a fresh machine or a clean checkout (Python 3.13 and git installed):

```bash
scripts/setup.sh                   # creates .venv (Studio) and .runner-venv (runs generated code), then checks
brew install plantuml              # optional: rendered UML diagrams in P2/P3 (otherwise the source is shown)
cp .env.example .env               # optional: add your OpenRouter key for live/record mode; replay needs none
.venv/bin/python -m streamlit run app.py
```

`scripts/setup.sh` is safe to run again. `scripts/preflight.py` lists what is ready and, for anything missing, the
command that fixes it (it never shows the key, only whether one is set). Without `.runner-venv`, P5 and P6 say so
before any click, and the tests that need it are skipped, not failed.

`.env` is never committed. Settings (all optional except the key in live and record mode):

| Setting | Meaning |
|---|---|
| `OPENROUTER_API_KEY` | OpenRouter key (live and record modes) |
| `FINAGENT_LLM_MODE` | `live` (default), `record` (live, and every answer is stored in the workspace's `llm_cache/`), `replay` (answers only from that cache, no key needed) |
| `FINAGENT_MODEL`, `FINAGENT_MAX_TOKENS` | leave unset: the recorded showcases replay only with the defaults (`deepseek/deepseek-v4.1-flash-1017`, 131,072 tokens) |
| `FINAGENT_WORKSPACES_DIR` | where workspaces live; default `workspaces/` (git-ignored) |
| `FINAGENT_RUNNER_PYTHON` | another interpreter for generated code instead of `.runner-venv` |

## Running the tests

```bash
pytest -q                     # the whole suite: no network, no API key, about 5 minutes
```

The suite uses scripted model answers. One test (a real read-only GitHub check) is opt-in and skipped by default.
Tests that run generated code need `.runner-venv` and are skipped without it; the UML tests need PlantUML.

## Showcases and offline replay

`showcase_projects/` holds the exported showcases: S1 Personal Expense Tracker, S2 Global Accounts Receivable
Manager, and `replay_p1_p7`, a small app recorded from the first idea to a maintenance release. Each folder holds the
approved requirements, design, code, tests and deployment of its latest baseline, the logs, the whole history
(`history.bundle`, one tag per approval), a `SHOWCASE.md` summary and `replay/`: every model answer of its recorded
scenarios and the exact steps that produced them. Credentials, runtime data and unapproved files are never exported.

Replay a showcase without an API key or network, and check that it reproduces the recording byte for byte:

```bash
.venv/bin/python scripts/showcase.py verify showcase_projects/s2_ar_manager
```

`verify` restores the scenario's start baseline in a temporary folder, clicks the same steps through Studio
(`app.py`) in replay mode, and compares the baselines, artifact versions, test results and a digest of every
approved file with the recording. To click through it yourself:

```bash
.venv/bin/python scripts/showcase.py import showcase_projects/s2_ar_manager --slug s2_demo --baseline 6
FINAGENT_LLM_MODE=replay .venv/bin/python -m streamlit run app.py      # type the texts of replay/scenarios.json
```

A replay answers only from the recording: a request that differs (other text, other model or token settings,
changed agent prompts) is a clear error, never a silent model call; record it again with
`scripts/showcase.py record` (live calls, a daily budget check between steps). Other commands:

```bash
.venv/bin/python scripts/showcase.py export workspaces/<slug> showcase_projects/<name> [--scenarios recorded.json]
.venv/bin/python scripts/showcase.py import showcase_projects/<name> --slug <new_slug> [--baseline N]
.venv/bin/python scripts/showcase.py record scenarios.json --workspaces <empty folder> [--start <export>]
```

To preview a generated app with demo data outside Studio: `scripts/preview_app.py` (see
[docs/demo_seeding.md](docs/demo_seeding.md)).

## Safety

- Generated code runs only in a sandbox (`sandbox-exec` on macOS): no internet, no reading of your home folder,
  writing only in a temporary folder, no API keys in its environment.
- Agents cannot run shell commands; generated code that imports process, network-server or dynamic-code modules is
  refused before review.
- Nothing is published without your explicit confirmation in P6.

## Repository layout

```
app.py                 Streamlit interface
finagent/agents/       agent definitions, prompts, runner (JSON action protocol)
finagent/llm/          gateway to OpenRouter (live / record / replay), cache, usage log
finagent/artifacts/    workspace, manifest (artifact states), requirements and design models, git baselines
finagent/orchestrator/ phases, checks, test runs, deployment, maintenance, traceability, showcase export
finagent/ui/           interface views
scripts/               preview_app.py, showcase.py
showcase_projects/     exported showcases
docs/                  blueprint, architecture, audit, dev logs
tests/                 pytest suite
```

## Team

Coding with AI, HSG, Winter Semester 2026. Development logs: [docs/devlog_rafael.md](docs/devlog_rafael.md),
[docs/devlog_teammate.md](docs/devlog_teammate.md).
