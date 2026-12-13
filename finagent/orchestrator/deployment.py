"""P6 Deployment (blueprint sections 05, 07 and 12): a way to run the approved, tested app outside FinAgent.

prepare_deployment()   the Developer fills the deployment templates from the approved code and design
                       (deterministic, no model call): deploy/run.sh, deploy/streamlit_app.py (a Streamlit app's start
                       file, also the main file on Streamlit hosting), deploy/requirements.txt (pinned),
                       deploy/.env.example and deploy/README.md are staged, deploy_check runs on them, and the package
                       goes IN_REVIEW. Requires approved design, code and tests, and a passing current P5 run.
deploy_check()         entry point exists and starts the app, every third-party import is pinned and allowed, every
                       environment variable the code reads is in .env.example (without secret values), and the
                       design's components all run on a deployment node.
smoke_test()           starts the package from deploy/run.sh in a temporary copy inside the OS sandbox (localhost
                       only, no home-folder reads, no API keys), checks the health URL and that the page renders
                       without an exception (or, for a script, exit code 0), then stops it. Stored in deploy_runs/.
approval_block()       the package can be approved only after a passing smoke test of exactly the files in review;
                       each approval is a git baseline: a release.
releases() / export_package() / verify_export()
                       every approved release (from the baselines); a self-contained zip of a release in exports/
                       (no .env, data, logs or history); and its verification: installed from scratch in a clean
                       folder (fresh virtual environment, pip install of the pinned requirements) and started from
                       run.sh in the sandbox, without FinAgent's workspace or environments.
launch_local() / deployment_status() / stop_local() / cleanup_local()
                       the developer's local deployment of the approved release, or of an earlier one (rollback): a
                       copy in runtime/app (git-ignored; its data/ folder is kept across launches and versions),
                       started in the sandbox on 127.0.0.1, health checked, stopped, cleaned up; a process that died is
                       detected and its record cleared. Nothing is ever published beyond this computer.
Every step is recorded in the activity log (deployment_history()); approved artifacts never change when a step fails.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace, atomic_write_text, file_sha256
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.orchestrator import OrchestratorError
from finagent.orchestrator.run_lock import RunLocked, run_lock
from finagent.orchestrator.sandbox import ISOLATION_PROCESS, ISOLATION_SANDBOX, sandbox_enabled, sandboxed
from finagent.orchestrator.test_run import PROJECT_ROOT, latest_run, run_freshness, runner_missing, runner_python

ARTIFACT = "deployment"
RUN_SH, REQUIREMENTS_TXT, ENV_EXAMPLE, README = ("deploy/run.sh", "deploy/requirements.txt", "deploy/.env.example",
                                                 "deploy/README.md")
DEPLOY_FILES = (RUN_SH, REQUIREMENTS_TXT, ENV_EXAMPLE, README)   # every package
LAUNCHER = "deploy/streamlit_app.py"    # a Streamlit app's start file: run.sh and Streamlit hosting both use it
PACKAGE_FILES = (*DEPLOY_FILES, LAUNCHER)
SMOKE_RUNS_DIR = "deploy_runs"          # smoke test and export records (committed with the baselines, like test_runs/)
EXPORTS_DIR = "exports"                 # exported packages (git-ignored build output)
RUNTIME_DIR = "runtime"                 # the local deployment: app copy, data, log and state (git-ignored)
STATE_FILE = "deployment.json"
DEFAULT_PORT = 8501
PORT_RANGE = range(8501, 8600)
HEALTH_PATH = "/_stcore/health"
START_TIMEOUT_SECONDS = 90              # the app must answer its health URL within this time
RENDER_TIMEOUT_SECONDS = 120            # the page render check (Streamlit AppTest)
SCRIPT_TIMEOUT_SECONDS = 60             # a script app must finish its self-check within this time
STOP_TIMEOUT_SECONDS = 15
INSTALL_TIMEOUT_SECONDS = 900           # a clean `pip install` of the pinned requirements (export verification)
MAX_LOG_CHARS = 6000
ALLOWED_PACKAGES = {"streamlit": "streamlit", "requests": "requests"}   # import name -> distribution (blueprint)
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", re.IGNORECASE)
RUNNER_REQUIREMENTS = PROJECT_ROOT / "requirements-runner.txt"

AppKind = Literal["streamlit", "script"]


class DeploymentError(OrchestratorError):
    """A P6 step cannot run now (gate closed, nothing to check, app not running ...)."""


class LaunchFailed(DeploymentError):
    """The app was started but never became healthy (it was stopped again)."""

    def __init__(self, message: str, version: int, baseline: int | None, output: str = "") -> None:
        super().__init__(message)
        self.version, self.baseline, self.output = version, baseline, output


# ---------- reading the approved code ----------

def code_sources(workspace: Workspace) -> dict[str, str]:
    """The approved src/ modules (path -> source)."""
    src = workspace.root / "src"
    if not src.is_dir():
        return {}
    return {p.relative_to(workspace.root).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(src.rglob("*.py")) if "__pycache__" not in p.parts and p.is_file()}


def _parse(source: str) -> ast.Module | None:
    try:
        return ast.parse(source)
    except SyntaxError:
        return None


def _runs_when_executed(tree: ast.Module) -> bool:
    """True when running the module does something: `if __name__ == "__main__":` or a top-level call."""
    for node in tree.body:
        if isinstance(node, ast.If) and "__main__" in ast.unparse(node.test) and "__name__" in ast.unparse(node.test):
            return True
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            return True
    return False


def _top_imports(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def find_entry(sources: dict[str, str]) -> tuple[str | None, AppKind | None, str | None]:
    """(entry module, kind, problem). A Streamlit app's entry imports streamlit and starts the page when run;
    otherwise a module that runs when executed (`if __name__ == "__main__":`) is a script entry."""
    trees = {path: tree for path, source in sources.items() if (tree := _parse(source)) is not None}
    streamlit = [p for p, t in trees.items() if "streamlit" in _top_imports(t)]
    runnable = [p for p, t in trees.items() if _runs_when_executed(t)]
    if streamlit:
        candidates = [p for p in streamlit if p in runnable]
        if len(candidates) == 1:
            return candidates[0], "streamlit", None
        if not candidates:
            return None, None, (f"{', '.join(streamlit)} import(s) streamlit but nothing starts the page when it "
                                "runs: add `if __name__ == \"__main__\": main()` to the app module")
        return None, None, f"more than one module could start the app: {', '.join(candidates)}"
    if len(runnable) == 1:
        return runnable[0], "script", None
    if not runnable:
        return None, None, "no module starts the app when it runs (no `if __name__ == \"__main__\":` block)"
    return None, None, f"more than one module could start the app: {', '.join(runnable)}"


def runner_pins() -> dict[str, str]:
    """Pinned versions of the allowed packages, as installed in the runner environment (requirements-runner.txt)."""
    pins: dict[str, str] = {}
    if RUNNER_REQUIREMENTS.is_file():
        for line in RUNNER_REQUIREMENTS.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r"\s*([A-Za-z0-9_.-]+)\s*==\s*([^\s#]+).*", line)
            if match:
                pins[match.group(1).lower()] = match.group(2)
    return pins


def third_party_imports(sources: dict[str, str]) -> set[str]:
    """Top-level imports that are neither the standard library nor the app's own modules."""
    local = {"src"} | {Path(p).stem for p in sources}
    found: set[str] = set()
    for source in sources.values():
        tree = _parse(source)
        if tree is not None:
            found |= {name for name in _top_imports(tree)
                      if name not in sys.stdlib_module_names and name not in local and name != "__future__"}
    return found


def environment_variables(sources: dict[str, str]) -> list[str]:
    """Names the code reads with os.getenv("X"), os.environ.get("X") or os.environ["X"]."""
    names: set[str] = set()
    for source in sources.values():
        tree = _parse(source)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str):
                func = ast.unparse(node.func)
                if func.endswith("getenv") or func.endswith("environ.get"):
                    names.add(node.args[0].value)
            elif isinstance(node, ast.Subscript) and ast.unparse(node.value).endswith("environ") \
                    and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                names.add(node.slice.value)
    return sorted(names)


# ---------- the templates ----------

def required_files(kind: AppKind | None) -> tuple[str, ...]:
    return PACKAGE_FILES if kind == "streamlit" else DEPLOY_FILES


