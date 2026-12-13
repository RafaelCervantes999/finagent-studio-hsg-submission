"""P1 in the real app: the developer edits a requirement and saves it as a proposal for review (no model call)."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.ui.session import approve_action, run_phase_action
from tests.test_ui_session import client, final, requirements_result  # noqa: F401 (fixture)

APP = Path(__file__).resolve().parents[1] / "app.py"


def open_p1(tmp_path, monkeypatch, client):  # noqa: F811
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    workspace = Workspace.create(tmp_path / "workspaces" / "pet", "Personal Expense Tracker")
    client.add(final(requirements_result()))
    run_phase_action(workspace, "requirements", "Expense tracker")
    approve_action(workspace, "requirements")
    app = AppTest.from_file(str(APP), default_timeout=90).run()
    app.radio(key="phase").set_value("P1").run()
    assert not app.exception
    return workspace, app


def test_a_requirement_is_edited_on_the_page_and_staged_for_review(tmp_path, monkeypatch, client):  # noqa: F811
    workspace, app = open_p1(tmp_path, monkeypatch, client)
    calls = len(client.calls)
    app.selectbox(key="req_edit_target").set_value("REQ-001").run()
    statement = app.text_area(key="comment_req_edit_statement_REQ-001")
    assert statement.value == "The system shall record an expense in CHF."              # prefilled
    assert app.text_area(key="comment_req_edit_acceptance_REQ-001").value == (
        "no expenses | 15.49 CHF is added | one expense is listed")
    statement.set_value("The system shall record an expense in CHF with two decimals.").run()
    app.button(key="req_edit_save").click().run()
    assert not app.exception
    assert workspace.load_manifest().state_of("requirements") == ArtifactState.IN_REVIEW
    assert len(client.calls) == calls                                                   # no model call
    assert any("REQ-001" in str(m.value) and "review" in str(m.value) for m in app.success)


def test_a_new_requirement_can_be_added_and_a_bad_one_is_explained(tmp_path, monkeypatch, client):  # noqa: F811
    workspace, app = open_p1(tmp_path, monkeypatch, client)
    app.selectbox(key="req_edit_target").set_value("new").run()
    assert app.button(key="req_edit_remove").disabled
    app.text_input(key="comment_req_edit_title_new").set_value("Monthly total").run()
    app.text_area(key="comment_req_edit_statement_new").set_value("The system shall show the monthly total.").run()
    app.text_area(key="comment_req_edit_acceptance_new").set_value("two expenses | the month is shown").run()
    app.button(key="req_edit_save").click().run()
    assert not app.exception
    assert any("given | when | then" in str(m.value) for m in app.warning)               # explained, not saved
    assert workspace.load_manifest().state_of("requirements") == ArtifactState.APPROVED
