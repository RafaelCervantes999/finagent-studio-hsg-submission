# FinAgent Studio: roadmap completion audit

Audit date: 2026-12-06. Baseline commit `3c18d21`; all changes below were reviewed and approved by the developer.

Precedence of sources: professor requirements, Master Blueprint v2.0, Master Specification v1.0, milestones and work packages, then repository documents. A capability counts as COMPLETE only when it works through its user workflow with evidence (test, run or browser check). Trial #3 and presentation activities are pending milestones, not platform defects, and are counted as DEFERRED BY DESIGN (outside the denominator).

## Verdict

- **Roadmap completion: 92%** (46 scored requirements; 1 deferred by design not counted). This is not 100%: showcase P7 changes, S3 and the exports remain.
- **Pre-Trial #3 platform readiness: 95%** (the same requirements without S3/showcase-only rows).
- **Reliability: No known critical or high-severity defect remains open: 13 defects found (3 high, 5 medium, 5 low), all fixed with regression tests; full suite 1105 passed, 0 failed, 1 skipped (opt-in real GitHub check).**
- **Overall: READY WITH LIMITATIONS**

Blockers and conditions before Trial #3:

1. No blocker for Trial #3 in the platform itself.
2. Run Trial #3 with FINAGENT_LLM_MODE=record: live runs leave no replay cache, so S1/S2 cannot be replayed offline today (NFR-06, M4 rehearsal).
3. Demonstrate one P7 change on S1 and the three change kinds on S2 (M2, M3, C2): P7 now works live, but not yet on a showcase.
4. Export S1 and S2 into showcase_projects/ with scripts/showcase.py after review (FR-17, C6, C7 sample artifacts).
5. Audit changes reviewed and approved for commit.

## Completion matrix

