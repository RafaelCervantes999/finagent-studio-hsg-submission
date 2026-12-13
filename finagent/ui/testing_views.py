"""P5 Testing in the interface: run the tests, show the results, diagnose failures, send them back.

run_tests_action()      runs the Tester's tests against the approved code in the runner environment (no model call);
                        it is also how a pending request (from chat or the Tester) is confirmed; the results,
                        failures and requirement coverage are posted to the P5 chat
dismiss_request_action() drops a pending test run request without running anything
diagnose_action()       asks the Tester to diagnose one failing test (one model call); stored with the run
send_failures_action()  rejects the proposed tests with the failures (and diagnoses) as feedback, through the
                        existing reject; the next Run phase gives that feedback to the Tester
request_fix_action()    sends one failing test of the current run to one approved module in P4 (no model call);
                        the existing module revision steps fix it there
resubmit_tests_action() after the code was fixed and re-approved (tests STALE): the same tests go back to review,
                        only once a current run exists
revise_test_action()    sends one failing test back to the Tester (even an approved one); no model call
regenerate_test_action() the Tester rewrites only that test (one AI request)
revision_feedback_action() another feedback round on the revised test; no model call
cancel_revision_action() withdraws the active test revision: the test and the tests state are restored; no model call
submit_test_revision_action() the revised test goes to the existing review card (tests DRAFT -> IN_REVIEW)
fix_candidates()        the approved modules to offer for a fix, the most likely first
fix_history_html()      every fix request with its status (in progress, awaiting rerun, verified, still failing)
results_html()          the summary and the per-requirement list of a run; every value is HTML-escaped
Approving the tests stays the developer's decision in the existing review card.
"""
from __future__ import annotations

import html

from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.module_generation import ModuleGenerator
from finagent.orchestrator.test_fixes import FixRecord, request_fix, suggested_modules
from finagent.orchestrator.test_requests import dismiss_test_run, request_test_run, results_markdown
from finagent.orchestrator.test_revision import (
    cancel_test_revision,
    regenerate_test,
    request_changes_again,
    request_test_revision,
    submit_test_revision,
)
from finagent.orchestrator.test_run import (
    TestRun,
    TestRunError,
    diagnose_failure,
    failure_feedback,
    failure_line,
    latest_run,
    resubmit_stale_tests,
    run_freshness,
    run_tests,
)
from finagent.ui.theme import icon
from finagent.ui.session import ActionResult, _chat, _safe, build_orchestrator, reject_action

ROUTE_LABELS = {
    "developer": "the code is wrong: a fix for the Developer",
    "rewrite_test": "the test is wrong: the Tester should rewrite it",
    "requirements_analyst": "the requirement is unclear: clarify it with the Requirements Analyst",
    "environment": "a setup or environment problem",
}
FIX_CHIPS = {"withdrawn": ("unchanged", "WITHDRAWN"), "cancelled": ("unchanged", "CANCELLED"), "in_progress": ("modified", "IN PROGRESS"), "awaiting_downstream": ("modified", "UPDATE DOWNSTREAM"), "awaiting_rerun": ("unchanged", "RUN TESTS AGAIN"),
             "verified": ("added", "VERIFIED"), "still_failing": ("removed", "STILL FAILING")}
STATUS_CHIPS = {"passed": ("added", "PASSED"), "failed": ("removed", "FAILED"), "untested": ("unchanged", "NO TEST")}


