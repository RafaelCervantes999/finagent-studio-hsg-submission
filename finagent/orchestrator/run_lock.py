"""One agent run per phase and workspace at a time.

Streamlit's runner.fastReruns (on by default) starts a new script run as soon as the user
interacts, while the previous run may still be waiting for the model. Without a guard, two runs
of the same phase overlap: both start from the same draft, the first records its outcome, and the
second then attempts an impossible transition (for example FAILED -> FAILED) or mixes its staged
files with the first run's proposal.

The lock is a small JSON file in the workspace root, published atomically with os.link (it either
appears complete or not at all). Its name ends in .tmp, so the workspace .gitignore keeps it out of
git baselines. A lock left behind by a process that no longer runs, or older than MAX_AGE_SECONDS,
is treated as stale and taken over. A lock is only ever removed by the run that created it.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

MAX_AGE_SECONDS = 2 * 60 * 60


class RunLocked(RuntimeError):
    """Another run of the same phase is still in progress in this workspace."""


def lock_path(workspace_root: Path | str, artifact: str) -> Path:
    return Path(workspace_root) / f".run-{artifact}.lock.tmp"


def _process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _is_stale(path: Path, now: float) -> bool:
    data = _read(path)
    if data is None:
        return True
    pid, started = data.get("pid"), data.get("started_at")
    if not isinstance(pid, int) or not isinstance(started, (int, float)):
        return True
    return not _process_alive(pid) or now - started > MAX_AGE_SECONDS


def _describe(path: Path, artifact: str, now: float) -> str:
    data = _read(path) or {}
    started = data.get("started_at")
    age = f" (started {int(now - started)} s ago)" if isinstance(started, (int, float)) else ""
    return (f"{artifact}: another run of this phase is still in progress{age}. "
            "Wait for it to finish, then try again.")


def active_run(workspace_root: Path | str, artifact: str, *, now: Callable[[], float] = time.time) -> float | None:
    """When the live run of `artifact` started (epoch seconds), or None: read-only, for the interface to show a run
    in progress after a rerun (fastReruns) or a reload. A stale lock (stopped process, too old) is no run."""
    path = lock_path(workspace_root, artifact)
    if not path.exists() or _is_stale(path, now()):
        return None
    started = (_read(path) or {}).get("started_at")
    return float(started) if isinstance(started, (int, float)) else None


@contextmanager
def run_lock(workspace_root: Path | str, artifact: str, *, now: Callable[[], float] = time.time,
             pid: int | None = None) -> Iterator[None]:
    """Hold the lock for one run of `artifact`; raises RunLocked if another live run holds it."""
    path = lock_path(workspace_root, artifact)
    token = uuid.uuid4().hex
    payload = json.dumps({"pid": os.getpid() if pid is None else pid, "token": token, "started_at": now()})
    temp = path.with_name(f".run-{artifact}.{token}.tmp")
    temp.write_text(payload, encoding="utf-8")
    try:
        acquired = False
        for _ in range(2):
            try:
                os.link(temp, path)
                acquired = True
                break
            except FileExistsError:
                if not _is_stale(path, now()):
                    raise RunLocked(_describe(path, artifact, now())) from None
                path.unlink(missing_ok=True)
        if not acquired:
            raise RunLocked(_describe(path, artifact, now()))
    finally:
        temp.unlink(missing_ok=True)
    try:
        yield
    finally:
        held = _read(path)
        if held is not None and held.get("token") == token:
            path.unlink(missing_ok=True)
            