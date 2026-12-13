"""Deterministic code review engine (WP4 Step 2b-5B-1).

load_code_review(workspace)   approved code (src/) vs the staged Developer proposal:
                              added, modified and unchanged files with exact line counts, a neutral
                              description, a Python outline (ast.parse, never executed), requirement
                              IDs named in docstrings, the design class each module implements (the
                              blueprint naming rule ExpenseService -> src/expense_service.py) with its
                              requirements, plus versions, design inputs and downstream STALE impact
                              taken from the manifest.
read_preview(), file_diff()   bounded, safe text for the review interface.

Generated code is untrusted: it is only read as bytes and parsed, never imported or executed.
Every path is checked against the workspace, symbolic links (as the file or as any parent folder)
are refused and never read or followed, secret-like files are never read or shown, binary and very
large files are summarised without content. Reviewing is read-only.
Deleting files is not part of the code artifact protocol (CodeProposal lists files to write), so a
proposal can add or modify files but not remove them; files the design no longer needs are reported.
"""
from __future__ import annotations

import ast
import difflib
import re
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from finagent.artifacts.design import DesignClass
from finagent.artifacts.manifest import ArtifactState, Manifest, downstream_of
from finagent.artifacts.workspace import Workspace, WorkspaceError, file_sha256

CODE_ROOTS = ("src",)                   # same roots the orchestrator stages for the code artifact (deploy/: P6)
MAX_REVIEW_BYTES = 200_000              # larger files are summarised without content
PREVIEW_LINES = 400
DIFF_LINES = 800
FileKind = Literal["added", "modified", "unchanged"]
FILE_KINDS: tuple[FileKind, ...] = ("added", "modified", "unchanged")

LANGUAGES = {
    ".py": "Python", ".sh": "Shell script", ".toml": "TOML", ".txt": "Text", ".md": "Markdown",
    ".yaml": "YAML", ".yml": "YAML", ".json": "JSON", ".cfg": "Config", ".ini": "Config",
    ".html": "HTML", ".css": "CSS", ".sql": "SQL", ".csv": "CSV",
}
SPECIAL_NAMES = {"Dockerfile": "Dockerfile", "Procfile": "Procfile", "Makefile": "Makefile"}
REQ_REF = re.compile(r"\bREQ-\d{3}\b")
SECRET_NAME = re.compile(
    r"^(\.env(\..+)?|.+\.(pem|key|p12|pfx|keystore|jks)|id_(rsa|dsa|ecdsa|ed25519)(\.pub)?"
    r"|credentials\.(json|ya?ml|toml|txt|env)|secrets?\.(json|ya?ml|toml|txt|env))$",
    re.IGNORECASE,
)
SAFE_TEMPLATES = {".env.example", ".env.sample", ".env.template"}
SECRET_DESCRIPTION = "Secret-like file: content excluded from the review"
SYMLINK_REFUSED = "symbolic links are not reviewed"


class Outline(BaseModel):
    """What a Python module defines, from its syntax tree."""

    classes: list[str] = Field(default_factory=list)
    functions: list[str] = Field(default_factory=list)
    methods: dict[str, list[str]] = Field(default_factory=dict)
    requirement_refs: list[str] = Field(default_factory=list)
    syntax_error: str | None = None


class FileReview(BaseModel):
    """One file of the code artifact, approved and/or proposed."""

    path: str
    kind: FileKind
    language: str
    in_proposal: bool
    tracked: bool = False                 # recorded in the manifest (approved through the workflow)
    size_bytes: int | None = None
    line_count: int | None = None
    lines_added: int | None = None
    lines_removed: int | None = None
    binary: bool = False
    too_large: bool = False
    secret: bool = False
    description: str
    classes: list[str] = Field(default_factory=list)
    functions: list[str] = Field(default_factory=list)
    requirement_refs: list[str] = Field(default_factory=list)
    design_class: str | None = None
    design_traces: list[str] = Field(default_factory=list)
    missing_methods: list[str] = Field(default_factory=list)
    syntax_error: str | None = None
    problems: list[str] = Field(default_factory=list)


