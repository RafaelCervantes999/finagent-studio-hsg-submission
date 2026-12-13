"""P7 deterministic analysis: the trace graph, impact_query, drift_scan, git_diff and release comparison
(blueprint sections 07, 08 and 09). No model call; nothing here writes to the workspace.

build_trace_graph()  every link from sources that already exist: requirement IDs in the design's traces, the naming
                     rule class -> src/<module>.py, AST imports between modules, design dependencies (relations and
                     attribute / parameter types), @pytest.mark.req markers and the modules each test imports, and the
                     deployment package (which depends on all code). Rebuilt on demand, so links never go stale.
impact_query()       from changed elements (REQ-001, UC-02, CLS-Budget, Expense.amount, src/x.py, tests/test_x.py,
                     deployment) to everything affected: DEFINITE (the element and what links to it directly),
                     POTENTIAL (transitively: dependent classes, importing modules, their tests, the requirements
                     implemented by affected classes, the deployment package), UNAFFECTED (the rest) and UNKNOWN
                     (references that do not exist yet: new elements). Each item says why it is included.
suggest_refs()       candidate references for a free-text request (word overlap with requirements, classes and
                     methods), a hint for the Change Coordinator and a fallback when it names nothing.
drift_scan()         the approved design against the code in the workspace: missing or extra modules, classes,
                     methods and attributes, changed signatures, renamed methods, imports the design does not
                     declare, and files edited by hand (hash differs from the manifest). Logic inside a method body is
                     not structural and is caught by tests only (blueprint limitation). Accepted exceptions are
                     listed separately, never hidden.
git_diff()           files changed between two baselines (or a baseline and now) and the diff of one file.
compare_releases()   two baselines side by side: requirements, design elements, code, tests and deployment files.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from finagent.artifacts.baseline import BaselineError, BaselineStore
from finagent.artifacts.compare import compare_requirements
from finagent.artifacts.design import DesignClass, DesignModel
from finagent.artifacts.design_compare import compare_designs
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, file_sha256
from finagent.orchestrator.module_plan import is_exception_class

Level = Literal["definite", "potential", "unaffected", "unknown"]
Kind = Literal["requirement", "use_case", "class", "method", "behavior", "module", "test", "deployment",
               "dependency"]
LEVEL_ORDER: tuple[Level, ...] = ("definite", "potential", "unknown", "unaffected")
KIND_LABELS = {"requirement": "P1 requirements", "use_case": "P1/P2 use cases", "class": "P2 design classes",
               "method": "P2 methods", "behavior": "P3 diagrams", "module": "P4 code modules", "test": "P5 tests",
               "deployment": "P6 deployment", "dependency": "External dependencies"}
DEPLOY_FILES = ("deploy/run.sh", "deploy/requirements.txt", "deploy/.env.example", "deploy/README.md",
                "deploy/streamlit_app.py")
STDLIB = frozenset(getattr(__import__("sys"), "stdlib_module_names", ()))
WORD = re.compile(r"[a-z][a-z0-9]+")
STOP_WORDS = {"the", "and", "for", "with", "that", "this", "from", "into", "should", "shall", "system", "user",
              "users", "able", "each", "when", "will", "must", "existing", "remain", "unchanged", "feature", "add",
              "new", "clear", "application", "app", "my", "our", "allow", "make", "use", "can", "are", "have",
              "data", "records", "record", "a", "an", "to", "of", "in", "on", "be", "is", "it", "or", "by"}
EXCEPTIONS_FILE = "maintenance/drift_exceptions.json"


# ---------- the code as written ----------

class CodeMethod(BaseModel):
    name: str
    params: list[tuple[str, str]] = Field(default_factory=list)    # (name, annotation) without self
    returns: str = ""


class CodeClass(BaseModel):
    name: str
    module: str
    methods: dict[str, CodeMethod] = Field(default_factory=dict)
    attributes: list[str] = Field(default_factory=list)
    line: int = 0


class CodeModule(BaseModel):
    path: str
    classes: dict[str, CodeClass] = Field(default_factory=dict)
    imports: list[str] = Field(default_factory=list)                # project modules, as src/x.py
    third_party: list[str] = Field(default_factory=list)
    syntax_error: str | None = None


def _annotation(node: ast.AST | None) -> str:
    return ast.unparse(node) if node is not None else ""


def parse_module(path: str, source: str) -> CodeModule:
    """Classes (methods with signatures, attributes) and imports of one module. Parses only."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as exc:
        return CodeModule(path=path, syntax_error=str(exc))
    module = CodeModule(path=path)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            top = node.module.split(".")[0]
            if top == "src" and "." in node.module:
                module.imports.append(f"src/{node.module.split('.', 1)[1].replace('.', '/')}.py")
            elif top not in STDLIB and top != "src":
                module.third_party.append(top)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top == "src" and "." in alias.name:
                    module.imports.append(f"src/{alias.name.split('.', 1)[1].replace('.', '/')}.py")
                elif top not in STDLIB and top != "src":
                    module.third_party.append(top)
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        cls = CodeClass(name=node.name, module=path, line=node.lineno)
        attributes: list[str] = []
        for child in node.body:
            if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
                attributes.append(child.target.id)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = child.args
                positional = [*args.posonlyargs, *args.args]
                if positional and positional[0].arg in ("self", "cls") and not any(
                        isinstance(d, ast.Name) and d.id == "staticmethod" for d in child.decorator_list):
                    positional = positional[1:]
                params = [(a.arg, _annotation(a.annotation)) for a in [*positional, *args.kwonlyargs]]
                cls.methods[child.name] = CodeMethod(name=child.name, params=params,
                                                     returns=_annotation(child.returns))
                if child.name == "__init__":
                    for sub in ast.walk(child):
                        targets = (sub.targets if isinstance(sub, ast.Assign)
                                   else [sub.target] if isinstance(sub, ast.AnnAssign) else [])
                        for target in targets:
                            if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                                    and target.value.id == "self"):
                                attributes.append(target.attr)
        cls.attributes = list(dict.fromkeys(a.lstrip("_") if a.startswith("_") and not a.startswith("__") else a
                                            for a in attributes))
        module.classes[node.name] = cls
    module.imports = sorted(set(module.imports))
    module.third_party = sorted(set(module.third_party))
    return module


