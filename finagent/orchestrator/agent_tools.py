"""Agent read tools: read_artifact for every agent that lists it, and the Tester's read_trace (blueprint section 07).

The tools are bound to one workspace and only read. read_artifact follows one access policy per agent (ReadPolicy),
registered as that agent's own version of the tool:
- Tester: approved requirements and design only (as its gate), class interfaces of the approved code (signatures,
  bodies hidden, as in for_tester) and the test files (approved, with its staged proposal laid over them);
- Requirements Analyst: its requirements draft (staged) or the approved requirements, and the approved design;
- Designer: the approved requirements and its design draft (model and behaviour diagrams), interfaces from the design;
- Change Coordinator: requirements and design (draft when one is open, labelled), approved interfaces and the tests.
No agent reads implementation bodies or staged code through read_artifact; protected areas (staging internals,
caches, .git, run folders), symbolic links and anything outside the workspace are refused. A Tester failure
diagnosis gets the bodies it needs through its own context.

read_trace (Tester): requirement -> design -> tests -> results, run history, diagnoses and fixes; approved inputs only.

The agents' prompts list tool names, not argument schemas, so the arguments are forgiving: read_artifact infers the
kind from the id ("REQ-001", "CLS-Expense", "tests/test_x.py::test_y"), and a call without arguments lists what
can be read.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, BaseModel, Field

from finagent.artifacts.code_compare import _checked
from finagent.artifacts.design import DesignClass, DesignModel
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.context import signatures_from_design, signatures_from_source
from finagent.orchestrator.test_fixes import fix_records
from finagent.orchestrator.test_revision import target_name
from finagent.orchestrator.test_run import (
    _is_test_file,
    failure_line,
    latest_run,
    list_runs,
    load_run,
    run_freshness,
    tagged_tests,
)
from finagent.tools.registry import Tool, ToolError, ToolRegistry

HISTORY_RUNS = 5                  # runs shown per requirement, newest last
MAX_SOURCE_CHARS = 80_000         # one test file or diagram in an observation (within the registry's limit)
PROPOSED_STATES = (ArtifactState.IN_REVIEW, ArtifactState.STALE, ArtifactState.DRAFT)
IMPLEMENTATION_REFUSED = ("implementation source is not available through read_artifact: it gives the class "
                          "interface (attributes and method signatures); a Tester failure diagnosis includes the "
                          "bodies it needs")
KINDS = ("requirement", "use_case", "class", "behavior", "test", "design")
KIND_ALIASES = {
    "requirements": "requirement", "req": "requirement", "acceptance": "requirement",
    "usecase": "use_case", "use_cases": "use_case", "uc": "use_case",
    "classes": "class", "interface": "class", "signatures": "class", "design_class": "class",
    "diagram": "behavior", "behaviour": "behavior", "sequence": "behavior", "activity": "behavior",
    "tests": "test", "test_file": "test", "test_case": "test",
    "design_model": "design", "model": "design",
}
REFUSED_KINDS = ("code", "source", "implementation", "module", "body", "src")


class ArtifactReadError(ValueError):
    """A read the agent may not make, or a reference that does not exist; the agent sees the message."""


@dataclass(frozen=True)
class ReadPolicy:
    """What one agent may read through read_artifact."""

    agent: str
    label: str
    kinds: tuple[str, ...]
    drafts: frozenset[str] = frozenset()             # artifacts read from the working copy (a staged draft, if any)
    interface: Literal["code", "design"] = "code"    # class interfaces from the approved code, or the design model


TESTER = ReadPolicy("tester", "the Tester", KINDS)
READ_POLICIES = {policy.agent: policy for policy in (
    TESTER,
    ReadPolicy("requirements_analyst", "the Requirements Analyst", ("requirement", "use_case", "design"),
               drafts=frozenset({"requirements"})),
    ReadPolicy("designer", "the Designer", ("requirement", "use_case", "class", "behavior", "design"),
               drafts=frozenset({"design"}), interface="design"),
    ReadPolicy("change_coordinator", "the Change Coordinator", KINDS, drafts=frozenset({"requirements", "design"})),
)}


def _require_approved(workspace: Workspace, artifact: str, policy: ReadPolicy) -> None:
    state = workspace.load_manifest().state_of(artifact)
    if state != ArtifactState.APPROVED:
        verb = "are" if artifact.endswith("s") else "is"
        raise ArtifactReadError(f"the {artifact} {verb} not approved (state: {state.value if state else 'missing'}); "
                                f"{policy.label} reads the approved {artifact} only")


def _draft(workspace: Workspace, artifact: str, relpath: str, policy: ReadPolicy) -> str | None:
    """The staged draft of `artifact`, when `policy` reads its working copy and a draft exists."""
    if artifact not in policy.drafts or workspace.load_manifest().state_of(artifact) == ArtifactState.APPROVED:
        return None
    return _read(workspace, workspace.staging_dir, relpath)


def _requirements(workspace: Workspace, policy: ReadPolicy = TESTER) -> tuple[RequirementsDocument, str]:
    """The requirements the agent may read, and where they come from ("draft" or "approved")."""
    draft = _draft(workspace, "requirements", "requirements.json", policy)
    if draft is not None:
        return RequirementsDocument.model_validate_json(draft), "draft"
    if "requirements" not in policy.drafts:
        _require_approved(workspace, "requirements", policy)
    document = workspace.load_requirements()
    if document is None:
        raise ArtifactReadError("there are no requirements yet")
    return document, "approved"


def _design(workspace: Workspace, policy: ReadPolicy = TESTER) -> tuple[DesignModel, str]:
    draft = _draft(workspace, "design", "design/model.json", policy)
    if draft is not None:
        return DesignModel.model_validate_json(draft), "draft"
    if "design" not in policy.drafts:
        _require_approved(workspace, "design", policy)
    model = workspace.load_design()
    if model is None:
        raise ArtifactReadError("there is no design yet")
    return model, "approved"


def _read(workspace: Workspace, base: Path, relpath: str) -> str | None:
    """A file under `base` through the vetted path checks (no '..', protected areas or symbolic links)."""
    path, problem = _checked(workspace, base, relpath)
    if problem:
        raise ArtifactReadError(problem)
    return path.read_text(encoding="utf-8") if path.is_file() else None


def visible_test_files(workspace: Workspace) -> dict[str, str]:
    """Test file -> "approved" or "proposal": the approved tests with a staged proposal laid over them."""
    manifest = workspace.load_manifest()
    files = {p: "approved" for p in manifest.files if _is_test_file(p) and (workspace.root / p).is_file()}
    if manifest.state_of("tests") in PROPOSED_STATES:
        files.update({p: "proposal" for p in workspace.staged_files() if _is_test_file(p)})
    return dict(sorted(files.items()))


def _test_source(workspace: Workspace, path: str, files: dict[str, str]) -> str | None:
    base = workspace.staging_dir if files.get(path) == "proposal" else workspace.root
    return _read(workspace, base, path)


def _all_tagged(workspace: Workspace) -> tuple[dict[str, list[str]], dict[str, str], list[str]]:
    """Every test with its requirement IDs, where each file comes from, and files that do not parse."""
    files = visible_test_files(workspace)
    tagged, unreadable = {}, []
    for path in files:
        try:
            tagged.update(tagged_tests(path, _test_source(workspace, path, files) or ""))
        except (SyntaxError, ArtifactReadError, UnicodeDecodeError):
            unreadable.append(path)
    return tagged, files, unreadable


# ---------- read_trace ----------

class ReadTraceArgs(BaseModel):
    requirement: str | None = Field(
        default=None, validation_alias=AliasChoices("requirement", "id", "requirement_id", "req"),
        description="A requirement ID such as REQ-001; omit it for every requirement")


def _design_links(model: DesignModel, req: str) -> dict:
    classes = []
    for design_class in model.classes:
        methods = [m.name for m in design_class.methods if req in m.traces]
        if req in design_class.traces or methods:
            classes.append({"class": design_class.id, "module": design_class.module_path, "methods": methods})
    return {
        "use_cases": [f"{u.id} {u.name}" for u in model.use_cases if req in u.traces],
        "classes": classes,
        "behavior": [f"{b.id} ({b.file})" for b in model.behavior if req in b.traces],
    }


def _run_view(workspace: Workspace, run, req: str | None = None, tests: list[str] | None = None) -> dict:
    outdated = run_freshness(workspace, run)
    view = {"run": run.id, "current": outdated is None, "summary": run.summary()}
    if req is None and run.collection_errors:
        view["not_collected"] = [c.nodeid for c in run.collection_errors]
    if outdated:
        view["outdated_because"] = outdated
    if req is not None:
        view["status"] = next((r.status for r in run.requirements if r.id == req), "untested")
        view["tests"] = [{"test": c.nodeid, "outcome": "not collected" if c.collection_error else c.outcome,
                          **({"error": failure_line(c)} if c.outcome in ("failed", "error") else {})}
                         for c in run.cases if req in c.requirements or c.nodeid in (tests or [])]
        diagnoses = {n: d for n, d in run.diagnoses.items() if n in (tests or []) or req in d.refs}
        if diagnoses:
            view["diagnoses"] = [{"test": n, "route": d.route, "diagnosis": d.diagnosis} for n, d in diagnoses.items()]
    return view


def read_trace(workspace: Workspace, requirement: str | None = None) -> dict:
    """Requirement -> design elements -> tests -> run results and fixes, for one requirement or all of them."""
    (document, _), (model, _) = _requirements(workspace), _design(workspace)
    tagged, files, unreadable = _all_tagged(workspace)
    runs = [r for r in (load_run(workspace, i) for i in list_runs(workspace)) if r is not None]
    known = set(document.ids())
    if requirement is None:
        latest = runs[-1] if runs else None
        rows = []
        for item in document.requirements:
            links = _design_links(model, item.id)
            row = {"id": item.id, "title": item.title, "priority": item.priority,
                   "use_cases": [u.split(" ")[0] for u in links["use_cases"]],
                   "classes": [c["class"] for c in links["classes"]],
                   "tests": sum(1 for reqs in tagged.values() if item.id in reqs)}
            if latest is not None:
                row["latest"] = next((r.status for r in latest.requirements if r.id == item.id), "untested")
            rows.append(row)
        output = {"requirements": rows, "untested": [r["id"] for r in rows if not r["tests"]],
                  "latest_run": _run_view(workspace, latest) if latest else None}
        unknown = sorted({r for reqs in tagged.values() for r in reqs if r not in known})
        if unknown:
            output["unknown_requirement_tags"] = unknown
        if unreadable:
            output["unreadable_test_files"] = unreadable
        return output

    req = requirement.strip().upper()
    item = next((r for r in document.requirements if r.id == req), None)
    if item is None:
        raise ArtifactReadError(f"unknown requirement {requirement!r}; known: {', '.join(document.ids())}")
    tests = [n for n, reqs in tagged.items() if req in reqs]
    output = {
        "requirement": {"id": item.id, "title": item.title, "priority": item.priority, "statement": item.statement},
        "design": _design_links(model, req),
        "tests": [{"test": n, "from": files[n.split("::")[0]]} for n in tests],
        "latest_run": _run_view(workspace, runs[-1], req, tests) if runs else None,
        "history": [{"run": r.id, "status": next((x.status for x in r.requirements if x.id == req), "untested")}
                    for r in runs[-HISTORY_RUNS:]],
        "fixes": [{"test": f.nodeid, "sent_to": {"code": "P4 code", "tests": "Tester", "requirements": "P1 requirements"}[f.artifact], "path": f.path,
                   "run": f.run_id, "status": f.status} for f in fix_records(workspace)
                  if f.nodeid in tests or f.nodeid in {n.split("::")[0] for n in tests}],   # a file correction
    }
    if unreadable:
        output["unreadable_test_files"] = unreadable
    return output


# ---------- read_artifact ----------

class ReadArtifactArgs(BaseModel):
    kind: str | None = Field(
        default=None, validation_alias=AliasChoices("kind", "artifact", "type"),
        description=f"One of {', '.join(KINDS)}; inferred from the id when omitted")
    id: str | None = Field(
        default=None, validation_alias=AliasChoices("id", "name", "path", "ref", "nodeid", "requirement"),
        description="REQ-001, UC-01, CLS-Expense (or Expense), SEQ-UC-01, tests/test_x.py or tests/test_x.py::test_y; "
                    "omit it for an index")


def _kind(kind: str | None, ref: str | None, policy: ReadPolicy) -> str:
    resolved = _infer_kind(kind, ref)
    if resolved not in ("index", *policy.kinds):
        raise ArtifactReadError(f"{policy.label} cannot read {resolved} artifacts; it may read: "
                                f"{', '.join(policy.kinds)}")
    return resolved


def _infer_kind(kind: str | None, ref: str | None) -> str:
    if kind:
        key = re.sub(r"[\s-]+", "_", kind.strip().lower())
        if key in REFUSED_KINDS:
            raise ArtifactReadError(IMPLEMENTATION_REFUSED)
        key = KIND_ALIASES.get(key, key)
        if key not in KINDS:
            raise ArtifactReadError(f"unknown kind {kind!r}; use one of: {', '.join(KINDS)}")
        return key
    if ref is None:
        return "index"
    upper = ref.strip().upper()
    for prefix, inferred in (("REQ-", "requirement"), ("UC-", "use_case"), ("CLS-", "class"),
                             ("SEQ-", "behavior"), ("ACT-FLOW-", "behavior")):
        if upper.startswith(prefix):
            return inferred
    if ref.startswith(("tests/", "test_")):
        return "test"
    if ref.startswith("design/behavior/"):
        return "behavior"
    if ref.startswith("src/") or ref.endswith(".py"):
        raise ArtifactReadError(IMPLEMENTATION_REFUSED)
    raise ArtifactReadError(f"cannot tell what {ref!r} is; give kind, one of: {', '.join(KINDS)}")


def _clip(text: str) -> str:
    return text if len(text) <= MAX_SOURCE_CHARS else text[:MAX_SOURCE_CHARS] + "\n... (cut; ask for one test)"


def _requirement(workspace: Workspace, policy: ReadPolicy, ref: str | None) -> dict:
    document, origin = _requirements(workspace, policy)
    if ref is None:
        return {"from": origin, "requirements": [f"{r.id} [{r.priority}] {r.title}" for r in document.requirements]}
    item = next((r for r in document.requirements if r.id == ref.strip().upper()), None)
    if item is None:
        raise ArtifactReadError(f"unknown requirement {ref!r}; known: {', '.join(document.ids())}")
    return {"from": origin, "requirement": item.model_dump(mode="json", exclude_none=True)}


def _use_case(workspace: Workspace, policy: ReadPolicy, ref: str | None) -> dict:
    model, origin = _design(workspace, policy)
    if ref is None:
        return {"from": origin, "use_cases": [f"{u.id} {u.name}" for u in model.use_cases]}
    item = next((u for u in model.use_cases if u.id == ref.strip().upper()), None)
    if item is None:
        raise ArtifactReadError(f"unknown use case {ref!r}; known: {', '.join(u.id for u in model.use_cases) or 'none'}")
    return {"from": origin, "use_case": item.model_dump(mode="json", exclude_none=True)}


def _find_class(model: DesignModel, ref: str) -> DesignClass:
    key = ref.strip()
    for design_class in model.classes:
        if key in (design_class.id, design_class.name, design_class.module_path):
            return design_class
    raise ArtifactReadError(f"unknown class {ref!r}; known: {', '.join(c.id for c in model.classes) or 'none'}")


def _class(workspace: Workspace, policy: ReadPolicy, ref: str | None) -> dict:
    model, origin = _design(workspace, policy)
    if ref is None:
        return {"from": origin, "classes": [f"{c.id} -> {c.module_path}" for c in model.classes]}
    design_class = _find_class(model, ref)
    source = None
    if policy.interface == "code":
        source = _read(workspace, workspace.root, design_class.module_path)   # approved code only, never staging
    if source is None and policy.interface == "design":
        signatures, origin = signatures_from_design(design_class), f"{origin} design"
    elif source is None:
        signatures, origin = signatures_from_design(design_class), "design (module not approved yet)"
    else:
        try:
            signatures, origin = signatures_from_source(source), "approved code, bodies hidden"
        except SyntaxError as exc:
            signatures, origin = f"# could not parse: syntax error on line {exc.lineno}", "approved code"
    relations = [f"{r.source} -{r.kind}-> {r.target}" + (f" ({r.label})" if r.label else "")
                 for r in model.relations if design_class.id in (r.source, r.target)]
    return {
        "class": design_class.id, "module": design_class.module_path, "kind": design_class.kind,
        "layer": design_class.layer, "traces": design_class.traces,
        "methods": [{"name": m.name, "traces": m.traces, **({"description": m.description} if m.description else {})}
                    for m in design_class.methods],
        **({"values": design_class.values} if design_class.values else {}),
        **({"relations": relations} if relations else {}),
        "signatures": signatures, "signatures_from": origin,
    }


def _behavior(workspace: Workspace, policy: ReadPolicy, ref: str | None) -> dict:
    model, origin = _design(workspace, policy)
    if ref is None:
        return {"from": origin, "behavior": [f"{b.id} ({b.kind}, {b.use_case}) {b.file}" for b in model.behavior]}
    key = ref.strip()
    diagram = next((b for b in model.behavior if key in (b.id, b.file)), None)
    if diagram is None:
        raise ArtifactReadError(f"unknown behaviour diagram {ref!r}; known: "
                              f"{', '.join(b.id for b in model.behavior) or 'none'}")
    content = _read(workspace, workspace.staging_dir, diagram.file) if origin == "draft" else None
    content = content if content is not None else _read(workspace, workspace.root, diagram.file)
    if content is None:
        raise ArtifactReadError(f"{diagram.file} does not exist")
    return {"from": origin, "diagram": diagram.id, "kind": diagram.kind, "use_case": diagram.use_case, "traces": diagram.traces,
            "content": _clip(content)}


def _test(workspace: Workspace, policy: ReadPolicy, ref: str | None) -> dict:
    files = visible_test_files(workspace)
    if ref is None:
        return {"test_files": [f"{p} ({origin})" for p, origin in files.items()]}
    path = ref.strip().split("::")[0]
    if path.startswith("test_"):
        path = f"tests/{path}"
    if not _is_test_file(path):
        raise ArtifactReadError(IMPLEMENTATION_REFUSED if path.startswith("src/") or "/src/" in path
                              else f"{path!r} is not a test file (tests/test_*.py)")
    if path not in files:
        raise ArtifactReadError(f"no test file {path}; test files: {', '.join(files) or 'none'}")
    source = _test_source(workspace, path, files) or ""
    output = {"path": path, "from": files[path]}
    target = target_name(ref.strip())
    if target is None:
        output["content"] = _clip(source)
        return output
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise ArtifactReadError(f"{path} does not parse: line {exc.lineno}: {exc.msg}") from exc
    node = next((n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                 and n.name == target), None)
    if node is None:
        raise ArtifactReadError(f"{path} defines no {target}")
    start = min([node.lineno] + [d.lineno for d in node.decorator_list])
    output["test"] = f"{path}::{target}"
    output["content"] = _clip("\n".join(source.splitlines()[start - 1:node.end_lineno]))
    return output


def _design_index(workspace: Workspace, policy: ReadPolicy, ref: str | None = None) -> dict:
    model, origin = _design(workspace, policy)
    return {"from": origin, "actors": [f"{a.id} {a.name}" for a in model.actors],
            "use_cases": [f"{u.id} {u.name}" for u in model.use_cases],
            "classes": [f"{c.id} -> {c.module_path}" for c in model.classes],
            "behavior": [f"{b.id} ({b.kind}) {b.file}" for b in model.behavior]}


READERS = {"requirement": _requirement, "use_case": _use_case, "class": _class, "behavior": _behavior,
           "test": _test, "design": _design_index}


def read_artifact(workspace: Workspace, kind: str | None = None, ref: str | None = None,
                  policy: ReadPolicy = TESTER) -> dict:
    """One requirement, use case, class interface, behaviour diagram or test that `policy` allows; or an index."""
    resolved = _kind(kind, ref, policy)
    if resolved != "index":
        return READERS[resolved](workspace, policy, ref)
    index: dict = {"kinds": list(policy.kinds)}
    for key, name, read in (("requirement", "requirements", lambda: _requirements(workspace, policy)[0].ids()),
                            ("class", "classes", lambda: [c.id for c in _design(workspace, policy)[0].classes]),
                            ("test", "test_files", lambda: list(visible_test_files(workspace)))):
        if key in policy.kinds:
            try:
                index[name] = read()
            except ArtifactReadError as exc:
                index[name] = f"not available: {exc}"
    return index


# ---------- the tools ----------

def read_trace_tool(workspace: Workspace) -> Tool:
    return Tool(name="read_trace", args_model=ReadTraceArgs,
                function=lambda args: read_trace(workspace, args.requirement),
                description="show links between a requirement, design elements, code and tests, with the latest "
                            "results, run history and fixes")


def read_artifact_tool(workspace: Workspace, policy: ReadPolicy = TESTER) -> Tool:
    return Tool(name="read_artifact", args_model=ReadArtifactArgs,
                function=lambda args: read_artifact(workspace, args.kind, args.id, policy),
                description=f"read part of an artifact {policy.label} may see: "
                            f"{', '.join(policy.kinds)} (class interfaces are method signatures only)")


# ---------- Change Coordinator: impact_query, drift_scan, git_diff (P7, read-only, deterministic) ----------

class ImpactQueryArgs(BaseModel):
    refs: list[str] = Field(default_factory=list, validation_alias=AliasChoices("refs", "ids", "elements", "changed"),
                            description="Changed elements: REQ-001, UC-02, CLS-Expense, Expense.amount, src/x.py, "
                                        "tests/test_x.py or deployment; new elements are reported as unknown")
    text: str | None = Field(default=None, validation_alias=AliasChoices("text", "query", "request"),
                             description="Free text: the references sharing words with it are used when refs is empty")


class DriftScanArgs(BaseModel):
    severity: Literal["error", "warning", "info"] | None = Field(
        default=None, description="Only findings of this severity (omit for all)")


class GitDiffArgs(BaseModel):
    from_baseline: int | None = Field(default=None, validation_alias=AliasChoices("from_baseline", "from", "base"),
                                      description="Baseline number; omit for the previous baseline")
    to_baseline: int | None = Field(default=None, validation_alias=AliasChoices("to_baseline", "to"),
                                    description="Baseline number; omit for the current files")
    path: str | None = Field(default=None, description="One file to show the diff of")


def impact_query(workspace: Workspace, refs: list[str], text: str | None = None) -> dict:
    from finagent.orchestrator.trace_graph import impact_query as query, suggest_refs

    if not refs and text:
        refs = [ref for ref, _ in suggest_refs(workspace, text, limit=8)]
    if not refs:
        raise ToolError("name the changed elements in refs (or give text to match)")
    report = query(workspace, refs[:30])
    shown = {level: [{"id": i.id, "kind": i.kind, "why": i.reasons[0] if i.reasons else ""}
                     for i in report.at(level)][:60] for level in ("definite", "potential", "unknown")}
    return {"refs": refs[:30], "counts": report.counts(), **shown,
            "unaffected": [i.id for i in report.at("unaffected")][:80]}


def drift_report(workspace: Workspace, severity: str | None = None) -> dict:
    from finagent.orchestrator.trace_graph import drift_scan

    report = drift_scan(workspace)
    findings = [f for f in report.findings if severity is None or f.severity == severity]
    return {"clean": report.clean, "counts": report.counts(), "scanned_modules": report.scanned_modules,
            "design_version": report.design_version, "code_version": report.code_version,
            "findings": [{"kind": f.kind, "severity": f.severity, "element": f.element, "path": f.path,
                          "detail": f.detail} for f in findings][:80],
            "accepted_exceptions": [f.element for f in report.accepted]}


def git_diff_report(workspace: Workspace, from_baseline: int | None, to_baseline: int | None,
                    path: str | None) -> dict:
    from finagent.artifacts.baseline import BaselineError
    from finagent.orchestrator.trace_graph import git_diff

    current = workspace.load_manifest().baseline
    if current < 1:
        raise ToolError("there are no baselines yet")
    start = from_baseline if from_baseline is not None else max(1, current - 1)
    if path is not None:
        workspace.safe_relative(path)
    try:
        diff = git_diff(workspace, start, to_baseline, path)
    except BaselineError as exc:
        raise ToolError(str(exc)) from exc
    return {"from_baseline": start, "to_baseline": to_baseline if to_baseline is not None else "current files",
            "current_baseline": current, "files": [f.model_dump() for f in diff.files][:100], "diff": diff.diff}


def coordinator_tools(workspace: Workspace) -> list[Tool]:
    return [
        Tool(name="impact_query", args_model=ImpactQueryArgs,
             function=lambda args: impact_query(workspace, args.refs, args.text),
             description="what a change to the given elements affects: definite, potential (transitive), "
                         "unaffected and unknown items across requirements, design, code, tests and deployment, "
                         "each with the reason"),
        Tool(name="drift_scan", args_model=DriftScanArgs,
             function=lambda args: drift_report(workspace, args.severity),
             description="compare the approved design with the code: missing or extra classes and methods, "
                         "changed signatures, undeclared imports and files edited outside FinAgent"),
        Tool(name="git_diff", args_model=GitDiffArgs,
             function=lambda args: git_diff_report(workspace, args.from_baseline, args.to_baseline, args.path),
             description="files changed between two baselines (or a baseline and the current files), and the "
                         "diff of one file"),
    ]


def register_agent_tools(registry: ToolRegistry, workspace: Workspace,
                         activity_log: ActivityLog | None = None) -> ToolRegistry:
    """Each agent's own read_artifact, the Tester's run_tests (never executes) and read_trace, the Analyst's exact
    date_calc and decimal_calc, the Designer's validate_design and coverage_check, the Developer's deploy_check, and
    the Change Coordinator's impact_query, drift_scan and git_diff."""
    from finagent.orchestrator.deployment import deploy_check_tool       # imports the orchestrator
    from finagent.orchestrator.design_checks import coverage_check_tool, validate_design_tool
    from finagent.orchestrator.test_requests import run_tests_tool   # imports test_run, like this module
    from finagent.tools.calc import date_calc_tool, decimal_calc_tool

    registry.register(run_tests_tool(workspace, activity_log), agents=["tester"])
    registry.register(read_trace_tool(workspace), agents=["tester"])
    registry.register(date_calc_tool(), agents=["requirements_analyst"])
    registry.register(decimal_calc_tool(), agents=["requirements_analyst"])
    registry.register(validate_design_tool(workspace), agents=["designer"])
    registry.register(coverage_check_tool(workspace), agents=["designer"])
    registry.register(deploy_check_tool(workspace), agents=["developer"])
    for tool in coordinator_tools(workspace):
        registry.register(tool, agents=["change_coordinator"])
    for policy in READ_POLICIES.values():
        registry.register(read_artifact_tool(workspace, policy), agents=[policy.agent])
    return registry
