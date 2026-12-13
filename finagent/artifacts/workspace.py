"""Workspace folder for one FinAgent project (blueprint section 08).

workspaces/<name>/
  workspace.json          project metadata
  requirements.json       canonical requirements
  requirements.md         rendered view, never edited by hand
  design/model.json       canonical design
  design/behavior/        sequence and activity diagrams (.puml)
  design/generated/       PlantUML rendered from model.json
  design/rendered/        SVG images
  src/  tests/  deploy/   the generated application
  staging/                proposals waiting for approval (git-ignored)
  llm_cache/              recorded LLM answers for replay
  manifest.json           artifact states, versions, file hashes
  events.jsonl            gateway event log
  changes.jsonl           change requests and decisions

Every write is atomic. Agents never write workspace files directly: they stage
proposals, and only apply_staged() (after developer approval) moves them in.
"""
from __future__ import annotations

import difflib
import hashlib
import os
from pathlib import Path, PurePosixPath
from typing import Iterable, Literal

from pydantic import BaseModel, Field

from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument

WORKSPACE_FILE = "workspace.json"
LAYOUT_DIRS = (
    "design/behavior", "design/generated", "design/rendered",
    "src", "tests", "deploy", "staging", "llm_cache",
)
PROTECTED_FILES = {"workspace.json", "manifest.json", "events.jsonl", "changes.jsonl", ".gitignore"}
PROTECTED_DIRS = {"staging", "llm_cache", ".git", "test_runs",   # test_runs: P5 results, written only by run_tests
                  "deploy_runs", "runtime", "exports", "publishing",   # P6: run records, local deployment, exported packages
                  "maintenance"}                                       # P7: drift exceptions, kept hand edits
WORKSPACE_GITIGNORE = "staging/\n__pycache__/\n*.tmp\nruntime/\nexports/\n"


class WorkspaceError(RuntimeError):
    """Raised for invalid workspace operations or refused paths."""


class WorkspaceInfo(BaseModel):
    """Contents of workspace.json."""

    project: str = Field(min_length=1)
    schema_version: int = 1


