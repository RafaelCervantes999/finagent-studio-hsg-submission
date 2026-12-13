"""Test revision safeguards: Run phase never replaces an active revision; Cancel revision restores everything.

Real workspace, manifest, orchestrator and runner environment; scripted model, no network."""
import pytest

from finagent.artifacts.manifest import ArtifactState, InvalidTransition, Manifest
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.orchestrator import OrchestratorError
from finagent.orchestrator.test_fixes import fix_records, request_fix
from finagent.orchestrator.test_revision import (
    active_test_revision,
    cancel_test_revision,
    open_test_revision,
    regenerate_test,
    request_test_revision,
    run_phase_block,
    submit_test_revision,
)
from finagent.orchestrator.test_run import (
    TestRunError,
    latest_run,
    load_run,
    planned_tests,
    run_freshness,
    run_tests,
    runner_python,
)
from finagent.ui import session
from tests.test_p5_fix_loop import SERVICE_PATH, SERVICE_V2, fix_and_approve
from tests.test_p5_test_revision import (
    CATEGORIES,
    CATEGORY_TESTS,
    EXPENSES,
    EXPENSES_V1,
    EXPENSES_V2,
    WRONG_ID,
    revision_reply,
)
from tests.test_p5_test_run import ScriptedClient, make_workspace, orchestrator, propose_tests, runner

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

WHOLE_PROPOSAL = {"action": "final", "summary": "tests", "result": {
    "files": [{"path": EXPENSES, "content": EXPENSES_V2}], "covers": ["REQ-001"]}}


def record(workspace):
    return workspace.load_manifest().artifacts["tests"]


def snapshot(workspace):
    """Workspace tests, staged files and the manifest's file records."""
    manifest = workspace.load_manifest()
    return ({p: (workspace.root / p).read_bytes() for p in (EXPENSES, CATEGORIES) if (workspace.root / p).exists()},
            {p: (workspace.staging_dir / p).read_bytes() for p in workspace.staged_files()},
            {p: r for p, r in manifest.files.items() if p.startswith("tests/")})


def revise(workspace, stage="needs_regeneration"):
    """Bring a revision of the wrong test to `stage`: needs_regeneration, in_review or submitted."""
    request_test_revision(workspace, latest_run(workspace).id, WRONG_ID, "Two were added.")
    if stage in ("in_review", "submitted"):
        regenerate_test(workspace, runner(workspace, ScriptedClient([revision_reply(EXPENSES_V2)])))
    if stage == "submitted":
        submit_test_revision(workspace)
    return workspace


@pytest.fixture
def approved(tmp_path):
    workspace = propose_tests(make_workspace(tmp_path), {EXPENSES: EXPENSES_V1, CATEGORIES: CATEGORY_TESTS})
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    assert run_tests(workspace).status == "failed"
    return workspace


# ---------- Run phase never replaces an active revision ----------

@pytest.mark.parametrize("stage", ["needs_regeneration", "in_review", "submitted"])
def test_run_phase_is_refused_while_a_revision_is_active(approved, stage):
    revise(approved, stage)
    before, state = snapshot(approved), record(approved)
    idle = ScriptedClient([WHOLE_PROPOSAL])
    with pytest.raises(OrchestratorError, match="cannot run the whole Tester: the test revision of "
                                                "test_two_expenses_are_listed"):
        orchestrator(approved, idle).run_phase("tests")
    assert idle.calls == [] and snapshot(approved) == before and record(approved) == state
    assert active_test_revision(approved).state == stage


def test_every_path_to_run_phase_is_guarded(approved, monkeypatch):
    revise(approved)
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    client = ScriptedClient([WHOLE_PROPOSAL])
    session.set_client_factory(lambda: client)
    try:
        result = session.run_phase_action(approved, "tests", "Write the tests again.")
        assert result.level == "error" and "cannot run the whole Tester" in result.text
        result = session.answer_action(approved, "tests", "Some answers.")
        assert result.level == "error" and "cannot run the whole Tester" in result.text
    finally:
        session.set_client_factory(None)
    assert client.calls == [] and open_test_revision(approved) is not None


def test_run_phase_works_again_once_the_revision_is_approved_or_cancelled(approved, tmp_path):
    revise(approved, "submitted")
    run_tests(approved)                 # Approve needs a run of exactly the tests in review
    orchestrator(approved).approve("tests")
    assert run_phase_block(approved) is None
    assert orchestrator(approved, ScriptedClient([WHOLE_PROPOSAL])).run_phase("tests").status == "in_review"

    other = propose_tests(make_workspace(tmp_path, "other"), {EXPENSES: EXPENSES_V1})
    run_tests(other)                 # Approve needs a run of exactly the tests in review
    orchestrator(other).approve("tests")
    run_tests(other)
    revise(other)
    cancel_test_revision(other)
    assert orchestrator(other, ScriptedClient([WHOLE_PROPOSAL])).run_phase("tests").status == "in_review"


# ---------- Cancel revision ----------

