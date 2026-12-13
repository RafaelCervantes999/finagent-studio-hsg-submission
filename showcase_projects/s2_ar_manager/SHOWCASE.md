<!-- finagent showcase export -->
# Global Accounts Receivable Manager

Exported from a FinAgent Studio workspace. Every file is the approved version committed at the latest baseline; nothing unapproved, no runtime data and no credentials are included.

## Artifacts

| Artifact | State | Approved version |
|---|---|---|
| requirements | APPROVED | 1 |
| design | APPROVED | 2 |
| code | APPROVED | 2 |
| tests | APPROVED | 1 |
| deployment | APPROVED | 2 |

## Baselines (approvals)

| Baseline | Date | Approval |
|---|---|---|
| baseline-1 | 2026-12-06 | approve requirements v1 |
| baseline-2 | 2026-12-06 | approve design v1 |
| baseline-3 | 2026-12-06 | approve design v2 |
| baseline-4 | 2026-12-06 | approve code v1 |
| baseline-5 | 2026-12-06 | approve tests v1 |
| baseline-6 | 2026-12-06 | approve deployment v1 |
| baseline-7 | 2026-12-12 | approve code v2 (stale: tests, deployment) |
| baseline-8 | 2026-12-12 | approve tests v1 |
| baseline-9 | 2026-12-12 | approve deployment v2 |

## Last test run

run-005 (2026-12-12): 74 of 74 tests passed, status passed.

## Contents

| Folder | Files |
|---|---|
| (top level) | 7 |
| deploy | 5 |
| deploy_runs | 2 |
| design | 12 |
| module_history | 7 |
| src | 31 |
| test_runs | 5 |
| tests | 9 |

`history.bundle` holds the whole git history: one commit and tag per approval.

## Reproduce

Restore the workspace, with its baselines, and open it in FinAgent Studio:

```bash
.venv/bin/python scripts/showcase.py import {this folder} --slug <new_name>
.venv/bin/python -m streamlit run app.py
```

Viewing, running the tests (P5), launching the app (P6) and inspecting changes (P7) need no model call. Re-running an AI phase calls the model (live mode).
