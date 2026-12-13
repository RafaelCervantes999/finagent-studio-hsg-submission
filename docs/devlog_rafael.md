# Dev log: Rafael

One entry per work session. Feeds the individual report (section 9 of the brief).

## 2026-11-08: WP0 environment setup
- AI tool and mode: Claude (chat), prompting
- Task: install PlantUML, packages, runner venv, project skeleton, Git
- Worked: step-by-step commands with verification after each step
- Failed or surprising:
  - .gitignore line 1 was `..env` (typo), so .env was NOT ignored; caught before any commit
  - load_dotenv() crashed when code was pasted into the terminal; fixed with load_dotenv(".env")
  - Model calls itself "OpenAI-based" although routed to DeepSeek; self-identification is unreliable
  - reasoning_tokens count against max_tokens, which explains the empty reply at 150 tokens
- Time spent:

## 2026-11-08: WP1 Step 1, gateway configuration
- AI tool and mode: Claude (chat), prompting
- Task: finagent/llm/config.py (LLMConfig, load_config) plus 9 mocked tests
- Worked: Pydantic SecretStr masks the key as **********; invalid mode and too-small max_tokens are rejected at startup
- Design choice: replay mode does not require an API key (helps teammate and graders)
- Failed or surprising: nothing; 13 tests passed, no API calls
- Time spent:

## 2026-11-08: WP1 Step 2, result and usage types
- AI tool and mode: Claude (chat), prompting; results cross-checked with ChatGPT
- Task: finagent/llm/types.py (ChatMessage, Usage, LLMResult) plus 11 mocked tests
- Worked: Usage.from_api reads OpenRouter's real usage format, including reasoning_tokens and cost; JSON round-trip proven for the future replay cache
- Surprising: in the real WP0 call, all 13 completion tokens were reported as reasoning although "ok" was visible, so visible_output_tokens is clamped at zero
- Result: 24 tests passed in 0.50 s, no API calls
- Time spent:

## 2026-11-08: WP1 Step 3, live gateway call
- AI tool and mode: Claude (chat), prompting; cross-checked with ChatGPT
- Task: finagent/llm/gateway.py (LLMGateway.complete, result_from_response) plus 10 tests with a fake client
- Design: dependency injection (fake client and clock in tests); real client created only on the first live call; OpenAI SDK retries disabled (gateway will own retries)
- Result: 34 tests passed in 0.47 s
- First real call through the gateway: 'ok', served deepseek/deepseek-v4.1-flash-1017, finish stop, 0.89 s, 50 tokens (11 reasoning), about $0.0000067
- Time spent:

## 2026-11-08: WP1 Step 4, structured JSON outputs
- AI tool and mode: Claude (chat), prompting; cross-checked with ChatGPT
- Task: finagent/llm/structured.py (extract_json, parse_structured, repair prompt) and LLMGateway.complete_structured, plus 13 tests with a scripted fake client
- Failed or surprising: gateway.py was not fully replaced at first, so 4 tests failed; the test suite caught the incomplete change before commit
- Result: 47 tests passed in 0.48 s
- Real call: Netflix expense classified as "subscriptions"; valid JSON on the first attempt (no repair); 191 tokens (36 reasoning); about $0.000038
- Time spent:

## 2026-11-08: WP1 Step 5, reliability, retries and fallback
- AI tool and mode: Claude (chat), prompting; cross-checked with ChatGPT
- Task: finagent/llm/retry.py (is_retryable, describe_error, backoff_delays); retries, fallback model and LLMCallError in gateway.py; repair attempts capped at the blueprint maximum of one; 13 tests with a fake failing client and fake sleep
- Design: temporary errors (429, 5xx, timeout, network) retried after 2, 4, 8 s, then fallback; permanent errors (400, 401, 402, 404) never retried
- Result: 60 tests passed in 0.57 s (fake sleep, so no real waiting)
- Real check: nonexistent model returned HTTP 400; reported retryable False, attempts 1; no cost
- Time spent:

