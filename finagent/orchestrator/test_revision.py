"""Revising one test: a failing test that is itself wrong goes back to the Tester, even after approval.

request_test_revision()  the developer sends one failing test of the current run back to the Tester. No model
                         call. Approved (or stale) tests start a new DRAFT version and only that test file is
                         staged as the version under revision; a proposal in review returns to DRAFT and its other
                         staged files stay as they are. The file's current version is kept in test_history/ and the
                         failure, the Tester's diagnosis and the developer's note are recorded as the feedback.
regenerate_test()        the explicit, paid step: the Tester rewrites only that test. The result schema accepts
                         exactly the one file and refuses a reply that changes any other test, helper or fixture,
                         or drops an import (the runner then asks the model to correct it). The revision is staged.
request_changes_again()  another feedback round on the revised test (a new history copy). No model call.
submit_test_revision()   tests DRAFT -> IN_REVIEW: the revision goes to the existing review card, where Run tests
                         checks it against the approved code and Approve applies only the staged files.
cancel_test_revision()   withdraws the revision: the test file is restored exactly as it was before (approved, or
                         the staged proposal) and the tests go back to the state and version they started from
                         (Manifest.withdraw_draft); a revised version is kept in test_history/ first. No model call.
open_test_revision()     the revision in progress (state, round, feedback, both versions), from the activity log;
active_test_revision()   also a revision submitted and waiting in the review card. While one is active, the whole
                         Tester run (Run phase) is refused (run_phase_block), so it can never replace the revision.
Unaffected approved tests are never staged, rewritten or re-approved.

A test file pytest could not collect (an import error, a broken fixture or helper, a syntax error) is revised the
same way as a whole file (TestRevision.whole_file): the Tester may change its imports, fixtures, helpers and test
definitions, but must keep every test of the file and every requirement it tags (file_preservation_problem), and
may change no other file. History, cancel, review, approval, fingerprints and fix records work as for one test.
"""
from __future__ import annotations

import ast
import json
import re
from typing import Literal

from pydantic import BaseModel, ValidationError, model_validator

from finagent.agents.definitions import build_system_prompt
from finagent.agents.results import TestProposal
from finagent.agents.runner import AgentRunner, AgentSpec
from finagent.artifacts.code_compare import _checked
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace, WorkspaceError, atomic_write_text, file_sha256
from finagent.llm.gateway import MAX_TOKENS_CEILING
from finagent.orchestrator.activity import ActivityEvent, ActivityLog
from finagent.orchestrator.context import ContextBuilder, ContextError
from finagent.orchestrator.module_generation import MAX_FEEDBACK_CHARS
from finagent.orchestrator.run_lock import RunLocked, run_lock
from finagent.orchestrator.test_fixes import TEST_REVISION_REQUESTED
from finagent.orchestrator.test_run import (
    TestRun,
    TestRunError,
    failure_line,
    load_run,
    names_and_tags,
    planned_tests,
    run_freshness,
)

TEST_REVISION_STAGED = "test_revision_staged"
TEST_REVISION_SUBMITTED = "test_revision_submitted"
TEST_REVISION_FAILED = "test_revision_failed"
TEST_REVISION_CANCELLED = "test_revision_cancelled"
STAGED_ORIGIN, APPROVED_ORIGIN = "from_staging", "from_workspace"   # where the file under revision came from
ROUND = "round"                                   # status of a further feedback round on the same revision
TEST_HISTORY_DIR = "test_history"
TEST_MAX_STEPS = 3

TEST_RULES = [
    "Revise exactly one test per reply: the test named under 'Test to revise'. Reply with the complete file at "
    "exactly that path as the only entry in result.files.",
    "Keep every other test, class, helper, fixture and constant of the file exactly as it is, character for "
    "character. You may add imports, never remove one.",
    "Tag the test with @pytest.mark.req(\"REQ-###\") for the requirements it verifies; list them in covers.",
    "Expected values come only from the approved acceptance criteria and worked examples; never compute them "
    "from the implementation. You see method signatures, never method bodies.",
    "Address the failure, the Tester's diagnosis and the developer's feedback.",
    "You have no tools: never reply with action 'tool'. Reply with 'final', or 'ask_user' if the requirement "
    "leaves a real ambiguity.",
]