def code_modules(workspace: Workspace) -> dict[str, CodeModule]:
    """Every src/ module in the workspace (the code as it is on disk), parsed."""
    src = workspace.root / "src"
    if not src.is_dir():
        return {}
    modules = {}
    for path in sorted(src.rglob("*.py")):
        if "__pycache__" in path.parts or path.is_symlink() or path.name == "__init__.py":
            continue
        relpath = path.relative_to(workspace.root).as_posix()
        modules[relpath] = parse_module(relpath, path.read_text(encoding="utf-8", errors="replace"))
    return modules


def _tests(workspace: Workspace) -> dict[str, tuple[dict[str, list[str]], list[str]]]:
    """test file -> (test nodeid -> requirement IDs, project modules it imports). Approved files on disk."""
    from finagent.orchestrator.test_run import tagged_tests

    folder = workspace.root / "tests"
    found = {}
    if not folder.is_dir():
        return found
    for path in sorted(folder.rglob("test_*.py")):
        if path.is_symlink() or "__pycache__" in path.parts:
            continue
        relpath = path.relative_to(workspace.root).as_posix()
        source = path.read_text(encoding="utf-8", errors="replace")
        try:
            tagged = tagged_tests(relpath, source)
        except SyntaxError:
            tagged = {}
        found[relpath] = (tagged, parse_module(relpath, source).imports)
    return found


# ---------- the trace graph ----------

class Node(BaseModel):
    id: str
    kind: Kind
    label: str = ""


Relation = Literal["traces", "implements", "member", "depends", "imports", "tests", "deploys", "package"]
DIRECT = ("traces", "implements", "member", "tests")      # a change to the source changes the target for certain


class Edge(BaseModel):
    source: str
    target: str
    why: str
    rel: Relation


class TraceGraph(BaseModel):
    nodes: dict[str, Node] = Field(default_factory=dict)
    edges: list[Edge] = Field(default_factory=list)

    def add(self, node_id: str, kind: Kind, label: str = "") -> None:
        self.nodes.setdefault(node_id, Node(id=node_id, kind=kind, label=label))

    def link(self, source: str, target: str, why: str, rel: Relation) -> None:
        if source in self.nodes and target in self.nodes and source != target:
            self.edges.append(Edge(source=source, target=target, why=why, rel=rel))

    def out(self, node_id: str) -> list[Edge]:
        return [e for e in self.edges if e.source == node_id]

    def into(self, node_id: str) -> list[Edge]:
        return [e for e in self.edges if e.target == node_id]


