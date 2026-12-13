"""Traceability: a requirement's P5 failure history (the Tester's diagnoses and the fixes sent back), not only its
latest result (professor C5: navigate from a requirement to the diagram to the code and back; P5: help the
developer understand why tests fail and re-run them after the fix).

Everything comes from what P5 already stores: the diagnoses inside test_runs/<id>.json and the fix requests that
fix_records() reads from the activity log. A test belongs to a requirement through the requirement IDs recorded for
it in that run (its @pytest.mark.req markers). Nothing is computed twice and nothing is written."""
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.test_fixes import FixRecord
from finagent.orchestrator.test_run import RUNS_DIR, TestCaseResult, TestRun
from finagent.ui import trace_views
from finagent.ui.trace_views import links_html, requirement_history, requirement_links

REQUIREMENTS = {"project": "P", "requirements": [
    {"id": f"REQ-00{i}", "title": f"Requirement {i}", "statement": "The system shall work.",
     "acceptance": [{"given": "a", "when": "b", "then": "c"}]} for i in (1, 2, 3)]}
FAILING = "tests/test_total.py::test_total_is_the_sum"


def run(run_id, outcome, diagnoses=None):
    return TestRun(id=run_id, started_at="2026-12-07T09:00:00+00:00", source="approved", tests_version=1,
                   code_version=1, files=["tests/test_total.py"], status="failed" if outcome == "failed" else "passed",
                   cases=[TestCaseResult(nodeid=FAILING, outcome=outcome, requirements=["REQ-001"]),
                          TestCaseResult(nodeid="tests/test_total.py::test_other", outcome="passed",
                                         requirements=["REQ-002"])],
                   diagnoses=diagnoses or {})


def workspace_with_history(tmp_path, monkeypatch, fixes=()):
    ws = Workspace.create(tmp_path / "ws", "P")
    ws.save_requirements(RequirementsDocument.model_validate(REQUIREMENTS))
    folder = ws.root / RUNS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    from finagent.agents.results import FailureDiagnosis
    diagnosis = FailureDiagnosis(route="developer", diagnosis="total() ignores the second expense.",
                                 proposed_fix="Add every expense in total().")
    for item in (run("run-001", "failed", {FAILING: diagnosis}), run("run-002", "passed")):
        (folder / f"{item.id}.json").write_text(item.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(trace_views, "fix_records", lambda workspace: list(fixes))
    return ws


FIX = FixRecord(artifact="code", run_id="run-001", nodeid=FAILING, path="src/expense_book.py", version=2,
                status="verified", verified_by="run-002", requested_at="2026-12-07T09:05:00+00:00")


def test_a_requirement_shows_its_diagnoses_and_fixes_in_order(tmp_path, monkeypatch):
    ws = workspace_with_history(tmp_path, monkeypatch, [FIX])
    history = requirement_history(ws, "REQ-001")
    assert len(history) == 2
    assert "run-001" in history[0] and "total() ignores the second expense." in history[0]
    assert "Add every expense in total()." in history[0] and "developer" in history[0]
    assert "src/expense_book.py" in history[1] and "code v2" in history[1]
    assert "verified" in history[1] and "run-002" in history[1]


def test_other_requirements_do_not_inherit_the_history(tmp_path, monkeypatch):
    ws = workspace_with_history(tmp_path, monkeypatch, [FIX])
    assert requirement_history(ws, "REQ-002") == []            # its test passed, nothing was diagnosed
    assert requirement_history(ws, "REQ-999") == []            # unknown requirement: nothing, no error


def test_a_requirement_correction_belongs_to_its_requirement(tmp_path, monkeypatch):
    correction = FixRecord(artifact="requirements", run_id="run-001", nodeid=FAILING, path="REQ-003", version=5,
                           status="in_progress", requested_at="2026-12-07T09:06:00+00:00")
    ws = workspace_with_history(tmp_path, monkeypatch, [correction])
    assert any("REQ-003" in line and "requirements v5" in line for line in requirement_history(ws, "REQ-003"))


def test_a_fix_whose_run_is_gone_is_not_attributed_by_guessing(tmp_path, monkeypatch):
    """Outdated data: the run that recorded the failure was removed, so the test's requirements are unknown."""
    lost = FIX.model_copy(update={"run_id": "run-077"})
    ws = workspace_with_history(tmp_path, monkeypatch, [lost])
    assert all("run-077" not in line for line in requirement_history(ws, "REQ-001"))   # never guessed


def test_the_view_shows_the_history_or_says_there_is_none(tmp_path, monkeypatch):
    ws = workspace_with_history(tmp_path, monkeypatch, [FIX])
    document = ws.load_requirements()
    with_history = links_html(requirement_links(ws, document.requirements[0]))
    assert "P5 failures and fixes" in with_history and "total() ignores the second expense." in with_history
    without = links_html(requirement_links(ws, document.requirements[2]))
    assert "no failure diagnosed or fixed" in without
