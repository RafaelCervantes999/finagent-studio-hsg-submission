"""P5 Testing in the real app.py: Run tests, results, diagnosis, send failures back, approve. Scripted model."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.test_run import latest_run, list_runs, runner_python
from finagent.ui import session
from tests.test_p5_test_run import (
    HEADER,
    PASSING,
    TEST_PATH,
    TESTS,
    ScriptedClient,
    make_workspace,
    propose_tests,
)

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

APP = Path(__file__).resolve().parents[1] / "app.py"
FAILING_ID = f"{TEST_PATH}::test_a_negative_amount_is_refused"
DIAGNOSIS = {"action": "final", "summary": "diagnosis", "result": {
    "route": "rewrite_test", "diagnosis": "The test expects a refusal that REQ-002 describes differently.",
    "refs": ["REQ-002"], "proposed_fix": "Assert the documented behaviour."}}
REVISED = {"action": "final", "summary": "tests", "result": {
    "files": [{"path": TEST_PATH, "content": HEADER + PASSING}], "covers": ["REQ-001"]}}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    yield tmp_path / "workspaces"
    session.set_client_factory(None)


def use_model(replies=()):
    client = ScriptedClient(replies)
    session.set_client_factory(lambda: client)
    return client


def open_p5():
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.run()
    app.radio(key="phase").set_value("P5").run()
    assert not app.exception
    return app


def click(app, key):
    app.button(key=key).click().run()
    assert not app.exception
    return app


def buttons(app):
    return {button.key: button for button in app.button}


def captions(app):
    return " ".join(block.value for block in app.caption)


def markdown(app):
    return " ".join(block.value for block in app.markdown)


def p5_state(workspace):
    return workspace.load_manifest().state_of("tests")


def test_run_tests_is_disabled_until_the_code_is_approved(root):
    Workspace.create(root / "early", "Early")
    use_model()
    keys = buttons(open_p5())
    assert keys["run_tests"].disabled


def test_running_the_proposed_tests_shows_results_per_requirement_and_each_failure(root):
    workspace = propose_tests(make_workspace(root))
    client = use_model()
    app = open_p5()
    assert not buttons(app)["run_tests"].disabled
    click(app, "run_tests")
    assert client.calls == []                                                   # running tests is not an AI call
    assert any("Test run run-001 of the proposed tests v1: 1 passed, 1 failed." in w.value for w in app.warning)
    text = markdown(app)
    assert "run-001: proposed tests v1 against approved code v1: 1 passed, 1 failed" in text
    assert "REQ-002" in text and "NO TEST" in text                              # REQ-003 has no test
    assert {"diagnose_0", "send_failures", "approve", "reject"} <= set(buttons(app))
    assert any("DID NOT RAISE" in block.value for block in app.code)
    assert p5_state(workspace) == ArtifactState.IN_REVIEW                   # nothing decided for the developer


def test_diagnose_shows_the_testers_diagnosis(root):
    workspace = propose_tests(make_workspace(root))
    client = use_model([DIAGNOSIS])
    app = click(open_p5(), "run_tests")
    click(app, "diagnose_0")
    assert len(client.calls) == 1
    assert "The test expects a refusal that REQ-002 describes differently." in markdown(app)
    assert latest_run(workspace).diagnoses[FAILING_ID].route == "rewrite_test"


def test_full_cycle_send_failures_rerun_tester_run_again_and_approve(root):
    workspace = propose_tests(make_workspace(root))
    client = use_model([REVISED])
    app = click(open_p5(), "run_tests")

    app.text_area(key="comment_test_failures").input("The negative-amount test looks wrong.")
    click(app, "send_failures")
    assert p5_state(workspace) == ArtifactState.DRAFT and workspace.staged_files() == []
    assert any("Sent 1 failure(s) from run-001 back to the Tester" in box.value for box in app.info)
    assert "send_failures" not in buttons(app) and buttons(app)["run_tests"].disabled

    click(app, "run_phase")                                                    # the Tester revises with the feedback
    prompt = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert "The negative-amount test looks wrong." in prompt and FAILING_ID in prompt and "DID NOT RAISE" in prompt
    assert p5_state(workspace) == ArtifactState.IN_REVIEW

    click(app, "run_tests")
    assert latest_run(workspace).status == "passed" and list_runs(workspace) == ["run-001", "run-002"]
    assert any("1 passed, 0 failed" in box.value for box in app.success)
    assert "send_failures" not in buttons(app)

    click(app, "approve")
    assert p5_state(workspace) == ArtifactState.APPROVED
    assert (workspace.root / TEST_PATH).read_text() == HEADER + PASSING
    click(app, "run_tests")                                                    # approved tests can be run again
    assert latest_run(workspace).source == "approved" and len(client.calls) == 1


def test_results_stay_in_their_workspace(root):
    alpha = propose_tests(make_workspace(root, "alpha", "Alpha Tracker"))
    beta = propose_tests(make_workspace(root, "beta", "Beta Tracker"), {TEST_PATH: TESTS})
    use_model()
    app = open_p5()
    app.selectbox(key="workspace").set_value("alpha").run()
    app.radio(key="phase").set_value("P5").run()
    click(app, "run_tests")
    assert list_runs(alpha) == ["run-001"] and list_runs(beta) == []
    app.selectbox(key="workspace").set_value("beta").run()
    app.radio(key="phase").set_value("P5").run()
    assert "run-001" not in markdown(app) and "send_failures" not in buttons(app)


def test_approve_waits_for_a_run_of_the_tests_now_in_review_even_under_the_same_version(root):
    """December 2026 browser journey: after Re-run replaced tests v3 with other files (still v3), Approve stayed
    enabled on the previous proposal's passing run."""
    workspace = propose_tests(make_workspace(root))
    use_model([REVISED])
    app = open_p5()
    assert buttons(app)["approve"].disabled
    assert "To approve: run the tests in review first (Run tests)." in captions(app)

    click(app, "run_tests")
    assert not buttons(app)["approve"].disabled
    version = workspace.load_manifest().artifacts["tests"].version

    click(app, "run_phase")                                                   # Re-run: another proposal, same version
    assert workspace.load_manifest().artifacts["tests"].version == version
    assert p5_state(workspace) == ArtifactState.IN_REVIEW
    assert buttons(app)["approve"].disabled
    assert ("To approve: the last test run (run-001) did not test these files (the code or test files changed since "
            "this run): run the tests again.") in captions(app)
    assert "OUTDATED" in markdown(app)

    click(app, "run_tests")
    assert not buttons(app)["approve"].disabled
    click(app, "approve")
    assert p5_state(workspace) == ArtifactState.APPROVED
    assert (workspace.root / TEST_PATH).read_text() == HEADER + PASSING      # the content that was tested


def test_the_next_line_asks_for_the_test_run_before_the_approval(root):
    """December 2026 browser journey: "Next: Review and approve tests v3" while Approve waited for a run."""
    propose_tests(make_workspace(root))
    use_model()
    app = open_p5()
    nexts = [box.value for box in app.info if box.value.startswith("Next:")]
    assert nexts == ["Next: In P5: run the tests in review first (Run tests), then approve tests v1"]
    click(app, "run_tests")
    nexts = [box.value for box in app.info if box.value.startswith("Next:")]
    assert nexts == ["Next: Review and approve tests v1"]
