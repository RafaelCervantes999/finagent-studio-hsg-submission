"""P6 Deployment completeness: releases from the git baselines, portable export (no secrets, data or workspace
history), verification of the exported package outside the workspace, rollback to the previous working release
(manual and automatic) with the data folder preserved, stale processes, clean-up and the deployment history.
Real workspace, git baselines and runner interpreter; no model call, no network (install=False)."""
import json
import os
import signal
import stat
import time
import zipfile

import pytest

from finagent.orchestrator import deployment as d
from finagent.orchestrator.activity import ActivityLog
from tests.test_p6_deployment import make_workspace, needs_runner, orchestrator


def release(workspace):
    """Prepare, smoke test and approve the deployment as a git baseline."""
    assert d.prepare_deployment(workspace).status == "in_review"
    assert d.smoke_test(workspace).status == "passed"
    orchestrator(workspace, baselines=True).approve("deployment")


def actions(workspace):
    return [e.action for e in ActivityLog(workspace.events_path).read() if e.artifact == "deployment"]


@pytest.fixture
def released(tmp_path):
    workspace = make_workspace(tmp_path)
    release(workspace)
    return workspace


@pytest.fixture
def stop_after(released):
    yield released
    d.stop_local(released)


# ---------- releases ----------

@needs_runner
def test_each_approval_is_a_release_and_earlier_releases_are_read_from_git(released):
    (first,) = d.releases(released)
    assert (first.version, first.current) == (1, True)
    (released.root / "src" / "expense_app.py").write_text("# changed after the release\n")
    sources, package, tests, version, baseline = d.release_files(released, first.baseline)
    assert "changed after" not in sources["src/expense_app.py"] and set(package) == set(d.PACKAGE_FILES)
    assert (version, baseline) == (1, first.baseline) and "tests/test_expense.py" in tests
    with pytest.raises(d.DeploymentError, match="not an approved deployment"):
        d.release_files(released, 999)


# ---------- portable export ----------

@needs_runner
def test_the_export_is_self_contained_and_never_holds_secrets_data_or_history(released):
    (released.root / "deploy" / ".env").write_text("OPENROUTER_API_KEY=sk-or-not-real\n")
    (released.root / "src" / "credentials.json").write_text("{}")
    data = d.runtime_dir(released) / "app" / "data"
    data.mkdir(parents=True)
    (data / "expenses.json").write_text("[]")
    result = d.export_package(released)
    assert result.path.endswith("exports/ws-deployment-v1.zip") and result.version == 1
    with zipfile.ZipFile(result.path) as archive:
        names = {n.split("/", 1)[1]: archive.getinfo(n) for n in archive.namelist()}
        manifest = json.loads(archive.read(f"ws/{d.RELEASE_FILE}"))
    assert set(names) == {*d.PACKAGE_FILES, "src/expense.py", "src/expense_app.py", "tests/test_expense.py",
                          ".gitignore", "README.md", "requirements.txt", d.RELEASE_FILE, d.STATIC_RELEASE,
                          ".streamlit/config.toml"}
    assert stat.S_IMODE(names[d.RUN_SH].external_attr >> 16) == 0o755
    assert manifest["deployment_version"] == 1 and manifest["kind"] == "streamlit"
    assert set(manifest["files"]) == set(names) - {d.RELEASE_FILE, d.STATIC_RELEASE}
    assert manifest["fingerprint"] == d.release_content(released).fingerprint     # stable: no timestamps
    assert "exports/" in (released.root / ".gitignore").read_text().splitlines()
    assert "deployment_exported" in actions(released)


@needs_runner
def test_an_exported_package_starts_outside_the_workspace(released):
    run = d.verify_export(released, d.export_package(released).path, install=False)
    assert run.status == "passed", run.checks
    assert (run.id, run.kind, run.deployment_version) == ("export-001", "export", 1)
    assert [c.ok for c in run.checks] == [True] * len(run.checks) and len(run.checks) >= 3
    assert "serves its release record" in [c.name for c in run.checks]           # deploy/static/ is served
    assert d.latest_smoke(released, "export").id == "export-001" and d.latest_smoke(released).id == "smoke-001"
    assert actions(released)[-1] == "export_verified"