def _launcher(project: str, entry: str) -> str:
    return f'''"""Start {project} with Streamlit. Generated by FinAgent Studio (P6 Deployment).

Used by deploy/run.sh, and as the main file on a Streamlit hosting service (main file path: {LAUNCHER}).
It puts the project folder on the import path, so the app's `from src.<module> import ...` works anywhere.
"""
import runpy
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))
runpy.run_path(str(PROJECT / "{entry}"), run_name="__main__")
'''


def _run_sh(project: str, entry: str, kind: AppKind) -> str:
    start = (f'exec "$PYTHON" -m streamlit run {LAUNCHER} --server.address "$APP_HOST" --server.port "$APP_PORT" \\\n'
             '    --server.headless true --browser.gatherUsageStats false'
             if kind == "streamlit" else f'exec "$PYTHON" {entry} "$@"')
    where = ('echo "Starting on http://$APP_HOST:$APP_PORT (press Ctrl+C to stop)"\n'
             if kind == "streamlit" else "")
    address = ('APP_HOST="${APP_HOST:-127.0.0.1}"\n'
               f'APP_PORT="${{APP_PORT:-{DEFAULT_PORT}}}"\n' if kind == "streamlit" else "")
    choose = "; APP_HOST / APP_PORT choose the address" if kind == "streamlit" else ""
    return f"""#!/usr/bin/env bash
# Start {project}. Generated by FinAgent Studio (P6 Deployment) from the approved code.
# Usage, from any folder:   bash deploy/run.sh
# The first start creates .venv in the project folder and installs deploy/requirements.txt (needs internet).
# APP_PYTHON=<python with the requirements installed> skips that step{choose}.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then set -a; . ./.env; set +a; fi
{address}if [ -n "${{APP_PYTHON:-}}" ]; then
    PYTHON="$APP_PYTHON"
else
    if [ ! -f .venv/.requirements-installed ]; then
        echo "First start: creating .venv and installing deploy/requirements.txt ..."
        python3 -m venv .venv
        .venv/bin/python -m pip install --quiet -r deploy/requirements.txt
        touch .venv/.requirements-installed
    fi
    PYTHON=.venv/bin/python
fi
export PYTHONPATH="$PWD${{PYTHONPATH:+:$PYTHONPATH}}"
{where}{start}
"""


def _requirements_txt(packages: dict[str, str]) -> str:
    lines = ["# Runtime dependencies of the generated app (pinned to the versions it was tested with)."]
    lines += [f"{name}=={version}" if version else name for name, version in sorted(packages.items())]
    if not packages:
        lines.append("# none: the app uses the Python standard library only")
    return "\n".join(lines) + "\n"


def _env_example(variables: list[str], kind: AppKind) -> str:
    lines = ["# Copy to .env in the project folder and adjust. Never commit .env.",
             "# Address of the app (127.0.0.1: only this computer can open it).",
             "APP_HOST=127.0.0.1", f"APP_PORT={DEFAULT_PORT}"] if kind == "streamlit" else \
        ["# Copy to .env in the project folder and adjust. Never commit .env."]
    if variables:
        lines.append("# Read by the app:")
        lines += [f"{name}=" for name in variables]
    return "\n".join(lines) + "\n"


def _readme(workspace: Workspace, entry: str, kind: AppKind, packages: dict[str, str],
            variables: list[str]) -> str:
    requirements = workspace.load_requirements()
    model = workspace.load_design()
    project = workspace.project
    lines = [f"# {project}", "",
             "Generated by FinAgent Studio from approved requirements, design, code and tests.", ""]
    if requirements is not None:
        lines += ["## What it does", ""]
        lines += [f"- {r.id}: {r.title}" for r in requirements.requirements]
        lines.append("")
    lines += ["## Requirements", "", "- macOS or Linux with Python 3.11 or newer (`python3`)",
              "- Internet access on the first start only (to install: "
              + (", ".join(f"{n} {v}" for n, v in sorted(packages.items())) or "nothing") + ")", "",
              "## Start", "", "From the project folder (the folder that contains `src/` and `deploy/`):", "",
              "```bash", "bash deploy/run.sh", "```", ""]
    if kind == "streamlit":
        lines += [f"Then open http://127.0.0.1:{DEFAULT_PORT} in your browser. Only this computer can open it.",
                  f"Another port: `APP_PORT=8502 bash deploy/run.sh`.",
                  f"Health check: http://127.0.0.1:{DEFAULT_PORT}{HEALTH_PATH} answers `ok` while the app runs.", ""]
    lines += ["## Stop", "", "Press Ctrl+C in the terminal where it runs.", "", "## Configuration", "",
              "Optional: copy `deploy/.env.example` to `.env` in the project folder and edit it; `run.sh` reads it.",
              "Never put real keys or passwords in `.env.example` or commit `.env`."]
    if variables:
        lines.append(f"The app reads: {', '.join(variables)}.")
    if kind == "streamlit":
        lines += ["", "## Hosting on a Streamlit-compatible service (optional)", "",
                  "The package is ready for a service that runs Streamlit apps from a Git repository, such as "
                  "Streamlit Community Cloud. Publishing makes the app reachable from the internet: do it only "
                  "when you mean to.", "",
                  "1. Put this folder (as exported, with `.gitignore`) in its own Git repository; a private "
                  "repository is fine.",
                  f"2. Create the app on the service: main file path `{LAUNCHER}`; dependencies come from "
                  "`requirements.txt`; choose Python 3.11 or newer.",
                  "3. Enter any settings from `.env.example` in the service's secrets or environment settings, "
                  "never in the repository.",
                  "4. Files the app writes (for example under `data/`) are usually lost when a hosted app restarts "
                  "or is redeployed. Keep a copy of important data, or use local deployment for data you need "
                  "to keep."]
    lines += ["", "## Files", "", f"- `{entry}`: entry point"]
    if kind == "streamlit":
        lines.append(f"- `{LAUNCHER}`: starts the app (used by `run.sh` and by hosting services)")
    lines += ["- `src/`: one module per design class",
              "- `tests/`: generated tests (`python -m pytest tests` with pytest installed)"]
    if model is not None and (model.components or model.deployment):
        lines += ["", "## Architecture (from the approved design)", ""]
        lines += [f"- {c.name} ({c.id})" + (f": {c.description}" if c.description else "") for c in model.components]
        for node in model.deployment:
            names = [c.name for c in model.components if c.id in node.runs]
            lines.append(f"- Runs on {node.name} ({node.id}): {', '.join(names) or 'nothing'}")
    return "\n".join(lines) + "\n"


def build_package(workspace: Workspace) -> dict[str, str]:
    """The deployment files for the approved code (path -> content). Raises DeploymentError when the code has no
    usable entry point."""
    sources = code_sources(workspace)
    if not sources:
        raise DeploymentError("there is no approved code in src/")
    entry, kind, problem = find_entry(sources)
    if entry is None or kind is None:
        raise DeploymentError(f"the app has no usable entry point: {problem}")
    pins = runner_pins()
    packages = {ALLOWED_PACKAGES[name]: pins.get(ALLOWED_PACKAGES[name], "")
                for name in third_party_imports(sources) if name in ALLOWED_PACKAGES}
    variables = environment_variables(sources)
    files = {
        RUN_SH: _run_sh(workspace.project, entry, kind),
        REQUIREMENTS_TXT: _requirements_txt(packages),
        ENV_EXAMPLE: _env_example(variables, kind),
        README: _readme(workspace, entry, kind, packages, variables),
    }
    if kind == "streamlit":
        files[LAUNCHER] = _launcher(workspace.project, entry)
    return files


# ---------- deploy_check ----------

class DeployCheck(BaseModel):
    ok: bool
    problems: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    entry: str | None = None
    kind: AppKind | None = None
    packages: dict[str, str] = Field(default_factory=dict)
    variables: list[str] = Field(default_factory=list)


def package_files(workspace: Workspace, source: Literal["review", "approved"] | None = None) -> dict[str, str]:
    """The deployment files in review (staged) or approved (deploy/); by default the ones in review if any."""
    staged = set(workspace.staged_files())
    if source is None:
        source = "review" if any(p in staged for p in PACKAGE_FILES) else "approved"
    base = workspace.staging_dir if source == "review" else workspace.root
    return {p: (base / p).read_text(encoding="utf-8") for p in PACKAGE_FILES if (base / p).is_file()}


