"""P5 results say what they count, and a P7 reproducing test's failures are explained (found in a real run).

1. run-009 showed "38 passed, 3 failed" next to a requirement list with a single FAILED row (REQ-015): the list
   counts requirements, the summary counts tests, and nothing said so; the developer read it as a contradiction.
2. A P7 bug request starts with a test that must FAIL on the current code. Only P7 said so; P5 showed red failures
   and the developer rejected the reproducing tests, which sent the request back to the Tester."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.orchestrator import maintenance as m
from finagent.orchestrator.test_run import RequirementResult, TestCaseResult, TestRun
from finagent.ui.testing_views import reproduction_note, results_html
from tests.test_change_requests import final
from tests.test_p7_maintenance import REPRO_TEST, analysed, setup  # noqa: F401 (fixture)

APP = Path(__file__).resolve().parents[1] / "app.py"
BUG_PLAN = {"origin": "bug", "summary": "Totals are wrong", "affected": ["REQ-002", "src/expense_service.py"],
            "tasks": [{"agent": "tester", "instruction": "Reproduce the wrong total", "refs": ["REQ-002"]},
                      {"agent": "developer", "instruction": "Fix total()", "refs": ["src/expense_service.py"]}]}


def run_like_run_009():
    cases = [TestCaseResult(nodeid=f"tests/test_a.py::test_{i}", outcome="passed", requirements=["REQ-001"])
             for i in range(2)]
    cases += [TestCaseResult(nodeid=f"tests/test_cli.py::test_{i}", outcome="failed", requirements=["REQ-015"])
              for i in range(3)]
    return TestRun(id="run-009", started_at="2026-12-06T14:34:26+00:00", source="proposal", tests_version=3,
                   code_version=4, files=["tests/test_a.py", "tests/test_cli.py"], status="failed", cases=cases,
                   requirements=[RequirementResult(id="REQ-001", status="passed", passed=2),
                                 RequirementResult(id="REQ-015", status="failed", passed=1, failed=3),
                                 RequirementResult(id="REQ-016", status="untested")])


def test_the_results_say_the_list_counts_requirements_and_the_summary_counts_tests():
    text = results_html(run_like_run_009())
    assert "2 passed, 3 failed" in text                                               # tests, as before
    assert "By requirement: 1 passed, 1 failed, 1 without a test" in text
    assert "a requirement fails when any of its tests fails" in text


def proposed_reproducing_test(orchestrator, workspace, client):
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, "Fix the totals bug", BUG_PLAN).id)
    client.add(final({"files": [{"path": "tests/test_total_bug.py", "content": REPRO_TEST}], "covers": ["REQ-002"]}))
    m.continue_request(workspace, orchestrator, record.id)                          # the Tester proposes it
    return record


def test_a_proposed_reproducing_test_explains_its_expected_failures(setup):
    orchestrator, workspace, client = setup
    record = proposed_reproducing_test(orchestrator, workspace, client)
    note = reproduction_note(workspace)
    assert note is not None and record.id in note
    assert "expected" in note and "Approve" in note

    from finagent.orchestrator.test_run import run_tests, runner_python
    if not runner_python().is_file():
        return                                               # approving the tests needs a run of exactly these files
    run_tests(workspace)
    assert reproduction_note(workspace) is not None                                 # still explained after the run
    orchestrator.approve("tests")                                                    # approved: the fix is next
    assert reproduction_note(workspace) is None


def test_no_note_for_a_request_that_does_not_start_with_a_reproducing_test(setup):
    orchestrator, workspace, client = setup
    m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)       # a feature request
    assert reproduction_note(workspace) is None


def test_p5_shows_the_note_above_the_results(setup, tmp_path, monkeypatch):
    orchestrator, workspace, client = setup
    proposed_reproducing_test(orchestrator, workspace, client)
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(workspace.root.parent))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.run()
    app.radio(key="phase").set_value("P5").run()
    assert not app.exception
    assert any("reproduce the bug" in block.value for block in app.markdown)
