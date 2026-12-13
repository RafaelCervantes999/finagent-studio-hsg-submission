<!-- finagent showcase export -->
# Personal Expense Tracker

Exported from a FinAgent Studio workspace. Every file is the approved version committed at the latest baseline; nothing unapproved, no runtime data and no credentials are included.

## Artifacts

| Artifact | State | Approved version |
|---|---|---|
| requirements | APPROVED | 3 |
| design | APPROVED | 4 |
| code | APPROVED | 5 |
| tests | APPROVED | 2 |
| deployment | APPROVED | 5 |

## Baselines (approvals)

| Baseline | Date | Approval |
|---|---|---|
| baseline-1 | 2026-12-06 | approve requirements v1 |
| baseline-2 | 2026-12-06 | approve design v1 |
| baseline-3 | 2026-12-06 | approve design v2 |
| baseline-4 | 2026-12-06 | approve code v1 |
| baseline-5 | 2026-12-06 | approve code v2 (stale: tests) |
| baseline-6 | 2026-12-06 | approve tests v1 |
| baseline-7 | 2026-12-06 | approve deployment v1 |
| baseline-8 | 2026-12-12 | approve code v3 (stale: tests, deployment) |
| baseline-9 | 2026-12-12 | approve tests v1 |
| baseline-10 | 2026-12-12 | approve deployment v2 |
| baseline-11 | 2026-12-12 | approve requirements v2 (stale: design, code, tests, deployment) |
| baseline-12 | 2026-12-13 | restore baseline-10 after maintenance request 7d12d7cc37bd (requirements, design, code, tests, deployment) |
| baseline-13 | 2026-12-13 | approve deployment v4 |
| baseline-14 | 2026-12-13 | approve code v5 (stale: tests, deployment) |
| baseline-15 | 2026-12-13 | approve tests v2 |
| baseline-16 | 2026-12-13 | approve deployment v5 |

## Last test run

run-006 (2026-12-13): 45 of 45 tests passed, status passed.

## Contents

| Folder | Files |
|---|---|
| (top level) | 7 |
| deploy | 5 |
| deploy_runs | 4 |
| design | 10 |
| module_history | 11 |
| src | 11 |
| test_runs | 6 |
| tests | 6 |

`history.bundle` holds the whole git history: one commit and tag per approval.

## Reproduce

Restore the workspace, with its baselines, and open it in FinAgent Studio:

```bash
.venv/bin/python scripts/showcase.py import {this folder} --slug <new_name>
.venv/bin/python -m streamlit run app.py
```

Viewing, running the tests (P5), launching the app (P6) and inspecting changes (P7) need no model call. Re-running an AI phase calls the model (live mode).