| ID | Source | Requirement | Implementation | Status | % | Evidence | Gap | Action |
|---|---|---|---|---|---|---|---|---|
| PR-P1 | Professor | P1 Requirements | Requirements Analyst (definitions.py), questions_view, orchestrator gates, requirement_views | COMPLETE | 100 | Live run 2026-12-06: 5 clarifying questions, answers -> requirements v1 approved through the UI; tests/test_orchestrator.py questions test | Edits go through chat or reject-with-comment (no form editor) | - |
| PR-P2 | Professor | P2 Design (UML) | Designer; design/model.json canonical; uml_render.py (new) renders all diagrams locally; chat intents explain_design/refine_design | COMPLETE | 100 | tests/test_uml_render.py (8); browser journey: use case 426x875 px and class 4037x4366 px SVG rendered in P2; live P2 run | Before this audit only PlantUML source was shown ('rendered diagrams arrive in WP4 Step 3') | Closed in this audit |
| PR-P3 | Professor | P3 Design refinement | Designer refinement runs from comments; validate_design, coverage_check; model.json is the single source of the structural diagrams | COMPLETE | 100 | Live P3 run 2026-12-06 produced design v2 from a refinement instruction; tests/test_design_*  | Sequence diagrams are separate files: their consistency is checked (sequence_check), not regenerated automatically | - |
| PR-P4 | Professor | P4 Code from design | Module-by-module generation; conformance_check (blocking), sequence_check (reported), contract and import checks | COMPLETE | 100 | tests/test_code_checks.py (18); calibration on real apps: 0 conformance findings; sequence calls present S1 29/31, AR 69/76; live P4 run | sequence_check confirms that a call exists, not its order | - |
| PR-P5 | Professor | P5 Testing | Tester; req markers; sandboxed run_tests; diagnose_failure; test_fixes/test_revision | COMPLETE | 100 | S1 copy: injected off-by-one fails 4 REQ-009/013 tests, 45/45 after fix; tests/test_injected_bug.py; fuzz run_tests on 8 workspaces | - | - |
| PR-P6 | Professor | P6 Deployment | deploy/ templates, deploy_check, smoke_test, local launch (saved/blank/demo), export package, optional GitHub publish | COMPLETE | 100 | Live run 2026-12-06: prepare, smoke test, approve, then saved-data, blank and demo launches healthy (demo data first attempt, 32,220 tokens); fuzz on 6 workspaces; tests/test_p6_*; Trial #1/#2 releases | Cloud deployment optional and user-controlled (not required) | - |
| PR-P7 | Professor | P7 Maintenance and consistency | Change Coordinator, impact_query, maintenance.py lifecycle, drift_scan, drift repair A/B/C, baseline restore | COMPLETE | 100 | First live P7 run (2026-12-06, through app.py): Change Coordinator proposal (4 phase tasks, impact review) -> requirements v2 -> design v3 -> 9 modules regenerated + 1 new -> code v2 -> tests v2 27/27 -> run of the approved tests -> deployment v1 -> verified (4/4 checks) and closed; tests/test_p7_maintenance*.py cover bug-first, design-origin, drift A/B/C, cancel and restore | Only a new-feature change was run live; bug report and drift repair are verified by tests, not live; no P7 change on S1/S2 yet | Run one change per showcase (S1, S2 three kinds) in record mode |
| PR-S | Professor | Three showcases end to end, each with a maintenance change | S1 Expense Tracker and S2 AR Manager through P1-P6 (live, approved); S3 = Trial #3 | PARTIAL | 45 | Workspaces e2e_trial1_expense_tracker (7 baselines), e2e_trial2_after (6 baselines); event logs show no P7 change on either | No maintenance change on S1/S2; S3 not run (pending milestone, by instruction) | Run one P7 change on S1 and S2; Trial #3 when authorised |
| C1 | Professor | C1 Phases beyond coding | P1-P7 pages, gates, handoffs | COMPLETE | 100 | Crawl 56/56 phase renders; live P1-P7 run through app.py on a disposable workspace, request closed after verification | - | - |
| C2 | Professor | C2 Alignment under change | Maintenance flow, STALE propagation, drift repair, requirement corrections | PARTIAL | 70 | Live P7: one new-feature change propagated requirements v2 -> design v3 -> 9 regenerated + 1 new module -> tests v2 (27/27) -> release, verified and closed; bug, design-origin and drift A/B/C changes covered by lifecycle tests | Demo of all three change kinds on a showcase not yet recorded | Record the three change kinds on S2 before the demo |
| C3 | Professor | C3 Usability | Streamlit UI, next-action banner, review cards | COMPLETE | 100 | Click-fuzz ~165 buttons: 0 unhandled exceptions; 30 injected faults: 86 exceptions before the fixes, 0 application exceptions after; browser journey | Large class diagrams are dense when fitted to the page (full-size toggle) | - |
| C4 | Professor | C4 Architecture documentation | README.md rewritten; docs/architecture.md (new); Blueprint v2.0 | COMPLETE | 100 | README.md, docs/architecture.md | Report section and presentation slide are presentation activities | - |
| C5 | Professor | C5 Developer-to-code connection | Traceability tab: coverage matrix + per-requirement chain with diagram and code (trace_views.py, new) | COMPLETE | 100 | tests/test_trace_views.py (3); browser journey: matrix of 27 requirements on S2 | Before this audit the tab said 'arrives in a later WP4 step' | Closed in this audit |
| C6 | Professor | C6 End-to-end showcases and scalability | S1, S2 complete to P6; showcase export tool (new) | PARTIAL | 50 | S1/S2 approved releases; export dry run S1 (51 files) and S2 (72 files) restored with all baselines | S3 pending; showcase_projects/ still empty; scalability comparison not written | Export S1/S2 (one command each) after review; Trial #3 |
| C7 | Professor | C7 Artifact quality, injected bug | run_tests on current src/; drift detection of the hand edit | PARTIAL | 85 | S1 real app: 4 failures then 45/45; tests/test_injected_bug.py | Sample artifacts in the repository depend on the showcase exports | Export S1/S2 |
| FR-01 | Master Spec | Workspace from a vague idea | Workspace.create, P1 idea field | COMPLETE | 100 | Live run; fuzz | - | - |
| FR-02 | Master Spec | Ambiguity -> questions -> REQ IDs | Analyst ask_user; REQ-### schema | COMPLETE | 100 | Live run: 5 questions | - | - |
| FR-03 | Master Spec | Show, edit/comment, approve before design | Gates in manifest | COMPLETE | 100 | GateClosed tests; fuzz | - | - |
| FR-04 | Master Spec | Rendered UML diagrams | uml_render.py (new) | COMPLETE | 100 | tests/test_uml_render.py; browser | Was source-only before the audit | Closed |
| FR-05 | Master Spec | Dialogue-driven UML revision, consistency | P3 refinement, validate_design | COMPLETE | 100 | Live P3 | - | - |
| FR-06 | Master Spec | Code preserves design structure | conformance_check gate | COMPLETE | 100 | tests/test_code_checks.py | - | - |
| FR-07 | Master Spec | Requirement-linked tests, results, diagnosis | P5 | COMPLETE | 100 | test_p5_*; C7 | - | - |
| FR-08 | Master Spec | Local deployment + smoke check | P6 | COMPLETE | 100 | test_p6_*; fuzz | - | - |
| FR-09 | Master Spec | Maintenance with impact before applying | maintenance.py | COMPLETE | 100 | First live P7 run (2026-12-06, through app.py): Change Coordinator proposal (4 phase tasks, impact review) -> requirements v2 -> design v3 -> 9 modules regenerated + 1 new -> code v2 -> tests v2 27/27 -> run of the approved tests -> deployment v1 -> verified (4/4 checks) and closed; tests/test_p7_maintenance*.py cover bug-first, design-origin, drift A/B/C, cancel and restore | One change per showcase not done | As PR-S |
| FR-10 | Master Spec | Drift detection and repair both ways | drift_scan, maint_drift_a/b/c | COMPLETE | 100 | Drift warning shown on e2e_trial2_ar_manager (real hand-edit); tests/test_injected_bug.py drift assertion | - | - |
| FR-11 | Master Spec | Navigate REQ -> UML -> code -> tests | trace_views.py (new) | COMPLETE | 100 | tests/test_trace_views.py | Was missing | Closed |
| FR-12 | Master Spec | Agents coordinate via state, tools, handoffs | Orchestrator, router, ActivityLog | COMPLETE | 100 | events.jsonl of every run | - | - |
| FR-13 | Master Spec | Usable UI with gates and errors | app.py | COMPLETE | 100 | Fuzz, faults, browser | - | - |
| FR-14 | Master Spec | Financial-domain validation (Should) | Calculators, worked examples, fin_lint (new) | COMPLETE | 100 | fin_lint flags float money, hidden clocks, round() (tests/test_code_checks.py) | Was prompt-only | Closed |
| FR-15 | Master Spec | Versioned artifacts, logs, restore | git baselines, restore baseline, damaged-file restore (new) | COMPLETE | 100 | tests; fuzz | - | - |
| FR-16 | Master Spec | LLM failures never corrupt state | Gateway retries/repair; run lock; approval integrity check (new) | COMPLETE | 100 | Replay-miss fuzz; tests/test_orchestrator.py vanished-staging test | An emptied staging could be approved before the fix | Fixed |
| FR-17 | Master Spec | Export into the repository | showcase_export.py + scripts/showcase.py (new) | PARTIAL | 70 | tests/test_showcase_export.py (7); S1/S2 exported to scratch and restored | showcase_projects/ not yet populated (user decision) | Run the two exports |
| FR-18 | Master Spec | Provider abstraction, avoid avoidable calls (Should) | LLMGateway, approved artifacts never regenerated unless STALE, demo seed reuse | COMPLETE | 90 | tests/test_llm_* | Live mode keeps no answer cache (only record mode) | Use record mode for showcase runs |
| NFR-01 | Master Spec | Local-first, Python 3.13 | pyproject | COMPLETE | 100 | Runs on this Mac | - | - |
| NFR-02 | Master Spec | No secrets in source control | tests/test_repository_secrets.py (new) | COMPLETE | 100 | Repository scan: 0 findings | Was not automated | Closed |
| NFR-03 | Master Spec | Decimal money, currency, rounding | Rules + fin_lint | COMPLETE | 100 | Generated apps use Decimal; fin_lint 0 findings on real apps | - | - |
| NFR-04 | Master Spec | IDs, versions, provenance | manifest, events | COMPLETE | 100 | manifest.json, release trace | - | - |
| NFR-05 | Master Spec | Restricted cwd and timeouts | sandbox.py, timeouts | COMPLETE | 100 | tests/test_p5_test_run.py sandbox tests | - | - |
| NFR-06 | Master Spec | Repeatable demos from a clean checkout | replay mode; showcase import | PARTIAL | 50 | Fresh clone of 3c18d21 + audit changes, no .env, workspaces or caches: 1104 passed, 0 failed, 2 skipped (opt-in GitHub check; no .env by design) after the README setup step (.runner-venv). Without that step: 222 runner tests skip, but 7 fail and 5 error instead of skipping | S1/S2 ran live: no replay cache; rebuild from exports needs the exports | Record Trial #3; export S1/S2 |
| NFR-07 | Master Spec | States and next action visible | Sidebar badges, next-action banner | COMPLETE | 100 | P4 label corrected in this audit | - | - |
| NFR-08 | Master Spec | No false success | _safe actions; approval integrity; next step follows the real gates | COMPLETE | 100 | Fuzz; vanished-staging fix; P6 guidance fix (live run) | - | - |
| M0 | Blueprint | Contracts and spikes | WP0-WP4 | COMPLETE | 100 | Devlog 2026-11-08 | - | - |
| M1 | Blueprint | Walking skeleton on S1 | P1-P6 | COMPLETE | 100 | Trial #1 (7 baselines) | - | - |
| M2 | Blueprint | Wings on S1 | P5 fix loop, P7 | PARTIAL | 60 | Injected bug verified on S1 copy | No P7 change on S1 | Run one P7 change on S1 |
| M3 | Blueprint | S2 and reliability | S2 P1-P6 | PARTIAL | 40 | S2 approved release; reliability hardening in this audit | Three change kinds not shown on S2; replay caches absent | Record changes on S2 |
| M4 | Blueprint | S3 and demo | - | DEFERRED BY DESIGN | 0 | - | Trial #3 and rehearsal are pending milestones | After authorisation |
| SUB | Blueprint | Submission gate | README (new), export tool (new) | PARTIAL | 60 | Fresh clone of 3c18d21 + audit changes, no .env, workspaces or caches: 1104 passed, 0 failed, 2 skipped (opt-in GitHub check; no .env by design) after the README setup step (.runner-venv). Without that step: 222 runner tests skip, but 7 fail and 5 error instead of skipping | Exports not placed | Export after review |

