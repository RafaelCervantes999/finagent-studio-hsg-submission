"""P5 test execution: run the Tester's tests against the approved P4 code in the isolated runner environment.

run_tests() is the developer's explicit action (no model call):
  1. the gate: code must be approved (P4 final approval); the tests come from the Tester's proposal in review
     (staging) or, once approved, from the workspace's tests/;
  2. the approved src/ and those test files are copied into a fresh temporary project (symbolic links and
     anything outside src/ and tests/ are never copied), so a run can never change the workspace;
  3. pytest runs with the runner interpreter (.runner-venv, or FINAGENT_RUNNER_PYTHON) in that copy, with a
     minimal environment (no API keys or other secrets), a per-test timeout and a timeout for the whole run;
     on macOS also inside an operating-system sandbox (sandbox.py): no network, no reading of the home folder
     (.env, credentials, personal files) and no writing outside the run folder;
  4. a small pytest plugin reports every test with its outcome, failure text and @pytest.mark.req IDs; the
     result is summarised per test and per requirement, stored in test_runs/<id>.json and logged as a
     "tests_run" decision.
diagnose_failure() is the explicit, paid follow-up: the Tester (task "diagnose", the existing spec and context
pack) explains one failing test and routes the fix: developer, rewrite_test, requirements_analyst or
environment. The diagnosis is stored with the run. Approving or rejecting the tests stays the developer's
decision in the existing review card.
Only one tests run per workspace at a time (run_lock.py, shared with the Tester's phase run).
Every run keeps the SHA-256 fingerprint of the code and test files it ran. run_freshness() says whether a stored
run still describes the current code and tests; an outdated run stays readable (traceability) but is never
used for decisions. When re-approved code makes the tests STALE, the same tests (the staged proposal, else the
approved tests) are run against the new code and can be re-submitted for review (resubmit_stale_tests).
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from finagent.agents.definitions import agent_spec
from finagent.agents.results import FailureDiagnosis
from finagent.agents.runner import AgentRunner
from finagent.artifacts.code_compare import _checked
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.requirements import REQ_ID_PATTERN
from finagent.artifacts.workspace import Workspace, atomic_write_text, file_sha256
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.context import ContextBuilder, ContextError
from finagent.orchestrator.orchestrator import OrchestratorError
from finagent.orchestrator.run_lock import RunLocked, run_lock
from finagent.orchestrator.sandbox import ISOLATION_PROCESS, ISOLATION_SANDBOX, sandbox_enabled, sandboxed

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUNNER_PYTHON_ENV = "FINAGENT_RUNNER_PYTHON"
RUNS_DIR = "test_runs"
TEST_TIMEOUT_SECONDS = 20          # per test (pytest-timeout in the runner environment)
RUN_TIMEOUT_SECONDS = 300          # the whole pytest process
MAX_MESSAGE_CHARS = 4000           # failure text kept per test
OUTSIDE_PROPOSAL_NOTE = "Approved test files outside your proposal fail"
MAX_OUTPUT_CHARS = 8000            # tail of the pytest console output kept per run
TESTS_RUN = "tests_run"
FAILURE_DIAGNOSED = "failure_diagnosed"

Outcome = Literal["passed", "failed", "error", "skipped"]

PLUGIN = '''"""FinAgent result reporter: one JSON record per test (outcome, failure text, requirement IDs)."""
import json
import os

_results = {}
_RANK = {"passed": 0, "skipped": 1, "failed": 2, "error": 3}


def _keep(nodeid, outcome, text, reqs, duration):
    current = _results.setdefault(nodeid, {"nodeid": nodeid, "outcome": "passed", "message": None,
                                           "requirements": [], "duration": 0.0})
    current["duration"] += duration
    current["requirements"] = current["requirements"] or reqs
    if _RANK[outcome] > _RANK[current["outcome"]]:
        current["outcome"], current["message"] = outcome, text or None


def pytest_configure(config):
    config.addinivalue_line("markers", "req(*ids): requirement IDs verified by this test")


def pytest_runtest_logreport(report):
    reqs = []
    for name, value in report.user_properties:
        if name == "finagent_reqs":
            reqs = value
    if report.when == "call":
        outcome = "passed" if report.passed else "skipped" if report.skipped else "failed"
    elif report.failed:
        outcome = "error"
    elif report.skipped:
        outcome = "skipped"
    else:
        outcome = "passed"
    _keep(report.nodeid, outcome, report.longreprtext if not report.passed else "", reqs, report.duration)


def pytest_runtest_setup(item):
    item.user_properties.append(("finagent_reqs", [str(a) for m in item.iter_markers("req") for a in m.args]))


def pytest_collectreport(report):
    if report.failed:
        _keep(report.nodeid or "collection", "error", report.longreprtext, [], 0.0)


def pytest_sessionfinish(session, exitstatus):
    with open(os.environ["FINAGENT_RESULTS"], "w", encoding="utf-8") as handle:
        json.dump(list(_results.values()), handle)
'''
PYTEST_INI = "[pytest]\nmarkers =\n    req(*ids): requirement IDs verified by this test\n"


class TestRunError(OrchestratorError):
    """The tests cannot be run in the current state."""

    __test__ = False


class TestCaseResult(BaseModel):
    """One test of a run."""

    __test__ = False

    nodeid: str
    outcome: Outcome
    requirements: list[str] = Field(default_factory=list)
    duration: float = 0.0
    message: str | None = None

    @property
    def file(self) -> str:
        return self.nodeid.split("::", 1)[0]

    @property
    def collection_error(self) -> bool:
        """pytest could not import or collect this test file, so none of its tests ran."""
        return self.outcome == "error" and "::" not in self.nodeid and _is_test_file(self.nodeid)


class RequirementResult(BaseModel):
    """How the tests of one requirement did."""

    id: str
    title: str | None = None
    status: Literal["passed", "failed", "untested"]
    passed: int = 0
    failed: int = 0


class TestRun(BaseModel):
    """One execution of the tests, stored in test_runs/<id>.json."""

    __test__ = False

    id: str
    started_at: str
    source: Literal["proposal", "approved"]       # the Tester's proposal in review, or approved tests
    tests_version: int
    code_version: int | None = None
    files: list[str]
    status: Literal["passed", "failed", "error"]  # error: nothing ran properly (collection, timeout, runner)
    exit_code: int | None = None
    duration: float = 0.0
    cases: list[TestCaseResult] = Field(default_factory=list)
    requirements: list[RequirementResult] = Field(default_factory=list)
    output: str = ""
    error: str | None = None
    diagnoses: dict[str, FailureDiagnosis] = Field(default_factory=dict)   # nodeid -> Tester diagnosis
    fingerprint: str | None = None                # SHA-256 over the code and test files that ran
    staged: list[str] | None = None               # test files that ran from staging (the rest: approved)
    inputs: dict[str, int] | None = None          # approved requirements and design versions the run checked
    isolation: str | None = None                  # "os-sandbox" or "process" (see sandbox.py); None: older runs

    def count(self, outcome: Outcome) -> int:
        return sum(1 for case in self.cases if case.outcome == outcome)

    @property
    def failures(self) -> list[TestCaseResult]:
        return [case for case in self.cases if case.outcome in ("failed", "error")]

    def case(self, nodeid: str) -> TestCaseResult | None:
        return next((c for c in self.cases if c.nodeid == nodeid), None)

    @property
    def collection_errors(self) -> list[TestCaseResult]:
        return [case for case in self.cases if case.collection_error]

    def summary(self) -> str:
        if self.status == "error" and not self.cases:
            return f"The tests could not run: {self.error or 'see the output'}"
        parts = [f"{self.count('passed')} passed", f"{self.count('failed')} failed"]
        broken = len(self.collection_errors)
        if self.count("error") - broken:
            parts.append(f"{self.count('error') - broken} errors")
        if broken:
            parts.append(f"{broken} file(s) not collected")
        if self.count("skipped"):
            parts.append(f"{self.count('skipped')} skipped")
        return ", ".join(parts)


class TestPlan(BaseModel):
    """What run_tests() would run now, or why it cannot run."""

    __test__ = False

    source: Literal["proposal", "approved"] | None = None
    tests_version: int = 0
    code_version: int | None = None
    files: list[str] = Field(default_factory=list)
    staged: list[str] = Field(default_factory=list)  # files taken from staging; the others are approved
    stale: bool = False                            # the tests were approved or proposed for older code
    blocked: str | None = None


# ---------- what to run ----------

RUNNER_SETUP = ("run scripts/setup.sh in the project folder (or: python3 -m venv .runner-venv && "
                ".runner-venv/bin/pip install -r requirements-runner.txt); scripts/preflight.py checks the setup")


def runner_missing(python: Path) -> str:
    """The message for every action that needs the runner interpreter when it is not installed."""
    return f"the runner environment is missing ({python}): {RUNNER_SETUP}"


def runner_python() -> Path:
    """The isolated interpreter that runs generated code: FINAGENT_RUNNER_PYTHON or .runner-venv."""
    configured = os.environ.get(RUNNER_PYTHON_ENV)
    return Path(configured) if configured else PROJECT_ROOT / ".runner-venv" / "bin" / "python"


def _is_test_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return path.startswith("tests/") and name.startswith("test_") and name.endswith(".py")


def _req_ids(decorators: list[ast.expr]) -> list[str]:
    """IDs of @pytest.mark.req("REQ-001", ...) (also @mark.req) among `decorators`."""
    ids = []
    for node in decorators:
        func = node.func if isinstance(node, ast.Call) else None
        owner = func.value if isinstance(func, ast.Attribute) else None
        if func is not None and func.attr == "req" and (          # pytest.mark.req(...) or mark.req(...)
                (isinstance(owner, ast.Attribute) and owner.attr == "mark")
                or (isinstance(owner, ast.Name) and owner.id == "mark")):
            ids += [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return ids


def tagged_tests(path: str, source: str) -> dict[str, list[str]]:
    """Test ID -> requirement IDs, from the markers of the module (pytestmark), classes and functions.

    Read from the source without importing it, so it also works for a file pytest could not collect."""
    tree = ast.parse(source)
    module = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets):
            module += _req_ids(node.value.elts if isinstance(node.value, (ast.List, ast.Tuple)) else [node.value])
    found: dict[str, list[str]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            found[f"{path}::{node.name}"] = sorted(set(module + _req_ids(node.decorator_list)))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            outer = module + _req_ids(node.decorator_list)
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test"):
                    found[f"{path}::{node.name}::{item.name}"] = sorted(set(outer + _req_ids(item.decorator_list)))
    return found


TEST_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(test\w*)\s*\(", re.MULTILINE)
REQ_TAG = re.compile(r"""\breq\(\s*((?:["']REQ-\d{3}["']\s*,?\s*)+)\)""")


def names_and_tags(source: str) -> tuple[set[str], set[str]]:
    """Test names and requirement IDs of a test file; read from the text when the file does not parse."""
    try:
        tagged = tagged_tests("f", source)
        return {n.split("::")[-1] for n in tagged}, {r for reqs in tagged.values() for r in reqs}
    except (SyntaxError, ValueError):
        tags = {t for m in REQ_TAG.finditer(source) for t in re.findall(r"REQ-\d{3}", m.group(1))}
        return set(TEST_DEF.findall(source)), tags


def file_requirements(source: str) -> list[str]:
    """Every requirement ID a test file tags, even when pytest (or Python) cannot load the file."""
    return sorted(names_and_tags(source)[1])


class RemovedTests(BaseModel):
    """What approving the proposed tests would take away from the approved tests."""
    tests: dict[str, list[str]] = Field(default_factory=dict)   # "file::name" -> its requirement IDs
    uncovered: list[str] = Field(default_factory=list)          # requirements that had a test and would have none


def removed_tests(workspace: Workspace) -> RemovedTests:
    """Approved tests a proposal drops (its file replaces the approved file without them, and no other file has a
    test of that name) and the requirements left without a test. The S1 recording (December 2026) approved a
    proposal that replaced two approved files with shorter ones: 15 approved tests and the only tests of REQ-015
    and REQ-016 were gone, and nothing said so."""
    manifest = workspace.load_manifest()
    approved = {p: (workspace.root / p).read_text(encoding="utf-8") for p in manifest.files
                if _is_test_file(p) and (workspace.root / p).is_file()}
    staged = {p: (workspace.staging_dir / p).read_text(encoding="utf-8") for p in workspace.staged_files()
              if _is_test_file(p) and (workspace.staging_dir / p).is_file()}
    if not staged:
        return RemovedTests()
    final = {**approved, **staged}

    def tags(path: str, source: str) -> dict[str, list[str]]:
        try:
            return {key.split("::", 1)[1]: reqs for key, reqs in tagged_tests(path, source).items()}
        except (SyntaxError, ValueError):
            names, reqs = names_and_tags(source)
            return {name: sorted(reqs) for name in names}

    final_names = {name for path, source in final.items() for name in tags(path, source)}
    final_reqs = {r for path, source in final.items() for reqs in tags(path, source).values() for r in reqs}
    before_reqs = {r for path, source in approved.items() for reqs in tags(path, source).values() for r in reqs}
    gone = {f"{path}::{name}": reqs for path in sorted(set(approved) & set(staged))
            for name, reqs in tags(path, approved[path]).items() if name not in final_names}
    current = {r.id for r in workspace.load_requirements().requirements} if workspace.requirements_path.is_file() \
        else before_reqs
    return RemovedTests(tests=gone, uncovered=sorted((before_reqs - final_reqs) & current))


def planned_tests(workspace: Workspace) -> TestPlan:
    """The tests to run against the approved code.

    While tests are proposed (in review, stale, or a draft being revised) the staged test files are laid over
    the approved ones: exactly the tests the workspace will have once the proposal is approved.
    """
    manifest = workspace.load_manifest()
    code = manifest.artifacts.get("code")
    if manifest.state_of("code") != ArtifactState.APPROVED:
        if code is not None and code.approved_version is not None:
            return TestPlan(blocked=f"Code v{code.version} is being revised in P4; approve it there, then run the "
                                    "tests again.")
        return TestPlan(blocked="The code must be approved in P4 before its tests can run.")
    record = manifest.artifacts.get("tests")
    state = manifest.state_of("tests")
    stale = state == ArtifactState.STALE
    approved = sorted(p for p in manifest.files if _is_test_file(p) and (workspace.root / p).is_file())
    if state in (ArtifactState.IN_REVIEW, ArtifactState.STALE, ArtifactState.DRAFT):
        staged = sorted(p for p in workspace.staged_files() if _is_test_file(p))
        if staged:
            return TestPlan(source="proposal", tests_version=record.version, code_version=code.approved_version,
                            files=sorted(set(approved) | set(staged)), staged=staged, stale=stale)
    if approved:
        return TestPlan(source="approved", tests_version=record.approved_version or record.version,
                        code_version=code.approved_version, files=approved, stale=stale)
    return TestPlan(blocked="There are no tests yet: run the Tester first.")


def _code_files(workspace: Workspace) -> list[str]:
    return sorted(p for p in workspace.load_manifest().files
                  if p.startswith("src/") and p.endswith(".py") and (workspace.root / p).is_file())


def fingerprint(workspace: Workspace, plan: TestPlan) -> str:
    """SHA-256 over the paths and contents of the approved code and the planned test files."""
    digest = hashlib.sha256()
    entries = [(p, workspace.root / p) for p in _code_files(workspace)]
    entries += [(p, (workspace.staging_dir if p in plan.staged else workspace.root) / p) for p in plan.files]
    for path, file in entries:
        digest.update(f"{path}\0{file_sha256(file) if file.is_file() else '-'}\n".encode())
    return digest.hexdigest()


def approved_inputs(workspace: Workspace) -> dict[str, int]:
    """The approved requirements and design versions: a run checks the code against them."""
    manifest = workspace.load_manifest()
    return {name: record.approved_version for name in ("requirements", "design")
            if (record := manifest.artifacts.get(name)) is not None and record.approved_version is not None}


def run_freshness(workspace: Workspace, run: TestRun) -> str | None:
    """None when `run` describes the current code and tests; otherwise why it is outdated.

    A run is also outdated when the approved requirements or design changed after it, even if no code or test
    file changed: its results said nothing about the new versions (runs recorded before this check carry none)."""
    plan = planned_tests(workspace)
    if plan.blocked:
        return plan.blocked
    current = approved_inputs(workspace)
    if run.inputs is not None and run.inputs != current:
        changed = [f"{name} v{run.inputs.get(name)} -> v{current.get(name)}" for name in ("requirements", "design")
                   if run.inputs.get(name) != current.get(name)]
        return f"the approved {' and '.join(c.split(' ')[0] for c in changed)} changed since this run ({', '.join(changed)})"
    if run.code_version != plan.code_version:
        return f"it ran against code v{run.code_version}; the approved code is now v{plan.code_version}"
    if run.source != plan.source or run.tests_version != plan.tests_version:
        what = "proposed" if plan.source == "proposal" else "approved"
        return f"the tests to run are now the {what} tests v{plan.tests_version}"
    if run.fingerprint is None or run.fingerprint != fingerprint(workspace, plan):
        return "the code or test files changed since this run"
    return None


def stale_step(workspace: Workspace) -> str | None:
    """What STALE tests wait for, named like the P5 buttons, or None when they are not stale.

    After a P4 fix the tests are STALE until they go back to review; the header said "Update tests: one of its inputs
    changed" whether they still had to run, still failed, or only waited for Re-submit (December 2026 browser run:
    three fixes in a row, each followed by that line)."""
    if workspace.load_manifest().state_of("tests") != ArtifactState.STALE:
        return None
    plan = planned_tests(workspace)
    if plan.blocked:
        return plan.blocked.rstrip(".")
    run = latest_run(workspace)
    outdated = "there is no test run yet" if run is None else run_freshness(workspace, run)
    if outdated:
        return (f"run the tests against code v{plan.code_version} (Run tests), then re-submit them for review "
                "or run the Tester again")
    if run.status != "passed":
        return (f"the last test run ({run.id}) did not pass ({run.summary()}): open each failure and fix the code "
                "in P4 or revise the test, or re-submit the tests for review as they are")
    return f"the tests passed against code v{plan.code_version} ({run.id}): re-submit them for review"


def approval_block(workspace: Workspace) -> str | None:
    """Why the tests in review cannot be approved yet, or None: the latest run tested exactly the files in review.

    The run is matched by the SHA-256 fingerprint of the files it ran (run_freshness), never by the version number:
    Re-run and a one-test revision replace the proposal under the same version, and Approve stayed enabled on the
    results of the replaced content (December 2026 browser journey: run-009 of a 1-file tests v3, then a 10-file
    tests v3). A failing run still allows approval (the failures can then be fixed in P4); a run that produced no
    results does not."""
    if workspace.load_manifest().state_of("tests") != ArtifactState.IN_REVIEW:
        return None
    plan = planned_tests(workspace)
    if plan.blocked:                                  # e.g. the code is being revised in P4: nothing can run now
        return plan.blocked.rstrip(".")
    run = latest_run(workspace)
    if run is None:
        return "run the tests in review first (Run tests)"
    outdated = run_freshness(workspace, run)
    if outdated:
        return f"the last test run ({run.id}) did not test these files ({outdated}): run the tests again"
    if run.status == "error" and not run.cases:
        return f"the last test run ({run.id}) produced no results ({run.error or 'see its output'}): run it again"
    return None


# ---------- execution ----------

def _copy(workspace: Workspace, base: Path, relpath: str, project: Path) -> None:
    source, reason = _checked(workspace, base, relpath)
    if reason:
        raise TestRunError(f"refused to copy {relpath}: {reason}")
    target = project / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def _build_project(workspace: Workspace, plan: TestPlan, project: Path) -> None:
    """The approved src/ plus the planned test files; nothing else from the workspace."""
    for path in _code_files(workspace):
        _copy(workspace, workspace.root, path, project)
    for path in plan.files:
        _copy(workspace, workspace.staging_dir if path in plan.staged else workspace.root, path, project)
    (project / "pytest.ini").write_text(PYTEST_INI, encoding="utf-8")


def _environment(project: Path, plugin_dir: Path, results: Path, home: Path) -> dict[str, str]:
    """A minimal environment: no API keys, tokens or other inherited secrets."""
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(home),
        "LANG": "C.UTF-8",
        "PYTHONPATH": os.pathsep.join([str(project), str(plugin_dir)]),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "FINAGENT_RESULTS": str(results),
    }


def _execute(python: Path, project: Path, plugin_dir: Path, results: Path, home: Path,
             test_timeout: int, run_timeout: int) -> tuple[int | None, str, list[dict], str | None]:
    command = [str(python), "-m", "pytest", "-q", "-rN", "-p", "finagent_results", "-p", "no:cacheprovider",
               "--continue-on-collection-errors",   # one broken file must not hide the results of the others
               f"--timeout={test_timeout}", "--rootdir", str(project), "tests"]
    command, _ = sandboxed(command, results.parent, python)     # the run folder holds project, plugin and home
    try:
        completed = subprocess.run(command, cwd=project, env=_environment(project, plugin_dir, results, home),
                                   capture_output=True, text=True, timeout=run_timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        return None, output, [], f"the test run took longer than {run_timeout} seconds and was stopped"
    except OSError as exc:
        return None, "", [], f"the runner environment could not start: {exc}"
    output = completed.stdout + (("\n" + completed.stderr) if completed.stderr else "")
    if not results.exists():
        return completed.returncode, output, [], "pytest did not report any results"
    return completed.returncode, output, json.loads(results.read_text(encoding="utf-8")), None


def _requirement_results(workspace: Workspace, cases: list[TestCaseResult]) -> list[RequirementResult]:
    document = workspace.load_requirements()
    titles = {r.id: r.title for r in document.requirements} if document else {}
    ids = list(titles) + sorted({r for c in cases for r in c.requirements if r not in titles})
    results = []
    for rid in ids:
        mine = [c for c in cases if rid in c.requirements]
        passed = sum(1 for c in mine if c.outcome == "passed")
        failed = sum(1 for c in mine if c.outcome in ("failed", "error"))
        status = "untested" if not passed and not failed else "failed" if failed else "passed"
        results.append(RequirementResult(id=rid, title=titles.get(rid), status=status, passed=passed, failed=failed))
    return results


def _workspace_nodeid(nodeid: str, files: list[str]) -> str:
    """pytest may report node IDs relative to the tests/ argument; always use workspace paths."""
    path, sep, rest = nodeid.partition("::")
    if path not in files and f"tests/{path}" in files:
        return f"tests/{path}{sep}{rest}"
    return nodeid


def _next_id(workspace: Workspace) -> str:
    runs = workspace.root / RUNS_DIR
    existing = [p.stem for p in runs.glob("run-*.json")] if runs.is_dir() else []
    numbers = [int(m.group(1)) for s in existing if (m := re.fullmatch(r"run-(\d+)", s))]
    return f"run-{max(numbers, default=0) + 1:03d}"


def _save(workspace: Workspace, run: TestRun) -> None:
    atomic_write_text(workspace.root / RUNS_DIR / f"{run.id}.json", run.model_dump_json(indent=2) + "\n")


def run_tests(workspace: Workspace, activity_log: ActivityLog | None = None, *,
              python: Path | None = None, test_timeout: int = TEST_TIMEOUT_SECONDS,
              run_timeout: int = RUN_TIMEOUT_SECONDS) -> TestRun:
    """Run the planned tests against the approved code in the runner environment. No model call."""
    try:
        with run_lock(workspace.root, "tests"):
            return _run_tests(workspace, activity_log or ActivityLog(workspace.events_path),
                              python or runner_python(), test_timeout, run_timeout)
    except RunLocked as exc:
        raise TestRunError(str(exc)) from exc


_ADDRESS = re.compile(r"\b0x[0-9a-fA-F]{6,}\b")


def stable_message(message: str | None, temp_dir: Path | None = None) -> str | None:
    """A failure message without what changes from run to run: object addresses ("<Service object at 0x1035...>")
    and the temporary run folder. The message reaches the Tester's diagnosis and the feedback, so a volatile one
    made the same failure a different model request every time: recorded answers could not be replayed (found
    replaying the P1-P7 recording, December 2026)."""
    if not message:
        return message
    text = _ADDRESS.sub("0x…", message)
    if temp_dir is not None:
        # longest first: /private/var/... contains /var/...; replacing the short form first left "/privatesrc/..."
        for folder in sorted({str(temp_dir), os.path.realpath(temp_dir)}, key=len, reverse=True):
            text = text.replace(folder + "/project/", "").replace(folder, "<run>")
    return text


def _run_tests(workspace: Workspace, activity_log: ActivityLog, python: Path,
               test_timeout: int, run_timeout: int) -> TestRun:
    plan = planned_tests(workspace)
    if plan.blocked:
        raise TestRunError(plan.blocked)
    if not python.is_file():
        raise TestRunError(runner_missing(python))
    files_fingerprint = fingerprint(workspace, plan)
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    clock = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="finagent-tests-") as temp:
        temp_dir = Path(temp)
        project, plugin_dir, home = temp_dir / "project", temp_dir / "plugin", temp_dir / "home"
        for directory in (project, plugin_dir, home):
            directory.mkdir()
        (plugin_dir / "finagent_results.py").write_text(PLUGIN, encoding="utf-8")
        _build_project(workspace, plan, project)
        isolation = ISOLATION_SANDBOX if sandbox_enabled() else ISOLATION_PROCESS
        exit_code, output, raw, error = _execute(python, project, plugin_dir, temp_dir / "results.json", home,
                                                 test_timeout, run_timeout)
    cases = []
    for item in raw:
        message = stable_message(item.get("message"), temp_dir)
        cases.append(TestCaseResult(
            nodeid=_workspace_nodeid(item["nodeid"], plan.files), outcome=item["outcome"], duration=round(float(item.get("duration") or 0), 3),
            requirements=[r for r in item.get("requirements") or [] if re.match(REQ_ID_PATTERN, r)],
            message=message[-MAX_MESSAGE_CHARS:] if message else None))
    for case in cases:
        if case.collection_error and case.nodeid in plan.files and not case.requirements:
            base = workspace.staging_dir if case.nodeid in plan.staged else workspace.root
            path, refused = _checked(workspace, base, case.nodeid)
            if not refused and path.is_file():
                case.requirements = [r for r in file_requirements(path.read_text(encoding="utf-8", errors="replace"))
                                     if re.match(REQ_ID_PATTERN, r)]
    if error is None and not cases:
        error = "no tests were collected"
    if error is not None and not any(c.outcome != "error" for c in cases):
        status = "error"
    else:
        status = "failed" if any(c.outcome in ("failed", "error") for c in cases) else "passed"
    run = TestRun(id=_next_id(workspace), started_at=started, source=plan.source, tests_version=plan.tests_version,
                  code_version=plan.code_version, files=plan.files, staged=plan.staged, status=status,
                  fingerprint=files_fingerprint, inputs=approved_inputs(workspace),
                  exit_code=exit_code, duration=round(time.monotonic() - clock, 2), cases=cases,
                  requirements=_requirement_results(workspace, cases), output=output[-MAX_OUTPUT_CHARS:],
                  error=error, isolation=isolation)
    _save(workspace, run)
    activity_log.record(event="decision", agent="tester", action=TESTS_RUN, artifact="tests",
                        version=plan.tests_version, refs=[run.id], status=status, observation=run.summary())
    return run


# ---------- stored runs ----------

def list_runs(workspace: Workspace) -> list[str]:
    runs = workspace.root / RUNS_DIR
    if not runs.is_dir():
        return []
    return sorted((p.stem for p in runs.glob("run-*.json") if re.fullmatch(r"run-\d+", p.stem)),
                  key=lambda s: int(s.split("-")[1]))


def load_run(workspace: Workspace, run_id: str) -> TestRun | None:
    if not re.fullmatch(r"run-\d+", run_id):
        return None
    path = workspace.root / RUNS_DIR / f"{run_id}.json"
    if not path.is_file() or path.is_symlink():
        return None
    try:
        return TestRun.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError:
        return None


def latest_run(workspace: Workspace) -> TestRun | None:
    runs = list_runs(workspace)
    return load_run(workspace, runs[-1]) if runs else None


# ---------- diagnosis ----------

def _imported_modules(source: str, known: set[str]) -> list[str]:
    """Module paths of the plan that a test file imports as src.<module>."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    found = []
    for node in ast.walk(tree):
        names = ([node.module] if isinstance(node, ast.ImportFrom) and node.module else
                 [a.name for a in node.names] if isinstance(node, ast.Import) else [])
        for name in names:
            parts = name.split(".")
            if parts[0] == "src" and len(parts) >= 2 and f"src/{parts[1]}.py" in known:
                found.append(f"src/{parts[1]}.py")
    return list(dict.fromkeys(found))


def _test_source(workspace: Workspace, run: TestRun, path: str) -> str | None:
    staged = path in run.staged if run.staged is not None else run.source == "proposal"
    base = workspace.staging_dir if staged else workspace.root
    source, reason = _checked(workspace, base, path)
    return source.read_text(encoding="utf-8") if not reason and source.is_file() else None


def _bug_report(workspace: Workspace, run: TestRun, path: str) -> str:
    """The bug report, when the failing test is a proposed reproducing test of the active bug request. S3 Treasury
    run (2026-12-07): without it the Tester judged a reproducing test against the approved requirements alone,
    called it wrong ("rewrite_test") and it was sent back although it failed exactly as the bug report said."""
    from finagent.orchestrator import maintenance   # maintenance imports this module
    record = maintenance.active_request(workspace)
    if record is None or not maintenance.reproduce_first(workspace, record):
        return ""
    if run.source != "proposal" or path not in (run.staged or []):
        return ""
    return (f"\n\n## Bug report (change request {record.id})\n{record.request}\n\n"
            "This test is a reproducing test of the bug report: it is expected to fail on the current code until the "
            "Developer fixes the bug. If it fails the way the bug report describes, route it to the developer; route "
            "it to rewrite_test only if it fails for another reason.")


def diagnose_failure(workspace: Workspace, runner: AgentRunner, run_id: str, nodeid: str,
                     activity_log: ActivityLog | None = None) -> FailureDiagnosis:
    """Ask the Tester to diagnose one failing test of a stored run (one model call)."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    run = load_run(workspace, run_id)
    if run is None:
        raise TestRunError(f"test run {run_id} does not exist")
    case = run.case(nodeid)
    if case is None or case.outcome not in ("failed", "error"):
        raise TestRunError(f"{nodeid} did not fail in {run_id}")
    outdated = run_freshness(workspace, run)
    if outdated:
        raise TestRunError(f"{run_id} is outdated ({outdated}); run the tests again first")
    model = workspace.load_design()
    known = {c.module_path for c in model.classes} if model else set()
    test_source = _test_source(workspace, run, case.file)
    modules = _imported_modules(test_source, known) if test_source else []
    failure = (f"{case.nodeid} ({case.outcome}; requirements: {', '.join(case.requirements) or 'none'})\n"
               f"{case.message or run.output[-MAX_MESSAGE_CHARS:]}")
    if test_source is not None:
        failure += f"\n\n## Test file {case.file} ({run.source})\n{test_source}"
    failure += _bug_report(workspace, run, case.file)
    try:
        pack = ContextBuilder(workspace).for_tester_diagnosis(failure=failure, modules=modules)
    except ContextError as exc:
        raise TestRunError(f"could not prepare the diagnosis: {exc}") from exc
    result = runner.run(agent_spec("tester", "diagnose"),
                        "Diagnose this failing test and route the fix.", context=pack.render())
    if result.status != "final":
        problem = "; ".join(result.questions) if result.status == "ask_user" else result.error
        raise TestRunError(f"the Tester could not diagnose {nodeid}: {problem or result.status}")
    try:
        diagnosis = FailureDiagnosis.model_validate(result.result)
    except ValidationError as exc:
        raise TestRunError(f"the Tester's diagnosis is invalid: {exc.errors()[0]['msg']}") from exc
    run = load_run(workspace, run_id) or run           # another diagnosis may have been stored meanwhile
    run.diagnoses[nodeid] = diagnosis
    _save(workspace, run)
    activity_log.record(event="decision", agent="tester", action=FAILURE_DIAGNOSED, artifact="tests",
                        run_id=result.run_id, refs=[run_id, nodeid], status=diagnosis.route,
                        observation=diagnosis.diagnosis)
    return diagnosis


def resubmit_stale_tests(workspace: Workspace, activity_log: ActivityLog | None = None) -> int:
    """STALE -> IN_REVIEW: the same tests go back to review after a run against the new code. No model call.

    Refused unless the latest run is current (it ran exactly these tests against exactly this code).
    """
    activity_log = activity_log or ActivityLog(workspace.events_path)
    try:
        with run_lock(workspace.root, "tests"):
            manifest = workspace.load_manifest()
            if manifest.state_of("tests") != ArtifactState.STALE:
                raise TestRunError("the tests are not stale; there is nothing to re-submit")
            run = latest_run(workspace)
            reason = "there is no test run yet" if run is None else run_freshness(workspace, run)
            if reason:
                raise TestRunError(f"run the tests against the current code first ({reason})")
            record = manifest.submit_for_review("tests")
            workspace.save_manifest(manifest)
            activity_log.record(event="decision", agent="developer", action="submit_for_review", artifact="tests",
                                version=record.version, refs=[run.id], status="resubmitted_after_code_change",
                                observation=f"re-submitted after {run.id}: {run.summary()}")
            return record.version
    except RunLocked as exc:
        raise TestRunError(str(exc)) from exc


def failure_line(case: TestCaseResult) -> str:
    """The most telling line of a failure: pytest's first 'E' line, else the last non-empty line."""
    lines = [ln.strip() for ln in (case.message or "").splitlines() if ln.strip()]
    errors = [ln[1:].strip() for ln in lines if ln.startswith("E ")]
    return (errors[0] if errors else lines[-1] if lines else case.outcome)[:300]


def failure_feedback(run: TestRun, note: str = "") -> str:
    """Feedback for the Tester when the developer sends failing tests back (used as the reject comment)."""
    lines = [note.strip()] if note.strip() else []
    lines.append(f"Test run {run.id} of the proposed tests: {run.summary()}.")
    for case in run.failures:
        lines.append(f"- {case.nodeid} {case.outcome}: {failure_line(case)}")
        diagnosis = run.diagnoses.get(case.nodeid)
        if diagnosis is not None:
            lines.append(f"  Diagnosis ({diagnosis.route}): {diagnosis.diagnosis}")
    outside = sorted({case.nodeid.split("::")[0] for case in run.failures} - set(run.staged or []))
    if run.source == "proposal" and outside:
        # Without this the Tester kept adding new files around an approved file it never replaced, and the same
        # failures came back round after round (S1 recording, December 2026: 15 rounds).
        lines.append(f"{OUTSIDE_PROPOSAL_NOTE}: {', '.join(outside)}. A failure in such a "
                     "file stays until your proposal includes a corrected complete version of that file (it replaces "
                     "the approved file when the tests are approved); keep its other tests.")
    return "\n".join(lines)[:MAX_MESSAGE_CHARS]