def _design_dependencies(model: DesignModel) -> dict[str, set[str]]:
    from finagent.orchestrator.module_plan import dependencies

    return dependencies(model)


def build_trace_graph(workspace: Workspace, document: RequirementsDocument | None = None,
                      model: DesignModel | None = None) -> TraceGraph:
    """Links from requirements to design, code, tests and deployment, computed from the current approved files.
    Edges point downstream: a change to the source affects the target."""
    graph = TraceGraph()
    document = document if document is not None else workspace.load_requirements()
    model = model if model is not None else workspace.load_design()
    if document is not None:
        for requirement in document.requirements:
            graph.add(requirement.id, "requirement", requirement.title)
    if model is not None:
        for use_case in model.use_cases:
            graph.add(use_case.id, "use_case", use_case.name)
            for req in use_case.traces:
                graph.link(req, use_case.id, f"{use_case.id} traces {req}", "traces")
        for design_class in model.classes:
            graph.add(design_class.id, "class", design_class.name)
            graph.add(design_class.module_path, "module", design_class.name)
            graph.link(design_class.id, design_class.module_path, f"{design_class.module_path} implements "
                                                                  f"{design_class.id} (naming rule)", "implements")
            for req in design_class.traces:
                graph.link(req, design_class.id, f"{design_class.id} traces {req}", "traces")
            for method in design_class.methods:
                key = f"{design_class.name}.{method.name}"
                graph.add(key, "method", key)
                graph.link(design_class.id, key, f"{key} belongs to {design_class.id}", "member")
                graph.link(key, design_class.module_path, f"{key} is implemented in {design_class.module_path}",
                           "implements")
                for req in method.traces:
                    graph.link(req, key, f"{key} traces {req}", "traces")
        for behavior in model.behavior:
            graph.add(behavior.id, "behavior", behavior.file)
            graph.link(behavior.use_case, behavior.id, f"{behavior.id} shows {behavior.use_case}", "traces")
            for req in behavior.traces:
                graph.link(req, behavior.id, f"{behavior.id} traces {req}", "traces")
        depends = _design_dependencies(model)
        for design_class in model.classes:
            for used in sorted(depends.get(design_class.id, ())):
                graph.link(used, design_class.id, f"{design_class.id} depends on {used} in the design", "depends")
    modules = code_modules(workspace)
    for path, module in modules.items():
        graph.add(path, "module", path)
    for path, module in modules.items():
        for used in module.imports:
            graph.link(used, path, f"{path} imports {used}", "imports")
        for package in module.third_party:
            graph.add(f"pkg:{package}", "dependency", package)
            graph.link(f"pkg:{package}", path, f"{path} imports the package {package}", "package")
    for test_file, (tagged, imports) in _tests(workspace).items():
        graph.add(test_file, "test", test_file)
        for nodeid, reqs in tagged.items():
            for req in reqs:
                graph.link(req, test_file, f"{nodeid} is marked req({req})", "traces")
        for used in imports:
            graph.link(used, test_file, f"{test_file} imports {used}", "tests")
    deployed = [p for p in DEPLOY_FILES if (workspace.root / p).is_file()]
    if deployed:
        graph.add("deployment", "deployment", "P6 deployment package (" + ", ".join(deployed) + ")")
        for path in modules:
            graph.link(path, "deployment", f"the deployment package runs {path}", "deploys")
        for node in [n for n in graph.nodes.values() if n.kind == "dependency"]:
            graph.link(node.id, "deployment", f"deploy/requirements.txt pins {node.label}", "deploys")
    return graph


# ---------- impact_query ----------

class ImpactItem(BaseModel):
    id: str
    kind: Kind
    level: Level
    label: str = ""
    reasons: list[str] = Field(default_factory=list)


class ImpactReport(BaseModel):
    refs: list[str] = Field(default_factory=list)
    items: list[ImpactItem] = Field(default_factory=list)

    def at(self, level: Level, kind: Kind | None = None) -> list[ImpactItem]:
        return [i for i in self.items if i.level == level and (kind is None or i.kind == kind)]

    def ids(self, level: Level, kind: Kind | None = None) -> list[str]:
        return [i.id for i in self.at(level, kind)]

    def counts(self) -> dict[str, int]:
        return {level: len(self.at(level)) for level in LEVEL_ORDER}

    def summary(self) -> str:
        parts = []
        for level in ("definite", "potential", "unknown"):
            items = self.at(level)
            if items:
                parts.append(f"{level}: " + ", ".join(i.id for i in items[:25]) + (" ..." if len(items) > 25 else ""))
        return "; ".join(parts) or "nothing affected"