def deploy_check(workspace: Workspace, files: dict[str, str] | None = None) -> DeployCheck:
    """Compare the deployment files with the approved code and design (blueprint tool deploy_check)."""
    files = package_files(workspace) if files is None else files
    sources = code_sources(workspace)
    problems: list[str] = []
    warnings: list[str] = []
    entry, kind, problem = find_entry(sources)
    if problem:
        problems.append(f"entry point: {problem}")
    missing = [p for p in required_files(kind) if p not in files]
    if missing:
        problems.append(f"missing deployment file(s): {', '.join(missing)}")
    run_sh = files.get(RUN_SH, "")
    if entry and run_sh:
        if not run_sh.startswith("#!"):
            problems.append(f"{RUN_SH} does not start with a shebang line")
        if kind == "streamlit":
            if f"streamlit run {LAUNCHER}" not in run_sh:
                problems.append(f"{RUN_SH} does not start the app with `streamlit run {LAUNCHER}`")
            if LAUNCHER in files and f'"{entry}"' not in files[LAUNCHER]:
                problems.append(f"{LAUNCHER} does not start the entry point {entry}")
        elif entry not in run_sh:
            problems.append(f"{RUN_SH} does not start the entry point {entry}")
    listed = {m.group(1).lower(): m.group(2) or "" for line in files.get(REQUIREMENTS_TXT, "").splitlines()
              if (m := re.fullmatch(r"\s*([A-Za-z0-9_.-]+)\s*(?:==\s*(\S+))?\s*", line))}
    imports = third_party_imports(sources)
    for name in sorted(imports):
        if name not in ALLOWED_PACKAGES:
            problems.append(f"the code imports {name}, which is not an allowed package "
                            f"({', '.join(sorted(ALLOWED_PACKAGES))} and the standard library)")
        elif ALLOWED_PACKAGES[name] not in listed:
            problems.append(f"the code imports {name} but {REQUIREMENTS_TXT} does not list it")
        elif not listed[ALLOWED_PACKAGES[name]]:
            warnings.append(f"{REQUIREMENTS_TXT} does not pin a version of {ALLOWED_PACKAGES[name]}")
    unused = sorted(set(listed) - {ALLOWED_PACKAGES.get(n, n) for n in imports})
    if unused:
        warnings.append(f"{REQUIREMENTS_TXT} lists package(s) the code does not import: {', '.join(unused)}")
    variables = environment_variables(sources)
    env_lines = {line.split("=", 1)[0].strip(): line.split("=", 1)[1].strip()
                 for line in files.get(ENV_EXAMPLE, "").splitlines()
                 if "=" in line and not line.lstrip().startswith("#")}
    for name in variables:
        if name not in env_lines:
            problems.append(f"the code reads {name} but {ENV_EXAMPLE} does not list it")
    for name, value in env_lines.items():
        if SECRET_NAME.search(name) and value:
            problems.append(f"{ENV_EXAMPLE} must not contain a value for {name}")
    model = workspace.load_design()
    if model is not None:
        deployed = {c for node in model.deployment for c in node.runs}
        if model.components and not model.deployment:
            warnings.append("the design has components but no deployment node")
        for component in model.components:
            if model.deployment and component.id not in deployed:
                problems.append(f"component {component.id} ({component.name}) runs on no deployment node")
            if "streamlit" in f"{component.id} {component.name}".lower() and kind not in (None, "streamlit"):
                problems.append(f"the design has a Streamlit component ({component.id}) but the app is not "
                                "started with Streamlit")
        if kind == "streamlit" and model.components and not any(
                "streamlit" in f"{c.id} {c.name} {c.description or ''}".lower() or "ui" in c.id.lower()
                for c in model.components):
            warnings.append("the app is a Streamlit page but no design component describes the user interface")
    return DeployCheck(ok=not problems, problems=problems, warnings=warnings, entry=entry, kind=kind,
                       packages={n: v for n, v in listed.items()}, variables=variables)


# ---------- the gate ----------

def tested_code_block(workspace: Workspace) -> str | None:
    """Why the app cannot be deployed yet (inputs not approved, or no passing P5 run of the current code and
    tests), or None."""
    manifest = workspace.load_manifest()
    blocking = manifest.blocking_inputs(ARTIFACT)
    if blocking:
        return f"approve first: {', '.join(blocking)}"
    run = latest_run(workspace)
    if run is None:
        return "run the approved tests in P5 Testing first"
    outdated = run_freshness(workspace, run)
    if outdated:
        return f"the last test run ({run.id}) is outdated: {outdated}; run the tests again in P5 Testing"
    if run.source != "approved":
        return f"the last test run ({run.id}) ran the proposed tests; run the approved tests in P5 Testing"
    if run.status == "error" and not run.cases:
        return (f"the last test run ({run.id}) produced no results ({run.error or 'see its output'}); "
                "run the tests again in P5 Testing")
    if run.status != "passed":
        return (f"the last test run ({run.id}) did not pass ({run.summary()}); in P5 Testing, open each failure "
                "and fix the code in P4 or revise the test, then run the tests again")
    return None


# ---------- prepare (stage the package for review) ----------

class PrepareOutcome(BaseModel):
    status: Literal["in_review", "failed"]
    version: int
    staged: list[str] = Field(default_factory=list)
    check: DeployCheck | None = None
    error: str | None = None
    kept: str | None = None


def _staged_deploy(workspace: Workspace) -> list[str]:
    return [p for p in workspace.staged_files() if p.startswith("deploy/")]


def prepare_deployment(workspace: Workspace, activity_log: ActivityLog | None = None) -> PrepareOutcome:
    """Stage the deployment package for the approved, tested code and put it IN_REVIEW (no model call)."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    try:
        with run_lock(workspace.root, ARTIFACT):
            return _prepare(workspace, activity_log)
    except RunLocked as exc:
        raise DeploymentError(str(exc)) from exc


def _prepare(workspace: Workspace, activity_log: ActivityLog) -> PrepareOutcome:
    block = tested_code_block(workspace)
    if block:
        raise DeploymentError(f"cannot prepare the deployment: {block}")
    _ensure_ignored(workspace)        # runtime/ and exports/ never enter a baseline (older workspaces)
    manifest = workspace.load_manifest()
    state = manifest.state_of(ARTIFACT)
    record = manifest.artifacts.get(ARTIFACT)
    previous = ((state, record.version, dict(record.based_on))
                if record is not None and state in (ArtifactState.APPROVED, ArtifactState.STALE,
                                                    ArtifactState.IN_REVIEW) else None)
    pending = {p: (workspace.staging_dir / p).read_text(encoding="utf-8") for p in _staged_deploy(workspace)}
    if state == ArtifactState.IN_REVIEW:
        workspace.discard_staged(list(pending))
        manifest.reject(ARTIFACT)
    elif state != ArtifactState.DRAFT:
        manifest.start_draft(ARTIFACT)
    workspace.save_manifest(manifest)
    version = manifest.artifacts[ARTIFACT].version

    try:
        files = build_package(workspace)
        staged = [workspace.stage(path, content) for path, content in files.items()]
        check = deploy_check(workspace, files)
    except DeploymentError as exc:
        return _failed(workspace, activity_log, version, previous, pending, str(exc))
    activity_log.record(event="decision", agent="developer", action="deploy_check", artifact=ARTIFACT,
                        version=version, ok=check.ok, status="passed" if check.ok else "failed",
                        observation="; ".join(check.problems + check.warnings) or "all checks passed")
    if not check.ok:
        workspace.discard_staged(_staged_deploy(workspace))
        return _failed(workspace, activity_log, version, previous, pending,
                       "deploy_check failed: " + "; ".join(check.problems), check)
    manifest = workspace.load_manifest()
    manifest.submit_for_review(ARTIFACT)
    workspace.save_manifest(manifest)
    activity_log.record(event="decision", agent="orchestrator", action="submit_for_review", artifact=ARTIFACT,
                        version=version, observation=", ".join(staged))
    return PrepareOutcome(status="in_review", version=version, staged=staged, check=check)


def _failed(workspace: Workspace, activity_log: ActivityLog, version: int, previous: tuple | None,
            pending: dict[str, str], reason: str, check: DeployCheck | None = None) -> PrepareOutcome:
    """Put back what existed (approved package, or the proposal in review), or record FAILED for a first draft."""
    workspace.discard_staged(_staged_deploy(workspace))
    manifest = workspace.load_manifest()
    kept = None
    if previous is not None and manifest.state_of(ARTIFACT) == ArtifactState.DRAFT:
        state, old_version, based_on = previous
        for path, content in pending.items():
            workspace.stage(path, content)
        record = manifest.withdraw_draft(ARTIFACT, state, old_version, based_on=based_on)
        kept = (f"the deployment v{record.version} in review is unchanged" if record.state == ArtifactState.IN_REVIEW
                else f"deployment v{record.version} is {record.state.value} again, unchanged")
        workspace.save_manifest(manifest)
        activity_log.record(event="decision", agent="orchestrator", action="run_failed_restored", artifact=ARTIFACT,
                            version=record.version, error=reason[:300], observation=kept)
    else:
        manifest.fail(ARTIFACT, reason)
        workspace.save_manifest(manifest)
        activity_log.record(event="decision", agent="orchestrator", action="fail", artifact=ARTIFACT,
                            version=version, error=reason[:300])
    return PrepareOutcome(status="failed", version=version, error=reason, check=check, kept=kept)


# ---------- running a package (smoke test, export verification, local deployment) ----------

def _answers(port: int) -> bool:
    """Something already accepts connections on this port, over IPv4 or IPv6 (S3 run, 2026-12-07: Studio on *:8501
    and a launched app on 127.0.0.1:8501 at the same time)."""
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as client:
                client.settimeout(0.3)
                if client.connect_ex((host, port)) == 0:
                    return True
        except OSError:
            continue
    return False


def _free_port(preferred: int = DEFAULT_PORT) -> int:
    for port in [preferred, *PORT_RANGE]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # like the app's server: TIME_WAIT is free
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
        if not _answers(port):            # a dual-stack server on all IPv6 addresses does not block the bind above
            return port
    raise DeploymentError(f"no free port between {PORT_RANGE.start} and {PORT_RANGE.stop - 1}")


def _environment(home: Path, port: int, python: Path | None) -> dict[str, str]:
    """Minimal environment: no API keys or other inherited secrets. With `python`, run.sh uses that interpreter
    (APP_PYTHON); without it, run.sh uses the package's own .venv."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "LANG": "C.UTF-8",
           "APP_HOST": "127.0.0.1", "APP_PORT": str(port), "PYTHONDONTWRITEBYTECODE": "1",
           "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false"}
    if python is not None:
        env["APP_PYTHON"] = str(python)
    return env


