# WP1 model spike results

- Generated (UTC): 2026-11-08T03:11:14+00:00
- Model: `deepseek/deepseek-v4.1-flash-1017`
- Mode: record | Runs: 2 | Scenarios: 8 | max_tokens: 2048
- Budget: 40 calls, $0.05 | Stopped early: no

## Summary metrics

| Metric | Value |
| --- | --- |
| Scenario runs | 16 |
| API calls (including repairs) | 16 |
| JSON valid, first reply | 100% |
| Schema valid, first reply | 100% |
| Schema valid, after repair | 100% |
| Decision correct | 100% |
| Repair rate | 0% |
| Error rate | 0% |
| Truncation rate | 0% |
| Avg total tokens per scenario | 987 |
| Avg reasoning tokens per scenario | 111 |
| Largest single completion | 1624 tokens |
| Avg latency (live calls) | 2.08 s |
| p95 latency (live calls) | 8.34 s |
| Total billed cost | $0.004423 |
| Avg cost per scenario | $0.000276 |

## Per scenario

| Scenario | Tests | Correct | First-try schema | Repaired | Errors | Avg tokens | Avg latency | Decisions seen |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `ra_vague_idea` | P1: asks clarifying questions instead of guessing | 2/2 | 2/2 | 0 | 0 | 1059 | 2.66 s | ask_user x2 |
| `ra_due_date_tool` | Computes example values with a tool instead of guessing | 2/2 | 2/2 | 0 | 0 | 921 | 1.44 s | tool:date_calc x2 |
| `ra_final_requirements` | Knows when to stop asking and deliver requirements | 2/2 | 2/2 | 0 | 0 | 2121 | 6.72 s | final x2 |
| `designer_validate` | Validates a new design version before presenting it | 2/2 | 2/2 | 0 | 0 | 657 | 0.82 s | tool:validate_design x2 |
| `developer_conformance` | Checks generated code against the design before presenting it | 2/2 | 2/2 | 0 | 0 | 672 | 1.79 s | tool:conformance_check x2 |
| `tester_route_code_bug` | Routes a code bug to the Developer | 2/2 | 2/2 | 0 | 0 | 838 | 1.11 s | final x2 |
| `tester_route_requirement` | Routes a requirement/design contradiction to the Requirements Analyst | 2/2 | 2/2 | 0 | 0 | 902 | 1.22 s | final x2 |
| `coordinator_impact` | P7: runs impact analysis before planning a change | 2/2 | 2/2 | 0 | 0 | 728 | 0.90 s | tool:impact_query x2 |

## Recommendation

- `FINAGENT_MAX_TOKENS`: 3328 (twice the largest single completion, rounded up to 256, minimum 1024).
