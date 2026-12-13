"""Demo data for a generated app: run a seed script through the app's own code, in the sandbox, before a preview.

A generated app opens empty; judging its screens needs realistic data. A seed script (kept outside the workspace)
imports the app's services and creates records with them, so every record passes the app's own validation and
computations. run_seed() copies the script next to a temporary copy of the app and runs it there:
- with the runner interpreter, inside the same OS sandbox as P5 tests and previews (no network, no reading of the
  home folder, writing only in the run folder), working folder = the copy, so `from src.<module> import ...` works;
- never in the workspace: the approved code and its data are not touched;
- a failing or slow script raises SeedError with its output, so an app never starts half-seeded.

How to write a seed script: docs/demo_seeding.md.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from finagent.orchestrator.sandbox import sandboxed

SEED_TIMEOUT = 120


class SeedError(RuntimeError):
    """The seed script failed, timed out or could not be run."""


def run_seed(seed: Path, project: Path, run: Path, python: Path, env: dict[str, str],
             args: list[str] | None = None) -> str:
    """Run `seed` in the app copy at `project` (inside the run folder `run`); returns what it printed."""
    if not seed.is_file():
        raise SeedError(f"No seed script at {seed}")
    target = run / "seed" / seed.name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(seed, target)
    command, _ = sandboxed([str(python), str(target), *(args or [])], run, python)
    try:
        result = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=SEED_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise SeedError(f"The seed script did not finish within {SEED_TIMEOUT} seconds.") from exc
    output = (result.stdout + result.stderr).strip()
    if result.returncode != 0:
        raise SeedError(f"The seed script failed (exit code {result.returncode}):\n{output}")
    return output