def _write_project(sources: dict[str, str], files: dict[str, str], project: Path) -> None:
    """The app's src/ and deployment files in `project` (replacing earlier ones); everything else there (data/) stays.
    Never .env, never anything else of the workspace."""
    for folder in ("src", "deploy"):
        if (project / folder).exists():
            shutil.rmtree(project / folder)
    for path, content in {**sources, **files}.items():
        atomic_write_text(project / path, content)
    if (project / RUN_SH).is_file():
        (project / RUN_SH).chmod(0o755)


def _health(port: int, timeout: float = 3.0) -> str | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{HEALTH_PATH}", timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace").strip()
    except OSError:
        return None


def _page_served(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
            return 'id="root"' in response.read().decode("utf-8", errors="replace")
    except OSError:
        return False


def _wait_healthy(process: subprocess.Popen, port: int, timeout: float) -> str | None:
    """The health answer once the app is up, or None when it stopped or did not answer in time."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return None
        answer = _health(port)
        if answer is not None:
            return answer
        time.sleep(0.5)
    return None


def _stop_group(process_or_pid: subprocess.Popen | int) -> None:
    """Stop the app and everything it started (its own process group): SIGTERM, then SIGKILL after a grace period."""
    pid = process_or_pid.pid if isinstance(process_or_pid, subprocess.Popen) else process_or_pid
    try:
        os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.monotonic() + STOP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if isinstance(process_or_pid, subprocess.Popen):
            if process_or_pid.poll() is not None:
                break
        elif not _alive(pid):
            break
        time.sleep(0.2)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    if isinstance(process_or_pid, subprocess.Popen):
        try:
            process_or_pid.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:   # a finished child that was never waited for (zombie) does not count
        finished, _ = os.waitpid(pid, os.WNOHANG)
        return finished == 0
    except ChildProcessError:
        return True


RENDER_CHECK = """import json, sys
from streamlit.testing.v1 import AppTest
at = AppTest.from_file(sys.argv[1], default_timeout=float(sys.argv[2]))
at.run()
print(json.dumps({"exceptions": [str(e.value) for e in at.exception], "errors": [str(e.value) for e in at.error],
                  "title": [str(t.value) for t in at.title]}))
"""


class SmokeCheck(BaseModel):
    name: str
    ok: bool
    detail: str = ""


class SmokeRun(BaseModel):
    """One run of a deployment package, stored in deploy_runs/<id>.json: a smoke test of the package in review (or
    approved), or the verification of an exported package installed in a clean environment."""

    id: str
    kind: Literal["smoke", "export"] = "smoke"
    started_at: str
    source: Literal["review", "approved"]
    deployment_version: int
    code_version: int | None = None
    release_baseline: int | None = None
    status: Literal["passed", "failed"]
    checks: list[SmokeCheck] = Field(default_factory=list)
    duration: float = 0.0
    fingerprint: str
    isolation: str
    log: str = ""
    app_kind: AppKind | None = None       # how the package was checked: a web page (streamlit) or a CLI (script)


def package_fingerprint(workspace: Workspace, files: dict[str, str]) -> str:
    """SHA-256 over the approved code and the deployment files: a smoke test is valid only for exactly these."""
    digest = hashlib.sha256()
    for path, source in sorted(code_sources(workspace).items()):
        digest.update(f"{path}\0{hashlib.sha256(source.encode()).hexdigest()}\n".encode())
    for path, content in sorted(files.items()):
        digest.update(f"{path}\0{hashlib.sha256(content.encode()).hexdigest()}\n".encode())
    return digest.hexdigest()


def _runs(workspace: Workspace, prefix: str) -> list[Path]:
    folder = workspace.root / SMOKE_RUNS_DIR
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.glob(f"{prefix}-*.json") if re.fullmatch(rf"{prefix}-\d+", p.stem)),
                  key=lambda p: int(p.stem.split("-")[1]))


def _next_run_id(workspace: Workspace, prefix: str) -> str:
    runs = _runs(workspace, prefix)
    return f"{prefix}-{int(runs[-1].stem.split('-')[1]) + 1 if runs else 1:03d}"


def latest_smoke(workspace: Workspace, kind: Literal["smoke", "export"] = "smoke") -> SmokeRun | None:
    for path in reversed(_runs(workspace, kind)):
        try:
            return SmokeRun.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError:
            continue
    return None


def _save_run(workspace: Workspace, run: SmokeRun) -> None:
    atomic_write_text(workspace.root / SMOKE_RUNS_DIR / f"{run.id}.json", run.model_dump_json(indent=2) + "\n")


def _served_release(port: int, timeout: float = 3.0) -> dict | None:
    """The release record a running copy serves from deploy/static/ (None: not served)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{STATIC_RELEASE_URL}", timeout=timeout) as answer:
            return json.loads(answer.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def _check_streamlit(run: Path, project: Path, home: Path, python: Path, app_python: Path | None,
                     start_timeout: float, checks: list[SmokeCheck], release: dict | None = None) -> str:
    """Start the package from deploy/run.sh in the sandbox, check health, page and a full render, stop it.
    `python` runs the render check; `app_python` is given to run.sh (None: run.sh uses the package's .venv)."""
    port = _free_port(DEFAULT_PORT + 50)
    command, _ = sandboxed(["/bin/bash", RUN_SH], run, python, allow_localhost=True)
    log_path = run / "app.log"
    with log_path.open("w") as log_file:
        process = subprocess.Popen(command, cwd=project, env=_environment(home, port, app_python), stdout=log_file,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            answer = _wait_healthy(process, port, start_timeout)
            checks.append(SmokeCheck(name="starts from deploy/run.sh", ok=answer is not None,
                                     detail=f"health {HEALTH_PATH}: {answer}" if answer is not None else
                                     ("the app stopped during start-up" if process.poll() is not None
                                      else f"no answer within {start_timeout:.0f} s")))
            if answer is not None:
                checks.append(SmokeCheck(name="health check", ok=answer == "ok", detail=answer))
                checks.append(SmokeCheck(name="page served", ok=_page_served(port)))
                if release is not None and (project / STATIC_RELEASE).is_file():
                    served = _served_release(port)
                    checks.append(SmokeCheck(
                        name="serves its release record", ok=served is not None
                        and served.get("fingerprint") == release.get("fingerprint"),
                        detail=f"v{served.get('deployment_version')} at {STATIC_RELEASE_URL}" if served
                        else f"nothing at {STATIC_RELEASE_URL}"))
        finally:
            _stop_group(process)
    checks.append(SmokeCheck(name="stops cleanly", ok=process.poll() is not None))
    log = log_path.read_text(encoding="utf-8", errors="replace")
    if all(c.ok for c in checks):
        script = run / "render_check.py"
        script.write_text(RENDER_CHECK, encoding="utf-8")
        env = {**_environment(home, port, None), "PYTHONPATH": str(project)}
        command, _ = sandboxed([str(python), str(script), str(project / LAUNCHER), str(RENDER_TIMEOUT_SECONDS)], run,
                               python)
        try:
            done = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True,
                                  timeout=RENDER_TIMEOUT_SECONDS + 30, check=False)
            lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
            report = json.loads(lines[-1]) if lines else None
            if report is None:
                checks.append(SmokeCheck(name="page renders without errors", ok=False,
                                         detail=(done.stderr or done.stdout)[-500:] or "no report"))
            else:
                broken = report["exceptions"]
                title = ", ".join(report["title"])
                checks.append(SmokeCheck(name="page renders without errors", ok=not broken,
                                         detail="; ".join(broken)[:500] if broken else
                                         f"rendered{f' (title: {title})' if title else ''}"
                                         + (f"; messages shown: {'; '.join(report['errors'])[:200]}"
                                            if report["errors"] else "")))
        except subprocess.TimeoutExpired:
            checks.append(SmokeCheck(name="page renders without errors", ok=False,
                                     detail=f"no result within {RENDER_TIMEOUT_SECONDS} s"))
    return log


SCRIPT_CHECK = "started from deploy/run.sh and exited cleanly (exit code 0) when its input ended"


def _check_script(run: Path, project: Path, home: Path, python: Path, app_python: Path | None,
                  checks: list[SmokeCheck]) -> str:
    command, _ = sandboxed(["/bin/bash", RUN_SH], run, python)
    try:
        done = subprocess.run(command, cwd=project, env=_environment(home, 0, app_python), capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=SCRIPT_TIMEOUT_SECONDS, check=False)
        checks.append(SmokeCheck(name=SCRIPT_CHECK, ok=done.returncode == 0, detail=f"exit code {done.returncode}"))
        return done.stdout + done.stderr
    except subprocess.TimeoutExpired as exc:
        checks.append(SmokeCheck(name=SCRIPT_CHECK, ok=False,
                                 detail=f"still running after {SCRIPT_TIMEOUT_SECONDS} s"))
        return str(exc.stdout or "")


def smoke_test(workspace: Workspace, activity_log: ActivityLog | None = None, *,
               python: Path | None = None, start_timeout: float = START_TIMEOUT_SECONDS) -> SmokeRun:
    """Start the package in review (or the approved one) from deploy/run.sh in a temporary sandboxed copy, check it,
    stop it, and store the result. No model call; the workspace files never change."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    try:
        with run_lock(workspace.root, "deployment_smoke"):
            return _smoke(workspace, activity_log, python or runner_python(), start_timeout)
    except RunLocked as exc:
        raise DeploymentError(str(exc)) from exc


def _smoke(workspace: Workspace, activity_log: ActivityLog, python: Path, start_timeout: float) -> SmokeRun:
    manifest = workspace.load_manifest()
    record = manifest.artifacts.get(ARTIFACT)
    in_review = manifest.state_of(ARTIFACT) == ArtifactState.IN_REVIEW
    files = package_files(workspace, "review" if in_review else "approved")
    if record is None or len(files) < len(DEPLOY_FILES):
        raise DeploymentError("there is no deployment package to test: prepare it first")
    if not python.is_file():
        raise DeploymentError(runner_missing(python))
    check = deploy_check(workspace, files)
    checks = [SmokeCheck(name="deploy_check", ok=check.ok, detail="; ".join(check.problems) or "passed")]
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    clock = time.monotonic()
    log = ""
    isolation = ISOLATION_SANDBOX if sandbox_enabled() else ISOLATION_PROCESS
    if check.ok:
        with tempfile.TemporaryDirectory(prefix="finagent-smoke-") as temp:
            run = Path(temp).resolve()
            project, home = run / "project", run / "home"
            home.mkdir()
            _write_project(code_sources(workspace), files, project)
            if check.kind == "streamlit":
                log = _check_streamlit(run, project, home, python, python, start_timeout, checks)
            else:
                log = _check_script(run, project, home, python, python, checks)
    status = "passed" if all(c.ok for c in checks) else "failed"
    result = SmokeRun(id=_next_run_id(workspace, "smoke"), started_at=started,
                      source="review" if in_review else "approved", deployment_version=record.version,
                      code_version=(manifest.artifacts["code"].approved_version
                                    if "code" in manifest.artifacts else None),
                      status=status, checks=checks, duration=round(time.monotonic() - clock, 2),
                      fingerprint=package_fingerprint(workspace, files), isolation=isolation,
                      log=log[-MAX_LOG_CHARS:], app_kind=check.kind)
    _save_run(workspace, result)
    activity_log.record(event="decision", agent="orchestrator", action="smoke_test", artifact=ARTIFACT,
                        version=record.version, refs=[result.id], status=status, ok=status == "passed",
                        observation="; ".join(f"{c.name}: {'ok' if c.ok else c.detail}" for c in checks)[:300])
    return result


def approval_block(workspace: Workspace) -> str | None:
    """Why the deployment in review cannot be approved yet, or None (a passing smoke test of exactly these files)."""
    if workspace.load_manifest().state_of(ARTIFACT) != ArtifactState.IN_REVIEW:
        return None
    files = package_files(workspace, "review")
    smoke = latest_smoke(workspace)
    if smoke is None:
        return "run the smoke test first"
    if smoke.fingerprint != package_fingerprint(workspace, files):
        return "the package or the code changed since the last smoke test: run it again"
    if smoke.status != "passed":
        return f"the last smoke test ({smoke.id}) failed: fix the problem and prepare the package again"
    return None


# ---------- releases (approved deployments, one git baseline each) ----------

class Release(BaseModel):
    """An approved deployment: the baseline that committed it holds its exact code and deployment files."""

    version: int
    baseline: int
    commit: str
    current: bool = False             # the deployment approved now


RELEASE_MESSAGE = re.compile(r"approve deployment v(\d+)")


def releases(workspace: Workspace) -> list[Release]:
    """Every approved deployment, newest first (empty without git baselines)."""
    store = BaselineStore(workspace)
    if not store.initialised:
        return []
    found = [Release(version=int(m.group(1)), baseline=b.number, commit=b.commit)
             for b in store.history() if (m := RELEASE_MESSAGE.search(b.message))]
    found.sort(key=lambda r: r.baseline, reverse=True)
    manifest = workspace.load_manifest()
    if found and manifest.state_of(ARTIFACT) == ArtifactState.APPROVED:
        approved = manifest.artifacts[ARTIFACT].approved_version
        found = [r.model_copy(update={"current": r.version == approved and r is found[0]}) for r in found]
    return found


def _release(workspace: Workspace, baseline: int) -> Release:
    for release in releases(workspace):
        if release.baseline == baseline:
            return release
    raise DeploymentError(f"baseline-{baseline} is not an approved deployment")


def release_files(workspace: Workspace, baseline: int | None = None) -> tuple[dict[str, str], dict[str, str],
                                                                               dict[str, str], int, int | None]:
    """(src sources, deployment files, test files, deployment version, baseline) of the approved deployment
    (baseline None) or of an earlier release, read from git; the workspace is never changed."""
    if baseline is None:
        manifest = workspace.load_manifest()
        if manifest.state_of(ARTIFACT) != ArtifactState.APPROVED:
            raise DeploymentError("only an approved deployment can be used: prepare, smoke test and approve it first")
        record = manifest.artifacts[ARTIFACT]
        tests = {p: (workspace.root / p).read_text(encoding="utf-8") for p in sorted(manifest.files)
                 if p.startswith("tests/") and p.endswith(".py") and (workspace.root / p).is_file()}
        current = next((r for r in releases(workspace) if r.current), None)
        return (code_sources(workspace), package_files(workspace, "approved"), tests,
                record.approved_version or record.version, current.baseline if current else None)
    release = _release(workspace, baseline)
    files = BaselineStore(workspace).files_at(baseline, ["src", "tests", "deploy"])
    sources = {p: c for p, c in files.items() if p.startswith("src/") and p.endswith(".py")}
    tests = {p: c for p, c in files.items() if p.startswith("tests/") and p.endswith(".py")}
    package = {p: c for p, c in files.items() if p in PACKAGE_FILES}
    return sources, package, tests, release.version, baseline


# ---------- portable export ----------

EXPORT_GITIGNORE = ".env\n.venv/\n__pycache__/\n*.pyc\ndata/\n"
# enableStaticServing: deploy/static/ is served at /app/static/, so a running copy (local or hosted) shows which
# release it is (Streamlit's documented static file serving; nothing else is in that folder)
STREAMLIT_CONFIG = ("[server]\nheadless = true\nenableStaticServing = true\n\n[browser]\n"
                    "gatherUsageStats = false\n")
RELEASE_FILE = "FINAGENT_RELEASE.json"
STATIC_RELEASE = "deploy/static/finagent_release.json"
STATIC_RELEASE_URL = "/app/static/finagent_release.json"
EXTRA_FILES = (".gitignore", "README.md", "requirements.txt", RELEASE_FILE, STATIC_RELEASE, ".streamlit/config.toml")


class ExportResult(BaseModel):
    path: str
    version: int
    baseline: int | None = None
    files: list[str] = Field(default_factory=list)
    excluded: list[str] = Field(default_factory=list)


def _exportable(path: str) -> bool:
    from finagent.artifacts.code_compare import is_secret_name
    parts = PurePosixPath(path).parts
    if not parts or ".." in parts or "__pycache__" in parts or is_secret_name(path):
        return False
    if parts[0] in ("src", "tests"):
        return path.endswith(".py")
    return path in PACKAGE_FILES


def _slug(workspace: Workspace) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", workspace.root.name).strip("-") or "app"


def export_path(workspace: Workspace, version: int) -> Path:
    """Where the export of deployment vN is written (exports/ is git-ignored)."""
    return workspace.root / EXPORTS_DIR / f"{_slug(workspace)}-deployment-v{version}.zip"


class ReleaseContent(BaseModel):
    """Every file of a release as it leaves FinAgent (export zip or published repository)."""

    version: int
    baseline: int | None = None
    kind: AppKind | None = None
    fingerprint: str                       # SHA-256 over version, baseline and files (stable: no timestamps)
    files: dict[str, str]
    excluded: list[str] = Field(default_factory=list)


def release_allowed(path: str) -> bool:
    """A path a release may contain: approved code and tests, the package files and the hosting files."""
    return _exportable(path) or path in EXTRA_FILES


def release_content(workspace: Workspace, baseline: int | None = None) -> ReleaseContent:
    """The approved deployment (or an earlier release) as self-contained files: code, tests, launcher, pinned
    requirements, configuration template, README and hosting files, plus a release record (version, baseline,
    checksums) at the root and in deploy/static/. Never .env, data, logs, the workspace's history or anything
    secret-like."""
    sources, package, tests, version, release_baseline = release_files(workspace, baseline)
    kind = find_entry(sources)[1]
    candidates = {**sources, **tests, **package}
    content = {p: c for p, c in candidates.items() if _exportable(p)}
    excluded = sorted(set(candidates) - set(content))
    content.update({
        ".gitignore": EXPORT_GITIGNORE,
        "README.md": package.get(README, f"# {workspace.project}\n"),
        "requirements.txt": package.get(REQUIREMENTS_TXT, ""),     # where hosting services look first
    })
    if kind == "streamlit":
        content[".streamlit/config.toml"] = STREAMLIT_CONFIG
    hashes = {p: hashlib.sha256(c.encode()).hexdigest() for p, c in sorted(content.items())}
    fingerprint = hashlib.sha256(json.dumps({"version": version, "baseline": release_baseline, "files": hashes},
                                            sort_keys=True).encode()).hexdigest()   # this release, no timestamps
    record = json.dumps({"project": workspace.project, "deployment_version": version, "baseline": release_baseline,
                         "kind": kind, "fingerprint": fingerprint, "files": hashes}, indent=2) + "\n"
    content[RELEASE_FILE] = record
    if kind == "streamlit":
        content[STATIC_RELEASE] = record
    return ReleaseContent(version=version, baseline=release_baseline, kind=kind, fingerprint=fingerprint,
                          files=content, excluded=excluded)


def export_package(workspace: Workspace, baseline: int | None = None,
                   activity_log: ActivityLog | None = None) -> ExportResult:
    """A self-contained zip of the approved deployment (or an earlier release) in exports/ (see release_content)."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    release = release_content(workspace, baseline)
    content, version, release_baseline, excluded = release.files, release.version, release.baseline, release.excluded
    _ensure_ignored(workspace)
    slug = _slug(workspace)
    path = export_path(workspace, version)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        for relpath, text in sorted(content.items()):
            info = zipfile.ZipInfo(f"{slug}/{relpath}", date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = (0o755 if relpath == RUN_SH else 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, text)
    os.replace(temporary, path)
    activity_log.record(event="decision", agent="orchestrator", action="deployment_exported", artifact=ARTIFACT,
                        version=version, baseline=release_baseline, ok=True,
                        observation=f"{path.name}: {len(content)} files"
                                    + (f"; excluded {', '.join(excluded)}" if excluded else ""))
    return ExportResult(path=str(path), version=version, baseline=release_baseline, files=sorted(content),
                        excluded=excluded)


def _extract(archive: Path, target: Path) -> Path:
    """Extract safely (no absolute paths, no ..); returns the package's top folder."""
    with zipfile.ZipFile(archive) as bundle:
        roots = set()
        for member in bundle.infolist():
            parts = PurePosixPath(member.filename).parts
            if not parts or member.filename.startswith("/") or ".." in parts:
                raise DeploymentError(f"unsafe path in the archive: {member.filename}")
            roots.add(parts[0])
            destination = target / member.filename
            if member.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(bundle.read(member))
            destination.chmod((member.external_attr >> 16) & 0o777 or 0o644)
    if len(roots) != 1:
        raise DeploymentError("the archive must contain exactly one top folder")
    return target / roots.pop()


def _base_python() -> Path:
    """A plain Python installation (not FinAgent's virtual environments) for the clean install."""
    candidate = Path(sys.base_prefix) / "bin" / "python3"
    if candidate.is_file():
        return candidate
    found = shutil.which("python3")
    if found is None:
        raise DeploymentError("python3 is not installed")
    return Path(found)


def verify_export(workspace: Workspace, archive: Path | str, *, install: bool = True, python: Path | None = None,
                  activity_log: ActivityLog | None = None, start_timeout: float = START_TIMEOUT_SECONDS) -> SmokeRun:
    """Install the exported package in a clean folder outside the workspace and start it like a user would.

    install=True: a fresh virtual environment from a plain Python installation and `pip install -r requirements.txt`
    (needs internet; nothing of the package runs during the install), then the app starts from deploy/run.sh with
    that environment only, inside the OS sandbox on 127.0.0.1. install=False (offline checks): the runner interpreter
    stands in for the installed requirements."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    archive = Path(archive)
    if not archive.is_file():
        raise DeploymentError(f"no exported package at {archive}")
    try:
        with run_lock(workspace.root, "deployment_smoke"):
            return _verify(workspace, archive, install, python or runner_python(), activity_log, start_timeout)
    except RunLocked as exc:
        raise DeploymentError(str(exc)) from exc


def _verify(workspace: Workspace, archive: Path, install: bool, runner: Path, activity_log: ActivityLog,
            start_timeout: float) -> SmokeRun:
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    clock = time.monotonic()
    checks: list[SmokeCheck] = []
    log = ""
    isolation = ISOLATION_SANDBOX if sandbox_enabled() else ISOLATION_PROCESS
    with tempfile.TemporaryDirectory(prefix="finagent-export-") as temp:
        run = Path(temp).resolve()
        project = _extract(archive, run / "extracted")
        home = run / "home"
        home.mkdir()
        release = json.loads((project / RELEASE_FILE).read_text(encoding="utf-8"))
        names = sorted(p.relative_to(project).as_posix() for p in project.rglob("*") if p.is_file())
        unexpected = [n for n in names if not release_allowed(n)]
        checks.append(SmokeCheck(name="contains only the app, its launcher and its configuration template",
                                 ok=not unexpected, detail=", ".join(unexpected) or f"{len(names)} files"))
        app_python: Path | None = runner
        python = runner
        if install and not unexpected:
            env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "LANG": "C.UTF-8",
                   "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1"}
            base = _base_python()
            try:
                subprocess.run([str(base), "-m", "venv", ".venv"], cwd=project, env=env, check=True,
                               capture_output=True, text=True, timeout=300)
                done = subprocess.run([str(project / ".venv/bin/python"), "-m", "pip", "install", "--quiet", "-r",
                                       REQUIREMENTS_TXT], cwd=project, env=env, capture_output=True, text=True,
                                      timeout=INSTALL_TIMEOUT_SECONDS, check=False)
                ok = done.returncode == 0
                detail = (f"fresh environment from {base}, {REQUIREMENTS_TXT} installed" if ok
                          else (done.stderr or done.stdout)[-500:])
            except (subprocess.SubprocessError, OSError) as exc:
                ok, detail = False, str(exc)[-500:]
            checks.append(SmokeCheck(name="clean install of the pinned requirements", ok=ok, detail=detail))
            if ok:
                (project / ".venv" / ".requirements-installed").touch()
            app_python, python = None, project / ".venv" / "bin" / "python"   # run.sh uses the package's .venv
        if all(c.ok for c in checks):
            if release.get("kind") == "streamlit":
                log = _check_streamlit(run, project, home, python, app_python, start_timeout, checks,
                                       release=release)
            else:
                log = _check_script(run, project, home, python, app_python, checks)
    status = "passed" if all(c.ok for c in checks) else "failed"
    result = SmokeRun(id=_next_run_id(workspace, "export"), kind="export", started_at=started, source="approved",
                      deployment_version=int(release.get("deployment_version") or 0),
                      release_baseline=release.get("baseline"), status=status, checks=checks,
                      duration=round(time.monotonic() - clock, 2),
                      fingerprint=hashlib.sha256(archive.read_bytes()).hexdigest(), isolation=isolation,
                      log=log[-MAX_LOG_CHARS:])
    _save_run(workspace, result)
    activity_log.record(event="decision", agent="orchestrator", action="export_verified", artifact=ARTIFACT,
                        version=result.deployment_version, baseline=result.release_baseline, refs=[result.id],
                        status=status, ok=status == "passed",
                        observation=("clean install, " if install else "offline, ")
                        + "; ".join(f"{c.name}: {'ok' if c.ok else c.detail}" for c in checks)[:280])
    return result


# ---------- local deployment ----------

class LocalDeployment(BaseModel):
    """The running local deployment (runtime/deployment.json)."""

    pid: int
    port: int
    url: str
    started_at: str
    deployment_version: int
    baseline: int | None = None           # the release (approval baseline) that runs
    rollback: bool = False                # an earlier release than the approved deployment
    folder: str
    isolation: str
    process_started: str | None = None   # the process's start time (ps lstart): a reused process id never matches
    # saved: runtime/app, the data entered is kept between launches; blank: an empty temporary copy; demo: a
    # temporary copy with generated sample data (blank and demo: demo_data.py, deleted when they stop)
    mode: Literal["saved", "blank", "demo"] = "saved"
    seed: str | None = None               # demo: the validated seed that created the sample data
    note: str | None = None               # demo: what the sample data contains


class DeploymentStatus(BaseModel):
    running: bool
    healthy: bool = False
    health: str | None = None
    deployment: LocalDeployment | None = None
    stale: bool = False                   # a recorded deployment whose process is gone
    note: str | None = None


def runtime_dir(workspace: Workspace) -> Path:
    return workspace.root / RUNTIME_DIR


def _ensure_ignored(workspace: Workspace) -> None:
    """runtime/ (app copy, data, log) and exports/ (built archives) are never part of a baseline."""
    path = workspace.root / ".gitignore"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = text.splitlines()
    missing = [f"{d}/" for d in (RUNTIME_DIR, EXPORTS_DIR) if f"{d}/" not in lines]
    if missing:
        atomic_write_text(path, text + ("" if text.endswith("\n") or not text else "\n") + "\n".join(missing) + "\n")


def _load_state(workspace: Workspace) -> LocalDeployment | None:
    path = runtime_dir(workspace) / STATE_FILE
    if not path.is_file():
        return None
    try:
        return LocalDeployment.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError:
        return None


def _process_started(pid: int) -> str | None:
    try:
        return subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=5).stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _ours(state: LocalDeployment) -> bool:
    """The process is still the app we started (a reused process id is never stopped by mistake)."""
    if not _alive(state.pid):
        return False
    return state.process_started is None or _process_started(state.pid) == state.process_started


def deployment_status(workspace: Workspace) -> DeploymentStatus:
    state = _load_state(workspace)
    if state is None:
        return DeploymentStatus(running=False)
    if not _ours(state):
        return DeploymentStatus(running=False, deployment=state, stale=True,
                                note=f"v{state.deployment_version} at {state.url} is no longer running (it stopped, "
                                     "crashed or the computer restarted); see the app output, then launch or clean "
                                     "up")
    answer = _health(state.port)
    return DeploymentStatus(running=True, healthy=answer == "ok", health=answer, deployment=state)


def _clear_stale(workspace: Workspace, activity_log: ActivityLog, state: LocalDeployment) -> None:
    (runtime_dir(workspace) / STATE_FILE).unlink(missing_ok=True)
    activity_log.record(event="decision", agent="orchestrator", action="deployment_stale_cleared", artifact=ARTIFACT,
                        version=state.deployment_version, baseline=state.baseline,
                        observation=f"{state.url} (process {state.pid}) was no longer running")


TERMINAL_COMMAND = f"bash {RUN_SH}"
TERMINAL_ONLY = ("this release is a command-line app: FinAgent cannot run an interactive terminal app in the "
                 "background (without a keyboard it would quit at once). Run it yourself in Terminal from the "
                 f"workspace (or unzipped package) folder: {TERMINAL_COMMAND}")


def release_kind(workspace: Workspace, baseline: int | None = None) -> AppKind | None:
    """How the approved release (or an earlier one) runs: "streamlit" (a web page) or "script" (a command-line
    app); None when there is no such release."""
    try:
        return find_entry(release_files(workspace, baseline)[0])[1]
    except (DeploymentError, KeyError, OSError):
        return None


def launch_local(workspace: Workspace, activity_log: ActivityLog | None = None, *, python: Path | None = None,
                 port: int | None = None, start_timeout: float = START_TIMEOUT_SECONDS,
                 baseline: int | None = None, rollback_on_failure: bool = True) -> DeploymentStatus:
    """Start the approved deployment (or, for a rollback, an earlier release by its baseline) on 127.0.0.1 inside
    the OS sandbox and wait until it is healthy. The data folder is kept between launches and versions.

    rollback_on_failure: when the release does not become healthy, the last release that ran healthy here before
    is started instead (once); the result's note says so. Without one, the failure is raised."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    python = python or runner_python()
    try:
        with run_lock(workspace.root, "deployment_local"):
            try:
                return _launch(workspace, activity_log, python, port, start_timeout, baseline)
            except LaunchFailed as failure:
                previous = last_working_release(workspace, exclude=failure.baseline) if rollback_on_failure else None
                if previous is None:
                    raise
                status = _launch(workspace, activity_log, python, port, start_timeout, previous.baseline,
                                 reason=f"automatic: v{failure.version} did not become healthy")
                return status.model_copy(update={"note": f"v{failure.version} did not become healthy and was "
                                                         f"stopped, so the previous working version "
                                                         f"v{previous.version} (baseline-{previous.baseline}) was "
                                                         f"restored; your data is unchanged. Last output of "
                                                         f"v{failure.version}: {failure.output}"})
    except RunLocked as exc:
        raise DeploymentError(str(exc)) from exc


def last_working_release(workspace: Workspace, exclude: int | None = None) -> Release | None:
    """The most recent release that was launched here and answered healthy (from the activity log)."""
    known = {r.baseline: r for r in releases(workspace)}
    for event in reversed(ActivityLog(workspace.events_path).read()):
        if (event.artifact == ARTIFACT and event.action in ("deployment_launched", "deployment_rollback") and event.ok
                and event.baseline in known and event.baseline != exclude):
            return known[event.baseline]
    return None


def _launch(workspace: Workspace, activity_log: ActivityLog, python: Path, port: int | None,
            start_timeout: float, baseline: int | None, reason: str | None = None) -> DeploymentStatus:
    current = deployment_status(workspace)
    if current.running:
        raise DeploymentError(f"the app is already running at {current.deployment.url}: stop it first")
    if current.stale and current.deployment is not None:
        _clear_stale(workspace, activity_log, current.deployment)
    sources, files, _, version, release_baseline = release_files(workspace, baseline)
    approved = next((r for r in releases(workspace) if r.current), None)
    rollback = baseline is not None and (approved is None or baseline != approved.baseline)
    if baseline is None:
        check = deploy_check(workspace, files)
        if not check.ok:
            raise DeploymentError("the approved package no longer matches the code: " + "; ".join(check.problems))
    kind = find_entry(sources)[1]
    if kind != "streamlit":
        raise DeploymentError(TERMINAL_ONLY)
    if not python.is_file():
        raise DeploymentError(runner_missing(python))
    _ensure_ignored(workspace)
    folder = runtime_dir(workspace)
    project, home = folder / "app", folder / "home"
    home.mkdir(parents=True, exist_ok=True)
    _write_project(sources, files, project)            # a fresh copy of this release; data/ is kept
    port = _free_port(port or DEFAULT_PORT)
    command, isolation = sandboxed(["/bin/bash", RUN_SH], folder, python, allow_localhost=True)
    log_path = folder / "app.log"
    with log_path.open("w") as log_file:
        process = subprocess.Popen(command, cwd=project, env=_environment(home, port, python), stdout=log_file,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    answer = _wait_healthy(process, port, start_timeout) if kind == "streamlit" else None
    if kind == "streamlit" and answer is None:
        _stop_group(process)
        tail = log_path.read_text(encoding="utf-8", errors="replace")
        earlier = [r for r in releases(workspace) if r.baseline != release_baseline]
        hint = (f" You can roll back to v{earlier[0].version} (baseline-{earlier[0].baseline})." if earlier else "")
        activity_log.record(event="decision", agent="orchestrator", action="deployment_launch_failed",
                            artifact=ARTIFACT, version=version, baseline=release_baseline, ok=False,
                            error=tail.strip()[-300:] or "no output")
        raise LaunchFailed(f"v{version} did not become healthy within {start_timeout:.0f} s and was stopped; your "
                           f"data is unchanged.{hint} Last output: {tail.strip()[-400:] or '(none)'}",
                           version, release_baseline, tail.strip()[-400:] or "(none)")
    state = LocalDeployment(pid=process.pid, port=port, url=f"http://127.0.0.1:{port}",
                            started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            deployment_version=version, baseline=release_baseline, rollback=rollback,
                            folder=str(folder), isolation=isolation, process_started=_process_started(process.pid))
    atomic_write_text(folder / STATE_FILE, state.model_dump_json(indent=2) + "\n")
    activity_log.record(event="decision", agent="orchestrator",
                        action="deployment_rollback" if rollback else "deployment_launched", artifact=ARTIFACT,
                        version=version, baseline=release_baseline, ok=True,
                        observation=f"SAVED DATA: {state.url} (isolation: {isolation}; the data entered is kept between launches)"
                                    + (" — an earlier release than the approved deployment" if rollback else "")
                                    + (f" ({reason})" if reason else ""))
    return DeploymentStatus(running=True, healthy=answer == "ok", health=answer, deployment=state)


def stop_local(workspace: Workspace, activity_log: ActivityLog | None = None) -> bool:
    """Stop the local deployment. Returns False when nothing was running (a stale record is cleared)."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    state = _load_state(workspace)
    if state is None:
        return False
    if not _ours(state):
        _clear_stale(workspace, activity_log, state)
        return False
    _stop_group(state.pid)
    (runtime_dir(workspace) / STATE_FILE).unlink(missing_ok=True)
    activity_log.record(event="decision", agent="orchestrator", action="deployment_stopped", artifact=ARTIFACT,
                        version=state.deployment_version, baseline=state.baseline, ok=True,
                        observation=f"stopped {state.url}")
    return True


def cleanup_local(workspace: Workspace, activity_log: ActivityLog | None = None, *,
                  remove_data: bool = False) -> list[str]:
    """Stop the app if it runs and remove its local copy, environment and log. The data folder is kept unless
    remove_data. Returns what was removed (relative to the workspace)."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    stop_local(workspace, activity_log)
    folder = runtime_dir(workspace)
    targets = [folder / "app" / "src", folder / "app" / "deploy", folder / "home", folder / "app.log",
               folder / STATE_FILE]
    if remove_data:
        targets.append(folder)
    removed = []
    for target in targets:
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
        else:
            continue
        removed.append(target.relative_to(workspace.root).as_posix())
    activity_log.record(event="decision", agent="orchestrator", action="deployment_cleaned", artifact=ARTIFACT,
                        ok=True, observation=(", ".join(removed) or "nothing to remove")
                        + ("; data removed" if remove_data else "; data kept"))
    return removed


def app_log(workspace: Workspace, chars: int = 3000) -> str:
    path = runtime_dir(workspace) / "app.log"
    return path.read_text(encoding="utf-8", errors="replace")[-chars:] if path.is_file() else ""


DEPLOYMENT_ACTIONS = ("deploy_check", "submit_for_review", "smoke_test", "approve", "reject", "fail",
                      "run_failed_restored", "deployment_launched", "deployment_rollback", "deployment_launch_failed",
                      "deployment_stopped", "deployment_stale_cleared", "deployment_cleaned", "deployment_exported",
                      "export_verified", "github_repository_created", "github_repository_linked",
                      "github_repository_unlinked", "release_pushed", "cloud_rollback_pushed", "cloud_checked",
                      "streamlit_app_registered", "cloud_app_confirmed", "cloud_action_requested",
                      "cloud_request_dismissed", "demo_data_generated", "demo_data_failed", "deployment_demo_launched",
                      "deployment_demo_launch_failed", "deployment_demo_stopped", "deployment_demo_stale_cleared",
                      "deployment_blank_launched", "deployment_blank_launch_failed", "deployment_blank_stopped",
                      "deployment_blank_stale_cleared")


def deployment_history(workspace: Workspace, limit: int = 50) -> list:
    """The deployment's decisions, newest first: preparations, checks, smoke tests, approvals, launches, rollbacks,
    failures, exports and clean-ups (from the activity log)."""
    events = [e for e in ActivityLog(workspace.events_path).read()
              if e.event == "decision" and e.artifact == ARTIFACT and e.action in DEPLOYMENT_ACTIONS]
    return events[::-1][:limit]


# ---------- agent tool ----------

class DeployCheckArgs(BaseModel):
    """deploy_check takes no arguments: it checks the package in review, or the approved one."""

    model_config = {"extra": "ignore"}


def deploy_check_tool(workspace: Workspace):
    from finagent.tools.registry import Tool

    def run(_: DeployCheckArgs) -> dict:
        files = package_files(workspace)
        if not files:
            return {"ok": False, "problems": ["there is no deployment package yet (P6 prepares it)"]}
        return deploy_check(workspace, files).model_dump()

    return Tool(name="deploy_check", args_model=DeployCheckArgs, function=run,
                description="check the deployment package (in review, else approved) against the approved code and "
                            "design: entry point, pinned dependencies, .env.example, components on deployment nodes. "
                            "No arguments.")
