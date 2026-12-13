"""P5 -> P1: a failure the Tester diagnosed as a requirements defect is corrected in P1 for one requirement, the
downstream artifacts become STALE, and each is kept or updated in order; environment problems never go to P1.

Real workspace, manifest, orchestrator, change log and runner environment; scripted model, no network."""
import json

import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.agent_tools import read_trace
from finagent.orchestrator.changes import ChangeLog
from finagent.orchestrator.orchestrator import OrchestratorError
from finagent.orchestrator.requirement_fixes import (
    RequirementCorrectionError,
    active_requirement_correction,
    cancel_requirement_correction,
    downstream_steps,
    keep_unchanged,
    pending_downstream,
    regenerate_requirement,
    request_requirement_changes_again,
    request_requirement_correction,
    submit_requirement_correction,
    sync_requirement_changes,
)
from finagent.orchestrator.test_fixes import fix_records
from finagent.orchestrator.test_run import diagnose_failure, resubmit_stale_tests, run_tests, runner_python
from tests.test_p5_test_run import TEST_PATH, ScriptedClient, make_workspace, orchestrator, propose_tests, runner

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

FAILING_ID = f"{TEST_PATH}::test_a_negative_amount_is_refused"
NOTE = "A refusal must raise ValueError."


def diagnosis(route, text="REQ-002 does not say how a refusal is signalled."):
    return {"action": "final", "summary": "diagnosis",
            "result": {"route": route, "diagnosis": text, "refs": ["REQ-002"]}}