def resolve_ref(graph: TraceGraph, ref: str, model: DesignModel | None) -> str | None:
    """A reference as written by a person or a model -> a graph node id (None: it does not exist)."""
    key = ref.strip().strip("`'\"")
    if not key:
        return None
    if key in graph.nodes:
        return key
    upper = key.upper()
    if upper in graph.nodes:
        return upper
    if key.lower() in ("deployment", "deploy", "p6") or key.startswith("deploy/"):
        return "deployment" if "deployment" in graph.nodes else None
    if key.split("::")[0] in graph.nodes:
        return key.split("::")[0]
    if model is not None:
        for design_class in model.classes:
            if key in (design_class.name, f"CLS-{design_class.name}") or key == design_class.module_path:
                return design_class.id
        if "." in key:
            owner, _, member = key.partition(".")
            for design_class in model.classes:
                if owner in (design_class.name, design_class.id) and f"{design_class.name}.{member}" in graph.nodes:
                    return f"{design_class.name}.{member}"
                if owner in (design_class.name, design_class.id) and member in {a.name for a in
                                                                                 design_class.attributes}:
                    return design_class.id                 # an attribute changes its class
    if not key.startswith(("src/", "tests/")) and f"src/{key}" in graph.nodes:
        return f"src/{key}"
    return None


def impact_query(workspace: Workspace, refs: list[str], graph: TraceGraph | None = None) -> ImpactReport:
    """Everything affected by changing `refs`, with the reason for each item (see the module docstring)."""
    model = workspace.load_design()
    graph = graph or build_trace_graph(workspace, model=model)
    items: dict[str, ImpactItem] = {}

    def mark(node_id: str, level: Level, reason: str) -> bool:
        node = graph.nodes[node_id]
        item = items.get(node_id)
        if item is None:
            items[node_id] = ImpactItem(id=node_id, kind=node.kind, level=level, label=node.label, reasons=[reason])
            return True
        if LEVEL_ORDER.index(level) < LEVEL_ORDER.index(item.level):
            item.level = level
        if reason not in item.reasons and len(item.reasons) < 6:
            item.reasons.append(reason)
        return False

    unknown = []
    seeds = []
    for ref in refs:
        node = resolve_ref(graph, ref, model)
        if node is None:
            unknown.append(ref)
        else:
            seeds.append(node)
            mark(node, "definite", "named in the change")
    # definite: the seeds and what they certainly change: elements tracing a changed requirement, a class's
    # methods and module, a method's class and module, and the tests of a changed module
    frontier = list(seeds)
    while frontier:
        current = frontier.pop()
        kind = graph.nodes[current].kind
        for edge in graph.out(current):
            if edge.rel not in DIRECT or (kind == "requirement" and edge.rel != "traces"):
                continue
            if graph.nodes[edge.target].kind in ("requirement", "deployment"):
                continue
            if mark(edge.target, "definite", edge.why) and graph.nodes[edge.target].kind in ("class", "method",
                                                                                              "module"):
                frontier.append(edge.target)
        if kind == "method":                              # the class owning a changed method changes too
            for edge in graph.into(current):
                if edge.rel == "member":
                    mark(edge.source, "definite", f"owns {current}")
    # potential: everything further downstream (transitive), plus requirements implemented by affected classes
    frontier = [i for i, item in items.items() if item.level == "definite"]
    seen = set(frontier)
    while frontier:
        current = frontier.pop()
        for edge in graph.out(current):
            if edge.target not in seen:
                seen.add(edge.target)
                mark(edge.target, "potential", f"transitive: {edge.why}")
                frontier.append(edge.target)
    for node_id in seeds:                                  # requirements a changed class implements: re-verify
        if graph.nodes[node_id].kind == "class":
            for edge in graph.into(node_id):
                if graph.nodes[edge.source].kind == "requirement" and edge.source not in items:
                    mark(edge.source, "potential", f"implemented by {node_id}: re-verify it")
    if any(i.kind in ("module", "class") for i in items.values()) and "deployment" in graph.nodes:
        mark("deployment", "potential", "the code changes, so the deployment package needs a new release")
    for node_id, node in graph.nodes.items():
        if node_id not in items and node.kind != "method":
            items[node_id] = ImpactItem(id=node_id, kind=node.kind, level="unaffected", label=node.label,
                                        reasons=["no link to the changed elements"])
    ordered = sorted(items.values(), key=lambda i: (LEVEL_ORDER.index(i.level), list(KIND_LABELS).index(i.kind), i.id))
    for ref in unknown:
        ordered.append(ImpactItem(id=ref, kind=_guess_kind(ref), level="unknown",
                                  reasons=["not in the approved artifacts: a new element, or a misspelt reference"]))
    return ImpactReport(refs=list(refs), items=ordered)


