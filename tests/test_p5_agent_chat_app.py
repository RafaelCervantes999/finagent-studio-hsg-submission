"""Test execution requests in the real app.py: the Tester's proposal and chat ask, the developer confirms."""
import pytest

from finagent.orchestrator.test_requests import pending_test_run
from finagent.orchestrator.test_run import latest_run, list_runs, runner_python
from tests.test_p5_test_run import TEST_PATH, TESTS, make_workspace, propose_tests
from tests.test_p5_test_run_app import buttons, click, markdown, open_p5, root, use_model  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

PROPOSAL = {"action": "final", "summary": "tests", "result": {
    "files": [{"path": TEST_PATH, "content": TESTS}], "covers": ["REQ-001", "REQ-002"]}}


def chat(app, text):
    app.chat_input[0].set_value(text).run()
    assert not app.exception
    return app


def test_the_testers_proposal_asks_for_a_run_and_the_developer_confirms_it(root):
    workspace = make_workspace(root)
    use_model([PROPOSAL])
    app = click(open_p5(), "run_phase")
    assert pending_test_run(workspace).requested_by == "tester" and list_runs(workspace) == []
    assert "The Tester asks to run the tests" in markdown(app)
    assert "chat_confirm_run" not in buttons(app)                              # P5 shows it once, above the tabs

    click(app, "p5_confirm_run")
    run = latest_run(workspace)
    assert (run.id, run.source, run.summary()) == ("run-001", "proposal", "1 passed, 1 failed")
    assert pending_test_run(workspace) is None and "p5_confirm_run" not in buttons(app)
    text = markdown(app)                                                       # results posted to the P5 chat
    assert "**run-001** (proposal tests v1, code v1): 1 passed, 1 failed" in text
    assert "Requirements: 1 passed, 1 failed, 1 without a test (REQ-003)." in text


def test_run_the_tests_in_chat_waits_for_confirmation_and_can_be_dismissed(root):
    workspace = propose_tests(make_workspace(root))
    use_model()
    app = open_p5()
    app.radio(key="phase").set_value("P4").run()
    chat(app, "run the tests")
    assert list_runs(workspace) == [] and "chat_confirm_run" in buttons(app)
    assert "Generated code runs only when you confirm" in markdown(app)
    click(app, "chat_dismiss_run")
    assert pending_test_run(workspace) is None and list_runs(workspace) == []
    assert "chat_confirm_run" not in buttons(app)

    chat(app, "please run the tests again")
    click(app, "chat_confirm_run")
    assert list_runs(workspace) == ["run-001"] and pending_test_run(workspace) is None


def test_a_negative_instruction_in_chat_shows_no_run_button(root):
    workspace = propose_tests(make_workspace(root))
    use_model()
    app = open_p5()
    app.radio(key="phase").set_value("P4").run()
    chat(app, "don't run the tests yet")
    assert pending_test_run(workspace) is None and list_runs(workspace) == []
    assert "chat_confirm_run" not in buttons(app)
    assert "Understood: no test run was requested." in markdown(app)
