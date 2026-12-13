"""Tests for the interface helpers. Real workspace files; no network calls."""
from datetime import datetime, timezone

import pytest

from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.llm.events import EventLog
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.changes import ChangeLog, ChangeRecord
from finagent.ui.state import (
    REJECTED_PREFIX,
    activity_rows,
    artifact_files,
    badge,
    create_workspace,
    last_reject_comment,
    list_workspaces,
    next_action,
    open_change_step,
    phase_overview,
    staged_files_for,
    usage_today,
    workspaces_root,
    all_workspaces,
    VISIBLE_WORKSPACES_FILE,
)


def approve(manifest, *names):
    for name in names:
        manifest.start_draft(name)
        manifest.submit_for_review(name)
        manifest.approve(name)


@pytest.fixture
def workspace(tmp_path):
    return Workspace.create(tmp_path / "s1_expense_tracker", "Personal Expense Tracker")


def test_workspaces_root_can_be_configured(monkeypatch, tmp_path):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "ws"))
    assert workspaces_root() == tmp_path / "ws"
    monkeypatch.delenv("FINAGENT_WORKSPACES_DIR")
    assert workspaces_root().name == "workspaces"


def test_create_and_list_workspaces(tmp_path):
    root = tmp_path / "workspaces"
    create_workspace(root, "s2_ar_manager", "Global AR Manager")
    create_workspace(root, "s1_expense_tracker", "Personal Expense Tracker")
    (root / "notes").mkdir()  # a plain folder is not a workspace
    entries = list_workspaces(root)
    assert [(e.slug, e.project) for e in entries] == [
        ("s1_expense_tracker", "Personal Expense Tracker"), ("s2_ar_manager", "Global AR Manager")]
    assert list_workspaces(tmp_path / "missing") == []


def test_visibility_file_hides_other_workspaces_without_deleting_them(tmp_path, monkeypatch):
    monkeypatch.delenv("FINAGENT_SHOW_ALL_WORKSPACES", raising=False)
    root = tmp_path / "workspaces"
    for slug, project in (("old_trial", "Personal Expense Tracker"), ("personal_expense_tracker",
                          "Personal Expense Tracker"), ("global_ar_manager", "Global Accounts Receivable Manager"),
                          ("scratch", "Example 2")):
        create_workspace(root, slug, project)
    (root / VISIBLE_WORKSPACES_FILE).write_text(
        '{"visible": ["personal_expense_tracker", "global_ar_manager", "gone"]}', encoding="utf-8")

    shown = list_workspaces(root)        # in the file's order; a listed slug that no longer exists is skipped
    assert [(e.slug, e.project) for e in shown] == [
        ("personal_expense_tracker", "Personal Expense Tracker"),
        ("global_ar_manager", "Global Accounts Receivable Manager")]
    assert len(all_workspaces(root)) == 4 and (root / "old_trial" / "workspace.json").exists()

    monkeypatch.setenv("FINAGENT_SHOW_ALL_WORKSPACES", "1")      # internal access to the hidden ones
    assert len(list_workspaces(root)) == 4
    monkeypatch.delenv("FINAGENT_SHOW_ALL_WORKSPACES")

    create_workspace(root, "new_app", "New App")                 # a new workspace is always offered
    assert [e.slug for e in list_workspaces(root)][-1] == "new_app"

    (root / VISIBLE_WORKSPACES_FILE).write_text("{not json", encoding="utf-8")
    assert len(list_workspaces(root)) == 5                       # a damaged file hides nothing
    (root / VISIBLE_WORKSPACES_FILE).write_text('{"visible": ["gone"]}', encoding="utf-8")
    assert len(list_workspaces(root)) == 5                       # never an empty selector
    (root / VISIBLE_WORKSPACES_FILE).unlink()
    assert len(list_workspaces(root)) == 5                       # removing the file restores the full list


def test_invalid_names_and_duplicates_are_refused(tmp_path):
    root = tmp_path / "workspaces"
    with pytest.raises(ValueError, match="folder name"):
        create_workspace(root, "Bad Name!", "X")
    with pytest.raises(ValueError, match="project name is required"):
        create_workspace(root, "s1_x", "   ")
    create_workspace(root, "s1_x", "X")
    with pytest.raises(ValueError, match="already exists"):
        create_workspace(root, "s1_x", "X")