def _guess_kind(ref: str) -> Kind:
    upper = ref.upper()
    if upper.startswith("REQ-"):
        return "requirement"
    if upper.startswith("UC-"):
        return "use_case"
    if upper.startswith(("SEQ-", "ACT-")):
        return "behavior"
    if ref.startswith("tests/"):
        return "test"
    if ref.startswith("src/"):
        return "module"
    if "." in ref:
        return "method"
    return "class"


def _words(text: str) -> set[str]:
    split = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "").lower()
    return {w.rstrip("s") for w in WORD.findall(split) if w not in STOP_WORDS and len(w) > 2}


def suggest_refs(workspace: Workspace, text: str, limit: int = 12) -> list[tuple[str, int]]:
    """Requirements, classes and methods sharing words with the request, best first: (reference, score)."""
    words = _words(text)
    if not words:
        return []
    scores: dict[str, int] = {}
    document = workspace.load_requirements()
    if document is not None:
        for requirement in document.requirements:
            overlap = words & _words(f"{requirement.title} {requirement.statement}")
            if overlap:
                scores[requirement.id] = len(overlap) * 2 + (1 if words & _words(requirement.title) else 0)
    model = workspace.load_design()
    if model is not None:
        for design_class in model.classes:
            overlap = words & _words(design_class.name)
            if overlap:
                scores[design_class.id] = len(overlap) * 3
            for method in design_class.methods:
                if words & _words(method.name):
                    scores[f"{design_class.name}.{method.name}"] = len(words & _words(method.name)) * 2
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]


# ---------- drift_scan ----------

DriftKind = Literal["missing_module", "missing_class", "extra_class", "extra_module", "missing_method",
                    "extra_method", "renamed_method", "signature", "missing_attribute", "extra_attribute",
                    "undeclared_dependency", "manual_edit", "untracked_file", "missing_file", "syntax_error"]
Severity = Literal["error", "warning", "info"]
SEVERITY = {"missing_module": "error", "missing_class": "error", "missing_method": "error", "signature": "error",
            "renamed_method": "warning", "syntax_error": "error", "manual_edit": "warning", "missing_file": "error",
            "extra_class": "warning", "extra_module": "warning", "missing_attribute": "warning",
            "undeclared_dependency": "info", "untracked_file": "warning", "extra_method": "info",
            "extra_attribute": "info"}


class DriftFinding(BaseModel):
    kind: DriftKind
    severity: Severity
    element: str                    # CLS-X, X.method, or a file path
    path: str | None = None
    design: str | None = None       # what the approved design says
    code: str | None = None         # what the code has
    detail: str
    fingerprint: str = ""


class DriftException(BaseModel):
    fingerprint: str
    element: str
    kind: str
    reason: str
    accepted_at: str
    request_id: str | None = None


class DriftReport(BaseModel):
    findings: list[DriftFinding] = Field(default_factory=list)
    accepted: list[DriftFinding] = Field(default_factory=list)     # matched an accepted exception
    scanned_modules: int = 0
    design_version: int | None = None
    code_version: int | None = None

    @property
    def clean(self) -> bool:
        return not [f for f in self.findings if f.severity != "info"]

    def counts(self) -> dict[str, int]:
        return {s: sum(f.severity == s for f in self.findings) for s in ("error", "warning", "info")}

    def paths(self) -> list[str]:
        return sorted({f.path for f in self.findings if f.path and f.path.startswith("src/")})


def _norm(annotation: str) -> str:
    text = re.sub(r"\s+", "", annotation or "")
    text = re.sub(r"^Optional\[(.*)\]$", r"\1|None", text)
    text = text.replace("typing.", "").replace("List[", "list[").replace("Dict[", "dict[")
    return text.strip("'\"")