class CodeReview(BaseModel):
    """Everything the review interface needs for the code artifact."""

    status: Literal["no_proposal", "ok"]
    approved_version: int | None = None
    proposed_version: int | None = None
    design_version: int | None = None
    built_on_design: int | None = None
    blocking_inputs: list[str] = Field(default_factory=list)
    outdated_inputs: list[str] = Field(default_factory=list)
    files: list[FileReview] = Field(default_factory=list)
    refused: list[str] = Field(default_factory=list)
    missing_files: list[str] = Field(default_factory=list)
    not_in_design: list[str] = Field(default_factory=list)
    untraced_design_classes: list[str] = Field(default_factory=list)
    downstream_stale: list[str] = Field(default_factory=list)
    deletions_supported: bool = False

    @property
    def proposal_files(self) -> list[FileReview]:
        return [f for f in self.files if f.in_proposal]

    def by_kind(self, kind: FileKind, proposal_only: bool = False) -> list[FileReview]:
        scope = self.proposal_files if proposal_only else self.files
        return [f for f in scope if f.kind == kind]

    def counts(self, proposal_only: bool = False) -> dict[str, int]:
        return {kind: len(self.by_kind(kind, proposal_only)) for kind in FILE_KINDS}

    @property
    def problems(self) -> list[str]:
        missing = [f"approved file missing from the workspace: {path}" for path in self.missing_files]
        return self.refused + missing + [problem for f in self.files for problem in f.problems]


# ---------- classification helpers ----------

def language_of(path: str) -> str:
    pure = PurePosixPath(path)
    if pure.name in SPECIAL_NAMES:
        return SPECIAL_NAMES[pure.name]
    return LANGUAGES.get(pure.suffix.lower(), "Text" if not pure.suffix else "File")


