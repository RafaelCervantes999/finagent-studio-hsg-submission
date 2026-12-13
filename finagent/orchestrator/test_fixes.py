"""From a P5 test failure back to a P4 module fix, and back to P5 (the fix loop).

request_fix()      the developer sends one failing test of the current test run to one module of the approved
                   code. No model call: ModuleGenerator.send_back_approved() stages the module's approved source
                   as the version under revision, records the failure (and the Tester's diagnosis, if any) as
                   the module feedback, and code starts a new DRAFT version. The existing P4 steps follow:
                   Regenerate module (the Developer, with that feedback), Accept module, Submit code for final
                   review, Approve. Re-approving code makes the tests STALE (manifest), so P5 runs them again.
fix_records()      every fix request (code fixes and test revisions, see test_revision.py) with where it stands, read from the activity log and the stored runs:
                   in_progress (code not approved again yet), awaiting_rerun (approved, not tested since),
                   verified (the failing test passed in a later current run) or still_failing.
suggested_modules() the modules a failure most likely belongs to: the classes in the Tester's diagnosis,
                   then the modules the test file imports.
Earlier runs, diagnoses and fix requests are never changed or deleted; run_freshness() keeps outdated runs
from being used for decisions.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.module_generation import MAX_FEEDBACK_CHARS, ModuleGenerator
from finagent.orchestrator.test_run import (
    TestRun,
    TestRunError,
    _imported_modules,
    _test_source,
    failure_line,
    list_runs,
    load_run,
    run_freshness,
)

FIX_REQUESTED = "fix_requested"
FixStatus = Literal["in_progress", "awaiting_downstream", "awaiting_rerun", "verified", "still_failing", "withdrawn",
                    "cancelled"]
TEST_REVISION_REQUESTED = "test_revision_requested"   # recorded by test_revision.request_test_revision
TEST_REVISION_CANCELLED = "test_revision_cancelled"   # recorded by test_revision.cancel_test_revision


class FixRecord(BaseModel):
    """One failing test sent back: to a P4 module (artifact "code"), to the Tester (artifact "tests") or to the
    Requirements Analyst in P1 (artifact "requirements")."""

    artifact: Literal["code", "tests", "requirements"] = "code"
    run_id: str
    nodeid: str
    path: str                      # the module, the test file, or the requirement ID
    version: int                   # the code, tests or requirements version that carries the fix
    status: FixStatus
    verified_by: str | None = None  # the later run that decided verified / still_failing
    requested_at: str


def fix_feedback(workspace: Workspace, run: TestRun, nodeid: str, note: str = "") -> str:
    """The module feedback for the Developer: the failure, the diagnosis, the note and the test source."""
    case = run.case(nodeid)
    parts = []
    if note.strip():
        parts.append(f"Developer note: {note.strip()}")
    parts.append(f"Failing test {nodeid} in {run.id} (requirements: {', '.join(case.requirements) or 'none'}): "
                 f"{failure_line(case)}")
    diagnosis = run.diagnoses.get(nodeid)
    if diagnosis is not None:
        parts.append(f"Tester diagnosis: {diagnosis.diagnosis}"
                     + (f" Proposed fix: {diagnosis.proposed_fix}" if diagnosis.proposed_fix else ""))
    parts.append("Fix the code so that this test passes, keeping to the approved design.")
    if case.message:
        parts.append(f"Failure details:\n{case.message[-1500:]}")
    text = "\n".join(parts)
    source = _test_source(workspace, run, case.file)
    room = MAX_FEEDBACK_CHARS - len(text) - 40
    if source and room > 200:
        text += f"\nTest file {case.file}:\n{source[:room]}"
    return text[:MAX_FEEDBACK_CHARS]


def suggested_modules(workspace: Workspace, run: TestRun, nodeid: str) -> list[str]:
    """Approved modules most likely to hold the bug: diagnosed classes first, then the test's imports."""
    model = workspace.load_design()
    if model is None:
        return []
    by_key = {key: c.module_path for c in model.classes for key in (c.id, c.name, c.module_path)}
    found = [by_key[r] for r in (run.diagnoses[nodeid].refs if nodeid in run.diagnoses else []) if r in by_key]
    case = run.case(nodeid)
    source = _test_source(workspace, run, case.file) if case else None
    if source:
        found += _imported_modules(source, {c.module_path for c in model.classes})
    return list(dict.fromkeys(found))