## Work packages (Blueprint WP0-WP17)

| WP | Work package | Status |
|---|---|---|
| WP0 | Setup | COMPLETE |
| WP1 | LLM gateway | COMPLETE |
| WP2 | Artifact foundation | COMPLETE |
| WP3 | Orchestrator and runner | COMPLETE |
| WP4 | UI shell | COMPLETE |
| WP5 | P1 Analyst | COMPLETE |
| WP6 | P2/P3 Designer, rendering | COMPLETE |
| WP7 | P4 Developer + code checks | COMPLETE |
| WP8 | P5 Tester, fix loop | COMPLETE |
| WP9 | P6 deployment | COMPLETE |
| WP10 | Traceability graph and view | COMPLETE |
| WP11 | P7 Change Coordinator | COMPLETE |
| WP12 | Own tests, failure simulation, key scan | COMPLETE |
| WP13 | S1 final run, export | PARTIAL |
| WP14 | S2 with three change kinds, export | PARTIAL |
| WP15 | S3 attempt | DEFERRED BY DESIGN |
| WP16 | Demo preparation | DEFERRED BY DESIGN |
| WP17 | Documentation and reports | PARTIAL |

## Superseded original requirements (approved v2.0 decisions)

| Original | Replaced by |
|---|---|
| LangGraph orchestrator (Spec v1.0) | Custom state machine with explicit gates (Blueprint v2.0) |
| Seven agents incl. Deployment, Maintenance, Financial Reviewer | Five agents; financial review as checklists, calculators and fin_lint |
| Stored .puml diagrams as canonical | design/model.json canonical; diagrams computed from it (rendered by uml_render.py) |
| Stored trace links | Links computed from design traces, naming rule and req markers |
| Docker required | Docker optional; run.sh + sandboxed local launch |
| render_uml / stage_write as agent tools | Rendering done by the interface; staging done by the orchestrator (agents never write files) |
| Developer tools conformance_check, sequence_check, fin_lint, safety_scan | Run automatically inside the Developer's run and at submission (code_checks.py), not as optional tool calls |

