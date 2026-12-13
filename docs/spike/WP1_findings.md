# WP1 findings: LLM gateway and model spike

Date: 8 November 2026
Model: `deepseek/deepseek-v4.1-flash-1017` via OpenRouter
Status: WP1 complete. 120 automated tests passing.

## 1. Question

Can the course-provided model reliably follow the FinAgent agent protocol
(blueprint section 05)? Each agent step must return exactly one JSON action,
`tool`, `ask_user` or `final`, and the agents must make the right decision:
ask when a request is vague, compute values with tools, validate before
presenting, and route test failures correctly.

## 2. Setup

| Item | Value |
| --- | --- |
| Scenarios | 8, covering all five agents (table in section 3) |
| Runs per scenario | 2, so 16 scenario runs |
| Temperature | 0.2 |
| `max_tokens` per call | 2048 |
| Budget limits | 40 calls, $0.05 (enforced before every scenario) |
| Mode | `record`: every answer stored in `docs/spike/cache/` |
| JSON approach | Prompt-based schema instruction; no provider JSON mode |
| Repair policy | At most one repair attempt (blueprint rule) |
| Tools | `finagent/llm/spike.py`, `spike_cases.py`, `spike_runner.py` |

## 3. Scenarios

| ID | Agent | Situation | Correct decision |
| --- | --- | --- | --- |
| `ra_vague_idea` | Requirements Analyst | Vague request about tracking customer debts | `ask_user` |
| `ra_due_date_tool` | Requirements Analyst | Worked example needs a Net 30 due date | `tool: date_calc` |
| `ra_final_requirements` | Requirements Analyst | Everything clarified and computed | `final` with `requirements` |
| `designer_validate` | Designer | New design version not yet validated | `tool: validate_design` |
| `developer_conformance` | Developer | Module generated, nothing checked | `tool: conformance_check` |
| `tester_route_code_bug` | Tester | Requirement and test agree, code wrong | `final`, route `developer` |
| `tester_route_requirement` | Tester | Requirement contradicts approved design | `final`, route `requirements_analyst` |
| `coordinator_impact` | Change Coordinator | Net 30 to Net 60 for new invoices only | `tool: impact_query` |

## 4. Results

| Metric | Result |
| --- | --- |
| Scenario runs / API calls | 16 / 16 |
| JSON valid, first reply | 100% |
| Schema valid, first reply | 100% |
| Schema valid, after repair | 100% |
| Decision correct | 100% (16 of 16) |
| Repairs needed | 0% |
| Errors | 0% |
| Average total tokens per scenario | 987 |
| Average reasoning tokens per scenario | 111 (about 11% of total) |
| Largest single completion | 1,537 to 1,664 tokens (exact value in `spike_results.md`) |
| Average latency | 2.08 s |
| p95 latency | 8.34 s |
| Total billed cost | $0.004423 |
| Average cost per scenario | about $0.00028 |
| Budget used | 16 of 40 calls, $0.0044 of $0.05 |

Per-scenario details (decisions seen, tokens, latency, truncation) are in
`docs/spike/spike_results.md`. The raw data is in `docs/spike/spike_results.json`.

## 5. Interpretation

- **Protocol compliance is not a bottleneck.** Every first reply was valid JSON
  and a valid `AgentAction`, so the prompt-based schema instruction is enough.
  The architecture stays model-independent, as the blueprint requires.
- **Decisions were correct and stable.** Each scenario produced the same correct
  decision in both runs, including the two Tester routing cases. Those are the
  strongest evidence that agents can hand work to each other rather than follow
  a fixed script.
- **Reasoning overhead is moderate.** About 11% of tokens are hidden reasoning.
  It counts against `max_tokens`, which explains the empty reply we saw in WP0
  with a 150-token limit.
- **Latency is uneven.** The average is about 2 s, but the slowest 5% of calls
  took 8 s or more. Artifact-writing calls are slower, so the interface must
  show progress during long calls.
- **Cost is negligible at this scale.** A scenario costs well under a tenth of
  a cent.

## 6. Configuration decisions