def test_phase_overview_of_a_new_workspace(workspace):
    phases = phase_overview(workspace)
    assert [p.code for p in phases] == ["P1", "P2", "P3", "P4", "P5", "P6", "P7"]
    assert (phases[0].state, phases[0].color) == ("MISSING", "gray")
    assert (phases[6].state, phases[6].detail) == ("0 open", "0 change requests")


def test_phase_overview_follows_the_manifest_and_change_log(workspace):
    manifest = Manifest()
    approve(manifest, "requirements")
    manifest.start_draft("design")
    manifest.submit_for_review("design")
    workspace.save_manifest(manifest)
    ChangeLog(workspace.changes_path).save(ChangeRecord(request="Accept EUR", status="planned"))
    phases = {p.code: p for p in phase_overview(workspace)}
    assert (phases["P1"].state, phases["P1"].detail) == ("APPROVED", "v1")
    assert phases["P2"].state == phases["P3"].state == "IN_REVIEW"
    assert (phases["P7"].state, phases["P7"].color) == ("1 open", "blue")


def test_next_action_follows_the_workflow():
    manifest = Manifest()
    assert next_action(manifest).label == "Run the requirements phase"
    manifest.start_draft("requirements")
    assert next_action(manifest).kind == "answer"
    manifest.submit_for_review("requirements")
    assert next_action(manifest).label == "Review and approve requirements v1"
    manifest.approve("requirements")
    assert next_action(manifest).label == "Run the design phase"
    manifest.start_draft("design")
    manifest.fail("design", "timeout")
    assert next_action(manifest).kind == "retry"
    manifest.start_draft("design")
    manifest.submit_for_review("design")
    manifest.approve("design")
    approve(manifest, "requirements")  # version 2 makes the design stale
    assert next_action(manifest).label == "Update design: one of its inputs changed"

    finished = Manifest()
    approve(finished, "requirements", "design", "code", "tests", "deployment")
    assert next_action(finished).kind == "done"


def test_badges_use_streamlit_markdown_colours():
    assert badge("APPROVED") == ":green-background[APPROVED]"
    assert badge("STALE") == ":violet-background[STALE]"
    assert badge("1 open", "blue") == ":blue-background[1 open]"


def test_activity_rows_are_newest_first_and_readable(workspace):
    log = ActivityLog(workspace.events_path)
    log.record(event="agent_step", run_id="r1", agent="requirements_analyst", step=1, action="tool",
               tool="date_calc", ok=True)
    log.record(event="decision", agent="orchestrator", action="approve", artifact="requirements",
               version=1, baseline=1)
    log.record(event="handoff", agent="requirements_analyst", recipient="designer",
               why="requirements v1 approved at baseline-1")
    rows = activity_rows(workspace)
    assert [r["event"] for r in rows] == ["handoff", "decision", "agent_step"]
    assert rows[0]["detail"] == "-> designer: requirements v1 approved at baseline-1"
    assert rows[1]["detail"] == "approve requirements v1 -> baseline-1"
    assert rows[2]["detail"] == "step 1: tool date_calc (ok)"


def test_usage_today_reads_the_event_log(workspace):
    log = EventLog(workspace.events_path, now=lambda: datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc))
    log.record(mode="live", status="ok", requested_model="m", request_key="abc123def456",
               total_tokens=50, recorded_cost_usd=0.00001, billed_cost_usd=0.00001)
    usage = usage_today(workspace, day="2026-11-08")
    assert (usage.calls, usage.live_tokens) == (1, 50)
    assert usage_today(workspace, day="2026-11-09").calls == 0


def test_staged_and_artifact_files(workspace):
    workspace.stage("requirements.json", "{}")
    workspace.stage("src/expense.py", "class Expense: ...\n")
    assert staged_files_for(workspace, "requirements") == ["requirements.json"]
    assert staged_files_for(workspace, "code") == ["src/expense.py"]
    workspace.apply_staged(["src/expense.py"])
    (workspace.root / "src" / "__pycache__").mkdir()
    (workspace.root / "src" / "__pycache__" / "expense.cpython-313.pyc").write_bytes(b"x")
    assert artifact_files(workspace, "code") == ["src/expense.py"]
    assert artifact_files(workspace, "tests") == []



def test_an_older_rejection_without_a_chat_line_falls_back_to_the_logged_comment(workspace):
    log = ActivityLog(workspace.events_path)
    log.record(event="decision", agent="orchestrator", action="reject", artifact="requirements",
               version=1, observation="Use CHF only")
    assert last_reject_comment(workspace, "requirements") == "Use CHF only"