@needs_runner
def test_a_package_with_extra_files_fails_verification(released, tmp_path):
    path = d.export_package(released).path
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("ws/.env", "SECRET=1\n")
    run = d.verify_export(released, path, install=False)
    assert run.status == "failed" and ".env" in run.checks[0].detail


def test_an_archive_with_unsafe_paths_is_refused(tmp_path):
    path = tmp_path / "bad.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("app/../../escape.txt", "x")
    with pytest.raises(d.DeploymentError, match="unsafe path"):
        d._extract(path, tmp_path / "out")
    assert not (tmp_path / "escape.txt").exists()


# ---------- rollback, stale processes, clean-up, history ----------

@needs_runner
def test_a_failing_new_release_is_rolled_back_to_the_previous_working_one_with_the_data_kept(stop_after):
    workspace = stop_after
    assert d.launch_local(workspace).healthy                                  # v1 ran healthy here
    data = d.runtime_dir(workspace) / "app" / "data" / "expenses.json"
    data.parent.mkdir(parents=True, exist_ok=True)
    data.write_text('[{"amount": "12.50"}]')
    assert d.stop_local(workspace)
    release(workspace)                                                        # v2 approved
    assert [(r.version, r.current) for r in d.releases(workspace)] == [(2, True), (1, False)]
    (workspace.root / d.RUN_SH).write_text("#!/usr/bin/env bash\n# streamlit run deploy/streamlit_app.py\necho broken v2; exit 3\n")
    status = d.launch_local(workspace, start_timeout=5)
    assert status.healthy and status.deployment.deployment_version == 1 and status.deployment.rollback
    assert "so the previous working version v1" in status.note and "broken v2" in status.note
    assert data.read_text() == '[{"amount": "12.50"}]'                        # the user's data survived
    assert actions(workspace)[-2:] == ["deployment_launch_failed", "deployment_rollback"]
    assert d.stop_local(workspace)
    with pytest.raises(d.DeploymentError, match="v2 did not become healthy"):
        d.launch_local(workspace, start_timeout=5, rollback_on_failure=False)
    v1 = d.releases(workspace)[1].baseline
    status = d.launch_local(workspace, baseline=v1)                           # a manual rollback
    assert status.healthy and status.deployment.baseline == v1 and data.is_file()
    history = d.deployment_history(workspace)
    assert history[0].action == "deployment_rollback" and history[0].baseline == v1
    assert {"approve", "smoke_test", "deployment_launch_failed", "deployment_launched"} <= {e.action for e in history}


@needs_runner
def test_a_process_that_died_is_reported_stale_and_cleared(stop_after):
    workspace = stop_after
    status = d.launch_local(workspace)
    os.killpg(status.deployment.pid, signal.SIGKILL)
    time.sleep(0.5)
    stale = d.deployment_status(workspace)
    assert stale.stale and not stale.running and "no longer running" in stale.note
    assert d.stop_local(workspace) is False and actions(workspace)[-1] == "deployment_stale_cleared"
    assert d.deployment_status(workspace) == d.DeploymentStatus(running=False)
    assert d.launch_local(workspace).healthy                                  # launch works again


@needs_runner
def test_clean_up_stops_the_app_and_removes_its_copy_but_keeps_the_data(stop_after):
    workspace = stop_after
    d.launch_local(workspace)
    data = d.runtime_dir(workspace) / "app" / "data" / "expenses.json"
    data.parent.mkdir(parents=True, exist_ok=True)
    data.write_text("[]")
    removed = d.cleanup_local(workspace)
    assert {"runtime/app/src", "runtime/app/deploy", "runtime/app.log"} <= set(removed)
    assert not d.deployment_status(workspace).running and data.is_file()
    assert actions(workspace)[-2:] == ["deployment_stopped", "deployment_cleaned"]
    d.cleanup_local(workspace, remove_data=True)
    assert not d.runtime_dir(workspace).exists()