## 2026-11-08: WP1 Step 6, record and replay cache
- AI tool and mode: Claude (chat), prompting; cross-checked with ChatGPT
- Task: finagent/llm/cache.py (request_key, ResponseCache) and live, record and replay modes in gateway.py; 12 tests (temporary folders, a client that fails if replay ever calls it)
- Design: SHA-256 fingerprint of model, messages, temperature and max_tokens; one readable JSON file per request; atomic writes; replay needs no API key; a changed request is a miss, never a wrong answer
- Result: 72 tests passed in 0.50 s
- Real check: record mode stored 'ok' (from_cache False, 1 entry); replay returned the same answer (from_cache True) with no API call
- Time spent:

## 2026-11-08: WP1 Step 7, event log for tokens, cost and latency
- Task: finagent/llm/events.py and event logging and agent names in gateway.py; 12 tests (84 total, 0.53 s)
- Design: append-only events.jsonl; replay billed at 0.0 while keeping original tokens and recorded cost
- Real check: 4 calls (2 live, 2 cache hits), 79 live tokens (26 reasoning), billed $0.0000187, avoided $0.0000187

## 2026-11-08: WP1 Step 8, model spike and configuration decisions
- AI tool and mode: Claude (chat), prompting; cross-checked with ChatGPT
- 8.1: AgentAction protocol (finagent/agents/protocol.py) and benchmark engine (spike.py: run_case, run_spike with call/cost budget, compute_metrics); 15 tests
- 8.2: 8 scenarios covering all five agents (spike_cases.py), result-value checks, command-line runner (spike_runner.py) with confirmation, JSON/Markdown reports and committed replay cache; 15 tests
- 8.2c real run (8 scenarios x 2 runs): JSON and schema valid on first reply 100%, decisions correct 100%, 0 repairs, 0 errors; 987 avg tokens (111 reasoning); latency 2.08 s avg, 8.34 s p95; $0.004423 total
- 8.3: decisions documented in docs/spike/WP1_findings.md (max_tokens 6000, temperature 0.2, one repair, no provider JSON mode); truncation-aware repair added (a cut-off reply gets twice the limit); 6 tests; 120 tests in total
- Lesson: the benchmark checks decisions, not content quality; artifact quality is evaluated with the showcases
- Time spent:

## 2026-11-08: WP2 Artifact Foundation (Steps 1-6)
- Schemas: requirements.json (IDs, "shall", Given/When/Then, worked examples), design/model.json (actors, use cases, classes, methods, relations, components, nodes, behaviour diagrams, traces)
- Manifest: blueprint state machine, phase gate, version tracking, transitive STALE propagation
- Workspace: blueprint layout, atomic writes, staging/diff/apply with SHA-256 records, path safety
- Git baselines: one repository per workspace, baseline-N tags, history and diffs, approve_and_baseline
- Handoff messages with allowed routes; end-to-end test of the WP2 done criterion (workspace -> approve -> baseline-1) joining WP1 and WP2
- Result: 193 tests passing, no API calls

## 2026-11-08: WP3 Orchestrator and agent runner (Steps 1-3)
- Tool registry with validated arguments; agent loop (tool, ask_user, final) with per-agent tool permissions, 8-step limit, self-correction via observations
- Five agent specs with blueprint tools, finance rules and typed result schemas (JSON Schema of the result in each prompt)
- Context packs: approved inputs only, Tester sees signatures but never method bodies (AST), workspace-confined reads (no '..', no symlink escapes), size limit
- Orchestrator: run_phase -> staged proposal -> review -> approve (git baseline, STALE propagation, handoff) or reject; intent router (LLM with keyword fallback); P7 change plans in changes.jsonl, executed task by task through the phase gates
- Lesson: one test wrongly expected manifest.files to contain only code files; the manifest is cumulative by design, so the test was fixed, not the code
- Result: 260 tests passing, no API calls

## 2026-12-06: Trial #2 (Global AR Manager) and Stage B quality optimization
- AI tool and mode: Claude Code (agent), DeepSeek V4.1 Flash through OpenRouter for the trials
- Trial #2 (before, commit 9040973): P1-P6 completed; 31 classes, 49 tests; release v1 passed 61/61 business and 23/23 UI checks in the OS sandbox; 9 change requests in P4; $0.457, 147 LLM calls
- Stage B changes (generic, nothing app-specific):
  - batched calculations (up to 20 per call) and step-budget reminders; reject comment kept across failed runs
  - code_contracts.py: static constructor check against the real project classes (blocks in-run and at assembly); review notes for REQ IDs in user text, guessed attribute names, unreachable UI actions, deprecated Streamlit arguments; one in-run correction round, then shown to the reviewer
  - missing UI actions: service actions traced to a view's requirements that no widget calls
  - Developer context: product name, exception classes, API of every reachable class; exception classes generated first
  - rules: UI structure, reject (never round) invalid user input, Tester entry smoke test and test-first diagnosis