@pytest.mark.parametrize("stage", ["needs_regeneration", "in_review", "submitted"])
def test_cancel_restores_the_approved_test_state_and_results(approved, stage):
    before, state = snapshot(approved), record(approved)
    revise(approved, stage)
    during = run_tests(approved)                                              # a run of the revision
    assert cancel_test_revision(approved) == ArtifactState.APPROVED
    assert record(approved) == state                                          # APPROVED v1, nothing new approved
    assert snapshot(approved) == before and approved.staged_files() == []
    assert active_test_revision(approved) is None and run_phase_block(approved) is None
    plan = planned_tests(approved)
    assert (plan.source, plan.tests_version, plan.staged) == ("approved", 1, [])
    assert run_freshness(approved, load_run(approved, "run-002")) is None     # the earlier results apply again
    assert run_freshness(approved, during) is not None                        # the revision's run is outdated
    assert (approved.root / "test_history/tests/test_expenses.py.r1").read_text() == EXPENSES_V1
    if stage != "needs_regeneration":                                         # the revised version is kept
        assert (approved.root / "test_history/tests/test_expenses.py.r2").read_text() == EXPENSES_V2
    assert [(r.artifact, r.status) for r in fix_records(approved)] == [("tests", "cancelled")]
    event = [e for e in ActivityLog(approved.events_path).read() if e.action == "test_revision_cancelled"][-1]
    assert event.status == "APPROVED" and event.refs[:2] == [EXPENSES, WRONG_ID]


def test_after_cancelling_a_new_revision_starts_cleanly_and_both_stay_traceable(approved):
    revise(approved, "in_review")
    cancel_test_revision(approved)
    revise(approved, "submitted")
    assert record(approved).version == 2
    run_tests(approved)                 # Approve needs a run of exactly the tests in review
    orchestrator(approved).approve("tests")
    run_tests(approved)
    assert [r.status for r in fix_records(approved)] == ["cancelled", "verified"]
    history = sorted(p.name for p in (approved.root / "test_history/tests").iterdir())
    assert history == ["test_expenses.py.r1", "test_expenses.py.r2", "test_expenses.py.r3"]


def test_cancel_restores_a_proposal_in_review_exactly(tmp_path):
    workspace = propose_tests(make_workspace(tmp_path), {EXPENSES: EXPENSES_V1, CATEGORIES: CATEGORY_TESTS})
    first = run_tests(workspace)
    before, state = snapshot(workspace), record(workspace)
    revise(workspace, "in_review")
    assert (workspace.staging_dir / EXPENSES).read_text() == EXPENSES_V2
    assert cancel_test_revision(workspace) == ArtifactState.IN_REVIEW
    assert record(workspace) == state and snapshot(workspace) == before      # the proposal file is back
    assert run_freshness(workspace, first) is None


def test_cancel_restores_stale_tests_as_stale(approved):
    request_fix(approved, "run-002", WRONG_ID, SERVICE_PATH, "Count properly.")
    fix_and_approve(approved, SERVICE_V2)                                     # code v2: the tests are STALE
    assert record(approved).state == ArtifactState.STALE
    run = run_tests(approved)
    assert run.status == "failed"
    stale = record(approved)
    revise(approved, "in_review")
    assert cancel_test_revision(approved) == ArtifactState.STALE
    assert record(approved) == stale and approved.staged_files() == []
    assert run_freshness(approved, run) is None


def test_there_is_nothing_to_cancel_without_a_revision(approved):
    with pytest.raises(TestRunError, match="no test revision to cancel"):
        cancel_test_revision(approved)


def test_a_failed_cancel_changes_nothing(approved):
    revise(approved, "in_review")
    (approved.root / "test_history/tests/test_expenses.py.r1").unlink()      # the earlier version is gone
    before, state = snapshot(approved), record(approved)
    with pytest.raises(TestRunError, match="missing; nothing was changed"):
        cancel_test_revision(approved)
    assert snapshot(approved) == before and record(approved) == state


# ---------- the manifest transition ----------

def manifest_with_tests(state_steps):
    manifest = Manifest()
    for name in ("requirements", "design", "code"):
        manifest.start_draft(name)
        manifest.submit_for_review(name)
        manifest.approve(name)
    for step in state_steps:
        getattr(manifest, step)("tests")
    return manifest


def test_withdraw_draft_restores_only_what_was_approved_before():
    manifest = manifest_with_tests(["start_draft", "submit_for_review", "approve", "start_draft"])
    assert manifest.withdraw_draft("tests", ArtifactState.APPROVED, 1).state == ArtifactState.APPROVED
    assert manifest.artifacts["tests"].version == 1
    with pytest.raises(InvalidTransition, match="only a DRAFT"):
        manifest.withdraw_draft("tests", ArtifactState.APPROVED, 1)
    manifest.start_draft("tests")
    with pytest.raises(InvalidTransition, match="not the last approved version"):
        manifest.withdraw_draft("tests", ArtifactState.APPROVED, 2)


def test_withdraw_draft_falls_back_to_stale_when_the_inputs_changed():
    manifest = manifest_with_tests(["start_draft", "submit_for_review", "approve", "start_draft"])
    manifest.artifacts["code"] = manifest.artifacts["code"].model_copy(update={"approved_version": 2, "version": 2})
    assert manifest.withdraw_draft("tests", ArtifactState.APPROVED, 1).state == ArtifactState.STALE
