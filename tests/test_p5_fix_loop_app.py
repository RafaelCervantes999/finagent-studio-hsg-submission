"""The P5 -> P4 -> P5 fix loop in the real app.py. Scripted model; the runner environment runs the tests."""
import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.test_fixes import fix_records
from finagent.orchestrator.test_run import latest_run, list_runs, runner_python
from tests.test_p5_fix_loop import FAILING_ID, SERVICE_PATH, SERVICE_V2
from tests.test_p5_test_run import MODULES, final, make_workspace, propose_tests
from tests.test_p5_test_run_app import buttons, click, markdown, open_p5, root, use_model  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


def state(workspace, artifact):
    return workspace.load_manifest().state_of(artifact)


def test_full_fix_loop_from_a_failing_test_to_verified_and_approved_tests(root):
    workspace = propose_tests(make_workspace(root))
    other = {p: (workspace.root / p).read_bytes() for p in MODULES if p != SERVICE_PATH}
    client = use_model([final(SERVICE_PATH, SERVICE_V2)])
    app = click(open_p5(), "run_tests")

    # P5: send the failure to the service module
    assert app.selectbox(key="comment_fix_module_0").options == list(MODULES)   # imports of the test, in order
    app.selectbox(key="comment_fix_module_0").set_value(SERVICE_PATH)
    app.text_area(key="comment_fix_note_0").input("Negative amounts must be refused.")
    click(app, "request_fix_0")
    assert any(f"Sent {FAILING_ID} from run-001 to the Developer" in box.value for box in app.success)
    assert client.calls == [] and state(workspace, "code") == ArtifactState.DRAFT
    keys = buttons(app)
    assert keys["run_tests"].disabled and "open_p4" in keys
    assert "request_fix_0" not in keys and "diagnose_0" not in keys            # run-001 is outdated now
    assert "OUTDATED" in markdown(app)

    # P4: regenerate, accept, submit and approve only the service module
    click(app, "open_p4")
    assert "Fixing src/expense_service.py for the failing test" in markdown(app)
    click(app, "regenerate_module")
    prompt = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert "Negative amounts must be refused." in prompt and FAILING_ID in prompt
    click(app, "accept_module")
    click(app, "submit_code")
    click(app, "approve")
    assert state(workspace, "code") == ArtifactState.APPROVED and state(workspace, "tests") == ArtifactState.STALE
    assert (workspace.root / SERVICE_PATH).read_text() == SERVICE_V2
    assert {p: (workspace.root / p).read_bytes() for p in other} == other
    assert "Run the tests again in P5" in markdown(app)

    # P5: the old run is outdated; run again, the fix is verified, re-submit and approve the tests
    click(app, "open_p5")
    assert "OUTDATED" in markdown(app) and buttons(app)["resubmit_tests"].disabled
    click(app, "run_tests")
    assert latest_run(workspace).status == "passed" and list_runs(workspace) == ["run-001", "run-002"]
    assert "OUTDATED" not in markdown(app) and "VERIFIED" in markdown(app)
    assert [(r.status, r.verified_by) for r in fix_records(workspace)] == [("verified", "run-002")]
    click(app, "resubmit_tests")
    assert state(workspace, "tests") == ArtifactState.IN_REVIEW
    click(app, "approve")
    assert state(workspace, "tests") == ArtifactState.APPROVED
    assert len(client.calls) == 1                                              # only the module regeneration


def test_a_current_failure_offers_both_routes_code_fix_or_test_rewrite(root):
    workspace = propose_tests(make_workspace(root))
    use_model()
    app = click(open_p5(), "run_tests")
    assert {"diagnose_0", "request_fix_0", "send_failures"} <= set(buttons(app))
    assert fix_records(workspace) == [] and state(workspace, "code") == ArtifactState.APPROVED
