"""P7 while a single-test revision is open in P5: no Continue into a whole Tester run.

When a test was sent back for revision (P5 "Revise this test"), the tests are a DRAFT. P7's progress read every tests
DRAFT as "rejected in review": its Continue ran the whole Tester again (an AI request) and its note said "Continue
here, or Run phase there". P5 refuses exactly that run while the revision is open (test_revision.run_phase_block), so
P7 recommended a blocked step. P7 now names the revision's own next step in P5 and offers no Continue for it."""
import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator import maintenance as m
from finagent.orchestrator.test_revision import request_test_revision, revision_step
from finagent.orchestrator.test_run import runner_python
from tests.test_p5_test_revision import NOTE, WRONG_ID, approved  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


def test_an_open_test_revision_is_named_in_p7_and_never_continued_as_a_tester_run(approved):  # noqa: F811
    request_test_revision(approved, "run-002", WRONG_ID, NOTE)
    assert approved.load_manifest().state_of("tests") == ArtifactState.DRAFT
    assert m._continue_action(approved, "tests", ArtifactState.DRAFT) is None
    note = m._in_progress_note(approved, "tests", ArtifactState.DRAFT)
    assert "Run phase" not in note and "runs its agent again" not in note
    assert "P5" in note and revision_step(approved) in note          # e.g. "regenerate the test ... (Regenerate test)"


def test_a_rejected_tests_draft_is_still_continued_with_the_tester(approved):  # noqa: F811
    assert m._continue_action(approved, "tests", ArtifactState.DRAFT) == "run_tests"   # no revision open
    assert "runs its agent again" in m._in_progress_note(approved, "tests", ArtifactState.DRAFT)
