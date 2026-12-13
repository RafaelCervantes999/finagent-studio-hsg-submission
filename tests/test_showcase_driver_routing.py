"""The scripted showcase driver follows the same order a reviewer would, and stops where a reviewer must read.

Found on the S3 Treasury run (2026-12-07):
- after a code fix the proposed tests were STALE; the driver ran them, saw failures and looked for "Send failures
  back", which P5 offers only for tests in review: it stopped. A reviewer re-submits the tests first.
- inside a maintenance request a fix sent to the Developer left code DRAFT while the tests step was still the
  current one (IN_REVIEW); the driver tried the tests again instead of generating the fix.
- inside a request, tests made STALE by the fix were not handled at all ("the request cannot continue").
- code was approved straight after generation; a regenerated module had rewritten unrelated methods and nobody
  had read the diff. With review_code the driver stops before every P4 approval."""
from types import SimpleNamespace

import pytest

from finagent.artifacts.manifest import ArtifactState as S
from scripts.showcase_scenarios import ScenarioError, Studio


def studio(tmp_path):
    driver = Studio(tmp_path, "s3", say=lambda text: None)
    driver.clicked = []
    driver.click = lambda app, key, required=True: driver.clicked.append(key)
    driver.open = lambda phase=None, select=True: SimpleNamespace(phase=phase)
    return driver


def test_failing_stale_tests_are_resubmitted_before_the_fix_loop(tmp_path):
    driver = studio(tmp_path)
    driver.tests_pass = lambda: False
    driver.fix_failures = lambda: driver.clicked.append("fix_failures")
    driver.retest()
    assert driver.clicked == ["run_tests", "resubmit_tests", "fix_failures"]


def test_passing_stale_tests_are_resubmitted(tmp_path):
    driver = studio(tmp_path)
    driver.tests_pass = lambda: True
    driver.retest()
    assert driver.clicked == ["run_tests", "resubmit_tests"]


def request_in(monkeypatch, driver, states, step):
    """A request whose current step is `step`, with the manifest in `states`; it closes after one action."""
    from finagent.orchestrator import maintenance as maint
    record = SimpleNamespace(status="testing")
    calls = {"n": 0}

    def active(ws):
        calls["n"] += 1
        return record if calls["n"] == 1 else None
    monkeypatch.setattr(maint, "active_request", active)
    monkeypatch.setattr(maint, "pending", lambda ws: [])
    monkeypatch.setattr(maint, "progress", lambda ws, r: [step])
    monkeypatch.setattr(maint, "current_step", lambda steps: steps[0])
    manifest = SimpleNamespace(state_of=lambda name: states[name])
    driver.workspace = lambda: SimpleNamespace(load_manifest=lambda: manifest)
    driver.enabled = lambda app: []
    driver.messages = lambda app: []


def test_a_code_fix_waiting_behind_the_tests_step_is_generated_first(tmp_path, monkeypatch):
    driver = studio(tmp_path)
    step = SimpleNamespace(phase="P5", artifact="tests", step="in_progress", state="IN_REVIEW", action=None, note="")
    request_in(monkeypatch, driver, {"code": S.DRAFT, "tests": S.IN_REVIEW}, step)
    driver.code = lambda: driver.clicked.append("code")
    driver.complete()
    assert driver.clicked == ["code"]


def test_stale_tests_inside_a_request_are_run_and_resubmitted(tmp_path, monkeypatch):
    driver = studio(tmp_path)
    step = SimpleNamespace(phase="P5", artifact="tests", step="in_progress", state="STALE", action=None, note="")
    request_in(monkeypatch, driver, {"code": S.APPROVED, "tests": S.STALE}, step)
    driver.retest = lambda: driver.clicked.append("retest")
    driver.complete()
    assert driver.clicked == ["retest"]


def test_with_review_code_the_driver_stops_before_approving_code(tmp_path):
    driver = Studio(tmp_path, "s3", say=lambda text: None, review_code=True)
    driver.open = lambda phase=None, select=True: pytest.fail("nothing may be clicked")
    with pytest.raises(ScenarioError, match="review"):
        driver.approve("P4")


def test_with_review_code_the_code_step_stops_before_its_own_approve_click(tmp_path):
    """Studio.code() clicks Approve itself, not through approve(): the S3 run approved code v7 unread that way."""
    driver = studio(tmp_path)
    driver.review_code = True
    driver.workspace = lambda: SimpleNamespace(load_manifest=lambda: SimpleNamespace(state_of=lambda name: S.DRAFT))
    driver.click = lambda app, key, required=True: (driver.clicked.append(key), key == "submit_code")[1]
    driver.enabled = lambda app: []
    with pytest.raises(ScenarioError, match="review"):
        driver.code()
    assert "approve" not in driver.clicked


def test_with_review_code_a_blocking_drift_is_left_to_the_reviewer(tmp_path, monkeypatch):
    """S3 run: closing the collections-delay request, the driver picked repair A ("code follows the design") on its
    own and sent 10 modules back, although the code was right and the design incomplete (B or C was the answer)."""
    from finagent.orchestrator import maintenance as maint
    driver = studio(tmp_path)
    driver.review_code = True
    request_in(monkeypatch, driver, {"code": S.APPROVED, "tests": S.APPROVED}, None)
    record = SimpleNamespace(status="deployed")
    monkeypatch.setattr(maint, "active_request", lambda ws: record)
    monkeypatch.setattr(maint, "verify", lambda ws, r: SimpleNamespace(ok=False))
    monkeypatch.setattr(maint, "progress", lambda ws, r: [])
    driver.drift_blocks_close = lambda ws, r: True
    driver.drift_repair = lambda option, note="": pytest.fail(f"the driver chose drift repair {option}")
    with pytest.raises(ScenarioError, match="drift"):
        driver.complete()