def is_secret_name(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.lower() not in SAFE_TEMPLATES and bool(SECRET_NAME.match(name))


def is_code_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return bool(parts) and parts[0] in CODE_ROOTS and "__pycache__" not in parts and not path.endswith(".pyc")


def python_outline(source: str) -> Outline:
    """Classes, functions, methods and REQ-### in docstrings. Parses only; nothing is executed."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return Outline(syntax_error=f"line {exc.lineno}: {exc.msg}")
    except (ValueError, RecursionError, MemoryError):
        return Outline(syntax_error="the file could not be parsed")
    classes, functions, methods = [], [], {}
    docs = [ast.get_docstring(tree) or ""]
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            classes.append(node.name)
            docs.append(ast.get_docstring(node) or "")
            members = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            methods[node.name] = [m.name for m in members]
            docs += [ast.get_docstring(m) or "" for m in members]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(node.name)
            docs.append(ast.get_docstring(node) or "")
    refs = sorted({ref for doc in docs for ref in REQ_REF.findall(doc)})
    return Outline(classes=classes, functions=functions, methods=methods, requirement_refs=refs)


def line_counts(old: str, new: str) -> tuple[int, int]:
    """Exact (added, removed) line counts between two texts."""
    old_lines, new_lines = old.splitlines(), new.splitlines()
    added = removed = 0
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
    return added, removed


# ---------- safe reading ----------

class _Content(BaseModel):
    text: str | None = None
    binary: bool = False
    too_large: bool = False
    size: int = 0


def _checked(workspace: Workspace, base: Path, key: str) -> tuple[Path | None, str | None]:
    """A safe path under `base`, or the exact reason it is refused.

    Order matters, and nothing is read or followed before the last step:
      1. lexical checks (no filesystem access): empty, padded, backslashes, absolute, '..';
      2. every component from `base` down to the target is checked for a symbolic link
         (is_symlink inspects the link itself and does not follow it);
      3. the workspace rules (protected names, workspace boundary) via safe_relative();
      4. the final location must stay inside `base`.
    """
    pure = PurePosixPath(key)
    if (not key or key != key.strip() or "\\" in key or pure.is_absolute()
            or not pure.parts or ".." in pure.parts):
        return None, f"refused path {key!r}: must be a relative path inside the workspace"
    clean = pure.as_posix()
    if base != workspace.root and base.is_symlink():
        return None, f"{clean}: {SYMLINK_REFUSED} (via {base.name}/)"
    current = base
    for index, part in enumerate(pure.parts):
        current = current / part
        if current.is_symlink():
            if index == len(pure.parts) - 1:
                return None, f"{clean}: {SYMLINK_REFUSED}"
            return None, f"{clean}: {SYMLINK_REFUSED} (via {'/'.join(pure.parts[:index + 1])}/)"
    try:
        clean = workspace.safe_relative(clean)
    except WorkspaceError as exc:
        return None, str(exc)
    path = base / clean
    if not path.resolve().is_relative_to(base.resolve()):
        return None, f"{clean}: resolves outside the workspace"
    return path, None


def _read(path: Path) -> _Content:
    size = path.stat().st_size
    if size > MAX_REVIEW_BYTES:
        return _Content(too_large=True, size=size)
    data = path.read_bytes()
    if b"\x00" in data[:8192]:
        return _Content(binary=True, size=size)
    try:
        return _Content(text=data.decode("utf-8"), size=size)
    except UnicodeDecodeError:
        return _Content(binary=True, size=size)


def _truncate(text: str, max_lines: int) -> str:
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text
    return "\n".join(lines[:max_lines]) + f"\n… {len(lines) - max_lines} more lines not shown"


def read_preview(workspace: Workspace, path: str, proposed: bool = True, max_lines: int = PREVIEW_LINES) -> str | None:
    """Bounded text of a proposed (staged) or approved code file; None if it must not be shown."""
    if not is_code_path(path) or is_secret_name(path):
        return None
    base = workspace.staging_dir if proposed else workspace.root
    checked, reason = _checked(workspace, base, path)
    if reason or checked is None or not checked.is_file():
        return None
    content = _read(checked)
    return None if content.text is None else _truncate(content.text, max_lines)


def file_diff(workspace: Workspace, path: str, max_lines: int = DIFF_LINES) -> str | None:
    """Bounded unified diff (approved -> proposed) for one code file; None if it must not be shown."""
    if not is_code_path(path) or is_secret_name(path):
        return None
    staged, reason = _checked(workspace, workspace.staging_dir, path)
    if reason or staged is None or not staged.is_file():
        return None
    approved, reason = _checked(workspace, workspace.root, path)
    if reason or approved is None:
        return None
    new = _read(staged)
    old = _read(approved) if approved.is_file() else _Content(text="")
    if new.text is None or old.text is None:
        return None
    diff = "".join(difflib.unified_diff(
        old.text.splitlines(keepends=True), new.text.splitlines(keepends=True),
        fromfile=f"a/{path}" if approved.is_file() else "/dev/null", tofile=f"b/{path}"))
    return _truncate(diff, max_lines)


# ---------- per-file review ----------

def _describe(kind: FileKind, language: str, in_proposal: bool, line_count: int,
              added: int | None, removed: int | None, classes: list[str]) -> str:
    if kind == "added":
        text = f"{language} file added ({line_count} lines)"
        return text + (f", defines {', '.join(classes)}" if classes else "")
    if kind == "modified":
        return f"{language} file modified (+{added} −{removed} lines)"
    return f"{language} file unchanged" + (", identical in the proposal" if in_proposal else ", not part of this proposal")


def _design_link(design_class: DesignClass, outline: Outline) -> tuple[list[str], list[str], list[str]]:
    """(design traces, missing methods, problems) for a module implementing a design class."""
    traces = sorted(set(design_class.traces) | {t for m in design_class.methods for t in m.traces})
    if outline.syntax_error is not None:
        return traces, [], []
    if design_class.name not in outline.classes:
        return traces, [], [f"design class {design_class.name} is not defined in this module"]
    defined = outline.methods.get(design_class.name, [])
    missing = [m.name for m in design_class.methods if m.name not in defined]
    problems = [f"methods from the design missing: {', '.join(missing)}"] if missing else []
    return traces, missing, problems


def _file_review(key: str, approved: Path | None, staged: Path | None, tracked: bool,
                 by_module: dict[str, DesignClass]) -> FileReview:
    current = staged or approved
    if approved is None:
        kind: FileKind = "added"
    elif staged is None:
        kind = "unchanged"
    else:
        kind = "unchanged" if file_sha256(approved) == file_sha256(staged) else "modified"
    language = language_of(key)
    base = {"path": key, "kind": kind, "language": language, "in_proposal": staged is not None,
            "tracked": tracked, "size_bytes": current.stat().st_size}

    if is_secret_name(key):
        return FileReview(**base, secret=True, description=SECRET_DESCRIPTION,
                          problems=[f"{key}: secret-like file in the code artifact; its content is not shown"])

    new = _read(current)
    old = _read(approved) if kind == "modified" else None
    if new.binary or (old is not None and old.binary):
        return FileReview(**base, binary=True, description=f"Binary file {kind}")
    if new.too_large or (old is not None and old.too_large):
        return FileReview(**base, too_large=True,
                          description=f"{language} file {kind}; too large to compare ({new.size:,} bytes)")

    lines = new.text.splitlines()
    added = removed = None
    if kind == "added":
        added, removed = len(lines), 0
    elif kind == "modified":
        added, removed = line_counts(old.text, new.text)
    fields: dict = {"line_count": len(lines), "lines_added": added, "lines_removed": removed}
    problems: list[str] = []
    classes: list[str] = []
    if key.endswith(".py"):
        outline = python_outline(new.text)
        classes = outline.classes
        fields.update(classes=outline.classes, functions=outline.functions,
                      requirement_refs=outline.requirement_refs, syntax_error=outline.syntax_error)
        if outline.syntax_error:
            problems.append(f"{key}: Python syntax error at {outline.syntax_error}")
        design_class = by_module.get(key)
        if design_class is not None:
            traces, missing, link_problems = _design_link(design_class, outline)
            fields.update(design_class=design_class.id, design_traces=traces, missing_methods=missing)
            problems += [f"{key}: {p}" for p in link_problems]
    description = _describe(kind, language, staged is not None, len(lines), added, removed, classes)
    return FileReview(**base, **fields, description=description, problems=problems)


# ---------- workspace loader ----------

def _symlinks_under(base: Path, start: Path) -> set[str]:
    """Symbolic links at or below `start` (a code root), as keys relative to `base`. Links are not followed."""
    if start.is_symlink():
        return {start.relative_to(base).as_posix()}
    if not start.is_dir():
        return set()
    return {path.relative_to(base).as_posix() for path in start.rglob("*") if path.is_symlink()}


def _staged_keys(workspace: Workspace) -> set[str]:
    """Staged code files, plus symbolic links in staging (including linked folders) so they get refused."""
    keys = {key for key in workspace.staged_files() if is_code_path(key)}
    for root in CODE_ROOTS:
        keys |= {key for key in _symlinks_under(workspace.staging_dir, workspace.staging_dir / root)
                 if is_code_path(key)}
    return keys


def _approved_keys(workspace: Workspace, manifest: Manifest) -> set[str]:
    """Code files recorded in the manifest plus code files and symbolic links present on disk."""
    keys = {key for key in manifest.files if is_code_path(key)}
    for root in CODE_ROOTS:
        base = workspace.root / root
        keys |= {key for key in _symlinks_under(workspace.root, base) if is_code_path(key)}
        if base.is_dir() and not base.is_symlink():
            for path in base.rglob("*"):
                key = path.relative_to(workspace.root).as_posix()
                if path.is_file() and not path.is_symlink() and is_code_path(key):
                    keys.add(key)
    return keys


def load_code_review(workspace: Workspace) -> CodeReview:
    """Approved vs staged code for a workspace. Read-only; never raises for missing or unusual files."""
    manifest = workspace.load_manifest()
    record = manifest.artifacts.get("code")
    design_record = manifest.artifacts.get("design")
    approved_version = record.approved_version if record else None
    proposed_version = record.version if record and record.state == ArtifactState.IN_REVIEW else None
    try:
        design = workspace.load_design()
    except ValidationError:
        design = None
    by_module = {c.module_path: c for c in design.classes} if design else {}

    refused: list[str] = []
    staged: dict[str, Path] = {}
    for key in sorted(_staged_keys(workspace)):
        path, reason = _checked(workspace, workspace.staging_dir, key)
        if reason:
            refused.append(f"proposal: {reason}")
        elif path.is_file():
            staged[key] = path
    approved: dict[str, Path] = {}
    for key in sorted(_approved_keys(workspace, manifest)):
        path, reason = _checked(workspace, workspace.root, key)
        if reason:
            refused.append(f"approved code: {reason}")
        elif path.is_file():
            approved[key] = path
    missing = sorted(key for key in manifest.files if is_code_path(key)
                     and not (workspace.root / key).exists() and not (workspace.root / key).is_symlink())

    files = [_file_review(key, approved.get(key), staged.get(key), key in manifest.files, by_module)
             for key in sorted(set(staged) | set(approved))]
    paths = {f.path for f in files}
    not_in_design = [f.path for f in files if design is not None and f.path.startswith("src/")
                     and f.path.endswith(".py") and PurePosixPath(f.path).name != "__init__.py"
                     and f.design_class is None]
    untraced = [c.id for c in design.classes if c.module_path not in paths] if design else []

    replaces_approved = (approved_version is not None and proposed_version is not None
                         and proposed_version > approved_version)
    downstream = [name for name in downstream_of("code") if replaces_approved and manifest.artifacts.get(name)
                  and manifest.artifacts[name].state in (ArtifactState.APPROVED, ArtifactState.IN_REVIEW)]

    return CodeReview(
        status="ok" if staged or any(r.startswith("proposal:") for r in refused) else "no_proposal",
        approved_version=approved_version,
        proposed_version=proposed_version,
        design_version=design_record.approved_version if design_record else None,
        built_on_design=record.based_on.get("design") if record else None,
        blocking_inputs=manifest.blocking_inputs("code"),
        outdated_inputs=manifest.outdated_inputs("code") if record else [],
        files=files,
        refused=refused,
        missing_files=missing,
        not_in_design=not_in_design,
        untraced_design_classes=untraced,
        downstream_stale=downstream,
    )
