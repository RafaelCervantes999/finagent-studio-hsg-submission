"""Requirement traceability view (criterion C5): from a requirement to its use case, diagram, design classes, code,
tests with their latest result and the deployment, through the real app's Traceability tab."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.orchestrator.test_run import run_tests, runner_python
from finagent.ui.trace_views import requirement_links, trace_matrix
from tests.test_p5_test_run import HEADER, PASSING, TEST_PATH, make_workspace, orchestrator, propose_tests

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    workspace = propose_tests(make_workspace(tmp_path), {TEST_PATH: HEADER + PASSING})
    run_tests(workspace)                 # Approve needs a run of exactly the tests in review
    orchestrator(workspace).approve("tests")
    run_tests(workspace)
    return workspace


def test_a_requirement_is_followed_to_its_classes_code_and_tests(workspace):
    document = workspace.load_requirements()
    links = requirement_links(workspace, document.requirements[0])                   # REQ-001
    assert [name for _, name in links.classes] == ["Category", "Expense", "ExpenseService"]
    assert links.modules == ["src/category.py", "src/expense.py", "src/expense_service.py"]
    assert links.tests == [(f"{TEST_PATH}::test_an_added_expense_is_listed", "passed")]
    assert links.status == "passed"
    untested = requirement_links(workspace, document.requirements[2])               # REQ-003: nothing traces it
    assert untested.classes == [] and untested.modules == [] and untested.status == "untested"


def test_the_matrix_has_one_row_per_requirement(workspace):
    rows = trace_matrix(workspace)
    assert [r["Requirement"] for r in rows] == ["REQ-001", "REQ-002", "REQ-003"]
    assert (rows[0]["Modules"], rows[0]["Tests"], rows[0]["Last result"]) == (3, 1, "passed")
    assert (rows[2]["Modules"], rows[2]["Last result"]) == (0, "untested")


def test_the_traceability_tab_shows_the_chain_and_the_code(workspace):
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=90).run()
    assert not app.exception
    selector = app.selectbox(key=f"trace_req_{workspace.root.name}")
    assert selector.value == "REQ-001"
    text = " ".join(m.value for m in app.markdown)
    assert "test_an_added_expense_is_listed" in text and "src/expense_service.py" in text
    assert any(e.label == "Code src/expense_service.py" for e in app.expander)
    selector.set_value("REQ-003").run()
    assert not app.exception and "no module yet" in " ".join(m.value for m in app.markdown)