def run_tests_action(workspace: Workspace) -> ActionResult:
    """Run the tests in the isolated runner environment. No model call; nothing is approved."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        run = run_tests(workspace, activity)
        what = "proposed" if run.source == "proposal" else "approved"
        text = f"Test run {run.id} of the {what} tests v{run.tests_version}: {run.summary()}."
        if run.status == "passed":
            level = "success"
            if run.source == "proposal":
                text += " Review the results, then approve or reject the tests."
        elif run.status == "failed":
            level = "warning"
            text += (" Open a failure to see the details, ask the Tester to diagnose it, or send the failures back."
                     if run.source == "proposal" else
                     " Open a failure to see the details, then fix the code in P4 or revise the test; the Tester "
                     "can diagnose it first.")
        else:
            level = "error"
        activity.record(event="chat", agent="tester", artifact="tests", message=results_markdown(workspace, run))
        return ActionResult(level=level, text=text)

    return _safe(action, "Could not run the tests")


def dismiss_request_action(workspace: Workspace) -> ActionResult:
    """Drop the pending test run request. Nothing runs."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        dismiss_test_run(workspace, activity)
        text = "Dismissed the test run request. Nothing was run."
        activity.record(event="chat", agent="orchestrator", artifact="tests", message=text)
        return ActionResult(level="info", text=text)

    return _safe(action, "Could not dismiss the request")


def diagnose_action(workspace: Workspace, run_id: str, nodeid: str) -> ActionResult:
    """Ask the Tester to diagnose one failing test (one new AI request)."""

    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        diagnosis = diagnose_failure(workspace, orchestrator.runner, run_id, nodeid, orchestrator.activity_log)
        text = (f"The Tester diagnosed {nodeid}: {diagnosis.diagnosis} "
                f"Suggested route: {ROUTE_LABELS[diagnosis.route]}.")
        if diagnosis.proposed_fix:
            text += f" Proposed fix: {diagnosis.proposed_fix}"
        _chat(orchestrator, "tester", "tests", text)
        return ActionResult(level="info", text=text)

    return _safe(action, "Could not diagnose the failure")


def can_send_failures(workspace: Workspace, run: TestRun | None) -> bool:
    """The latest run tested the proposal now in review and found failures."""
    if run is None or run.source != "proposal" or not run.failures:
        return False
    return workspace.load_manifest().state_of("tests") == ArtifactState.IN_REVIEW and run_freshness(workspace, run) is None


def send_failures_action(workspace: Workspace, note: str = "") -> ActionResult:
    """Reject the proposed tests with the failures as feedback for the Tester's next run."""
    run = latest_run(workspace)
    if not can_send_failures(workspace, run):
        return ActionResult(level="error", text="Could not send the failures: run the proposed tests first.")
    result = reject_action(workspace, "tests", failure_feedback(run, note))
    if result.level == "error":
        return result
    return ActionResult(level="info", text=(
        f"Sent {len(run.failures)} failure(s) from {run.id} back to the Tester and rejected the proposed tests. "
        "Click Run phase to let the Tester revise them with this feedback."))


def fix_candidates(workspace: Workspace, run: TestRun, nodeid: str) -> list[str]:
    """Approved modules, the ones the diagnosis or the test's imports point to first."""
    generator = ModuleGenerator(workspace, runner=None)
    plan = generator.plan()
    approved = [p for p in plan.paths if p in generator.approved_paths(plan)]
    suggested = [p for p in suggested_modules(workspace, run, nodeid) if p in approved]
    return suggested + [p for p in approved if p not in suggested]


