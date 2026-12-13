"""Clean-checkout reliability (Blueprint submission gate "clean-checkout reproduction"; Master Spec NFR-06).

Added after the December 2026 audit: on a fresh clone without .runner-venv, 11 tests failed or errored instead of
skipping like the other runner tests; copying .env.example to .env (as the README says) changed the token limit, so
recorded answers no longer replayed and large modules were cut short; a runner venv reached through a link failed
in the sandbox. Missing prerequisites must give one clear message with the command that fixes them."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from finagent import preflight
from finagent.llm.config import LLMConfig, load_config
from finagent.orchestrator.sandbox import SANDBOX_EXEC, sandboxed
from finagent.orchestrator.test_run import RUNNER_SETUP, TestRunError, run_tests, runner_missing, runner_python
from tests.test_p5_test_run import make_workspace, propose_tests

ROOT = Path(__file__).resolve().parent.parent
RUNNER_USE = re.compile(r"run_tests\(|runner_python|launch_app\(|launch_blank|launch_demo|smoke_test\(|generate_seed|"
                        r"sandboxed\(")
needs_runner = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")


def test_without_the_runner_every_test_that_needs_it_skips_instead_of_failing():
    """The state of a fresh clone before scripts/setup.sh: no failure and no error, only skips."""
    if os.environ.get("FINAGENT_CLEAN_CHECK"):
        pytest.skip("already inside the clean-checkout check")
    modules = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "tests").glob("test_*.py")
                     if p.name != Path(__file__).name and RUNNER_USE.search(p.read_text(encoding="utf-8")))
    env = {**os.environ, "FINAGENT_RUNNER_PYTHON": str(ROOT / "no-runner-here" / "bin" / "python"),
           "FINAGENT_CLEAN_CHECK": "1"}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", *modules],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=600, check=False)
    summary = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else done.stderr[-500:]
    assert done.returncode == 0 and " failed" not in summary and " error" not in summary, done.stdout[-3000:]
    assert "skipped" in summary


def test_copying_the_example_env_file_keeps_the_default_model_settings(tmp_path):
    """Recorded answers are keyed by model, temperature and token limit: the documented .env must not change them."""
    copied = load_config(ROOT / ".env.example")
    defaults = LLMConfig()
    assert (copied.model, copied.temperature, copied.max_tokens, copied.fallback_model) == \
        (defaults.model, defaults.temperature, defaults.max_tokens, defaults.fallback_model)


def test_a_missing_runner_names_the_setup_command(tmp_path):
    workspace = propose_tests(make_workspace(tmp_path))
    missing = tmp_path / "missing" / "bin" / "python"
    with pytest.raises(TestRunError) as error:
        run_tests(workspace, python=missing)
    assert str(error.value) == runner_missing(missing) and "scripts/setup.sh" in RUNNER_SETUP


def test_preflight_reports_a_missing_runner_as_blocking_with_its_fix(tmp_path):
    checks = preflight.run_checks(python=tmp_path / "missing" / "bin" / "python")
    runner = next(c for c in checks if c.name.startswith("Runner"))
    assert not runner.ok and runner.required and "scripts/setup.sh" in runner.fix
    text = preflight.report(checks)
    assert "Not ready" in text and "fix: run scripts/setup.sh" in text
    assert "sk-or-" not in text                                   # the key's presence only, never its value


def test_preflight_before_setup_names_the_missing_packages_instead_of_crashing():
    """Run with a Python that lacks the Studio packages (before scripts/setup.sh): no traceback, the fix instead."""
    done = subprocess.run([sys.executable, "-S", str(ROOT / "scripts" / "preflight.py")], cwd=ROOT,
                          capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 1 and "Traceback" not in done.stdout + done.stderr, done.stderr[-1500:]
    assert "[MISSING] Studio packages" in done.stdout and "fix: scripts/setup.sh" in done.stdout


@needs_runner
def test_preflight_accepts_the_installed_runner():
    assert preflight.runner_check().ok


@needs_runner
@pytest.mark.skipif(not SANDBOX_EXEC.is_file(), reason="sandbox-exec is only available on macOS")
def test_a_runner_environment_reached_through_a_link_starts_in_the_sandbox(tmp_path):
    link = tmp_path / "linked-venv"
    link.symlink_to(runner_python().parent.parent, target_is_directory=True)
    python = link / "bin" / "python"
    run = tmp_path / "run"
    run.mkdir()
    command, _ = sandboxed([str(python), "-I", "-c", "import pytest; print('started')"], run, python)
    # the real home folder is closed to generated code, and the linked venv's target lies inside the project
    done = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0 and "started" in done.stdout, done.stderr[-500:]


def test_studio_says_before_any_click_that_generated_code_cannot_run_yet(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from finagent.ui import session
    from tests.test_p5_test_run import ScriptedClient
    root = tmp_path / "workspaces"
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(root))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    monkeypatch.setenv("FINAGENT_RUNNER_PYTHON", str(tmp_path / "missing" / "bin" / "python"))
    propose_tests(make_workspace(root))
    session.set_client_factory(lambda: ScriptedClient([]))
    try:
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
        app.radio(key="phase").set_value("P5").run()
        assert any("cannot run on this computer yet" in w.value and "scripts/setup.sh" in w.value for w in app.warning)
        app.button(key="run_tests").click().run()
        assert not app.exception
        assert any("scripts/setup.sh" in e.value for e in app.error)
        app.radio(key="phase").set_value("P6").run()
        assert not app.exception
        assert any("cannot run on this computer yet" in w.value for w in app.warning)
    finally:
        session.set_client_factory(None)