## Features beyond the roadmap

| Feature | Purpose | Integrated | Validated | Risk |
|---|---|---|---|---|
| Populated demo / blank launch modes (P6) | Launch the approved release with generated demo data or empty | Yes (P6 cards) | Live AR + Expense, fuzz | A first demo costs one AI run (26k-120k tokens) |
| Demo-data seeding + preview_app.py | Showcase previews with realistic data outside Studio | Script | Live previews 8503/8504 | Hand-written seeds for previews |
| Reusable UI standards and review notes | Financial formatting, dashboards, chart rules for generated UIs | Developer prompts + review notes | Calibrated on real apps, 0 false positives | Pattern-based |
| Code contracts check (constructors, calls) | Catch broken calls between modules before review | P4 gate | tests | Static only |
| GitHub publication with release trace | Publish an approved release under user control | P6 (explicit confirmation) | 1 opt-in real check skipped by default | Never run in this audit |
| Intent router for chat | Route free-text chat to the right agent/action | Chat tab | tests | LLM-based in live mode |
| Damaged-workspace recovery (this audit) | Name the damaged file, restore from the last baseline, keep the damaged copy | Top bar | tests/test_damaged_workspace.py, browser | Restores to the last approval |
| Showcase export/import (this audit) | FR-17 bundles with full git history | scripts/showcase.py | tests/test_showcase_export.py | CLI only, not a UI button |
| UML rendering (this audit) | Local PlantUML in the OS sandbox | P2/P3, Traceability | tests, browser | Needs PlantUML installed |
| Requirement traceability view (this audit) | Matrix + chain to diagram and code | Traceability tab | tests, browser | - |