def _same_type(design: str, code: str) -> bool:
    """Annotations match, treating a bare container (dict) and a parameterised one (dict[str, object]) as equal."""
    a, b = _norm(design), _norm(code)
    if a == b or not a or not b:
        return True
    return a.split("[")[0] == b.split("[")[0] and ("[" not in a or "[" not in b)


def _fingerprint(kind: str, element: str, code: str | None) -> str:
    return hashlib.sha256(f"{kind}|{element}|{code or ''}".encode()).hexdigest()[:16]


def load_drift_exceptions(workspace: Workspace) -> list[DriftException]:
    path = workspace.root / EXCEPTIONS_FILE
    if not path.is_file():
        return []
    try:
        return [DriftException.model_validate(e) for e in json.loads(path.read_text(encoding="utf-8"))]
    except (ValueError, ValidationError):
        return []


def _method_text(params: list[tuple[str, str]], returns: str) -> str:
    return "(" + ", ".join(f"{n}: {t}" if t else n for n, t in params) + f") -> {returns or '?'}"


def _class_drift(design_class: DesignClass, code: CodeClass, findings: list[DriftFinding]) -> None:
    element = design_class.id
    path = design_class.module_path
    designed = {m.name: m for m in design_class.methods}
    written = {name: m for name, m in code.methods.items() if not name.startswith("_")}
    missing = [n for n in designed if n not in code.methods]
    extra = [n for n in written if n not in designed]
    renamed: set[str] = set()
    for name in missing:
        method = designed[name]
        wanted = ([_norm(p.type) for p in method.params], _norm(method.returns))
        match = next((x for x in extra if x not in renamed and
                      ([_norm(t) for _, t in written[x].params], _norm(written[x].returns)) == wanted), None)
        if match is not None:
            renamed.add(match)
            findings.append(DriftFinding(kind="renamed_method", severity="warning", element=f"{design_class.name}.{name}",
                                         path=path, design=name, code=match,
                                         detail=f"{design_class.name}.{name} seems renamed to {match} in the code "
                                                "(same parameters and return type)"))
        else:
            findings.append(DriftFinding(kind="missing_method", severity="error", element=f"{design_class.name}.{name}",
                                         path=path, design=_method_text([(p.name, p.type) for p in method.params],
                                                                        method.returns),
                                         detail=f"the design's method {design_class.name}.{name} is not in {path}"))
    for name in extra:
        if name in renamed:
            continue
        findings.append(DriftFinding(kind="extra_method", severity="info", element=f"{design_class.name}.{name}",
                                     path=path, code=_method_text(written[name].params, written[name].returns),
                                     detail=f"{design_class.name}.{name} is in the code but not in the design"))
    for name, method in designed.items():
        if name not in code.methods:
            continue
        actual = code.methods[name]
        want_names = [p.name for p in method.params]
        have_names = [n for n, _ in actual.params]
        problems = []
        if want_names != have_names:
            problems.append(f"parameters ({', '.join(want_names) or 'none'}) vs ({', '.join(have_names) or 'none'})")
        else:
            for parameter, (_, annotation) in zip(method.params, actual.params):
                if annotation and not _same_type(parameter.type, annotation):
                    problems.append(f"{parameter.name}: {parameter.type} vs {annotation}")
        if actual.returns and not _same_type(method.returns, actual.returns):
            problems.append(f"returns {method.returns} vs {actual.returns}")
        if problems:
            findings.append(DriftFinding(
                kind="signature", severity="error", element=f"{design_class.name}.{name}", path=path,
                design=_method_text([(p.name, p.type) for p in method.params], method.returns),
                code=_method_text(actual.params, actual.returns),
                detail=f"{design_class.name}.{name} signature differs: " + "; ".join(problems)))
    if design_class.kind == "enum":
        return
    have = set(code.attributes)
    for attribute in design_class.attributes:
        if attribute.name not in have and attribute.name not in code.methods:   # a property counts
            findings.append(DriftFinding(kind="missing_attribute", severity="warning",
                                         element=f"{design_class.name}.{attribute.name}", path=path,
                                         design=f"{attribute.name}: {attribute.type}",
                                         detail=f"the design's attribute {design_class.name}.{attribute.name} is not "
                                                "set in the code"))
    designed_attributes = {a.name for a in design_class.attributes}
    for name in code.attributes:
        if not name.startswith("_") and name not in designed_attributes and name not in designed:
            findings.append(DriftFinding(kind="extra_attribute", severity="info",
                                         element=f"{design_class.name}.{name}", path=path, code=name,
                                         detail=f"{design_class.name}.{name} is in the code but not in the design"))


