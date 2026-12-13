"""Operating-system sandbox for running generated code (P5 tests; later the P6 smoke test).

On macOS, generated code runs under sandbox-exec with a profile that
- denies all network access (optionally except listening and connecting on localhost, for a web app's own
  health check),
- denies reading file contents anywhere in the user's home folder (the project's .env, credentials, personal
  files), except the runner interpreter's own folders and the run folder,
- denies writing anywhere except the run folder.
The process environment is kept minimal by the caller (no API keys). Where sandbox-exec does not exist (other
operating systems) the command runs unchanged and the isolation is reported as "process" (temporary copy and
minimal environment only). FINAGENT_SANDBOX=off turns the sandbox off (not recommended).
"""
from __future__ import annotations

import os
from pathlib import Path

SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")
SANDBOX_ENV = "FINAGENT_SANDBOX"
ISOLATION_SANDBOX = "os-sandbox"        # sandbox-exec: no network, no home-folder reads, writes only in the run folder
ISOLATION_PROCESS = "process"           # temporary copy and minimal environment only


def _quote(path: Path) -> str:
    text = str(path)
    if '"' in text or "\\" in text:
        raise ValueError(f"unsupported character in sandbox path: {text!r}")
    return f'"{text}"'


def interpreter_folders(python: Path) -> list[Path]:
    """Folders the interpreter must read: its virtual environment and the installation it is based on."""
    venv = python.absolute().parent.parent
    folders = [venv, venv.resolve(), python.resolve().parent.parent]   # the sandbox checks real paths: a venv
    return list(dict.fromkeys(folders))                                 # reached through a link needs its target


def sandbox_profile(writable: Path, readable: list[Path], home: Path, allow_localhost: bool = False) -> str:
    writable = writable.resolve()
    read_rules = " ".join(f"(subpath {_quote(p)})" for p in [writable, *readable])
    lines = [
        "(version 1)",
        "(allow default)",
        "(deny network*)",
        *(["(allow network-bind (local ip \"localhost:*\"))", "(allow network-inbound (local ip \"localhost:*\"))",
           "(allow network-outbound (remote ip \"localhost:*\"))"] if allow_localhost else []),
        "(deny file-write*)",
        f"(allow file-write* (subpath {_quote(writable)}) (literal \"/dev/null\") (literal \"/dev/tty\") "
        "(regex #\"^/dev/fd/\"))",
        f"(deny file-read-data (subpath {_quote(home.resolve())}))",
        f"(allow file-read-data {read_rules})",
    ]
    return "\n".join(lines)


def sandbox_enabled() -> bool:
    return SANDBOX_EXEC.is_file() and os.environ.get(SANDBOX_ENV, "").strip().lower() != "off"


def sandboxed(command: list[str], writable: Path, python: Path, allow_localhost: bool = False,
              home: Path | None = None) -> tuple[list[str], str]:
    """(command to run, isolation label): the command under sandbox-exec when available."""
    if not sandbox_enabled():
        return command, ISOLATION_PROCESS
    profile = sandbox_profile(writable, interpreter_folders(python), home or Path.home(), allow_localhost)
    return [str(SANDBOX_EXEC), "-p", profile, *command], ISOLATION_SANDBOX
