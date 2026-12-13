"""A failed P6 deployment does not lock P7 (deadlock found in a real run, ben_p1_p3_test).

Prepare package failed because the approved code had no entry point. The fix needs a P7 request, but Start
implementation refused: "finish or reject the open work first: P6 deployment". A FAILED phase can only be run again,
and running P6 again fails until the code changes: neither side could move. Every request ends with a new P6
deployment, so a failed deployment is retried there; other phases with open or failed work still block the start."""
import pytest

from finagent.orchestrator import maintenance as m
from tests.test_p7_maintenance import analysed, setup  # noqa: F401 (fixture)


def fail(workspace, artifact, reason):
    manifest = workspace.load_manifest()
    manifest.start_draft(artifact)
    manifest.fail(artifact, reason)
    workspace.save_manifest(manifest)


def test_a_failed_deployment_does_not_block_the_request_that_fixes_it(setup):
    orchestrator, workspace, client = setup
    fail(workspace, "deployment", "the app has no usable entry point")
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)

    m.start_implementation(workspace, record.id)
    assert m.get(workspace, record.id).status == "implementing"
    steps = {s.artifact: s for s in m.progress(workspace, m.get(workspace, record.id))}
    # retried last; P6 first asks for a passing run of the approved tests (the release gate on main), then deploys
    assert (steps["deployment"].step, steps["deployment"].action) == ("failed", "request_test_run")


def test_a_failed_earlier_phase_still_blocks_the_start(setup):
    orchestrator, workspace, client = setup
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)
    fail(workspace, "tests", "the Tester's reply was cut off")
    with pytest.raises(m.MaintenanceError, match="open work first: P5 tests"):
        m.start_implementation(workspace, record.id)
