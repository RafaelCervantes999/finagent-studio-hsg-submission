"""A run in progress is visible, and its end is noticed (bug found in a real run, ben_p1_p3_test).

Streamlit's fastReruns start a new script run as soon as the developer clicks anything while an agent works: the
spinner disappears, the page looks idle with Run phase enabled, and the result only shows after the next click.
A second Run phase click then failed with "another run of this phase is still in progress".

The run lock (finagent/orchestrator/run_lock.py) is the record of a run in progress. While a live lock exists, P4
and P5 say so, the buttons that would start another run are disabled, and the page refreshes when it is released.
Each result is also announced as a toast, visible wherever the page is scrolled.
Real app.py, workspace and orchestrator; scripted model, no network."""
import json
import os
import re
import subprocess
import sys
import time

import pytest

from finagent.orchestrator.run_lock import active_run, lock_path
from tests.test_code_review_app import make_workspace as design_only_workspace
from tests.test_p5_test_run import make_workspace
from tests.test_p5_test_run_app import open_p5, root, use_model  # noqa: F401 (fixture)

IN_PROGRESS = "A run of this phase is still in progress"


def hold(root_dir, artifact, pid=None, started=None):
    """A lock as a live run leaves it (this test process stands in for the Streamlit server)."""
    lock_path(root_dir, artifact).write_text(json.dumps({
        "pid": os.getpid() if pid is None else pid, "token": "t",
        "started_at": time.time() - 42 if started is None else started}), encoding="utf-8")


def text(app):
    parts = [e.value for group in (app.markdown, app.info, app.caption) for e in group]
    return " ".join(str(p) for p in parts)


def dead_pid():
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def test_active_run_reports_only_a_live_lock(tmp_path):
    assert active_run(tmp_path, "tests") is None
    started = time.time() - 42
    hold(tmp_path, "tests", started=started)
    assert active_run(tmp_path, "tests") == pytest.approx(started)
    assert active_run(tmp_path, "code") is None                       # per phase
    hold(tmp_path, "tests", pid=dead_pid())
    assert active_run(tmp_path, "tests") is None                      # left behind by a stopped server


def test_p5_shows_the_run_in_progress_and_disables_run_phase(root):
    workspace = make_workspace(root)
    use_model()
    hold(workspace.root, "tests")
    app = open_p5()
    assert IN_PROGRESS in text(app)
    assert re.search(r"started (4[2-9]|5\d) s ago", text(app))       # 42 s, plus however long the run took
    assert app.button(key="run_phase").disabled

    lock_path(workspace.root, "tests").unlink()                       # the run finished
    app.run()
    assert IN_PROGRESS not in text(app)
    assert not app.button(key="run_phase").disabled


def test_p4_generate_is_disabled_while_the_developer_works(root):
    workspace = design_only_workspace(root)                          # requirements and design approved, no code
    use_model()
    app = open_p5()
    app.radio(key="phase").set_value("P4").run()
    assert not app.button(key="generate_module").disabled
    hold(workspace.root, "code")
    app.run()
    assert IN_PROGRESS in text(app)
    assert app.button(key="generate_module").disabled


def test_a_finished_run_is_announced_with_a_toast(root):
    make_workspace(root)
    use_model(["not json"] * 10)
    app = open_p5()
    app.button(key="run_phase").click().run()
    assert any("The tests phase failed" in t.value for t in app.toast)
