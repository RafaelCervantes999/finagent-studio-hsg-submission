"""Showcase export (Master Spec FR-17, Blueprint WP13 to WP15): put a workspace's approved deliverables into the
repository, readable on GitHub and reproducible.

export_showcase(source, target) writes, from the workspace's latest baseline (never from unapproved files):
  requirements.json/.md, design/, src/, tests/, deploy/, manifest.json, module_history/
                   the approved files exactly as committed at the latest baseline
  events.jsonl, changes.jsonl, test_runs/, deploy_runs/
                   the logs as they are now (agent steps and tokens, changes, test and smoke runs after the baseline)
  history.bundle   the workspace's whole git history (every baseline-N tag) in one file
  SHOWCASE.md      what the folder holds, the baselines, the artifact versions, the last test run, how to reproduce
  replay/          when the workspace was run in record mode: its recorded model answers (llm_cache.tar.gz, one
                   readable index.json) and, when given, the scripted scenarios that replay them (scenarios.json)

import_showcase(bundle folder, workspaces folder, slug) restores a workspace from history.bundle, with its
baselines, so Studio opens it like the original (viewing, testing, deploying and maintenance need no model call).
With baseline=N it restores the workspace as it was at baseline-N (later baselines are left out), with the recorded
answers in llm_cache/: the start of a recorded scenario, which FINAGENT_LLM_MODE=replay then runs without a key.

Safety: the source workspace is only read (git archive and git bundle read the repository); runtime/, staging/,
exports/, .env files and app data are never exported; the export is refused if a credential is found in any file
or in any version in the history (only its kind and file are reported, never the value); an existing folder is
replaced only when asked and only if it is empty or an earlier export.
"""
from __future__ import annotations

import gzip
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from finagent.artifacts.baseline import GIT_SETTINGS, BaselineError, BaselineStore
from finagent.artifacts.workspace import LAYOUT_DIRS, Workspace, WorkspaceError

BUNDLE = "history.bundle"
README = "SHOWCASE.md"
REPLAY = "replay"
CACHE_ARCHIVE = "llm_cache.tar.gz"
CACHE_INDEX = "index.json"
SCENARIOS = "scenarios.json"
MARKER = "<!-- finagent showcase export -->"
NEVER_EXPORTED = ("runtime/", "staging/", "exports/", "llm_cache/", "data/", "publishing/")
LOGS = ("events.jsonl", "changes.jsonl", "test_runs/", "deploy_runs/")   # append-only records: the current ones
GIT_TIMEOUT = 120


class ShowcaseError(RuntimeError):
    pass