- After-validation (same design and answers): P1 3 runs instead of 9 (0 step-limit failures); P4 1 change request instead of 9; 74 tests incl. app smoke test, 27/27 requirements; 61/61 and 23/23 checks; P4-P6 $0.282 instead of $0.389
- Result: 1012 tests passed, 1 skipped (18 new in tests/test_generated_code_quality.py)
- Remaining: Tester still writes some test bugs (3 proposals to reach 0 failures); reopening an accepted module needs a final rejection first

## 2026-12-06: AR Manager showcase, reusable UI standards and demo-data seeding
- AI tool and mode: Claude Code (agent); DeepSeek V4.1 Flash through OpenRouter for the regeneration check only
- Showcase (local only, outside the repository): the approved Trial #2 release, unchanged and read-only, and a showcase
  copy with dashboard and payments improvements, both seeded with realistic fictional data (11 clients, 32 rates,
  35 invoices in every status, 18 payments); it revealed defects of the generated app: bar charts in alphabetical
  order, amounts without thousands separators, a second invoice search box that only worked once
- Demo-data seeding (finagent/orchestrator/demo_seed.py, scripts/preview_app.py --seed / --seed-as-of,
  docs/demo_seeding.md): a seed script runs through the app's own services in the OS sandbox and a temporary copy,
  freshly at every preview start; the workspace is never touched; example: docs/examples/demo_seed_global_ar_manager.py
- Reusable UI standards (module_generation.UI_MODULE_RULES, every UI module):
  - page hierarchy: header, caption, message, summary, main table or chart, actions (grouped in tabs or expanders)
  - financial formatting: numbers stay numbers (NumberColumn(format='%,.2f'), st.metric format='%,.2f'),
    '{amount:,.2f} {currency}' in text, ISO codes when several currencies exist, YYYY-MM-DD dates, 1-decimal percentages
  - charts: meaningful order (sort=False), only values >= 0 for balances, no chart for all-zero or one category,
    named axes, long names in a table with a ProgressColumn, no redundant charts
  - dashboards: bordered KPI cards (4 per row, max 2 rows), at most two charts, a ranked top-10 table, items that need action
  - entry module: sidebar only (shared inputs, navigation with the overview first), a build method without Streamlit
- Designer guidance (definitions.designer_spec): a dashboard/report service returns one ready, ordered summary object;
  the entry class has a drawing-free build method
- New review notes (code_contracts.review_notes, UI layer): bar_chart without sort=, amounts without thousands
  separators (0-2 decimals; rates and percentages excluded), page inputs drawn by a dispatching entry module;
  calibrated on all generated apps: 8 real findings, 0 false positives after narrowing
- Validation:
  - validated by a real Developer regeneration: ReportView and AppShell of the AR Manager regenerated in a disposable
    copy with the new rules (2 modules, first attempt, no notes, $0.012); all 8 pages render in the sandbox with
    seeded data, totals identical (CHF 330,280.48 open, 218,563.10 overdue); screenshots show bordered KPIs,
    buckets in natural order, ranked client table with share bars, separators, no duplicate input
  - NOT yet validated live: the Designer guidance (summary object, named build method) takes effect at the next
    fresh P2 generation; the old AR design has no named build method, so the regenerated shell used a private one
  - demo seeding is generic infrastructure, but each app still needs its own hand-written seed script
- Result: 1028 tests passed, 1 skipped (16 new: tests/test_preview_seed.py, tests/test_generated_ui_standards.py)
- Remaining: review notes are pattern-based; prompt rules guide but cannot guarantee layout quality; the Studio's
  own P6 launch has no seeding yet; the regenerated dashboard still charted two figures the KPI cards already showed
  (rule tightened afterwards, not re-run); approved apps keep their look until regenerated

## 2026-12-06: P6 launch modes: saved data, blank and populated demo

