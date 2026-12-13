"""Preflight: is this machine ready to run FinAgent Studio? (Blueprint WP0, submission gate "clean-checkout
reproduction"; Master Spec NFR-06.)

Each check says what is missing and the exact command that fixes it. Required checks block Studio's core path;
the others only switch a feature off (rendered UML, model calls in live/record mode, cloud publishing). Reading the
key's presence never reads or prints its value beyond a yes/no. No network call is made.
"""
from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from finagent.orchestrator.sandbox import SANDBOX_EXEC
from finagent.orchestrator.test_run import RUNNER_SETUP, runner_python

MAIN_PACKAGES = ("streamlit", "openai", "pydantic", "dotenv", "pytest", "requests")
RUNNER_PACKAGES = ("pytest", "streamlit", "requests")
SETUP = "scripts/setup.sh"


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    required: bool
    detail: str
    fix: str = ""


def _main_python() -> Check:
    ok = sys.version_info >= (3, 13)
    return Check("Python 3.13 for Studio", ok, True, f"Python {platform.python_version()} at {sys.executable}",
                 "" if ok else f"install Python 3.13 (brew install python@3.13), then {SETUP}")


def _main_packages() -> Check:
    missing = [name for name in MAIN_PACKAGES if importlib.util.find_spec(name) is None]
    return Check("Studio packages (requirements.txt)", not missing, True,
                 "all installed" if not missing else "missing: " + ", ".join(missing),
                 "" if not missing else f"{SETUP} (or: .venv/bin/pip install -r requirements.txt)")


def _git() -> Check:
    found = shutil.which("git")
    return Check("git (baselines and history)", found is not None, True, found or "not on PATH",
                 "" if found else "xcode-select --install (or brew install git)")


def runner_check(python: Path | None = None) -> Check:
    """The isolated interpreter for generated code (P5 tests, P6 smoke test and launches)."""
    python = python or runner_python()
    if not python.is_file():
        return Check("Runner environment (.runner-venv)", False, True, f"{python} does not exist", RUNNER_SETUP)
    probe = "import importlib.util,sys;sys.exit(len([n for n in sys.argv[1:] if importlib.util.find_spec(n) is None]))"
    try:
        done = subprocess.run([str(python), "-I", "-c", probe, *RUNNER_PACKAGES], capture_output=True, timeout=60,
                              env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Check("Runner environment (.runner-venv)", False, True, f"{python} does not start: {exc}", RUNNER_SETUP)
    ok = done.returncode == 0
    return Check("Runner environment (.runner-venv)", ok, True,
                 f"{python}" + ("" if ok else f": {done.returncode} of {', '.join(RUNNER_PACKAGES)} not installed"),
                 "" if ok else RUNNER_SETUP)


def _sandbox() -> Check:
    ok = SANDBOX_EXEC.is_file()
    return Check("Operating-system sandbox (sandbox-exec)", ok, False,
                 str(SANDBOX_EXEC) if ok else "not available: generated code runs with process isolation only",
                 "" if ok else "use macOS for the full sandbox (see README, Safety)")


def _plantuml() -> Check:
    from finagent.orchestrator.uml_render import plantuml_path
    found = plantuml_path()
    return Check("PlantUML (rendered UML diagrams)", found is not None, False,
                 found or "not found: P2/P3 show the diagram source instead of the picture",
                 "" if found else "brew install plantuml")


def _model_key() -> Check:
    from finagent.llm.config import load_config
    try:
        config = load_config()
    except Exception as exc:                   # a damaged .env is reported, its content never is
        return Check("Model access (live and record modes)", False, False, f".env cannot be read ({type(exc).__name__})",
                     "fix .env (copy .env.example)")
    present = config.api_key is not None and bool(config.api_key.get_secret_value().strip())
    mode = config.mode
    return Check("Model access (live and record modes)", present or mode == "replay", False,
                 f"mode {mode}; OPENROUTER_API_KEY {'is set' if present else 'is not set'}"
                 + ("" if present else " (replay mode needs no key)"),
                 "" if present or mode == "replay" else
                 "put OPENROUTER_API_KEY in .env (copy .env.example), or use FINAGENT_LLM_MODE=replay")


def _gh() -> Check:
    found = shutil.which("gh")
    return Check("GitHub CLI (optional cloud publishing)", found is not None, False, found or "not installed",
                 "" if found else "brew install gh (only for P6 cloud publishing)")


def run_checks(python: Path | None = None) -> list[Check]:
    return [_main_python(), _main_packages(), _git(), runner_check(python), _sandbox(), _plantuml(), _model_key(),
            _gh()]


def report(checks: list[Check]) -> str:
    lines = []
    for check in checks:
        mark = "ok " if check.ok else ("MISSING" if check.required else "note")
        lines.append(f"[{mark}] {check.name}: {check.detail}")
        if not check.ok and check.fix:
            lines.append(f"        fix: {check.fix}")
    blocking = [c for c in checks if c.required and not c.ok]
    lines.append("Ready: Studio, tests and replay can run." if not blocking else
                 f"Not ready: {len(blocking)} required item(s) missing (see 'fix' above).")
    return "\n".join(lines)

