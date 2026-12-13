"""P5 at scale: the Tester writes the test suite in batches of related requirements.

A real medium run (21 modules) exhausted the Tester's whole answer budget in one reply; raising the ceiling only moved
the limit. When the approved requirements need more than one batch, the Tester runs once per batch instead.

plan_batches(requirements, design)   deterministic batches: the requirements of each use case stay together (in the
                                     design's use-case order), consecutive use cases share a batch while it has room,
                                     a use case larger than a batch is split, and requirements no use case traces come
                                     last. One batch (a small project) means the single run as before.
check_batch(batch, proposal, done)   a batch may only tag its own requirements, may not write a file an earlier batch
                                     wrote, and may not define the same test twice in one file.
merge(batches, done)                 the complete suite in batch order, for one review.
BatchProgress                        completed batches, kept in staging/.test_batches/progress.json (git-ignored, not
                                     part of any proposal) with a fingerprint of the inputs, so a failed or truncated
                                     batch is retried alone and a change of the inputs starts again from the first.
Nothing partial is ever staged as tests: the orchestrator stages the merged suite only when every batch is done.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re

from pydantic import BaseModel, Field

from finagent.artifacts.design import DesignModel
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, atomic_write_text

MAX_BATCH_REQUIREMENTS = 5
BATCH_DIR = ".test_batches"
PROGRESS = "progress.json"
REQ_MARK = re.compile(r"@pytest\.mark\.req\(([^)]*)\)")
REQ_ID = re.compile(r"REQ-\d+")


class TestBatch(BaseModel):
    __test__ = False  # not a pytest test class

    id: str
    requirement_ids: list[str]
    use_cases: list[str] = Field(default_factory=list)


class BatchProgress(BaseModel):
    fingerprint: str
    done: dict[str, dict] = Field(default_factory=dict)      # batch id -> {"files": [{path, content}], "covers": [..]}


def plan_batches(requirements: RequirementsDocument, design: DesignModel | None,
                 max_requirements: int | None = None) -> list[TestBatch]:
    size = max(1, max_requirements or MAX_BATCH_REQUIREMENTS)
    order = [r.id for r in requirements.requirements]
    groups: list[tuple[str, list[str]]] = []
    assigned: set[str] = set()
    for use_case in (design.use_cases if design else []):
        ids = [r for r in order if r in use_case.traces and r not in assigned]
        assigned.update(ids)
        groups += [(use_case.id, ids[i:i + size]) for i in range(0, len(ids), size)]
    rest = [r for r in order if r not in assigned]
    groups += [("other", rest[i:i + size]) for i in range(0, len(rest), size)]
    batches: list[tuple[list[str], list[str]]] = []
    for label, ids in groups:
        if not ids:
            continue
        if batches and len(batches[-1][0]) + len(ids) <= size:
            batches[-1][0].extend(ids)
            batches[-1][1].append(label)
        else:
            batches.append((list(ids), [label]))
    return [TestBatch(id=f"B{n:02d}", requirement_ids=ids, use_cases=labels)
            for n, (ids, labels) in enumerate(batches, start=1)]


def fingerprint(workspace: Workspace, batches: list[TestBatch], extra: str = "") -> str:
    """What a completed batch depends on: the approved requirements and design, the code version and the plan."""
    manifest = workspace.load_manifest()
    code = manifest.artifacts.get("code")
    parts = [(workspace.root / p).read_text(encoding="utf-8") if (workspace.root / p).is_file() else ""
             for p in ("requirements.json", "design/model.json")]
    parts += [str(code.approved_version if code else None), json.dumps([b.model_dump() for b in batches]), extra]
    return hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()


def _path(workspace: Workspace):
    return workspace.staging_dir / BATCH_DIR / PROGRESS


def load_progress(workspace: Workspace, expected: str) -> BatchProgress:
    """The completed batches for these inputs; a progress file of other inputs is ignored (and later replaced)."""
    path = _path(workspace)
    if path.is_file():
        try:
            progress = BatchProgress.model_validate_json(path.read_text(encoding="utf-8"))
            if progress.fingerprint == expected:
                return progress
        except ValueError:
            pass
    return BatchProgress(fingerprint=expected)


def save_progress(workspace: Workspace, progress: BatchProgress) -> None:
    path = _path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, progress.model_dump_json(indent=2) + "\n")


def clear_progress(workspace: Workspace) -> None:
    path = _path(workspace)
    path.unlink(missing_ok=True)
    if path.parent.is_dir() and not any(path.parent.iterdir()):
        path.parent.rmdir()


def tagged_requirements(content: str) -> set[str]:
    return {i for args in REQ_MARK.findall(content) for i in REQ_ID.findall(args)}


def _defined_twice(content: str) -> list[str]:
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return []                 # a syntax error is reported by the test run, not here
    twice = []
    for scope in [tree, *[n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]]:
        names = [n.name for n in scope.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and n.name.startswith("test")]
        twice += sorted({n for n in names if names.count(n) > 1})
    return twice


def check_batch(batch: TestBatch, result: dict, done: dict[str, dict]) -> list[str]:
    """Why the batch's proposal cannot be used ([] when it can)."""
    problems = []
    allowed = set(batch.requirement_ids)
    taken = {f["path"] for files in done.values() for f in files["files"]}
    outside = sorted(set(result.get("covers", [])) - allowed)
    for generated in result.get("files", []):
        path, content = generated["path"], generated["content"]
        if path in taken:
            problems.append(f"{path} was already written by an earlier batch")
        outside += sorted(tagged_requirements(content) - allowed)
        twice = _defined_twice(content)
        if twice:
            problems.append(f"{path} defines {', '.join(twice)} more than once")
    if outside:
        problems.append(f"it covers or tags requirements of other batches: {', '.join(sorted(set(outside)))}")
    return problems


def merge(batches: list[TestBatch], done: dict[str, dict]) -> dict:
    """The complete suite: every batch's files in batch order, and every requirement covered."""
    files = [f for b in batches for f in done[b.id]["files"]]
    covers = list(dict.fromkeys(c for b in batches for c in done[b.id]["covers"]))
    return {"files": files, "covers": covers}


def batch_note(batch: TestBatch, index: int, total: int, done: dict[str, dict]) -> str:
    taken = sorted(f["path"] for files in done.values() for f in files["files"])
    return (f"Batch {index} of {total}: write the tests for exactly these requirements: "
            f"{', '.join(batch.requirement_ids)}. Tag only them with @pytest.mark.req and list only them in covers; "
            "the other batches cover the other requirements. Use test file names that describe these requirements"
            + (f", and none of these files, which earlier batches wrote: {', '.join(taken)}." if taken else "."))