- P6 Deployment offers three launches of the same approved release, all local (127.0.0.1) in the OS sandbox:
  - Launch with Saved Data: the existing launch (runtime/app, data kept between launches, rollback); renamed so it
    is not mistaken for an empty app
  - Launch Blank Application: a temporary sandboxed copy with an empty dataset, BLANK pill, deleted when stopped
  - Launch Populated Demo: a temporary sandboxed copy with generated sample data, DEMO pill, deleted when stopped
- Demo data is generated by the Developer (finagent/orchestrator/demo_data.py), never hand-written per app: one run
  with the approved requirements, design interfaces and real source; a static contract check (imports, forbidden
  calls, existing methods, constructor signatures) inside the run; a sandboxed dry run (pages render, data stored
  through the services, every record page populated; forms and exports only reported); 3 attempts, then a clear
  error. The validated script is stored with its SHA-256 and the release fingerprint in runtime/demo_seed/ (never in
  a baseline); edited scripts and new releases are never run without a new generation
- History and release trace record demo_data_generated/failed and deployment_{blank,demo}_launched/stopped
- Live validation on disposable copies (no regeneration of the approved apps):
  - AR Manager: first attempt, 171 s, 119,788 tokens; 11 clients, 33 invoices in all 5 statuses, 16 payments,
    5 currencies, every aging bucket; 7 of 8 pages populated, Export Aging CSV reported as a page without records
  - Expense Tracker: the first generation failed 3 times because the dry run only counted tables (the app lists
    expenses as text rows with buttons); fixed in the check, then first attempt, 91 s, 25,850 tokens, 39 expenses
  - blank copy empty, saved data untouched, restart gives fresh data without a new AI request, original workspaces
    byte-identical; interaction checked in a real browser (sorting toggle)
  - Designer guidance validated in a real P2 run on a disposable copy: ReportService.get_dashboard returns a
    DashboardSummary, the page only draws it, App.build_services() wires services without drawing
- Result: 1047 tests passed, 1 skipped before the final adjustments; focused P6/UI tests after them: 89 passed,
  1 skipped
- Remaining: record pages are recognized by heuristics (empty-state wording, empty tables, zero figures); a first
  demo launch costs one AI request (about 26k-120k tokens, 1.5-4 minutes); download-only pages cannot be checked

## 2026-12-06: roadmap audit, gap closure and reliability hardening (reviewed and approved)

- Audit against professor requirements, Blueprint v2.0, Master Spec v1.0, milestones and WPs:
  docs/roadmap_completion_audit.md and docs/roadmap_dashboard.html (self-contained). Roadmap 92% over 46 scored
  requirements (M4 deferred by design, outside the denominator); pre-Trial #3 platform readiness 95%; verdict
  READY WITH LIMITATIONS
- Gaps closed: rendered UML in P2/P3 (local PlantUML in the OS sandbox), Traceability tab (matrix and per-requirement
  chain to diagram, code and tests), showcase export/import with full git history (scripts/showcase.py), repository
  key scan, injected-bug (C7) test, fin_lint/conformance/sequence/safety checks, README and docs/architecture.md
- Defects: 13 found, all fixed with regression tests (3 high: damaged workspace.json stopped Studio, damaged
  manifest crashed on selection, approval of a proposal whose staged files vanished; 5 medium; 5 low, one of them
  a regression introduced by the audit and caught by the suite)
- Validation:
  - first live P7 run ever, on a disposable workspace (P1-P7 through app.py): new-feature request ->
    requirements v2 -> design v3 -> 9 modules regenerated + 1 new -> tests v2 27/27 -> release -> verified 4/4 and
    closed; about USD 0.24 for the whole live run
  - click-fuzz ~165 buttons, 30 injected faults (86 exceptions before the fixes, 0 application exceptions after),
    headless-Chrome journey, C7 on an S1 copy (4 failures, 45/45 after the fix), S1/S2 export and re-import
  - protected workspaces byte-identical before and after
- Result: 1105 passed, 0 failed, 1 skipped; clean checkout 1104 passed, 2 skipped after the README runner step
- Remaining: no P7 change on S1/S2 yet; no replay caches (run Trial #3 in record mode); showcase exports not placed;
  without .runner-venv 11 tests fail or error instead of skipping (pre-existing)