@dataclass
class ShowcaseExport:
    target: Path
    baseline: int
    files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _git(root: Path, *args: str, binary: bool = False) -> str | bytes:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(root), "GIT_TERMINAL_PROMPT": "0",
           "GIT_CONFIG_NOSYSTEM": "1"}
    try:
        done = subprocess.run(["git", *GIT_SETTINGS, *args], cwd=root, capture_output=True, timeout=GIT_TIMEOUT,
                              env=env, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ShowcaseError(f"git {args[0]} did not finish: {exc}") from exc
    if done.returncode != 0:
        raise ShowcaseError(f"git {args[0]} failed: {done.stderr.decode(errors='replace').strip()[-300:]}")
    return done.stdout if binary else done.stdout.decode(errors="replace")


def _excluded(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.startswith(NEVER_EXPORTED) or name == ".env" or (name.startswith(".env.") and
                                                                  name != ".env.example")


def credential_findings(files: dict[str, str]) -> list[str]:
    """Credentials in these texts, by kind and file (the value is never repeated). The same patterns and known
    values as publishing.content_problems, without its release-only rules."""
    from finagent.orchestrator.publishing import SECRET_PATTERNS, _known_secret_values
    secrets = _known_secret_values()
    found = []
    for path, text in sorted(files.items()):
        for kind, pattern in SECRET_PATTERNS:
            if pattern.search(text):
                found.append(f"{path} contains what looks like a {kind}")
        for setting, value in secrets.items():
            if value in text:
                found.append(f"{path} contains the value of {setting}")
    return found


def _history_findings(root: Path) -> list[str]:
    """Credentials in any version of any file in the history (every commit, every tag)."""
    patch = _git(root, "log", "--all", "-p", "--no-color", "--no-ext-diff", "--format=commit %H")
    return [finding.replace("history contains", "the git history contains")
            for finding in credential_findings({"history": patch})]


def _replaceable(target: Path) -> bool:
    if not target.exists():
        return True
    entries = [p.name for p in target.iterdir()]
    if set(entries) <= {".gitkeep", ".DS_Store"}:
        return True
    readme = target / README
    return readme.is_file() and MARKER in readme.read_text(encoding="utf-8", errors="replace")


def _cache_entries(workspace: Workspace) -> list[Path]:
    return sorted(workspace.cache_dir.glob("*.json")) if workspace.cache_dir.is_dir() else []


def _write_replay(workspace: Workspace, folder: Path, scenarios: dict | None) -> list[str]:
    """replay/: the recorded answers as one reproducible archive (sorted, fixed dates) plus a readable index, and the
    scenarios that replay them. Every entry is scanned for credentials first."""
    entries = _cache_entries(workspace)
    if not entries and scenarios is None:
        return []
    folder.mkdir()
    written = []
    texts = {f"llm_cache/{p.name}": p.read_text(encoding="utf-8") for p in entries}
    problems = credential_findings(texts)
    if problems:
        raise ShowcaseError("not exported, credentials found: " + "; ".join(problems))
    if entries:
        index = []
        with open(folder / CACHE_ARCHIVE, "wb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as zipped:
                with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as tar:
                    for path in entries:
                        data = path.read_bytes()
                        info = tarfile.TarInfo(f"llm_cache/{path.name}")
                        info.size, info.mtime, info.mode = len(data), 0, 0o644
                        tar.addfile(info, io.BytesIO(data))
                        try:
                            entry = json.loads(data)
                            result, request = entry.get("result", {}), entry.get("request", {})
                            usage = result.get("usage") or {}
                            index.append({"key": path.stem, "recorded_at": entry.get("recorded_at"),
                                          "model": request.get("model"),
                                          "messages": len(request.get("messages") or []),
                                          "total_tokens": usage.get("total_tokens")})
                        except (ValueError, AttributeError):
                            index.append({"key": path.stem, "unreadable": True})
        (folder / CACHE_INDEX).write_text(json.dumps({"entries": len(index), "answers": index}, indent=1) + "\n",
                                          encoding="utf-8")
        written += [f"{REPLAY}/{CACHE_ARCHIVE}", f"{REPLAY}/{CACHE_INDEX}"]
    if scenarios is not None:
        (folder / SCENARIOS).write_text(json.dumps(scenarios, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(f"{REPLAY}/{SCENARIOS}")
    return written


def restore_cache(folder: Path, workspace: Workspace) -> int:
    """Unpack the showcase's recorded answers into the workspace's llm_cache/ (existing entries are kept)."""
    archive = folder / REPLAY / CACHE_ARCHIVE
    if not archive.is_file():
        return 0
    workspace.cache_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar.getmembers():
            name = member.name.removeprefix("llm_cache/")
            if not member.isfile() or not re.fullmatch(r"[0-9a-f]{64}\.json", name):
                continue                                    # only cache entries, never another path
            target = workspace.cache_dir / name
            if not target.exists():
                source = tar.extractfile(member)
                if source is not None:
                    target.write_bytes(source.read())
                    count += 1
    return count


def _summary(workspace: Workspace, store: BaselineStore, files: list[str], unexported: list[str]) -> str:
    manifest = workspace.load_manifest()
    lines = [MARKER, f"# {workspace.project}", "",
             "Exported from a FinAgent Studio workspace. Every file is the approved version committed at the "
             "latest baseline; nothing unapproved, no runtime data and no credentials are included.", "",
             "## Artifacts", "", "| Artifact | State | Approved version |", "|---|---|---|"]
    for name, record in manifest.artifacts.items():
        lines.append(f"| {name} | {record.state} | {record.approved_version or '-'} |")
    lines += ["", "## Baselines (approvals)", "", "| Baseline | Date | Approval |", "|---|---|---|"]
    for baseline in store.history():
        lines.append(f"| baseline-{baseline.number} | {store.commit_date(baseline.number)[:10]} | "
                     f"{baseline.message.replace('|', '/')} |")
    runs = sorted((workspace.root / "test_runs").glob("run-*.json"))
    if runs:
        try:
            run = json.loads(runs[-1].read_text(encoding="utf-8"))
            cases = run.get("cases", [])
            passed = sum(1 for c in cases if c.get("outcome") == "passed")
            lines += ["", "## Last test run", "", f"{run.get('id')} ({run.get('started_at', '')[:10]}): "
                      f"{passed} of {len(cases)} tests passed, status {run.get('status')}."]
        except (OSError, ValueError):
            pass
    counts: dict[str, int] = {}
    for path in files:
        top = path.split("/", 1)[0] if "/" in path else "(top level)"
        counts[top] = counts.get(top, 0) + 1
    lines += ["", "## Contents", "", "| Folder | Files |", "|---|---|"]
    lines += [f"| {top} | {n} |" for top, n in sorted(counts.items())]
    lines += ["", f"`{BUNDLE}` holds the whole git history: one commit and tag per approval.", "",
              "## Reproduce", "", "Restore the workspace, with its baselines, and open it in FinAgent Studio:", "",
              "```bash", f".venv/bin/python scripts/showcase.py import {{this folder}} --slug <new_name>",
              ".venv/bin/python -m streamlit run app.py", "```", "",
              "Viewing, running the tests (P5), launching the app (P6) and inspecting changes (P7) need no model "
              "call. Re-running an AI phase calls the model (live mode).", ""]
    entries = _cache_entries(workspace)
    if entries:
        lines += ["## Replay without a key", "",
                  f"`{REPLAY}/` holds {len(entries)} recorded model answers (record mode) and the scenarios that use "
                  "them. Replay every scenario from its start baseline and compare the result with the recording "
                  "(no API key, no network):", "", "```bash",
                  ".venv/bin/python scripts/showcase.py verify {this folder}", "```", "",
                  "Or restore the start and click through Studio yourself with the scenario's exact texts:", "",
                  "```bash", ".venv/bin/python scripts/showcase.py import {this folder} --slug <name> --baseline <start>",
                  "FINAGENT_LLM_MODE=replay .venv/bin/python -m streamlit run app.py", "```", ""]
    if unexported:
        lines += ["## Not exported", "", "Files changed after the latest baseline (not approved): "
                  + ", ".join(f"`{p}`" for p in unexported[:20]) + ("…" if len(unexported) > 20 else ""), ""]
    return "\n".join(lines)


def export_showcase(source: Path, target: Path, *, replace: bool = False,
                    scenarios: dict | None = None) -> ShowcaseExport:
    """Export the latest baseline of the workspace at `source` into `target` (see the module docstring)."""
    try:
        workspace = Workspace.open(source)
    except (WorkspaceError, OSError, ValueError) as exc:
        raise ShowcaseError(f"{source} is not a readable workspace: {exc}") from exc
    store = BaselineStore(workspace)
    try:
        history = store.history()
    except BaselineError as exc:
        raise ShowcaseError(f"could not read the baselines: {exc}") from exc
    if not history:
        raise ShowcaseError("the workspace has no baseline yet: approve at least the requirements first")
    latest = history[-1].number
    if target.exists() and not (replace and _replaceable(target)):
        if any(p.name not in {".gitkeep", ".DS_Store"} for p in target.iterdir()):
            raise ShowcaseError(f"{target} is not empty; pass replace=True to overwrite an earlier export"
                                if _replaceable(target) else f"{target} holds files that are not an export")

    target.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".showcase-", dir=target.parent))   # same disk: the final move is atomic
    try:
        archive = work / "baseline.tar"
        archive.write_bytes(_git(workspace.root, "archive", "--format=tar", f"baseline-{latest}", binary=True))
        tree = work / "tree"
        tree.mkdir()
        with tarfile.open(archive) as tar:
            members = [m for m in tar.getmembers() if (m.isfile() or m.isdir()) and not _excluded(m.name)]
            tar.extractall(tree, members=members, filter="data")
        archive.unlink()
        for log in LOGS:                      # logs keep growing after an approval (test runs, launches, changes)
            current = workspace.root / log
            if current.is_file():
                shutil.copy2(current, tree / log)
            elif current.is_dir():
                shutil.copytree(current, tree / log, dirs_exist_ok=True)
        files = sorted(str(p.relative_to(tree)) for p in tree.rglob("*") if p.is_file())
        texts = {}
        for path in files:
            try:
                texts[path] = (tree / path).read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
        problems = credential_findings(texts) + _history_findings(workspace.root)
        if problems:
            raise ShowcaseError("not exported, credentials found: " + "; ".join(problems))
        _git(workspace.root, "bundle", "create", str(tree / BUNDLE), "--all")
        _git(workspace.root, "bundle", "verify", str(tree / BUNDLE))
        status = _git(workspace.root, "status", "--porcelain")
        unexported = sorted({line[3:] for line in status.splitlines()
                             if line[3:] and not _excluded(line[3:]) and not line[3:].startswith(LOGS)})
        files += _write_replay(workspace, tree / REPLAY, scenarios)
        (tree / README).write_text(_summary(workspace, store, files, unexported), encoding="utf-8")
        warnings = [f"{len(unexported)} file(s) changed after baseline-{latest} are not approved and were not "
                    "exported"] if unexported else []
        if target.exists():
            shutil.rmtree(target)
        os.replace(tree, target)
        return ShowcaseExport(target=target, baseline=latest, files=files + [BUNDLE, README], warnings=warnings)
    finally:
        shutil.rmtree(work, ignore_errors=True)


SLUG = re.compile(r"^[a-z0-9_]{2,41}$")


def import_showcase(folder: Path, workspaces_root: Path, slug: str, baseline: int | None = None) -> Workspace:
    """Restore the exported workspace (with every baseline) as workspaces_root/slug; never overwrites. With
    `baseline`, restore it as it was at that baseline (later baselines are left out) with the recorded answers."""
    if not SLUG.match(slug):
        raise ShowcaseError("the workspace name must be 2-41 lowercase letters, digits or underscores")
    bundle = folder / BUNDLE
    if not bundle.is_file():
        raise ShowcaseError(f"{folder} has no {BUNDLE}")
    destination = workspaces_root / slug
    if destination.exists():
        raise ShowcaseError(f"{destination} already exists; choose another name")
    workspaces_root.mkdir(parents=True, exist_ok=True)
    _git(workspaces_root, "clone", "-q", "--branch", "main", str(bundle.resolve()), slug)
    try:
        _git(destination, "remote", "remove", "origin")
        _git(destination, "fetch", "-q", "--tags", str(bundle.resolve()))
        if baseline is not None:
            tags = [line for line in _git(destination, "tag", "--list", "baseline-*").split() if line]
            if f"baseline-{baseline}" not in tags:
                raise ShowcaseError(f"the history has no baseline-{baseline}")
            _git(destination, "reset", "-q", "--hard", f"baseline-{baseline}")
            later = [t for t in tags if int(t.removeprefix("baseline-")) > baseline]
            if later:
                _git(destination, "tag", "-d", *later)
        for directory in LAYOUT_DIRS:        # empty folders (staging/, llm_cache/) are not in git
            (destination / directory).mkdir(parents=True, exist_ok=True)
        workspace = Workspace.open(destination)
        if baseline is not None:
            restore_cache(folder, workspace)
            if workspace.load_manifest().baseline != baseline:
                raise ShowcaseError(f"baseline-{baseline} does not hold its own manifest")
        workspace.load_manifest()
        if not BaselineStore(workspace).history():
            raise ShowcaseError("the restored history has no baselines")
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    return workspace