def request_fix_action(workspace: Workspace, run_id: str, nodeid: str, path: str, note: str = "") -> ActionResult:
    """Send a failing test to one approved module; it becomes NEEDS CHANGES in P4. No model call."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        outcome = request_fix(workspace, run_id, nodeid, path, note, activity)
        version = workspace.load_manifest().artifacts["code"].version
        text = (f"Sent {nodeid} from {run_id} to the Developer: {outcome.path} needs changes (code v{version}). "
                f"Its approved version is kept in {outcome.previous}; the other modules stay approved. Open P4 to "
                "regenerate, accept and approve the fix, then run the tests again here.")
        activity.record(event="chat", agent="tester", artifact="code", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not send the failure to the Developer")


def revise_test_action(workspace: Workspace, run_id: str, nodeid: str, note: str = "") -> ActionResult:
    """Send one failing test back to the Tester; only its file is staged for revision. No model call."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        revision = request_test_revision(workspace, run_id, nodeid, note, activity)
        if revision.whole_file:
            text = (f"Sent {revision.path} from {run_id} back to the Tester to correct its collection error (tests "
                    f"v{revision.version}). Its current version is kept in {revision.previous}; every other test "
                    "file stays as it is. Click Regenerate test when you are ready; that sends a new AI request.")
        else:
            text = (f"Sent {nodeid} from {run_id} back to the Tester (tests v{revision.version}). Its current "
                    f"version is kept in {revision.previous}; every other test stays as it is. Click Regenerate "
                    "test when you are ready; that sends a new AI request.")
        activity.record(event="chat", agent="orchestrator", artifact="tests", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not send the test back")


def regenerate_test_action(workspace: Workspace) -> ActionResult:
    """The Tester rewrites only the test under revision (one new AI request)."""

    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        outcome = regenerate_test(workspace, orchestrator.runner, orchestrator.activity_log)
        if outcome.status == "staged":
            text = (f"The Tester revised the test in {outcome.path} ({outcome.total_tokens} tokens). Compare the "
                    "versions, run the tests, then submit the revision for review or request changes again.")
            level = "success"
            try:   # the Tester asks for a run of the revision; the developer starts it
                request_test_run(workspace, "tester", f"Run the revised test in {outcome.path} against the approved "
                                 "code.", orchestrator.activity_log)
            except TestRunError:
                pass
        elif outcome.status == "needs_input":
            text = "The Tester has questions:\n" + "\n".join(f"- {q}" for q in outcome.questions)
            level = "warning"
        else:
            text = (f"Regenerating the test failed: {outcome.error}. The test and the feedback are kept; click "
                    "Regenerate test to try again.")
            level = "error"
        _chat(orchestrator, "tester", "tests", text)
        return ActionResult(level=level, text=text)

    return _safe(action, "Could not regenerate the test")


def revision_feedback_action(workspace: Workspace, feedback: str) -> ActionResult:
    """Another feedback round on the revised test. No model call."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        revision = request_changes_again(workspace, feedback, activity)
        text = (f"Saved your feedback (round {revision.round}). Click Regenerate test when you are ready; that "
                "sends a new AI request.")
        activity.record(event="chat", agent="orchestrator", artifact="tests", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not request changes")


def submit_test_revision_action(workspace: Workspace) -> ActionResult:
    """The revised test goes to the review card. No model call; approving stays a separate step."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        version = submit_test_revision(workspace, activity)
        text = (f"Submitted tests v{version} with the revised test for review. Run the tests, then approve or "
                "reject them in the review card.")
        activity.record(event="chat", agent="orchestrator", artifact="tests", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not submit the revised test")


def cancel_revision_action(workspace: Workspace) -> ActionResult:
    """Cancel the active test revision and restore the test as it was. No model call."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        state = cancel_test_revision(workspace, activity)
        text = (f"Cancelled the test revision. The test is restored as it was and the tests are {state.value} "
                "again; every revised version is kept in test_history/.")
        activity.record(event="chat", agent="orchestrator", artifact="tests", message=text)
        return ActionResult(level="info", text=text)

    return _safe(action, "Could not cancel the revision")


def resubmit_tests_action(workspace: Workspace) -> ActionResult:
    """STALE tests back to review after a current run. No model call; approving stays a separate step."""

    def action() -> ActionResult:
        activity = ActivityLog(workspace.events_path)
        version = resubmit_stale_tests(workspace, activity)
        text = (f"Re-submitted tests v{version} for review against the new code. Approve or reject them in the "
                "review card.")
        activity.record(event="chat", agent="orchestrator", artifact="tests", message=text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not re-submit the tests")


def fix_history_html(records: list[FixRecord]) -> str:
    rows = []
    for record in records:
        chip, label = FIX_CHIPS[record.status]
        detail = f" · {record.verified_by}" if record.verified_by else ""
        rows.append(f'<li><span class="fa-chip fa-chip-{chip}">{label}</span> '
                    f'<span class="fa-req-id">{html.escape(record.path)}</span> '
                    f'<span class="fa-muted">· {record.artifact} v{record.version} · {html.escape(record.nodeid)} '
                    f'from {html.escape(record.run_id)}{html.escape(detail)}</span></li>')
    return f'<ul class="fa-rows">{"".join(rows)}</ul>'


VISIBLE_REQUIREMENTS = 6          # requirement rows shown before "Show N more requirements"
CASE_TONES = {"passed": "good", "failed": "bad", "error": "bad", "skipped": "muted"}


def test_functions(source: str) -> list[tuple[str, str]]:
    """(name, first docstring line) of every test in a test file, in file order: module functions named test*
    and test methods of Test* classes ("TestX::test_y"). An unreadable file gives []."""
    import ast

    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []

    def doc(node) -> str:
        text = ast.get_docstring(node) or ""
        return text.strip().splitlines()[0].strip() if text.strip() else ""

    found: list[tuple[str, str]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            found.append((node.name, doc(node)))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            found += [(f"{node.name}::{item.name}", doc(item)) for item in node.body
                      if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test")]
    return found


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def tests_artifact_head_html(counts: dict[str, int], version: int | None, code_version: int | None) -> str:
    """The Approved tests card: icon, title, what they run against, the version, and two badges (files, cases)."""
    if version is None:
        return ""
    sub = (f"Run against the approved code v{code_version}. Open a file for its test cases and source."
           if code_version is not None else "Open a file for its test cases and source.")
    return (f'<div class="fa-art-head"><div class="fa-art-lead"><span class="fa-art-icon">{icon("check_circle")}</span>'
            f'<div><div class="fa-art-title">Approved tests</div><div class="fa-art-sub">{html.escape(sub)}</div></div>'
            f'</div><div class="fa-review-versions"><span class="fa-version fa-version-approved">{icon("check")}'
            f'Approved v{version}</span></div></div>'
            f'<div class="fa-badges"><span class="fa-badge">{icon("file")}{_plural(len(counts), "approved file")}'
            f'</span><span class="fa-badge">{icon("layers")}{_plural(sum(counts.values()), "test case")}</span></div>')


def test_list_html(tests: list[tuple[str, str]]) -> str:
    """The test cases of one file: name and, when it has one, its docstring's first line (HTML-escaped)."""
    if not tests:
        return ('<div class="fa-mods-note">No test functions in this file (fixtures or helpers for the other '
                'files).</div>')
    items = "".join(f'<li class="fa-case"><span class="fa-dot fa-dot-muted"></span><span><code>{html.escape(name)}'
                    f'</code>' + (f' <span class="fa-case-desc">— {html.escape(doc)}</span>' if doc else "")
                    + "</span></li>" for name, doc in tests)
    return f'<ul class="fa-cases fa-test-list">{items}</ul>'


def test_descriptions(workspace: Workspace, run: TestRun) -> dict[str, str]:
    """"file::test" -> its docstring's first line, read from the files that ran (staged ones from staging)."""
    staged = set(run.staged or [])
    found: dict[str, str] = {}
    for path in run.files:
        source = (workspace.staging_dir if path in staged else workspace.root) / path
        try:
            text = source.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found.update({f"{path}::{name}": description for name, description in test_functions(text) if description})
    return found


def _base_nodeid(nodeid: str) -> str:
    return nodeid.split("[", 1)[0]                        # parametrised cases share their function's docstring


def run_line_html(run: TestRun, outdated: str | None = None) -> str:
    """The latest run in one line: its id, what ran against which code, the result, the duration, current or not."""
    what = "proposed" if run.source == "proposal" else "approved"
    head = (f"{run.id}: {what} tests v{run.tests_version} against approved code"
            + (f" v{run.code_version}" if run.code_version else "") + f": {run.summary()}")
    failed = run.count("failed") + run.count("error")
    tone = "warn" if outdated else "bad" if failed or run.status == "error" else "good"
    tag = ('<span class="fa-run-tag fa-run-tag-old">outdated</span>' if outdated
           else '<span class="fa-run-tag">current</span>')
    return (f'<div class="fa-run-line"><span class="fa-dot fa-dot-{tone}"></span><span>{html.escape(head)} · '
            f'{run.duration:.1f} s</span>{tag}</div>')


def run_stats_html(run: TestRun, outdated: str | None = None) -> str:
    """Five cards: passed, failed or errors, test cases, requirements tested (covered, not passing), duration."""
    if not run.cases:
        return ""
    failed = run.count("failed") + run.count("error")
    covered = sum(1 for r in run.requirements if r.status != "untested")
    quiet = outdated is not None
    cards = [(str(run.count("passed")), "Passed", "check_circle", "quiet" if quiet else "good"),
             (str(failed), "Failed or errors", "alert_circle", "quiet" if quiet else "bad" if failed else "plain"),
             (str(len(run.cases)), "Test cases", "layers", "plain"),
             (f"{covered} / {len(run.requirements)}", "Requirements tested", "clipboard", "quiet" if quiet else "info"),
             (f"{run.duration:.1f} s", "Duration", "timer", "plain")]
    items = "".join(
        f'<div class="fa-stat fa-stat-{tone}{" fa-stat-zero" if value == "0" else ""}">'
        f'<span class="fa-stat-icon">{icon(name)}</span><div><div class="fa-stat-value">{html.escape(value)}</div>'
        f'<div class="fa-stat-label">{html.escape(label)}</div></div></div>'
        for value, label, name, tone in cards)
    return f'<div class="fa-stat-wrap"><div class="fa-stats fa-stats-5">{items}</div></div>'


def _case_item(case, descriptions: dict[str, str]) -> str:
    path, _, name = case.nodeid.partition("::")
    description = descriptions.get(_base_nodeid(case.nodeid), "")
    tone = CASE_TONES.get(case.outcome, "muted")
    parts = [f'<li class="fa-case fa-case-{tone}"><span class="fa-dot fa-dot-{tone}"></span><div>'
             f'<code>{html.escape(name or case.nodeid)}</code>'
             + (f' <span class="fa-case-desc">– {html.escape(description)}</span>' if description else "")
             + f'<span class="fa-case-file">{html.escape(path)}'
             + (f" · {html.escape(case.outcome.upper())}" if case.outcome != "passed" else "") + "</span>"]
    if case.outcome in ("failed", "error") and case.message:
        parts.append(f'<div class="fa-case-fail">{html.escape(failure_line(case))}</div>')   # pytest's "E" line
    return "".join(parts) + "</div></li>"


def coverage_html(run: TestRun, outdated: str | None = None, descriptions: dict[str, str] | None = None,
                  scope: str = "p5") -> str:
    """Requirement coverage: a summary, then one row per requirement (status, ID, title, its passed and failed
    counts), the first six shown and every failing one kept in view; each row opens to its real test cases.
    Show more and Expand all are visually hidden checkboxes: no rerun, nothing changes in the workspace."""
    if not run.requirements:
        return ""
    descriptions = descriptions or {}
    counts = {status: sum(1 for r in run.requirements if r.status == status) for status in ("passed", "failed", "untested")}
    by_requirement = (f"By requirement: {counts['passed']} passed, {counts['failed']} failed, {counts['untested']} "
                      "without a test (a requirement fails when any of its tests fails).")
    rows = []
    for index, requirement in enumerate(run.requirements):
        _, label = STATUS_CHIPS[requirement.status]
        cases = [c for c in run.cases if requirement.id in c.requirements]
        counted = (f"{requirement.passed} passed, {requirement.failed} failed" if requirement.status != "untested"
                   else "no test")
        extra = index >= VISIBLE_REQUIREMENTS and requirement.status != "failed"
        toggle = f"fa-cov-{scope}-{index}"
        if cases:
            body = (f'<div class="fa-cov-tests">{icon("tests")}Tests ({len(cases)})</div>'
                    f'<ul class="fa-cases">{"".join(_case_item(c, descriptions) for c in cases)}</ul>')
        else:
            body = '<div class="fa-muted">No test of this run is tagged with this requirement.</div>'
        rows.append(f'<div class="fa-mod{" fa-mod-extra" if extra else ""}">'
                    f'<input type="checkbox" class="fa-mod-tg" id="{toggle}" aria-label="Tests of {html.escape(requirement.id)}">'
                    f'<label class="fa-mod-row" for="{toggle}"><span class="fa-mstatus fa-ms-{requirement.status}">'
                    f'{label}</span><span class="fa-req-id">{html.escape(requirement.id)}</span>'
                    f'<span class="fa-mod-desc">{html.escape(requirement.title or "")}</span>'
                    f'<span class="fa-cov-count">{html.escape(counted)}</span></label>'
                    f'<div class="fa-mod-detail">{body}</div></div>')
    hidden = sum(1 for index, r in enumerate(run.requirements) if index >= VISIBLE_REQUIREMENTS and r.status != "failed")
    pill = (f'{counts["passed"]} passed · {counts["failed"]} failed · {counts["untested"]} without a test'
            + (" · outdated" if outdated else ""))
    more = (f'<label class="fa-cov-more" for="fa-cov-more-{scope}"><span class="fa-on">Show {hidden} more requirements'
            '</span><span class="fa-off">Show fewer requirements</span></label>') if hidden else ""
    return ('<div class="fa-mods-wrap fa-cov">'
            f'<input type="checkbox" class="fa-mods-tg fa-mods-all" id="fa-cov-all-{scope}" aria-label="Expand all results">'
            + (f'<input type="checkbox" class="fa-mods-tg fa-mods-more" id="fa-cov-more-{scope}" '
               'aria-label="Show all requirements">' if hidden else "")
            + f'<div class="fa-mods-head"><span class="fa-mods-title">{icon("clipboard")}Requirement coverage</span>'
            f'<span class="fa-cov-pill{" fa-cov-pill-old" if outdated else " fa-cov-pill-bad" if counts["failed"] else ""}">{html.escape(pill)}</span>'
            f'<span class="fa-mods-tools"><label class="fa-mods-btn fa-mods-btn-all" for="fa-cov-all-{scope}">'
            '<span class="fa-on">Expand all results</span><span class="fa-off">Collapse all results</span></label>'
            '</span></div>'
            f'<div class="fa-mods-note">{html.escape(by_requirement)}</div>'
            f'<div class="fa-mods">{"".join(rows)}</div>{more}</div>')


def results_html(run: TestRun, outdated: str | None = None, descriptions: dict[str, str] | None = None,
                 scope: str = "p5") -> str:
    """The outdated warning (first), the run line, the five cards and the requirement coverage; every value is
    HTML-escaped."""
    return run_summary_html(run, outdated) + coverage_html(run, outdated, descriptions, scope)


def run_summary_html(run: TestRun, outdated: str | None = None) -> str:
    """The Test execution card's part of the results: the outdated warning (first), the run line, the five cards."""
    warning = (f'<div class="fa-callout fa-callout-warn"><span class="fa-chip fa-chip-removed">OUTDATED</span> '
               f'{html.escape(f"These results are kept for the record but are not current: {outdated}. Run the tests again.")}'
               "</div>") if outdated else ""
    return warning + run_line_html(run, outdated) + run_stats_html(run, outdated)


def reproduction_note(workspace: Workspace) -> str | None:
    """P5 while a P7 bug request's reproducing test is proposed: its failures are expected, so say so here.

    A bug request starts with a test that must FAIL on the current code (maintenance.reproduce_first); only P7 said
    so, and a developer reading the red results in P5 rejected the test, which sent the request back to the Tester."""
    from finagent.orchestrator import maintenance

    record = maintenance.active_request(workspace)
    if record is None or not maintenance.reproduce_first(workspace, record):
        return None
    if workspace.load_manifest().state_of("tests") not in (ArtifactState.DRAFT, ArtifactState.IN_REVIEW):
        return None
    return (f"Maintenance request {record.id} ({record.title}) is a bug fix: these tests first reproduce the bug, so "
            "the new test failing on the current code is expected. Approve the tests when the failure shows the bug; "
            "then P7 → Continue sends the fix to the Developer. Reject only if the test does not show the bug.")