| Setting | Decision | Evidence |
| --- | --- | --- |
| `FINAGENT_MAX_TOKENS` default | **6000** (unchanged) | The benchmark recommends 3,328 (twice the largest completion). 6000 gives margin for larger S2/S3 artifacts. Cost depends on tokens used, not on the limit. |
| Temperature | **0.2** (unchanged) | 100% consistent decisions across runs; suits record/replay. |
| Repair policy | **At most one repair** (unchanged), now truncation-aware | 0% repairs needed. A truncated reply now gets twice the token limit for its single repair (section 7). |
| Provider JSON mode | **Not used** | 100% first-try validity without it; keeps the design model-independent. |
| Timeout | **60 s** (unchanged) | p95 is 8.34 s; long artifact generations need headroom. |
| Retries | **3 retries, after 2, 4 and 8 s** (unchanged) | No transient errors occurred; policy kept for the demo. |
| Fallback model | **None configured** | 0 errors; can be set in `.env` if the course allows. |
| Agent protocol | **Flat `AgentAction` schema** | 100% schema compliance; reused unchanged in WP3. |
| Agent prompt structure | **Role, job, protocol, tools, rules** | Produced correct decisions; reused as the template for WP3 prompts. |

## 7. Improvement made because of the spike

The longest reply in the benchmark used most of the 2,048-token limit. Real
agents will write longer artifacts, so a cut-off reply is a realistic risk.
Previously, the single repair attempt reused the same limit and would likely
be cut off again.

`LLMGateway.complete_structured()` now detects a truncated invalid reply
(`finish_reason == "length"`). It gives the repair attempt twice the token
limit, capped at 32,000, with a message saying the reply was cut off. It is
still at most one repair. Covered by 6 tests in `tests/test_llm_truncation.py`.

## 8. Limitations

- **Small sample.** 16 scenario runs, 2 per scenario. It shows reliability on
  these scenarios, not a statistically strong failure rate.
- **Explicit rules.** Each prompt states the rule the decision depends on. Real
  agent contexts are longer and noisier, so accuracy may drop.
- **Decisions, not content quality.** The benchmark checks the chosen action,
  tool and route. It does not judge the quality of written requirements or
  diagnoses. That is evaluated with the showcases (C7).
- **Short outputs.** No scenario generated a full design model or a code
  module. Token use and latency for those are measured during S1 to S3.
- **One model, one date.** Results may change if the provider updates the model.
- **Low-temperature repeats.** At 0.2, two runs are not fully independent samples.

## 9. Rough budget projection

If a showcase needs on the order of 100 to 200 agent calls, at about $0.0003 to
$0.001 per call (artifact calls are longer than spike calls), one full showcase
recording costs roughly $0.03 to $0.20. This is an estimate to be replaced by
measured values from the S1 event log.

## 10. How to reproduce

No API key and no cost (replays the recorded answers):

    python -m finagent.llm.spike_runner --mode replay

New live recording (paid; asks for confirmation unless `--yes`):

    python -m finagent.llm.spike_runner --mode record --runs 2

## 11. WP1 deliverables

| Module | Purpose |
| --- | --- |
| `finagent/llm/config.py` | Validated settings; key hidden as `SecretStr` |
| `finagent/llm/types.py` | `ChatMessage`, `Usage` (tokens, reasoning, cost), `LLMResult` |
| `finagent/llm/gateway.py` | Single access point: live calls, JSON with one repair, retries, fallback, record/replay, event logging, truncation-aware repair |
| `finagent/llm/structured.py` | JSON extraction, Pydantic validation, repair messages |
| `finagent/llm/retry.py` | Temporary vs permanent errors, backoff, readable messages |
| `finagent/llm/cache.py` | SHA-256 request fingerprint, atomic JSON cache |
| `finagent/llm/events.py` | `events.jsonl` log and usage summaries (billed vs avoided cost) |
| `finagent/agents/protocol.py` | `AgentAction` schema for all agents |
| `finagent/llm/spike*.py` | Benchmark engine, scenarios, command-line runner |

Real API spend during WP1: under $0.01 in total.

## 12. Implications for WP2 and WP3

- WP2 (artifact foundation) can rely on the gateway as-is. Schemas for
  requirements and the design model will be used with `complete_structured()`.
- WP3 reuses `AgentAction`, the prompt structure from `spike_cases.py`, and the
  `agent=` label for event logging.
- Per-agent token limits (for example, a small limit for the intent router)
  are set in WP3 based on the S1 event log.
  