def requirements_reply(statement="The system shall refuse a negative amount by raising ValueError.",
                       other_title=None):
    document = {"project": "P", "requirements": [
        {"id": "REQ-001", "title": other_title or "Record an expense",
         "statement": "The system shall record an expense in CHF.",
         "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]},
        {"id": "REQ-002", "title": "Refuse negative amounts", "statement": statement,
         "acceptance": [{"given": "no expenses", "when": "-1 CHF is added", "then": "ValueError is raised"}]},
        {"id": "REQ-003", "title": "Monthly total", "statement": "The system shall total a month's expenses.",
         "acceptance": [{"given": "two expenses", "when": "the total is asked", "then": "it is their sum"}]}]}
    return {"action": "final", "summary": "corrected requirement", "result": document}


def state(workspace, artifact="requirements"):
    return workspace.load_manifest().artifacts[artifact]


def change(workspace, change_id):
    return ChangeLog(workspace.changes_path).get(change_id)


@pytest.fixture
def diagnosed(tmp_path):
    """Approved requirements, design, code and tests; run-002 has REQ-002 failing, diagnosed as a requirement defect."""
    workspace = propose_tests(make_workspace(tmp_path))
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    run = run_tests(workspace)
    diagnose_failure(workspace, runner(workspace, ScriptedClient([diagnosis("requirements_analyst")])),
                     run.id, FAILING_ID)
    return workspace


def corrected_and_approved(workspace):
    request_requirement_correction(workspace, "run-002", FAILING_ID, "REQ-002", NOTE)
    regenerate_requirement(workspace, runner(workspace, ScriptedClient([requirements_reply()])))
    submit_requirement_correction(workspace)
    return orchestrator(workspace).approve("requirements")


# ---------- routing: only requirement defects go to P1 ----------

@pytest.mark.parametrize("route, message", [
    ("environment", "an environment or setup problem: fix the runner environment"),
    ("developer", "a code defect: send it to the Developer"),
    ("rewrite_test", "a wrong test: send the test to the Tester"),
])
def test_other_diagnoses_are_never_routed_to_p1(tmp_path, route, message):
    workspace = propose_tests(make_workspace(tmp_path))
    run = run_tests(workspace)
    with pytest.raises(RequirementCorrectionError, match="diagnose the failure with the Tester first"):
        request_requirement_correction(workspace, run.id, FAILING_ID, "REQ-002")
    diagnose_failure(workspace, runner(workspace, ScriptedClient([diagnosis(route)])), run.id, FAILING_ID)
    with pytest.raises(RequirementCorrectionError, match=message):
        request_requirement_correction(workspace, run.id, FAILING_ID, "REQ-002")
    assert state(workspace).state == ArtifactState.APPROVED and ChangeLog(workspace.changes_path).all() == []


def test_a_requirement_defect_opens_a_targeted_correction_and_a_change_request(diagnosed):
    approved_text = diagnosed.requirements_path.read_text()
    correction = request_requirement_correction(diagnosed, "run-002", FAILING_ID, "REQ-002", NOTE)
    assert (correction.requirement_id, correction.version, correction.origin_version) == ("REQ-002", 2, 1)
    assert correction.state == "needs_regeneration" and state(diagnosed).state == ArtifactState.DRAFT
    for text in (NOTE, "Requirement to correct: REQ-002 Refuse negative amounts", f"Failing test {FAILING_ID} in "
                 "run-002", "Tester diagnosis (requirements defect): REQ-002 does not say how a refusal is signalled"):
        assert text in correction.feedback
    assert (diagnosed.root / "requirement_history/requirements.json.r1").read_text() == approved_text
    assert diagnosed.requirements_path.read_text() == approved_text           # nothing applied before approval

    record = change(diagnosed, correction.change_id)
    assert record.status == "approved" and record.plan.origin == "requirement"
    assert [t.agent for t in record.plan.tasks] == ["requirements_analyst", "designer", "developer", "tester"]
    assert {"REQ-002", "CLS-ExpenseService", "src/expense_service.py", TEST_PATH} <= set(record.plan.affected)
    assert "REQ-001" not in record.plan.affected

    with pytest.raises(OrchestratorError, match="cannot run the whole Requirements Analyst: the correction of REQ-002"):
        orchestrator(diagnosed).run_phase("requirements")
    with pytest.raises(RequirementCorrectionError, match="already open"):
        request_requirement_correction(diagnosed, "run-002", FAILING_ID, "REQ-002")
    assert [(r.artifact, r.path, r.status) for r in fix_records(diagnosed)] == [
        ("requirements", "REQ-002", "in_progress")]
    with pytest.raises(Exception, match="the Tester reads the approved requirements only"):
        read_trace(diagnosed, "REQ-002")                                      # the Tester never reads a P1 draft


# ---------- the correction itself ----------

def test_only_the_requirement_changes_with_rounds_history_review_and_approval(diagnosed):
    request_requirement_correction(diagnosed, "run-002", FAILING_ID, "REQ-002", NOTE)
    client = ScriptedClient([requirements_reply(other_title="Record any expense"), requirements_reply()])
    outcome = regenerate_requirement(diagnosed, runner(diagnosed, client))
    assert outcome.status == "staged"
    repair = "\n".join(m["content"] for m in client.calls[1]["messages"])
    assert "only REQ-002 may change; also changed: REQ-001" in repair
    request = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert "## Requirement to correct\nREQ-002" in request
    assert "self.expenses.append" not in request                             # never implementation code
    correction = active_requirement_correction(diagnosed)
    assert correction.state == "in_review" and "raising ValueError" in correction.current_requirement
    assert "raising ValueError" not in correction.previous_requirement

    # Another round: the staged correction is kept in history, the Analyst revises it again
    request_requirement_changes_again(diagnosed, "Say which error type.")
    assert active_requirement_correction(diagnosed).round == 2
    assert "raising ValueError" in (diagnosed.root / "requirement_history/requirements.json.r2").read_text()
    regenerate_requirement(diagnosed, runner(diagnosed, ScriptedClient([requirements_reply(
        "The system shall refuse a negative amount by raising ValueError, leaving the expenses unchanged.")])))
    assert submit_requirement_correction(diagnosed) == 2 and state(diagnosed).state == ArtifactState.IN_REVIEW

    outcome = orchestrator(diagnosed).approve("requirements")
    assert outcome.made_stale == ["design", "code", "tests"]
    document = json.loads(diagnosed.requirements_path.read_text())
    assert document["version"] == 2 and "leaving the expenses unchanged" in document["requirements"][1]["statement"]
    assert [r["title"] for r in document["requirements"]] == ["Record an expense", "Refuse negative amounts",
                                                             "Monthly total"]
    assert active_requirement_correction(diagnosed) is None and diagnosed.staged_files() == []


def test_a_p1_rejection_starts_another_round_and_cancel_restores_the_approved_requirements(diagnosed):
    approved_text = diagnosed.requirements_path.read_text()
    correction = request_requirement_correction(diagnosed, "run-002", FAILING_ID, "REQ-002")
    regenerate_requirement(diagnosed, runner(diagnosed, ScriptedClient([requirements_reply()])))
    submit_requirement_correction(diagnosed)
    orchestrator(diagnosed).reject("requirements", "Also mention the currency.")
    again = active_requirement_correction(diagnosed)
    assert again.state == "needs_regeneration" and again.feedback.startswith(
        "Review comment from P1: Also mention the currency.")

    assert cancel_requirement_correction(diagnosed) == 1
    record = state(diagnosed)
    assert (record.state, record.version, record.approved_version) == (ArtifactState.APPROVED, 1, 1)
    assert diagnosed.requirements_path.read_text() == approved_text and diagnosed.staged_files() == []
    assert state(diagnosed, "design").state == ArtifactState.APPROVED          # nothing downstream became stale
    assert change(diagnosed, correction.change_id).status == "rejected"
    assert fix_records(diagnosed)[-1].status == "cancelled" and active_requirement_correction(diagnosed) is None


# ---------- downstream: in order, keep what is still right ----------

def test_downstream_is_kept_or_updated_in_order_then_the_change_is_done(diagnosed):
    approval = corrected_and_approved(diagnosed)
    assert approval.made_stale == ["design", "code", "tests"]
    record = pending_downstream(diagnosed)
    steps = {s.artifact: s for s in downstream_steps(diagnosed, record)}
    assert [steps[a].step for a in ("design", "code", "tests")] == ["choose", "waiting", "waiting"]
    assert steps["design"].affected == ["CLS-ExpenseService"] and steps["code"].affected == ["src/expense_service.py"]
    assert steps["tests"].affected == [FAILING_ID]
    assert fix_records(diagnosed)[-1].status == "awaiting_downstream"

    orch = orchestrator(diagnosed)
    with pytest.raises(RequirementCorrectionError, match="the code cannot be kept now: it waits for the artifacts"):
        keep_unchanged(diagnosed, orch, "code", True)
    kept = keep_unchanged(diagnosed, orch, "design", True)
    assert (kept.version, kept.made_stale) == (1, [])                         # the same design, approved again
    design = state(diagnosed, "design")
    assert (design.state, design.version, design.based_on) == (ArtifactState.APPROVED, 1, {"requirements": 2})
    keep_unchanged(diagnosed, orch, "code", True)
    assert state(diagnosed, "code").state == ArtifactState.APPROVED
    with pytest.raises(RequirementCorrectionError, match="tests are re-submitted after a current run"):
        keep_unchanged(diagnosed, orch, "tests", True)
    assert downstream_steps(diagnosed, record)[-1].step == "rerun"

    # Tests: the existing P5 path (a current run, re-submit, approve) finishes the change
    run = run_tests(diagnosed)
    resubmit_stale_tests(diagnosed)
    orch.approve("tests")
    sync_requirement_changes(diagnosed)
    assert change(diagnosed, record.change_id).status == "done" and pending_downstream(diagnosed) is None
    fix = fix_records(diagnosed)[-1]
    assert (fix.artifact, fix.status, fix.verified_by) == ("requirements", "still_failing", run.id)
    assert read_trace(diagnosed, "REQ-002")["fixes"] == [{"test": FAILING_ID, "sent_to": "P1 requirements",
                                                           "path": "REQ-002", "run": "run-002",
                                                           "status": "still_failing"}]
    kinds = [e.action for e in orch.activity_log.read() if e.action == "kept_unchanged"]
    assert kinds == ["kept_unchanged", "kept_unchanged"]


def test_unaffected_files_and_hashes_survive_the_whole_correction(diagnosed):
    before = {p: r.sha256 for p, r in diagnosed.load_manifest().files.items() if not p.startswith("requirements")}
    corrected_and_approved(diagnosed)
    orch = orchestrator(diagnosed)
    keep_unchanged(diagnosed, orch, "design", True)
    keep_unchanged(diagnosed, orch, "code", True)
    after = {p: r.sha256 for p, r in diagnosed.load_manifest().files.items() if not p.startswith("requirements")}
    assert after == before