def drift_scan(workspace: Workspace) -> DriftReport:
    """The approved design against the code on disk, plus files changed by hand since their approval."""
    model = workspace.load_design()
    manifest = workspace.load_manifest()
    report = DriftReport(design_version=(manifest.artifacts["design"].approved_version
                                         if "design" in manifest.artifacts else None),
                         code_version=(manifest.artifacts["code"].approved_version
                                       if "code" in manifest.artifacts else None))
    findings: list[DriftFinding] = []
    modules = code_modules(workspace)
    report.scanned_modules = len(modules)
    if model is not None and manifest.artifacts.get("code") and manifest.artifacts["code"].approved_version:
        by_path = {c.module_path: c for c in model.classes}
        by_name = {c.name: c for c in model.classes}
        depends = _design_dependencies(model)
        module_of = {c.id: c.module_path for c in model.classes}
        for design_class in model.classes:
            module = modules.get(design_class.module_path)
            if module is None:
                findings.append(DriftFinding(kind="missing_module", severity="error", element=design_class.id,
                                             path=design_class.module_path, design=design_class.module_path,
                                             detail=f"{design_class.id} has no module {design_class.module_path}"))
                continue
            if module.syntax_error:
                findings.append(DriftFinding(kind="syntax_error", severity="error", element=design_class.module_path,
                                             path=design_class.module_path, code=module.syntax_error,
                                             detail=f"{design_class.module_path} does not parse: {module.syntax_error}"))
                continue
            code_class = module.classes.get(design_class.name)
            if code_class is None:
                findings.append(DriftFinding(kind="missing_class", severity="error", element=design_class.id,
                                             path=design_class.module_path, design=design_class.name,
                                             detail=f"{design_class.module_path} does not define {design_class.name}"))
                continue
            _class_drift(design_class, code_class, findings)
            allowed = {module_of[c] for c in depends.get(design_class.id, ()) if c in module_of}
            for used in module.imports:
                # an exception class is raised without a relation naming it (module_plan.is_exception_class): its
                # import is no drift (21 of 45 notes in the December 2026 browser journey)
                if (used in by_path and used not in allowed and used != design_class.module_path
                        and not is_exception_class(by_path[used])):
                    findings.append(DriftFinding(
                        kind="undeclared_dependency", severity="info", element=design_class.id,
                        path=design_class.module_path, code=f"imports {used}",
                        detail=f"{design_class.module_path} imports {used}, but the design has no relation or type "
                               f"from {design_class.id} to {by_path[used].id}"))
        for path, module in modules.items():
            if path not in by_path:
                findings.append(DriftFinding(kind="extra_module", severity="warning", element=path, path=path,
                                             code=", ".join(module.classes) or "no classes",
                                             detail=f"{path} is not a module of any design class"))
            for name, code_class in module.classes.items():
                if name.startswith("_") or (path in by_path and by_path[path].name == name):
                    continue
                if name in by_name:
                    continue                                   # defined in another module; import drift is shown
                findings.append(DriftFinding(kind="extra_class", severity="warning", element=name, path=path,
                                             code=name, detail=f"{path} defines {name}, which is not in the design"))
    for path, record in sorted(manifest.files.items()):
        if not path.startswith(("src/", "tests/", "deploy/")):
            continue
        target = workspace.root / path
        if not target.is_file():
            findings.append(DriftFinding(kind="missing_file", severity="error", element=path, path=path,
                                         detail=f"{path} was approved but is no longer in the workspace"))
        elif file_sha256(target) != record.sha256:
            findings.append(DriftFinding(kind="manual_edit", severity="warning", element=path, path=path,
                                         code=file_sha256(target)[:12],
                                         detail=f"{path} changed since its approval (baseline-{record.baseline}): "
                                                "edited outside FinAgent"))
    for path in modules:
        if path not in manifest.files and manifest.artifacts.get("code") and manifest.artifacts["code"].approved_version:
            findings.append(DriftFinding(kind="untracked_file", severity="warning", element=path, path=path,
                                         detail=f"{path} is in the workspace but was never approved"))
    for finding in findings:
        finding.fingerprint = _fingerprint(finding.kind, finding.element, finding.code)
    accepted = {e.fingerprint for e in load_drift_exceptions(workspace)}
    report.findings = [f for f in findings if f.fingerprint not in accepted]
    report.accepted = [f for f in findings if f.fingerprint in accepted]
    order = ("error", "warning", "info")
    report.findings.sort(key=lambda f: (order.index(f.severity), f.path or "", f.element))
    return report