def test_a_later_rejection_without_a_comment_does_not_reuse_an_earlier_comment(workspace):
    log = ActivityLog(workspace.events_path)
    log.record(event="decision", agent="orchestrator", action="reject", artifact="requirements",
               version=1, observation="Use CHF only")
    log.record(event="chat", agent="developer", artifact="requirements", action="reject",
               message=f"{REJECTED_PREFIX}Use CHF only")
    assert last_reject_comment(workspace, "requirements") == "Use CHF only"

    log.record(event="decision", agent="orchestrator", action="submit_for_review", artifact="requirements",
               version=1)
    log.record(event="decision", agent="orchestrator", action="reject", artifact="requirements", version=1)
    assert last_reject_comment(workspace, "requirements") is None


def test_a_failed_run_or_new_questions_keep_the_reviewers_comment(workspace):
    """Trial #2: the run after a rejection hit the step limit; the retry ran without the reviewer's comment."""
    log = ActivityLog(workspace.events_path)
    log.record(event="decision", agent="orchestrator", action="reject", artifact="requirements", version=1)
    log.record(event="chat", agent="developer", artifact="requirements", action="reject",
               message=f"{REJECTED_PREFIX}Add the overdue list")
    log.record(event="decision", agent="orchestrator", action="fail", artifact="requirements",
               observation="no final answer after 8 steps")
    log.record(event="decision", agent="orchestrator", action="needs_input", artifact="requirements")
    assert last_reject_comment(workspace, "requirements") == "Add the overdue list"

    log.record(event="decision", agent="orchestrator", action="submit_for_review", artifact="requirements",
               version=1)
    assert last_reject_comment(workspace, "requirements") is None      # the new proposal answered it


def test_the_next_action_for_the_code_names_the_module_by_module_steps_of_p4():
    """Audit, December 2026 (live run): during module generation the banner asked to "answer the agent's questions
    or run the phase again", and before it to "Run the code phase"; P4 has neither."""
    manifest = Manifest()
    approve(manifest, "requirements", "design")
    assert next_action(manifest).label == "Generate the code module by module in P4"
    manifest.start_draft("code")
    action = next_action(manifest)
    assert action.label.startswith("Continue the code in P4: generate the next module") and action.kind == "run"


def test_the_next_action_for_the_deployment_follows_the_p6_gate():
    """Audit, December 2026: with every input approved but no passing run of the approved tests, the banner said
    "Prepare the deployment package in P6" while that button was disabled."""
    manifest = Manifest()
    approve(manifest, "requirements", "design", "code", "tests")
    blocked = next_action(manifest, lambda: "run the approved tests in P5 Testing first")
    assert blocked.label == "Before deploying: run the approved tests in P5 Testing first" and blocked.artifact == "tests"
    assert next_action(manifest, lambda: None).label == "Prepare the deployment package in P6"
    assert next_action(manifest).label == "Prepare the deployment package in P6"


def test_a_failed_test_run_is_named_without_asking_to_run_the_tests_again():
    """December 2026 browser run: right after Run tests found 14 failures of the approved tests the Next line said
    "Run the approved tests in P5 before deploying (... did not pass ...; fix it in P5 Testing first)": the tests
    had just run, and the fix it needed is in P4 or in the test."""
    manifest = Manifest()
    approve(manifest, "requirements", "design", "code", "tests")
    reason = ("the last test run (run-002) did not pass (33 passed, 14 failed); in P5 Testing, open each failure "
              "and fix the code in P4 or revise the test, then run the tests again")
    blocked = next_action(manifest, lambda: reason)
    assert blocked.label == f"Before deploying: {reason}" and blocked.artifact == "tests"
    assert not blocked.label.startswith("Run the approved tests")


def test_a_stale_deployment_waits_for_the_approved_tests_like_a_new_one():
    """December 2026 browser journey (P7): after tests v2 were approved the header said "Update deployment: one of
    its inputs changed" while Prepare again was disabled until the approved tests v2 passed."""
    manifest = Manifest()
    approve(manifest, "requirements", "design", "code", "tests", "deployment")
    approve(manifest, "tests")                                  # tests v2 make the deployment stale
    assert manifest.state_of("deployment").value == "STALE"
    blocked = next_action(manifest, lambda: "run the tests again in P5 Testing")
    assert (blocked.label, blocked.artifact) == (
        "Before deploying: run the tests again in P5 Testing", "tests")
    assert next_action(manifest, lambda: None).label == "Update deployment: one of its inputs changed"