FILE_RULES = [
    "pytest could not collect the file named under 'File to correct', so none of its tests ran. Correct it so that "
    "pytest can import and collect it. Reply with the complete file at exactly that path as the only entry in "
    "result.files.",
    "You may change its imports, fixtures, helpers, constants and test definitions as the error requires. Keep every "
    "test of the file (same names) and every requirement it tags with @pytest.mark.req; you may add tests.",
    "Import only the standard library, pytest and the approved src modules whose signatures you see; never import "
    "another test file.",
    "Expected values come only from the approved acceptance criteria and worked examples; never compute them "
    "from the implementation. You see method signatures, never method bodies.",
    "Address the collection error and the developer's feedback.",
    "You have no tools: never reply with action 'tool'. Reply with 'final', or 'ask_user' if the requirement "
    "leaves a real ambiguity.",
]


class TestRevision(BaseModel):
    """The test revision in progress."""

    __test__ = False

    path: str
    nodeid: str
    target: str                                     # top-level function or class name in the file
    run_id: str
    version: int                                    # the tests version that carries the revision
    round: int
    state: Literal["needs_regeneration", "in_review", "submitted"]
    feedback: str
    previous: str                                   # workspace path of the preserved version (this round)
    original: str                                   # the version before the revision (first round)
    original_staged: bool = False                   # it was a staged proposal file (else approved in the workspace)
    origin_state: ArtifactState | None = None       # the tests state and version the revision started from
    origin_version: int | None = None
    origin_inputs: dict[str, int] | None = None     # the input versions that state was built on
    previous_source: str | None = None
    current_source: str | None = None               # the staged source now (the revision, once regenerated)
    error: str | None = None                        # the last failed regeneration, if any

    @property
    def whole_file(self) -> bool:
        """A file pytest could not collect: the whole file is corrected, not one test."""
        return not self.target

    @property
    def label(self) -> str:
        return f"{self.path} (collection error)" if self.whole_file else f"{self.target} in {self.path}"


class RevisionOutcome(BaseModel):
    """What happened when the Tester was asked to rewrite the test."""

    status: Literal["staged", "needs_input", "failed"]
    path: str
    run_id: str | None = None
    total_tokens: int = 0
    questions: list[str] = []
    error: str | None = None


def target_name(nodeid: str) -> str | None:
    """The top-level function or class of a test ID ('file.py::test_x[1]' -> 'test_x'), or None."""
    parts = nodeid.split("::")
    if len(parts) < 2 or not parts[1]:
        return None
    return re.sub(r"\[.*\]$", "", parts[1])


def _named(node: ast.stmt) -> str | None:
    return node.name if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else None


