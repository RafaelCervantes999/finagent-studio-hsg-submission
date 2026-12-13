"""Git baselines for a FinAgent workspace (blueprint sections 05 and 08).

Each workspace has its own git repository. Every approval becomes a commit
tagged baseline-N, where N is the counter stored in manifest.json. History and
diffs between baselines come straight from git. staging/ is never committed
(the workspace .gitignore excludes it).
Git is always called with an argument list (never through a shell) and with a
fixed FinAgent identity, so commits work the same on every machine.
"""
from __future__ import annotations

import os
import subprocess
from typing import Sequence

from pydantic import BaseModel

from finagent.artifacts.workspace import Workspace, file_sha256

GIT_SETTINGS = (
    "-c", "user.name=FinAgent Studio",
    "-c", "user.email=finagent@localhost",
    "-c", "commit.gpgsign=false",
    "-c", "tag.gpgsign=false",
)


class BaselineError(RuntimeError):
    """Raised when git is missing, a git command fails, or a baseline does not exist."""


class Baseline(BaseModel):
    """One approved state of the workspace."""

    number: int
    commit: str
    message: str


class BaselineStore:
    """Git operations for one workspace."""

    def __init__(self, workspace: Workspace, git: str = "git") -> None:
        self.workspace = workspace
        self.git = git

    # ---------- git plumbing ----------

    def _run(self, *args: str) -> str:
        try:
            completed = subprocess.run(
                [self.git, *GIT_SETTINGS, *args],
                cwd=self.workspace.root,
                capture_output=True,
                text=True,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            )
        except FileNotFoundError as exc:
            raise BaselineError("git is not installed or not on PATH") from exc
        if completed.returncode != 0:
            detail = completed.stderr.strip() or completed.stdout.strip()
            raise BaselineError(f"git {args[0]} failed: {detail}")
        return completed.stdout

    @property
    def initialised(self) -> bool:
        return (self.workspace.root / ".git").exists()

    def init(self) -> None:
        """Create the workspace repository (safe to call more than once)."""
        if not self.initialised:
            self._run("init", "-q", "-b", "main")

    def _tag(self, number: int) -> str:
        tag = f"baseline-{number}"
        try:
            self._run("rev-parse", "-q", "--verify", f"refs/tags/{tag}")
        except BaselineError as exc:
            raise BaselineError(f"unknown baseline {tag}") from exc
        return tag

    # ---------- baselines ----------

    def commit_baseline(self, message: str) -> Baseline:
        """Increase the baseline counter, refresh file hashes, commit everything, tag baseline-N."""
        self.init()
        previous_manifest = self.workspace.manifest_path.read_text(encoding="utf-8")
        manifest = self.workspace.load_manifest()
        number = manifest.next_baseline()
        for path, record in list(manifest.files.items()):
            target = self.workspace.root / path
            if target.exists():
                manifest.record_file(path, file_sha256(target), record.origin)
        self.workspace.save_manifest(manifest)

        tag = f"baseline-{number}"
        try:
            self._run("add", "-A")
            self._run("commit", "-q", "-m", f"{tag}: {message}")
            self._run("tag", "-a", tag, "-m", message)
        except BaselineError:
            # Keep manifest.json consistent with git if the commit did not happen
            self.workspace.manifest_path.write_text(previous_manifest, encoding="utf-8")
            raise
        commit = self._run("rev-parse", "HEAD").strip()
        return Baseline(number=number, commit=commit, message=message)

    def history(self) -> list[Baseline]:
        """All baselines, oldest first."""
        if not self.initialised:
            return []
        output = self._run(
            "for-each-ref", "refs/tags/baseline-*",
            "--format=%(refname:short)%09%(*objectname)%09%(contents:subject)",
        )
        baselines = []
        for line in output.splitlines():
            tag, commit, subject = (line.split("\t") + ["", ""])[:3]
            baselines.append(Baseline(number=int(tag.split("-")[1]), commit=commit, message=subject))
        return sorted(baselines, key=lambda b: b.number)

    def diff(self, from_number: int, to_number: int | None = None, paths: Sequence[str] = ()) -> str:
        """Unified diff between two baselines, or between a baseline and the current files."""
        args = ["diff", self._tag(from_number)]
        if to_number is not None:
            args.append(self._tag(to_number))
        return self._run(*args, "--", *paths)

    def changed_files(self, from_number: int, to_number: int | None = None) -> list[str]:
        args = ["diff", "--name-only", self._tag(from_number)]
        if to_number is not None:
            args.append(self._tag(to_number))
        return sorted(line for line in self._run(*args).splitlines() if line)

    def files_at(self, number: int, folders: Sequence[str]) -> dict[str, str]:
        """The text files under `folders` as they were at baseline-N (path -> content); the workspace is untouched."""
        tag = self._tag(number)
        names = [line for line in self._run("ls-tree", "-r", "--name-only", tag, "--", *folders).splitlines() if line]
        return {name: self._run("show", f"{tag}:{name}") for name in names}

    def names_at(self, number: int, folders: Sequence[str]) -> list[str]:
        """The file paths under `folders` at baseline-N, sorted (the workspace is untouched)."""
        tag = self._tag(number)
        return sorted(line for line in self._run("ls-tree", "-r", "--name-only", tag, "--", *folders).splitlines()
                      if line)

    def commit_date(self, number: int) -> str:
        """When baseline-N was committed (ISO 8601)."""
        return self._run("log", "-1", "--format=%cI", self._tag(number)).strip()

    def tracked_files(self) -> list[str]:
        return sorted(line for line in self._run("ls-files").splitlines() if line)

    def is_clean(self) -> bool:
        """True when every change is committed (staging/ is ignored, so it does not count)."""
        return self._run("status", "--porcelain") == ""


def approve_and_baseline(
    workspace: Workspace, store: BaselineStore, name: str, message: str | None = None
) -> tuple[Baseline, list[str]]:
    """Approve an artifact in the manifest and commit the result as a new baseline.

    Returns the baseline and the downstream artifacts that became STALE.
    """
    manifest = workspace.load_manifest()
    made_stale = manifest.approve(name)
    workspace.save_manifest(manifest)
    text = message or f"approve {name} v{manifest.artifacts[name].version}"
    if made_stale:
        text += f" (stale: {', '.join(made_stale)})"
    return store.commit_baseline(text), made_stale
