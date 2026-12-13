# FinAgent Studio: architecture

FinAgent Studio turns a short idea for a financial application into requirements, a UML design, code, tests and a
running app, then keeps all of them aligned when something changes. The source of truth for the design decisions
is `docs/FinAgent_Studio_Master_Blueprint_v2.0.pdf`; this page describes what the code implements today.

```
 Streamlit UI (app.py, finagent/ui/)            one workspace selected at a time, P1-P7 navigation
        │  actions (approve, reject, run phase, generate module, run tests, launch, change request)
        ▼
 Orchestrator (finagent/orchestrator/)          state machine per artifact, review gates, baselines, routing
        │                      │
        ▼                      ▼
 AgentRunner (finagent/agents/)                 deterministic tools (finagent/tools, orchestrator/*_checks)
   JSON action protocol, max 8 steps,           date_calc, decimal_calc, validate_design, coverage_check,
   result schemas validated in the run          conformance/sequence/fin_lint/safety checks, run_tests,
        │                                       deploy_check, smoke_test, impact_query, drift_scan, git_diff
        ▼
 LLMGateway (finagent/llm/)                     the only code that talks to the model (OpenRouter):
   live / record / replay, retries, repair      structured output, token and cost log, response cache
        │
        ▼
 Workspace (finagent/artifacts/)                one folder and one git repository per project:
   requirements.json, design/model.json,       manifest.json (states, versions, hashes), events.jsonl,
   src/, tests/, deploy/, staging/             baseline-N git tag per approval
        │
        ▼
 Sandbox (orchestrator/sandbox.py)              generated code runs only here: macOS sandbox-exec, no network
                                                (localhost only for apps), no home-folder reads, no API keys
```

## Phases and agents