def test_a_draft_names_what_it_waits_for_when_the_app_knows_it():
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    manifest.approve("requirements")
    manifest.start_draft("design")
    generic = next_action(manifest)
    assert generic.label == "Continue design: answer the agent's questions or run the phase again"
    assert next_action(manifest, draft_step=lambda artifact: None) == generic
    paused = next_action(manifest, draft_step=lambda artifact: f"the {artifact} revision is open; cancel it")
    assert (paused.label, paused.kind, paused.artifact) == ("Continue design: the design revision is open; cancel it",
                                                            "run", "design")


def test_an_open_change_request_is_the_next_step_once_every_phase_is_approved(tmp_path):
    """December 2026 browser journey: with a request waiting in impact review the header still said "All phases
    approved. Submit a change request to continue."."""
    workspace = Workspace.create(tmp_path / "ws", "Tracker")
    assert open_change_step(workspace) is None
    log = ChangeLog(workspace.changes_path)
    log.save(ChangeRecord(id="aaa111bbb222", request="old", status="closed", kind="maintenance"))
    assert open_change_step(workspace) is None
    log.save(ChangeRecord(id="58ac42213d0c", request="one decimal", status="impact_review", kind="maintenance"))
    step = open_change_step(workspace)
    assert step == "Continue change request 58ac42213d0c in P7 Maintenance (status: Impact review)"
    manifest = Manifest()
    for artifact in ("requirements", "design", "code", "tests", "deployment"):
        manifest.start_draft(artifact)
        manifest.submit_for_review(artifact)
        manifest.approve(artifact)
    assert next_action(manifest).kind == "done"
    assert next_action(manifest, open_change=lambda: None).kind == "done"
    action = next_action(manifest, open_change=lambda: step)
    assert (action.label, action.kind, action.artifact) == (step, "review", None)


def test_the_open_request_step_shows_the_status_the_manifest_gives_before_p7_syncs_it(tmp_path, monkeypatch):
    """December 2026 browser journey (P7): right after P6 approved the new release the header still said the request
    was "in ready for deployment"; the stored status is only brought up to date when P7 renders (maint.sync)."""
    from finagent.orchestrator import maintenance as maint

    workspace = Workspace.create(tmp_path / "ws", "Tracker")
    log = ChangeLog(workspace.changes_path)
    record = log.save(ChangeRecord(id="58ac42213d0c", request="one decimal", status="impact_review",
                                   kind="maintenance"))
    monkeypatch.setattr(maint, "derived_status", lambda ws, rec: "deployed")
    assert open_change_step(workspace).endswith("(status: Impact review)")     # not changing artifacts: as stored
    log.save(record.model_copy(update={"status": "ready_for_deployment"}))
    assert open_change_step(workspace) == "Continue change request 58ac42213d0c in P7 Maintenance (status: Deployed)"


def test_a_proposal_whose_approve_is_blocked_names_the_missing_step_first():
    """December 2026 browser journey: "Next: Review and approve tests v3" while Approve waited for a test run."""
    manifest = Manifest()
    approve(manifest, "requirements", "design", "code")
    manifest.start_draft("tests")
    manifest.submit_for_review("tests")
    assert next_action(manifest).label == "Review and approve tests v1"
    assert next_action(manifest, review_block=lambda artifact: None).label == "Review and approve tests v1"
    blocked = next_action(manifest, review_block=lambda artifact: "run the tests in review first (Run tests)")
    assert (blocked.label, blocked.kind, blocked.artifact) == (
        "In P5: run the tests in review first (Run tests), then approve tests v1", "run", "tests")


def test_stale_tests_name_their_step_when_the_app_knows_it():
    """December 2026 browser run: after a P4 fix the header said "Update tests: one of its inputs changed" while
    P5 showed the failing run and Re-submit tests for review."""
    manifest = Manifest()
    approve(manifest, "requirements", "design", "code", "tests")
    approve(manifest, "code")                                   # code v2 (a fix) makes the tests stale
    assert manifest.state_of("tests").value == "STALE"
    step = "the tests passed against code v2 (run-007): re-submit them for review"
    action = next_action(manifest, stale_step=lambda artifact: step if artifact == "tests" else None)
    assert (action.label, action.artifact) == (f"Update tests in P5: {step}", "tests")
    assert next_action(manifest).label == "Update tests: one of its inputs changed"