def atomic_write_text(path: Path, text: str) -> None:
    """Write via a temporary file and a rename, so the file is never half-written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Workspace:
    """All file operations for one project workspace."""

    def __init__(self, root: Path | str, info: WorkspaceInfo) -> None:
        self.root = Path(root)
        self.info = info

    # ---------- create and open ----------

    @classmethod
    def create(cls, root: Path | str, project: str) -> "Workspace":
        root = Path(root)
        if root.exists() and any(root.iterdir()):
            raise WorkspaceError(f"{root} already exists and is not empty")
        info = WorkspaceInfo(project=project)
        for directory in LAYOUT_DIRS:
            (root / directory).mkdir(parents=True, exist_ok=True)
        atomic_write_text(root / WORKSPACE_FILE, info.model_dump_json(indent=2) + "\n")
        atomic_write_text(root / ".gitignore", WORKSPACE_GITIGNORE)
        workspace = cls(root, info)
        workspace.save_manifest(Manifest())
        return workspace

    @classmethod
    def open(cls, root: Path | str) -> "Workspace":
        root = Path(root)
        info_path = root / WORKSPACE_FILE
        if not info_path.exists():
            raise WorkspaceError(f"{root} is not a FinAgent workspace (no {WORKSPACE_FILE})")
        return cls(root, WorkspaceInfo.model_validate_json(info_path.read_text(encoding="utf-8")))

    @property
    def project(self) -> str:
        return self.info.project

    # ---------- standard paths ----------

    @property
    def requirements_path(self) -> Path:
        return self.root / "requirements.json"

    @property
    def requirements_markdown_path(self) -> Path:
        return self.root / "requirements.md"

    @property
    def design_path(self) -> Path:
        return self.root / "design" / "model.json"

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    @property
    def staging_dir(self) -> Path:
        return self.root / "staging"

    @property
    def cache_dir(self) -> Path:
        return self.root / "llm_cache"

    @property
    def events_path(self) -> Path:
        return self.root / "events.jsonl"

    @property
    def changes_path(self) -> Path:
        return self.root / "changes.jsonl"

    # ---------- manifest ----------

    def load_manifest(self) -> Manifest:
        return Manifest.model_validate_json(self.manifest_path.read_text(encoding="utf-8"))

    def save_manifest(self, manifest: Manifest) -> None:
        atomic_write_text(self.manifest_path, manifest.model_dump_json(indent=2) + "\n")

    # ---------- requirements ----------

    def load_requirements(self) -> RequirementsDocument | None:
        if not self.requirements_path.exists():
            return None
        return RequirementsDocument.model_validate_json(self.requirements_path.read_text(encoding="utf-8"))

    def save_requirements(self, document: RequirementsDocument) -> None:
        """Write requirements.json and regenerate requirements.md."""
        atomic_write_text(self.requirements_path, document.model_dump_json(indent=2) + "\n")
        atomic_write_text(self.requirements_markdown_path, document.to_markdown())

    # ---------- design ----------

    def load_design(self) -> DesignModel | None:
        if not self.design_path.exists():
            return None
        return DesignModel.model_validate_json(self.design_path.read_text(encoding="utf-8"))

    def save_design(self, model: DesignModel) -> None:
        atomic_write_text(self.design_path, model.to_json() + "\n")

    # ---------- path safety ----------

    def safe_relative(self, relpath: str) -> str:
        """Normalise a workspace-relative path, refusing anything unsafe or protected."""
        pure = PurePosixPath(relpath)
        if (not relpath or relpath != relpath.strip() or "\\" in relpath
                or pure.is_absolute() or not pure.parts or ".." in pure.parts):
            raise WorkspaceError(f"refused path {relpath!r}: must be a relative path inside the workspace")
        if pure.parts[0] in PROTECTED_DIRS or (len(pure.parts) == 1 and pure.name in PROTECTED_FILES):
            raise WorkspaceError(f"refused path {relpath!r}: protected workspace location")
        target = (self.root / pure).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise WorkspaceError(f"refused path {relpath!r}: resolves outside the workspace")
        return pure.as_posix()

    # ---------- staging ----------

    def stage(self, relpath: str, content: str) -> str:
        """Write a proposed file into staging/; the workspace file is untouched."""
        key = self.safe_relative(relpath)
        atomic_write_text(self.staging_dir / key, content)
        return key

    def staged_files(self) -> list[str]:
        if not self.staging_dir.exists():
            return []
        return sorted(
            path.relative_to(self.staging_dir).as_posix()
            for path in self.staging_dir.rglob("*")
            if path.is_file() and not path.name.endswith(".tmp")
        )

    def diff_staged(self, paths: Iterable[str] | None = None) -> str:
        """Unified diff between the current workspace files and their staged proposals."""
        chunks = []
        for key in self._select_staged(paths):
            new = (self.staging_dir / key).read_text(encoding="utf-8")
            target = self.root / key
            old = target.read_text(encoding="utf-8") if target.exists() else ""
            chunks.append("".join(difflib.unified_diff(
                old.splitlines(keepends=True),
                new.splitlines(keepends=True),
                fromfile=f"a/{key}" if target.exists() else "/dev/null",
                tofile=f"b/{key}",
            )))
        return "".join(chunks)

    def apply_staged(
        self, paths: Iterable[str] | None = None, origin: Literal["generated", "manual"] = "generated"
    ) -> dict[str, str]:
        """Move approved proposals into the workspace and record their hashes in the manifest."""
        selected = self._select_staged(paths)
        manifest = self.load_manifest()
        applied: dict[str, str] = {}
        for key in selected:
            target = self.root / key
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(self.staging_dir / key, target)
            applied[key] = file_sha256(target)
            manifest.record_file(key, applied[key], origin)
        self.save_manifest(manifest)
        self._prune_staging()
        return applied

    def discard_staged(self, paths: Iterable[str] | None = None) -> list[str]:
        """Throw proposals away without touching the workspace."""
        selected = self._select_staged(paths)
        for key in selected:
            (self.staging_dir / key).unlink()
        self._prune_staging()
        return selected

    def _select_staged(self, paths: Iterable[str] | None) -> list[str]:
        staged = self.staged_files()
        if paths is None:
            return staged
        selected = [self.safe_relative(p) for p in paths]
        missing = [p for p in selected if p not in staged]
        if missing:
            raise WorkspaceError(f"not staged: {', '.join(missing)}")
        return selected

    def _prune_staging(self) -> None:
        """Remove empty folders left inside staging/ (staging/ itself stays)."""
        for directory in sorted(self.staging_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
                