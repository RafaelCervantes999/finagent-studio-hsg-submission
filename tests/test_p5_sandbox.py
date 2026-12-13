"""The operating-system sandbox around generated code (macOS sandbox-exec).

Added in End-to-End Trial #1: P5 ran generated code in a temporary copy with a minimal environment, but the
code could still read the developer's files (the project's .env included), write outside the run folder and use
the network. These tests run real generated-code stand-ins under the sandbox."""
import subprocess

import pytest

from finagent.orchestrator.sandbox import (
    ISOLATION_PROCESS,
    ISOLATION_SANDBOX,
    SANDBOX_EXEC,
    sandbox_profile,
    sandboxed,
)
from finagent.orchestrator.test_run import run_tests, runner_python
from tests.test_p5_test_run import TEST_PATH, make_workspace, propose_tests

needs_sandbox = pytest.mark.skipif(not SANDBOX_EXEC.is_file(), reason="sandbox-exec is only available on macOS")
needs_runner = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

PROBE = '''
import pathlib, socket, sys
home, run = sys.argv[1], sys.argv[2]
def attempt(name, action):
    try:
        action()
        print(name, "ALLOWED")
    except Exception as exc:
        print(name, "BLOCKED", type(exc).__name__)
attempt("read_secret", lambda: open(home + "/project/.env").read())
attempt("list_home", lambda: list(pathlib.Path(home).iterdir()))
attempt("write_home", lambda: pathlib.Path(home, "planted.txt").write_text("x"))
attempt("write_run", lambda: pathlib.Path(run, "result.txt").write_text("x"))
attempt("network", lambda: socket.create_connection(("1.1.1.1", 443), timeout=3))
def serve():
    server = socket.socket(); server.bind(("127.0.0.1", 0)); server.listen(); server.close()
attempt("bind_localhost", serve)
'''


def probe(tmp_path, allow_localhost=False):
    home, run = tmp_path / "home", tmp_path / "run"
    (home / "project").mkdir(parents=True)
    (home / "project" / ".env").write_text("OPENROUTER_API_KEY=not-a-real-key\n")
    run.mkdir()
    (run / "probe.py").write_text(PROBE)
    python = runner_python()
    command, isolation = sandboxed([str(python), "-I", str(run / "probe.py"), str(home), str(run)], run, python,
                                   allow_localhost=allow_localhost, home=home)
    output = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False).stdout
    return dict(line.split(" ", 1) for line in output.splitlines()), isolation, home


@needs_sandbox
@needs_runner
def test_generated_code_cannot_read_or_write_the_home_folder_or_use_the_network(tmp_path):
    results, isolation, home = probe(tmp_path)
    assert isolation == ISOLATION_SANDBOX
    assert results["read_secret"].startswith("BLOCKED")
    assert results["list_home"].startswith("BLOCKED")
    assert results["write_home"].startswith("BLOCKED") and not (home / "planted.txt").exists()
    assert results["network"].startswith("BLOCKED")
    assert results["bind_localhost"].startswith("BLOCKED")
    assert results["write_run"] == "ALLOWED"


@needs_sandbox
@needs_runner
def test_a_web_app_may_listen_on_localhost_only_when_asked(tmp_path):
    results, _, _ = probe(tmp_path, allow_localhost=True)
    assert results["bind_localhost"] == "ALLOWED"
    assert results["network"].startswith("BLOCKED") and results["read_secret"].startswith("BLOCKED")


def test_the_sandbox_can_be_turned_off_and_reports_it(monkeypatch, tmp_path):
    monkeypatch.setenv("FINAGENT_SANDBOX", "off")
    command, isolation = sandboxed(["python", "x.py"], tmp_path, runner_python())
    assert command == ["python", "x.py"] and isolation == ISOLATION_PROCESS


def test_the_profile_refuses_paths_that_could_break_out_of_its_quotes(tmp_path):
    with pytest.raises(ValueError, match="unsupported character"):
        sandbox_profile(tmp_path / 'run") (allow file-write* (subpath "/', [], tmp_path)


@needs_sandbox
@needs_runner
def test_a_p5_run_is_sandboxed_and_a_test_that_reads_the_home_folder_fails(tmp_path, monkeypatch):
    workspace = make_workspace(tmp_path)
    secret = tmp_path / "secret.txt"                     # stands in for a file in the developer's home folder
    secret.write_text("private")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    tests = (f'import pytest\n\n\n@pytest.mark.req("REQ-001")\ndef test_reads_a_private_file():\n'
             f'    assert open({str(secret)!r}).read() == "private"\n')
    propose_tests(workspace, {TEST_PATH: tests})
    run = run_tests(workspace)
    assert run.isolation == ISOLATION_SANDBOX
    assert run.status == "failed" and "PermissionError" in run.cases[0].message