| Phase | Agent | Produces | Review gate |
|---|---|---|---|
| P1 Requirements | Requirements Analyst | `requirements.json` (REQ-###, acceptance criteria, worked examples), clarifying questions; the developer can also edit, add or remove a requirement directly (`requirement_edits.py`, no model call, staged as a proposal) | approve / reject with comment / discard |
| P2 Design | Designer | `design/model.json`: use cases, classes, sequence and activity diagrams, deployment; PlantUML rendered from it. "Why?" on any element is answered from the design itself (`design_explain.py`, no model call); "Change this element" sends a targeted request to the Designer | approve / reject / discard |
| P3 Design refinement | Designer | a revised model from the user's comments; validation and requirement coverage shown; approved and proposed diagrams side by side | approve / reject / discard |
| P4 Code | Developer | one module per design class, generated and accepted one by one, then submitted as a whole | accept per module, approve the code |
| P5 Testing | Tester | pytest files tagged with `@pytest.mark.req("REQ-###")`; runs in the sandbox; failure diagnosis. More than 5 requirements: one Tester run per batch of related requirements (`test_batches.py`), checked and merged into one proposal; a failed batch is retried alone | approve the tests after a run |
| P6 Deployment | Developer | `deploy/` (run.sh, requirements.txt, .env.example, README); smoke test; local launch with saved data, blank, or a populated demo; export package; optional GitHub publication under explicit user control | approve the deployment |
| P7 Maintenance | Change Coordinator | change requests (requirement, design or code change, bug fix), impact analysis, ordered re-runs of only the affected phases, drift repair, baseline restore | each re-run is reviewed in its own phase |

Five agents (`finagent/agents/definitions.py`); the Blueprint v2.0 replaced the original seven. Each agent has a
system prompt, an allow-list of tools, a step limit (8) and a Pydantic result schema. An invalid result is sent back
to the agent with the exact error inside the same run; only a valid result reaches the orchestrator.

## Artifact lifecycle

Every artifact (requirements, design, code, tests, deployment) has a state in `manifest.json`:
`DRAFT → IN_REVIEW → APPROVED`, with `STALE` when an approved input changes and `FAILED` when a run fails.

- A phase cannot start before its inputs are approved; agents write only to `staging/`.
- Approval moves the staged files into place, records file hashes and commits `baseline-N` in the workspace's own
  git repository. Rejection discards the proposal and keeps the approved version in place; the new version
  stays open as a draft for the agent's next run.
- Discard (requirements and design, `revision_discard.py`) drops a pending revision: the last approved version
  applies again at once (STALE if its inputs changed since it was approved), with no model call and no baseline.
- A failed or interrupted run never overwrites an approved artifact (tested with simulated model failures).
- Deletion rule (agreed by the team): an agent may propose deleting a generated file, but the deletion must be
  shown in the proposal and needs the developer's explicit approval; an approved file is never deleted silently.
  Approval writes only the staged files, so a file left out of a proposal stays. The one deletion at approval is a
  code module whose class left the design: the review card names it beforehand and it is kept in `module_history/`.
  Restoring a baseline in P7 and cleaning up a local release are developer actions with their own confirmation.
- Approving an upstream artifact marks every downstream artifact `STALE`; P7 shows what to re-run and in which order.
- Files edited by hand are detected (hash drift and design/code comparison) and can be accepted, regenerated or
  restored from a baseline.

## Traceability (criterion C5)

Links are computed, not stored (Blueprint v2.0): requirement IDs in the design model's `traces`, the module path
of each design class, and the `req` marker of each test. `trace_graph.py` builds the graph requirement → use case →
class → module → test → deployment, used by the trace views, `impact_query` and `drift_scan`. Each requirement's
chain also lists its P5 failures, their diagnosed cause and the fixes made for them.

## Deterministic checks (no model call)

| Check | Where | Effect |
|---|---|---|
| `validate_design`, `coverage_check` | P2/P3 (`design_checks.py`) | structural errors, PlantUML syntax errors of the behaviour diagrams (local PlantUML), and requirements without design elements |
| `conformance_check` | P4 (`code_checks.py`) | a module must define its design class with every design method; blocks |
| `safety_scan` | P4 | process, shell, network-server and dynamic-code calls are refused; blocks |
| `sequence_check` | P4 | messages of the sequence diagrams that do not appear as calls; reported |
| `fin_lint` | P4 | float on amounts, hidden current-time calls, `round()` on amounts; reported to the Developer and the reviewer |
| contract check, import check | P4 (`code_contracts.py`, `code_assembly.py`) | calls and imports between modules must exist |
| `run_tests` | P5 (`test_run.py`) | pytest in the sandbox, results per test and per requirement |
| `deploy_check`, `smoke_test` | P6 (`deployment.py`) | deployment files against the deployment diagram; health check of the started app |
| demo-data validation | P6 (`demo_data.py`) | a generated seed script is dry-run in the sandbox and every record screen must show data |

## LLM gateway

`finagent/llm/gateway.py` is the only module that calls the model.

- **Modes** (`FINAGENT_LLM_MODE`): `live` calls OpenRouter; `record` calls OpenRouter and stores every request and
  answer in the workspace's `llm_cache/`; `replay` answers only from that cache, and a missing answer is a clear
  error, never a silent call.
- Transient errors are retried after 2, 4 and 8 seconds; an invalid JSON answer gets one repair prompt with the
  exact error; an answer cut off at the output limit is continued.
- Every call logs input, output and reasoning tokens and the cost in `events.jsonl`; the sidebar shows the daily total.
- The model is configured in `.env` (`FINAGENT_MODEL`, default `deepseek/deepseek-v4.1-flash-1017`, the model the
  university key allows).

## Safety

- Generated code never runs in the Studio process: tests, previews and launches run with the isolated
  `.runner-venv` interpreter inside `sandbox-exec` (no internet, localhost only for the app's own port, no reading
  of the home folder, writing only in the run folder), with an environment without API keys.
- Agents never run shell commands; they choose among fixed tools. The P4 safety scan refuses generated code that
  imports `subprocess`, `socket`, `pickle` and similar, or calls `eval`, `exec`, `os.system` and similar.
- `.env` is git-ignored; `tests/test_repository_secrets.py` scans every file git would commit for credentials, and
  publishing and showcase export refuse files containing one (only the kind is reported, never the value).
- Workspaces are independent folders with their own git history; a run lock prevents two runs on one workspace.
- GitHub publication (P6) happens only after explicit confirmation by the user; nothing is published automatically.

## Workspace layout

```
workspaces/<slug>/
  workspace.json         project name
  requirements.json      canonical requirements (requirements.md is rendered from it)
  design/model.json      canonical design; behavior/*.puml, generated/*.puml rendered from it
  src/  tests/  deploy/  the approved application, its tests and deployment files
  staging/               proposals under review (never committed)
  manifest.json          states, versions, file hashes, baseline counter
  events.jsonl           agent steps, tool calls, tokens, decisions
  test_runs/  deploy_runs/   results of P5 runs and P6 smoke tests
  runtime/               local launches and their data (never committed, never exported)
  .git                   one commit and tag baseline-N per approval
```

## Showcases (FR-17)

`scripts/showcase.py export workspaces/<slug> showcase_projects/<name>` copies a workspace's latest baseline, its
logs and its whole git history (`history.bundle`) into the repository, with a `SHOWCASE.md` summary;
`scripts/showcase.py import` restores it as a workspace with every baseline. See
`finagent/orchestrator/showcase_export.py`.

## Known limits

- Checks are structural: `conformance_check` and `sequence_check` see class, method and call names, not behaviour;
  behaviour is checked by the generated tests.
- The macOS sandbox uses `sandbox-exec`; on other systems generated code runs with the process isolation only
  (temporary copy, minimal environment), and the interface says so.
- Diagrams are drawn with a local PlantUML when it is installed; without it the interface shows their source and
  `validate_design` reports the diagram syntax as not checked.
- Replay mode reproduces only runs made in `record` mode; runs made in `live` mode leave no cache. Showcases are
  reproducible from their exported git history instead (viewing, testing, launching and maintenance need no model).