## Defects found and fixed in this audit

| # | Severity | Defect | Root cause | Fix | Regression test | Verified |
|---|---|---|---|---|---|---|
| 1 | High | A cut-off workspace.json stopped Studio for every workspace (traceback at start) | list_workspaces opened every workspace without handling read errors | Entry marked '(damaged)' with the reason; other workspaces stay usable; restore panel | tests/test_damaged_workspace.py | fault injection 17/17 renders, browser |
| 2 | High | A damaged, empty, wrong-shape or missing manifest.json crashed the page when the workspace was selected | Manifest loaded without validation handling | workspace_problem() names the file; 'Restore from the latest baseline' keeps the damaged copy | tests/test_damaged_workspace.py (4 parametrised cases) | faults_damaged 6/6 |
| 3 | High | Approving an IN_REVIEW artifact whose staged files had vanished reported success and set requirements APPROVED without requirements.json | approve() did not check that the proposal still had its essential content | missing_content() check before apply_staged; clear error, nothing approved | tests/test_orchestrator.py (2 tests) | fault staging_missing, suite |
| 4 | Medium | A damaged design/model.json or requirements.json raised a traceback on every phase | Unhandled validation errors when rendering | Integrity check names the file; restore from baseline | tests/test_damaged_workspace.py | fault injection |
| 5 | Medium | A damaged publishing/publishing.json raised a traceback on every phase | Release trace read without handling PublishingError | Release history shows a warning instead | tests/test_damaged_workspace.py | fault injection |
| 6 | Medium | With an approved release, a damaged publishing.json still crashed the whole P6 page: nothing could be launched or exported (found by the fault rerun after fix 5) | cloud_publishing() and the P6 release-trace expander read the file unguarded | Cloud publishing card paused with the file named; local launch, export, blank and demo keep working | tests/test_p6_deployment_app.py::test_a_damaged_publishing_record_pauses_cloud_publishing_only | fails before, passes after; fault rerun 44/44 |
| 7 | Medium | After tests were approved, the message and the header said 'prepare the deployment package in P6' while that button was disabled (found in the live run) | Guidance ignored the P6 gate (a passing run of the approved tests is required) | Approval message and next-action banner follow tested_code_block() | tests/test_p6_deployment_app.py::test_after_approving_tests_..., tests/test_ui_state.py | fails before, passes after; live P7/P6 run followed the new guidance |
| 8 | Medium | Populated-demo generation retried three times when the model gave no answer at all, wasting budget | Retry loop did not distinguish an unreachable model from a bad script | Stop after an attempt with no steps and no tokens | tests/test_p6_demo.py::test_when_the_model_gives_no_answer_at_all_... | fails before, passes after |
| 9 | Low | The header asked to 'answer the agent's questions or run the phase again' during P4 module generation | Generic DRAFT label | P4-specific next action | tests/test_ui_state.py | live P4 |
| 10 | Low | Sidebar caption wrong when the selected workspace cannot be opened | Caption assumed an open workspace | Caption names the choice | tests/test_damaged_workspace.py | browser |
| 11 | Low | Large class diagrams rendered 8352 px wide and unreadable | Default top-down layout | Left-to-right above 15 classes; fit-to-width with a full-size toggle | tests/test_uml_render.py | browser (4037x4366 px) |
| 12 | Low | With several modules sent back by P7, P4 said 'a.py, ..., app.py needs changes; regenerate it first' | Singular message | Count and plural instruction | tests/test_module_revision.py | live P7 |
| 13 | Low | Audit-introduced regression: the new traceability matrix used st.dataframe and broke two teammate isolation tests that count dataframes | New element of the same type on every page | Static st.table; the teammates' tests are unchanged | tests/test_ui_app.py, tests/test_workspace_isolation.py | full suite |

## Testing