# ---------- git_diff and release comparison ----------

class FileChange(BaseModel):
    path: str
    status: Literal["added", "modified", "removed"]


class GitDiff(BaseModel):
    from_baseline: int
    to_baseline: int | None = None
    files: list[FileChange] = Field(default_factory=list)
    diff: str | None = None


MAX_DIFF_CHARS = 40_000
ARTIFACT_PATHS = ("requirements.json", "design", "src", "tests", "deploy")


def git_diff(workspace: Workspace, from_baseline: int, to_baseline: int | None = None,
             path: str | None = None) -> GitDiff:
    """Files changed between two baselines (or a baseline and the current files), and one file's diff."""
    store = BaselineStore(workspace)
    raw = store._run("diff", "--name-status", store._tag(from_baseline),
                     *([store._tag(to_baseline)] if to_baseline is not None else []), "--", *ARTIFACT_PATHS)
    files = []
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            status = {"A": "added", "D": "removed"}.get(parts[0][0], "modified")
            files.append(FileChange(path=parts[-1], status=status))
    result = GitDiff(from_baseline=from_baseline, to_baseline=to_baseline, files=files)
    if path:
        text = store.diff(from_baseline, to_baseline, [path])
        result.diff = text if len(text) <= MAX_DIFF_CHARS else text[:MAX_DIFF_CHARS] + "\n... (cut)"
    return result


class ReleaseComparison(BaseModel):
    from_baseline: int
    to_baseline: int
    requirements: dict[str, list[str]] = Field(default_factory=dict)   # added / modified / removed -> IDs
    design: dict[str, list[str]] = Field(default_factory=dict)         # added / modified / removed -> element labels
    files: dict[str, list[FileChange]] = Field(default_factory=dict)   # code / tests / deployment / other
    versions: dict[str, tuple[int | None, int | None]] = Field(default_factory=dict)


def _at(store: BaselineStore, number: int, path: str) -> str | None:
    try:
        return store.files_at(number, [path]).get(path)
    except BaselineError:
        return None


def compare_releases(workspace: Workspace, from_baseline: int, to_baseline: int) -> ReleaseComparison:
    store = BaselineStore(workspace)
    result = ReleaseComparison(from_baseline=from_baseline, to_baseline=to_baseline)
    docs = []
    for number in (from_baseline, to_baseline):
        text = _at(store, number, "requirements.json")
        docs.append(RequirementsDocument.model_validate_json(text) if text else None)
    if docs[1] is not None:
        comparison = compare_requirements(docs[0], docs[1])
        result.requirements = {kind: [f"{c.requirement_id} {c.title}" for c in comparison.changes if c.kind == kind]
                               for kind in ("added", "modified", "removed")}
    models = []
    for number in (from_baseline, to_baseline):
        text = _at(store, number, "design/model.json")
        models.append(DesignModel.model_validate_json(text) if text else None)
    if models[1] is not None:
        comparison = compare_designs(models[0], models[1])
        result.design = {kind: [c.label for c in comparison.changes if c.kind == kind]
                         for kind in ("added", "modified", "removed")}
    diff = git_diff(workspace, from_baseline, to_baseline)
    groups = {"code": "src/", "tests": "tests/", "deployment": "deploy/"}
    for name, prefix in groups.items():
        result.files[name] = [f for f in diff.files if f.path.startswith(prefix)]
    manifests = []
    for number in (from_baseline, to_baseline):
        text = _at(store, number, "manifest.json")
        manifests.append(json.loads(text) if text else {})
    for artifact in ("requirements", "design", "code", "tests", "deployment"):
        before = manifests[0].get("artifacts", {}).get(artifact, {}).get("approved_version")
        after = manifests[1].get("artifacts", {}).get(artifact, {}).get("approved_version")
        result.versions[artifact] = (before, after)
    return result