def request_fix(workspace: Workspace, run_id: str, nodeid: str, path: str, note: str = "",
                activity_log: ActivityLog | None = None):
    """Send one failing test of the current run to one approved module (P4). No model call."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    run = load_run(workspace, run_id)
    if run is None:
        raise TestRunError(f"test run {run_id} does not exist")
    case = run.case(nodeid)
    if case is None or case.outcome not in ("failed", "error"):
        raise TestRunError(f"{nodeid} did not fail in {run_id}")
    outdated = run_freshness(workspace, run)
    if outdated:
        raise TestRunError(f"{run_id} is outdated ({outdated}); run the tests again first")
    generator = ModuleGenerator(workspace, runner=None, activity_log=activity_log)
    outcome = generator.send_back_approved(path, fix_feedback(workspace, run, nodeid, note), refs=[run_id, nodeid])
    version = workspace.load_manifest().artifacts["code"].version
    activity_log.record(event="decision", agent="developer", action=FIX_REQUESTED, artifact="code", version=version,
                        refs=[run_id, nodeid, path], observation=f"{nodeid} -> {path}")
    return outcome


def fix_records(workspace: Workspace) -> list[FixRecord]:
    """Every code fix and test revision, oldest first, with its status."""
    manifest = workspace.load_manifest()
    runs = [r for r in (load_run(workspace, i) for i in list_runs(workspace)) if r is not None]
    staged_tests = any(p.startswith("tests/") for p in workspace.staged_files())
    requests, cancelled, seen = [], set(), set()
    for event in ActivityLog(workspace.events_path).read():          # in order: one test revision at a time
        if event.event != "decision" or not event.refs:
            continue
        if event.action == TEST_REVISION_CANCELLED:
            latest = next((i for i in range(len(requests) - 1, -1, -1) if requests[i][0] == "tests"), None)
            if latest is not None:
                cancelled.add(latest)
            continue
        if event.action == TEST_REVISION_REQUESTED and event.status == "round":
            continue                                          # a further feedback round of the same revision
        if event.action == FIX_REQUESTED and len(event.refs) >= 3:
            artifact, (run_id, nodeid, path) = "code", event.refs[:3]
        elif event.action == TEST_REVISION_REQUESTED and len(event.refs) >= 4:
            artifact, path, run_id, nodeid = "tests", event.refs[0], event.refs[2], event.refs[3]
        else:
            continue
        version = event.version or 0
        if event.status is None and (artifact, version, nodeid) in seen:   # older logs: rounds had no status
            continue
        seen.add((artifact, version, nodeid))
        requests.append((artifact, run_id, nodeid, path, version, event.timestamp))

    records = []
    for index, (artifact, run_id, nodeid, path, version, requested_at) in enumerate(requests):
        record = manifest.artifacts.get(artifact)
        status: FixStatus = "in_progress"
        verified_by = None
        if index in cancelled:
            status = "cancelled"
        elif record is not None and (record.approved_version or 0) >= version:
            status = "awaiting_rerun"
            for run in runs:
                ran_fix = ((run.code_version or 0) >= version if artifact == "code"
                           else run.source == "approved" and run.tests_version >= version)
                outcome = _fix_outcome(run, nodeid)
                if ran_fix and run.started_at >= requested_at and outcome is not None:
                    status = "verified" if outcome == "passed" else "still_failing"
                    verified_by = run.id
        elif artifact == "tests" and record is not None and record.state == ArtifactState.DRAFT and not staged_tests:
            status = "withdrawn"                                 # the revision was rejected or discarded
        records.append(FixRecord(artifact=artifact, run_id=run_id, nodeid=nodeid, path=path, version=version,
                                 status=status, verified_by=verified_by, requested_at=requested_at))
    records += _requirement_records(workspace, runs)
    return sorted(records, key=lambda r: r.requested_at)          # stable: log order for equal timestamps


def _requirement_records(workspace: Workspace, runs: list[TestRun]) -> list[FixRecord]:
    """Requirement corrections sent to P1: verified by a later run of the failing test once all is approved."""
    from finagent.orchestrator.requirement_fixes import pending_downstream, requirement_corrections  # imports this

    pending = pending_downstream(workspace)
    records = []
    for record in requirement_corrections(workspace):
        status: FixStatus = "in_progress"
        verified_by = None
        if record.cancelled:
            status = "cancelled"
        elif record.approved_at and pending is not None and pending.change_id == record.change_id:
            status = "awaiting_downstream"
        elif record.approved_at:
            status = "awaiting_rerun"
            for run in runs:
                outcome = _fix_outcome(run, record.nodeid)
                if run.started_at >= record.approved_at and run.source == "approved" and outcome is not None:
                    status = "verified" if outcome == "passed" else "still_failing"
                    verified_by = run.id
        records.append(FixRecord(artifact="requirements", run_id=record.run_id, nodeid=record.nodeid,
                                 path=record.requirement_id, version=record.version, status=status,
                                 verified_by=verified_by, requested_at=record.requested_at))
    return records


def _fix_outcome(run, nodeid: str) -> str | None:
    """How `nodeid` did in `run`. For a test file pytest could not collect (a whole-file correction), "passed"
    means the file was collected this time; its own test failures are then listed as separate failures."""
    case = run.case(nodeid)
    if case is not None:
        return "passed" if case.outcome == "passed" else case.outcome
    if "::" in nodeid:
        return None
    return "passed" if any(c.file == nodeid for c in run.cases) else None


def open_fix(workspace: Workspace) -> FixRecord | None:
    """The fix whose code revision is still open in P4, if any."""
    open_records = [r for r in fix_records(workspace) if r.status == "in_progress" and r.artifact == "code"]
    if not open_records:
        return None
    if workspace.load_manifest().state_of("code") == ArtifactState.APPROVED:
        return None
    return open_records[-1]