| Layer | Scope | Result |
|---|---|---|
| Unit and integration (pytest) | Whole repository, replay mode, sandboxed runs | 1105 passed, 0 failed, 1 skipped (opt-in real GitHub check); 46 new test functions in this audit |
| Clean checkout | Fresh clone of 3c18d21 + audit changes; no .env, workspaces or caches | 1104 passed, 0 failed, 2 skipped (opt-in GitHub check; no .env by design) after the README setup step (.runner-venv). Without that step: 222 runner tests skip, but 7 fail and 5 error instead of skipping |
| UI click-fuzz (AppTest through app.py) | 8 workspace copies x 7 phases, ~165 buttons; GitHub/cloud buttons excluded | 0 unhandled exceptions; workspace kept selected; replay misses reported clearly |
| Fault injection | 30 faults (corrupt/missing manifest, workspace, design, requirements, staging, logs, runtime state, stale PIDs, test runs) x 7 phases x P5/P6 actions | Before fixes: 86 exceptions in 6 fault types. After: 0 application exceptions (359 cases; unopenable-workspace cases verified separately 6/6; affected types rerun 44/44) |
| Browser (headless Chrome, real clicks) | Damaged-workspace panel, workspace switch, P2 rendered UML, Traceability tab | All shown, 0 exceptions; screenshots in the session scratch folder |
| Live end-to-end (real model) | P1-P7 through app.py on a disposable workspace | Complete; request closed after 4/4 verification checks; about USD 0.24 of the daily budget |
| Injected bug (C7) | Copy of S1, off-by-one in total_spending | 4 REQ-009/013 tests fail, drift reported, 45/45 after the fix |
| Showcase export | S1 and S2 exported to a scratch folder and re-imported | All baselines restored; credential scan 0 findings |
| Safety and isolation | Repository key scan, protected workspaces, sandbox | 0 secrets; e2e_trial1 and e2e_trial2_after byte-identical before/after (315 and 179 files); no network, publishing or GitHub action |

## Real end-to-end validation (live model)

- Live model through the university OpenRouter key, all clicks through app.py (AppTest), disposable workspace 'Savings Goal Tracker' in the session scratch folder.
- P1: 5 clarifying questions, answered, requirements v1 approved (12,871 tokens). P2: design v1 approved (30,764). P3: refinement -> design v2 (42,043).
- P4: 13 modules generated and accepted one by one (298,441 tokens; the largest UI module 104,942), code v1 approved; the review notes flagged inputs drawn in the entry module.
- P5: Tester proposed tests v1 (40,534 tokens), 17/17 passed, approved; the next step then pointed to a disabled P6 button (defect 7, fixed).
- P7 (first live maintenance run ever): new-feature request analysed, approved, requirements v2, design v3, 9 modules regenerated + 1 new, code v2, tests v2 27/27, approved tests re-run, deployment approved, verified 4/4 and closed.
- P6: package prepared, smoke test passed in 1 s, approved; saved-data, blank and populated-demo launches each healthy and stopped; demo data generated first attempt (32,220 tokens).
- Interruptions in the run came from the test driver (loop limit, missing regenerate step) and from editing code while it ran; none was an application failure. No provider or API failure occurred.
- Cost: daily usage went from USD 2.14 to 2.38 (provider-reported).

## Risks and technical debt

- S1 and S2 ran live: no replay cache exists, so an offline demo of them is not possible today; record Trial #3 and future showcase runs.
- P7 has run live once, on a validation app, with one change kind; showcase changes and the three kinds on S2 are still to be recorded (M2, M3).
- UI module generation is the costliest step (up to ~105k tokens per module); budget a large S3 accordingly.
- Pre-existing test hygiene: without .runner-venv, tests/test_p5_sandbox.py (3), tests/test_p6_demo.py (3) and the tests/test_p6_deployment.py fixture (5) fail or error instead of skipping like the other 222 runner tests; the README documents the step.
- Review notes, sequence_check and record-page detection are heuristic: they report, they do not prove.
- Fault recovery restores damaged files to the last approval; work done after it in that file is lost (the damaged copy is kept).
- Large class diagrams are dense when fitted to the page (full-size toggle available).
- DEVELOPER_TOOLS still lists Blueprint names (conformance_check, ...) pinned by a team test while the checks run automatically; documented, low severity.

## Scope notes

- No commit or push was made. No cloud publication, GitHub action or credential change was made. Trial #3 was not started.
- Approved showcase workspaces (e2e_trial1_expense_tracker, e2e_trial2_after) were only read; all runs used copies under the session scratch folder.