def preservation_problem(original: str, revised: str, target: str) -> str | None:
    """Why `revised` is not `original` with only `target` changed (None when it is)."""
    try:
        before, after = ast.parse(original), ast.parse(revised)
    except SyntaxError as exc:
        return f"not valid Python: line {exc.lineno}: {exc.msg}"
    if not any(_named(n) == target for n in after.body):
        return f"the revised file must still define {target}"
    imports_before = [ast.dump(n) for n in before.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    imports_after = {ast.dump(n) for n in after.body if isinstance(n, (ast.Import, ast.ImportFrom))}
    if any(i not in imports_after for i in imports_before):
        return "an import of the original file was removed; keep every import"
    rest_before = [n for n in before.body if not isinstance(n, (ast.Import, ast.ImportFrom)) and _named(n) != target]
    rest_after = [n for n in after.body if not isinstance(n, (ast.Import, ast.ImportFrom)) and _named(n) != target]
    if [ast.dump(n) for n in rest_before] != [ast.dump(n) for n in rest_after]:
        changed = sorted({_named(n) or type(n).__name__ for n in rest_before + rest_after
                          if ast.dump(n) not in {ast.dump(m) for m in rest_before}
                          or ast.dump(n) not in {ast.dump(m) for m in rest_after}})
        return f"only {target} may change; also changed: {', '.join(changed) or 'other statements'}"
    return None


def file_preservation_problem(original: str, revised: str) -> str | None:
    """Why `revised` is not an acceptable correction of the uncollectable test file `original` (None when it is)."""
    try:
        ast.parse(revised)
    except SyntaxError as exc:
        return f"not valid Python: line {exc.lineno}: {exc.msg}"
    tests_before, tags_before = names_and_tags(original)
    tests_after, tags_after = names_and_tags(revised)
    if not tests_after:
        return "the corrected file must still define its tests"
    missing = sorted(tests_before - tests_after)
    if missing:
        return f"every test of the file must stay; missing: {', '.join(missing)}"
    untagged = sorted(tags_before - tags_after)
    if untagged:
        return f"every requirement the file verified must stay tagged; missing: {', '.join(untagged)}"
    return None


def revision_result_schema(path: str, target: str, original: str) -> type[TestProposal]:
    """TestProposal restricted to `path`, with every part of the file except `target` unchanged.

    With no target (a whole-file correction) any part may change, but the file's tests and tags must stay."""

    class TestRevisionProposal(TestProposal):
        @model_validator(mode="after")
        def only_the_target_changes(self) -> "TestRevisionProposal":
            paths = [f.path for f in self.files]
            if paths != [path]:
                raise ValueError(f"result.files must contain exactly one file, {path}; got {', '.join(paths)}")
            problem = (preservation_problem(original, self.files[0].content, target) if target
                       else file_preservation_problem(original, self.files[0].content))
            if problem:
                raise ValueError(f"{path}: {problem}")
            return self

    TestRevisionProposal.__name__ = "TestRevisionProposal"
    TestRevisionProposal.__test__ = False
    return TestRevisionProposal


def revision_spec(path: str, target: str, original: str) -> AgentSpec:
    schema = revision_result_schema(path, target, original)
    if target:
        prompt = build_system_prompt("Tester", "revise one test that is wrong, keeping the rest of its file "
                                     "unchanged.", (), TEST_RULES, schema)
    else:
        prompt = build_system_prompt("Tester", "correct one test file that pytest could not collect, keeping its "
                                     "tests and requirement tags.", (), FILE_RULES, schema)
    return AgentSpec(name="tester", system_prompt=prompt, tools=(), result_schema=schema,
                     max_steps=TEST_MAX_STEPS, max_tokens=MAX_TOKENS_CEILING, reasoning_effort="high")


# ---------- state from the log ----------

def _revision_events(workspace: Workspace) -> list[ActivityEvent]:
    return [e for e in ActivityLog(workspace.events_path).read()
            if e.event == "decision" and e.artifact == "tests" and e.action in (
                TEST_REVISION_REQUESTED, TEST_REVISION_STAGED, TEST_REVISION_SUBMITTED, TEST_REVISION_FAILED,
                TEST_REVISION_CANCELLED, "submit_for_review", "reject", "approve")]


def _read(workspace: Workspace, base, relpath: str) -> str | None:
    path, reason = _checked(workspace, base, relpath)
    return path.read_text(encoding="utf-8") if not reason and path.is_file() else None


def _origin(event: ActivityEvent) -> tuple[ArtifactState | None, int | None]:
    """The tests state and version a revision started from ("from_APPROVED:v1"), if recorded."""
    match = re.fullmatch(r"from_([A-Z_]+):v(\d+)", event.status or "")
    return (ArtifactState(match.group(1)), int(match.group(2))) if match else (None, None)


def active_test_revision(workspace: Workspace) -> TestRevision | None:
    """The revision in progress (tests DRAFT) or submitted and waiting in the review card (tests IN_REVIEW).

    It ends when it is approved, rejected or cancelled, or when a whole Tester run replaces the proposal.
    """
    tests_state = workspace.load_manifest().state_of("tests")
    first = latest = None
    state, error = "needs_regeneration", None
    for event in _revision_events(workspace):
        if event.action == TEST_REVISION_REQUESTED:
            if event.status != ROUND or first is None:   # a new revision (older logs have no status)
                first = event
            latest, state, error = event, "needs_regeneration", None
        elif first is None:
            continue
        elif event.action == TEST_REVISION_STAGED:
            state, error = "in_review", None
        elif event.action == TEST_REVISION_FAILED:
            error = event.error
        elif event.action == TEST_REVISION_SUBMITTED:
            state = "submitted"
        else:                                       # approve, reject, cancel or a whole-phase submission
            first = latest = None
    if first is None:
        return None
    if (state == "submitted") != (tests_state == ArtifactState.IN_REVIEW):
        return None
    if state != "submitted" and tests_state != ArtifactState.DRAFT:
        return None
    path, previous, run_id, nodeid = latest.refs[:4]
    match = re.search(r"\.r(\d+)$", previous)
    origin_state, origin_version = _origin(first)
    return TestRevision(path=path, nodeid=nodeid, target=target_name(nodeid) or "", run_id=run_id,
                        version=latest.version or 0, round=int(match.group(1)) if match else 1, state=state,
                        feedback=latest.message or "", previous=previous, original=first.refs[1], error=error,
                        original_staged=(first.refs[4] == STAGED_ORIGIN if len(first.refs) > 4
                                         else origin_state == ArtifactState.IN_REVIEW),
                        origin_state=origin_state, origin_version=origin_version,
                        origin_inputs=json.loads(first.refs[5]) if len(first.refs) > 5 else None,
                        previous_source=_read(workspace, workspace.root, previous),
                        current_source=_read(workspace, workspace.staging_dir, path))


def open_test_revision(workspace: Workspace) -> TestRevision | None:
    """The revision being worked on (tests DRAFT): waiting for regeneration or for the developer's review."""
    revision = active_test_revision(workspace)
    return revision if revision is not None and revision.state != "submitted" else None


def run_phase_block(workspace: Workspace) -> str | None:
    """Why a whole Tester run (Run phase) must not run now: it would replace the active test revision."""
    revision = active_test_revision(workspace)
    if revision is None:
        return None
    return (f"the test revision of {revision.label} is open; submit and approve it, or "
            "cancel it, before running the whole Tester again")


def revision_step(workspace: Workspace) -> str | None:
    """For the header: the next step of the open test revision, named like its button, or None.

    run_phase_block says why Run phase is paused; as the next step it said "submit and approve it, or cancel it"
    both before the test was regenerated and after (December 2026 browser run), never naming Regenerate test."""
    revision = open_test_revision(workspace)
    if revision is None:
        return None
    if revision.state == "needs_regeneration":
        failed = f"; the last attempt failed: {revision.error}" if revision.error else ""
        return f"regenerate the test {revision.label} (Regenerate test){failed}"
    return (f"compare the revised {revision.label} with its previous version, then submit it for review (Submit "
            "revised test for review) or request changes again")


# ---------- actions ----------

def revision_feedback(run: TestRun, nodeid: str, note: str = "") -> str:
    case = run.case(nodeid)
    parts = [f"Developer note: {note.strip()}"] if note.strip() else []
    if case.collection_error:
        parts.append(f"Collection error in {nodeid} in {run.id}: pytest could not import or collect the file, so "
                     f"none of its tests ran (requirements tagged: {', '.join(case.requirements) or 'none found'}): "
                     f"{failure_line(case)}")
    else:
        parts.append(f"Failing test {nodeid} in {run.id} (requirements: {', '.join(case.requirements) or 'none'}): "
                     f"{failure_line(case)}")
    diagnosis = run.diagnoses.get(nodeid)
    if diagnosis is not None:
        parts.append(f"Tester diagnosis ({diagnosis.route}): {diagnosis.diagnosis}"
                     + (f" Proposed fix: {diagnosis.proposed_fix}" if diagnosis.proposed_fix else ""))
    if case.message:
        parts.append(f"Failure details:\n{case.message[-2000:]}")
    return "\n".join(parts)[:MAX_FEEDBACK_CHARS]


def _keep_history(workspace: Workspace, path: str, source: str) -> str:
    rounds = 1 + sum(1 for e in _revision_events(workspace)
                     if e.action == TEST_REVISION_REQUESTED and e.refs and e.refs[0] == path)
    while True:
        previous = f"{TEST_HISTORY_DIR}/{path}.r{rounds}"
        target, reason = _checked(workspace, workspace.root, previous)
        if reason:
            raise TestRunError(f"refused to keep the previous version: {reason}")
        if not target.exists():             # an earlier round is never overwritten
            break
        rounds += 1
    atomic_write_text(target, source)
    return previous


def _locked(function):
    def wrapper(workspace: Workspace, *args, **kwargs):
        try:
            with run_lock(workspace.root, "tests"):
                return function(workspace, *args, **kwargs)
        except RunLocked as exc:
            raise TestRunError(str(exc)) from exc
    wrapper.__doc__ = function.__doc__
    return wrapper


@_locked
def request_test_revision(workspace: Workspace, run_id: str, nodeid: str, note: str = "",
                          activity_log: ActivityLog | None = None) -> TestRevision:
    """Send one failing test of the current run back to the Tester. No model call."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    if active_test_revision(workspace) is not None:
        raise TestRunError("a test revision is already active; approve, reject or cancel it before revising "
                           "another test")
    run = load_run(workspace, run_id)
    if run is None:
        raise TestRunError(f"test run {run_id} does not exist")
    case = run.case(nodeid)
    if case is None or case.outcome not in ("failed", "error"):
        raise TestRunError(f"{nodeid} did not fail in {run_id}")
    outdated = run_freshness(workspace, run)
    if outdated:
        raise TestRunError(f"{run_id} is outdated ({outdated}); run the tests again first")
    target = target_name(nodeid)
    if target is None and not case.collection_error:
        raise TestRunError(f"{nodeid} is neither a single test nor a test file pytest could not collect")
    plan = planned_tests(workspace)
    path = case.file
    if path not in plan.files:
        raise TestRunError(f"{path} is not one of the tests that ran")
    base = workspace.staging_dir if path in plan.staged else workspace.root
    source = _read(workspace, base, path)
    if source is None:
        raise TestRunError(f"refused to read {path}")

    manifest = workspace.load_manifest()
    state = manifest.state_of("tests")
    origin = f"from_{state.value}:v{manifest.artifacts['tests'].version}"
    origin_inputs = json.dumps(manifest.artifacts["tests"].based_on, sort_keys=True)
    if state == ArtifactState.IN_REVIEW:
        manifest.reject("tests")              # the proposal returns to DRAFT; its staged files stay
    elif state != ArtifactState.DRAFT:        # APPROVED or STALE: a new tests version (a DRAFT continues)
        manifest.start_draft("tests")
    previous = _keep_history(workspace, path, source)
    workspace.stage(path, source)             # the version under revision
    workspace.save_manifest(manifest)
    version = manifest.artifacts["tests"].version
    activity_log.record(event="decision", agent="developer", action=TEST_REVISION_REQUESTED, artifact="tests",
                        version=version, refs=[path, previous, run_id, nodeid,
                                               STAGED_ORIGIN if path in plan.staged else APPROVED_ORIGIN,
                                               origin_inputs], status=origin,
                        observation=file_sha256(workspace.staging_dir / path),
                        message=revision_feedback(run, nodeid, note))
    return open_test_revision(workspace)


@_locked
def request_changes_again(workspace: Workspace, feedback: str, activity_log: ActivityLog | None = None) -> TestRevision:
    """Another feedback round on the revised test. No model call."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    revision = open_test_revision(workspace)
    if revision is None or revision.state != "in_review":
        raise TestRunError("there is no revised test waiting for your review")
    text = (feedback or "").strip()
    if not text:
        raise TestRunError("describe the changes you want before sending the test back")
    if len(text) > MAX_FEEDBACK_CHARS:
        raise TestRunError(f"feedback is limited to {MAX_FEEDBACK_CHARS} characters")
    previous = _keep_history(workspace, revision.path, revision.current_source or "")
    activity_log.record(event="decision", agent="developer", action=TEST_REVISION_REQUESTED, artifact="tests",
                        version=revision.version, refs=[revision.path, previous, revision.run_id, revision.nodeid],
                        status=ROUND, observation=file_sha256(workspace.staging_dir / revision.path),
                        message=f"Developer feedback on the revised test: {text}\n\n{revision.feedback}"[
                            :MAX_FEEDBACK_CHARS])
    return open_test_revision(workspace)


@_locked
def regenerate_test(workspace: Workspace, runner: AgentRunner,
                    activity_log: ActivityLog | None = None) -> RevisionOutcome:
    """The Tester rewrites only the test under revision (one model call)."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    revision = open_test_revision(workspace)
    if revision is None or revision.state != "needs_regeneration":
        raise TestRunError("there is no test waiting to be regenerated")
    original = revision.current_source
    if original is None:
        raise TestRunError(f"the version under revision of {revision.path} is missing from staging")
    run = load_run(workspace, revision.run_id)
    requirement_ids = run.case(revision.nodeid).requirements if run and run.case(revision.nodeid) else []
    try:
        pack = ContextBuilder(workspace).for_tester(requirement_ids=requirement_ids or None)
    except ContextError as exc:
        raise TestRunError(f"could not prepare the Tester's context: {exc}") from exc
    if revision.whole_file:
        context = (pack.render()
                   + f"\n\n## File to correct\n{revision.path}: pytest could not collect it"
                   + f"\n\n## Current {revision.path}\n{original}"
                   + f"\n\n## Collection error and developer feedback\n{revision.feedback}")
        request = (f"Correct {revision.path} so that pytest can collect it. Reply with action 'final'; result.files "
                   "must contain exactly this one file with its complete source, keeping every test and "
                   "requirement tag.")
    else:
        context = (pack.render()
                   + f"\n\n## Test to revise\n{revision.target} in {revision.path} ({revision.nodeid})"
                   + f"\n\n## Current {revision.path}\n{original}"
                   + f"\n\n## Failure, diagnosis and developer feedback\n{revision.feedback}")
        request = (f"Revise only {revision.target} in {revision.path}. Reply with action 'final'; result.files must "
                   "contain exactly this one file with its complete source, every other part unchanged.")
    result = runner.run(revision_spec(revision.path, revision.target, original), request, context=context)
    base = {"path": revision.path, "run_id": result.run_id, "total_tokens": result.usage.total_tokens}
    if result.status == "ask_user":
        return RevisionOutcome(status="needs_input", questions=result.questions, **base)
    error = result.error if result.status == "failed" else None
    if error is None:
        try:
            proposal = revision_result_schema(revision.path, revision.target, original).model_validate(result.result)
            staged = workspace.stage(revision.path, proposal.files[0].content)
        except (ValidationError, WorkspaceError) as exc:
            error = f"invalid revision: {exc}"
    if error is not None:
        activity_log.record(event="decision", agent="tester", action=TEST_REVISION_FAILED, artifact="tests",
                            run_id=result.run_id, refs=[revision.path], error=error)
        return RevisionOutcome(status="failed", error=error, **base)
    activity_log.record(event="decision", agent="tester", action=TEST_REVISION_STAGED, artifact="tests",
                        version=revision.version, run_id=result.run_id, refs=[staged, revision.nodeid],
                        observation=file_sha256(workspace.staging_dir / staged))
    return RevisionOutcome(status="staged", **base)


@_locked
def submit_test_revision(workspace: Workspace, activity_log: ActivityLog | None = None) -> int:
    """Tests DRAFT -> IN_REVIEW with the revised test. No model call; approving stays a separate step."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    revision = open_test_revision(workspace)
    if revision is None or revision.state != "in_review":
        raise TestRunError("there is no revised test to submit")
    manifest = workspace.load_manifest()
    blocking = manifest.blocking_inputs("tests")
    if blocking:
        raise TestRunError(f"cannot submit the tests: input(s) not approved: {', '.join(blocking)}")
    record = manifest.submit_for_review("tests")
    workspace.save_manifest(manifest)
    staged = sorted(p for p in workspace.staged_files() if p.startswith("tests/"))
    activity_log.record(event="decision", agent="developer", action=TEST_REVISION_SUBMITTED, artifact="tests",
                        version=record.version, refs=[revision.path, revision.nodeid],
                        observation=json.dumps(staged))
    return record.version


@_locked
def cancel_test_revision(workspace: Workspace, activity_log: ActivityLog | None = None) -> ArtifactState:
    """Withdraw the active revision and restore the test and the tests state from before it. No model call."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    revision = active_test_revision(workspace)
    if revision is None:
        raise TestRunError("there is no test revision to cancel")
    original = _read(workspace, workspace.root, revision.original)
    if original is None:
        raise TestRunError(f"the version before the revision ({revision.original}) is missing; nothing was changed")
    manifest = workspace.load_manifest()
    record = manifest.artifacts["tests"]
    origin_state, origin_version = revision.origin_state, revision.origin_version
    if origin_state is None:                                  # recorded before origins were kept
        approved = record.approved_version
        origin_state, origin_version = ((ArtifactState.APPROVED, approved)
                                        if approved is not None and record.version == approved + 1
                                        else (ArtifactState.DRAFT, record.version))
    if manifest.state_of("tests") == ArtifactState.IN_REVIEW:
        manifest.reject("tests")                              # the submitted revision leaves the review card

    kept = None
    current = revision.current_source
    if current is not None and current not in (original, revision.previous_source):
        kept = _keep_history(workspace, revision.path, current)   # the revised version is never lost
    if revision.original_staged:
        workspace.stage(revision.path, original)                  # the proposal file exactly as it was
    else:
        workspace.discard_staged([revision.path])                 # the approved file in the workspace applies
    restored = manifest.withdraw_draft("tests", origin_state, origin_version, revision.origin_inputs)
    workspace.save_manifest(manifest)
    activity_log.record(event="decision", agent="developer", action=TEST_REVISION_CANCELLED, artifact="tests",
                        version=revision.version, refs=[revision.path, revision.nodeid] + ([kept] if kept else []),
                        status=restored.state.value,
                        observation=f"restored {revision.path} and tests v{restored.version} ({restored.state.value})")
    return restored.state
