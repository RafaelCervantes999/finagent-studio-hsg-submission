<!-- finagent showcase export -->
# Corporate Treasury Dashboard

Exported from a FinAgent Studio workspace. Every file is the approved version committed at the latest baseline; nothing unapproved, no runtime data and no credentials are included.

## Artifacts

| Artifact | State | Approved version |
|---|---|---|
| requirements | APPROVED | 5 |
| design | APPROVED | 5 |
| code | APPROVED | 17 |
| tests | APPROVED | 19 |
| deployment | APPROVED | 9 |

## Baselines (approvals)

| Baseline | Date | Approval |
|---|---|---|
| baseline-1 | 2026-12-07 | approve requirements v1 |
| baseline-2 | 2026-12-07 | approve design v1 |
| baseline-3 | 2026-12-07 | approve code v1 |
| baseline-4 | 2026-12-07 | approve code v2 (stale: tests) |
| baseline-5 | 2026-12-07 | approve code v3 |
| baseline-6 | 2026-12-07 | approve code v4 |
| baseline-7 | 2026-12-07 | approve tests v2 |
| baseline-8 | 2026-12-07 | approve tests v3 |
| baseline-9 | 2026-12-07 | approve tests v4 |
| baseline-10 | 2026-12-07 | approve deployment v1 |
| baseline-11 | 2026-12-07 | approve code v5 (stale: tests, deployment) |
| baseline-12 | 2026-12-07 | approve code v6 (stale: tests) |
| baseline-13 | 2026-12-07 | approve tests v6 |
| baseline-14 | 2026-12-07 | approve deployment v2 |
| baseline-15 | 2026-12-07 | approve requirements v2 (stale: design, code, tests, deployment) |
| baseline-16 | 2026-12-07 | approve design v2 |
| baseline-17 | 2026-12-07 | approve code v7 |
| baseline-18 | 2026-12-07 | approve tests v7 |
| baseline-19 | 2026-12-07 | approve deployment v3 |
| baseline-20 | 2026-12-07 | approve code v8 (stale: tests, deployment) |
| baseline-21 | 2026-12-07 | approve code v9 (stale: tests) |
| baseline-22 | 2026-12-07 | approve tests v9 |
| baseline-23 | 2026-12-07 | approve deployment v4 |
| baseline-24 | 2026-12-07 | approve requirements v3 (stale: design, code, tests, deployment) |
| baseline-25 | 2026-12-07 | approve design v3 |
| baseline-26 | 2026-12-07 | approve code v10 |
| baseline-27 | 2026-12-07 | approve code v11 (stale: tests) |
| baseline-28 | 2026-12-07 | restore baseline-23 after maintenance request 4ef1bbf19119 (requirements, design, code, tests, deployment) |
| baseline-29 | 2026-12-07 | approve tests v13 (stale: deployment) |
| baseline-30 | 2026-12-07 | approve requirements v5 (stale: design, code, tests) |
| baseline-31 | 2026-12-07 | approve design v5 |
| baseline-32 | 2026-12-07 | approve code v14 |
| baseline-33 | 2026-12-07 | approve tests v14 |
| baseline-34 | 2026-12-07 | approve deployment v6 |
| baseline-35 | 2026-12-07 | approve code v15 (stale: tests, deployment) |
| baseline-36 | 2026-12-07 | approve tests v15 |
| baseline-37 | 2026-12-08 | restore baseline-36 after maintenance request f952fb1dd11d (tests, deployment) |
| baseline-38 | 2026-12-08 | restore baseline-37 after maintenance request e86ccb3a9e88 (tests) |
| baseline-39 | 2026-12-08 | approve code v16 (stale: tests, deployment) |
| baseline-40 | 2026-12-08 | approve tests v19 |
| baseline-41 | 2026-12-08 | approve deployment v8 |
| baseline-42 | 2026-12-12 | approve code v17 (stale: tests, deployment) |
| baseline-43 | 2026-12-12 | approve tests v19 |
| baseline-44 | 2026-12-12 | approve deployment v9 |

## Last test run

run-036 (2026-12-12): 149 of 149 tests passed, status passed.

## Contents

| Folder | Files |
|---|---|
| (top level) | 7 |
| deploy | 5 |
| deploy_runs | 7 |
| design | 8 |
| maintenance | 1 |
| module_history | 52 |
| src | 36 |
| test_history | 6 |
| test_runs | 36 |
| tests | 32 |

`history.bundle` holds the whole git history: one commit and tag per approval.

## Reproduce

Restore the workspace, with its baselines, and open it in FinAgent Studio:

```bash
.venv/bin/python scripts/showcase.py import {this folder} --slug <new_name>
.venv/bin/python -m streamlit run app.py
```

Viewing, running the tests (P5), launching the app (P6) and inspecting changes (P7) need no model call. Re-running an AI phase calls the model (live mode).
