"""Context packs: each agent gets only the artifact slices it needs (blueprint section 05).

The orchestrator builds one pack per agent run. Packs keep prompts small and
enforce blueprint rules by construction:
  - agents work only from APPROVED inputs (the phase gate);
  - the Tester writes tests from requirements, sequence diagrams and method
    signatures, never from method bodies;
  - every file read stays inside the workspace (no '..', no symlink escapes).
"""
from __future__ import annotations

import ast
import json

from pydantic import BaseModel, Field

from finagent.artifacts.design import DesignClass, DesignModel
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, WorkspaceError

# About 500,000 tokens: with the whole output limit (384,000) it still fits the models' 1,048,576-token context
# window. A larger pack is refused with its largest sections named; a provider that rejects a request for its
# size gets fewer output tokens (see the gateway), never silently shortened input.
MAX_CONTEXT_CHARS = 1_800_000
# The files of the latest rejected tests proposal (Orchestrator.reject keeps them; the next Tester run revises them)
REJECTED_TESTS_DIR = "test_history/rejected_proposal"


class ContextError(RuntimeError):
    """Raised when a pack cannot be built (missing artifact, closed gate, unsafe path, unknown reference)."""


class ContextTooLarge(ContextError):
    """Raised when a pack exceeds the size limit."""


class ContextSection(BaseModel):
    title: str
    content: str


class ContextPack(BaseModel):
    """The artifact slices for one agent run."""

    agent: str
    task: str | None = None
    sections: list[ContextSection] = Field(default_factory=list)

    def render(self) -> str:
        """Text passed to AgentRunner.run(..., context=...)."""
        return "\n\n".join(f"## {s.title}\n{s.content}" for s in self.sections)

    @property
    def chars(self) -> int:
        return len(self.render())

    def section(self, title: str) -> str | None:
        for s in self.sections:
            if s.title == title:
                return s.content
        return None


# ---------- signatures without bodies ----------

def _strip(node: ast.AST) -> ast.AST:
    """Replace function bodies with '...'; keep docstrings, decorators and annotations."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        docstring = ast.get_docstring(node, clean=False)
        node.body = ([ast.Expr(ast.Constant(docstring))] if docstring else []) + [ast.Expr(ast.Constant(...))]
    elif isinstance(node, ast.ClassDef):
        docstring = ast.get_docstring(node, clean=False)
        body: list[ast.stmt] = [ast.Expr(ast.Constant(docstring))] if docstring else []
        for child in node.body:
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body.append(_strip(child))
            elif isinstance(child, ast.AnnAssign):
                child.value = None  # keep the field and its type, hide the default
                body.append(child)
        node.body = body or [ast.Expr(ast.Constant(...))]
    return node


def signatures_from_source(source: str) -> str:
    """Imports, classes and functions with their signatures; every body becomes '...'."""
    tree = ast.parse(source)
    keep = (ast.Import, ast.ImportFrom, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    tree.body = [_strip(node) for node in tree.body if isinstance(node, keep)]
    return ast.unparse(tree)


def _instance_attributes(init: ast.FunctionDef) -> list[str]:
    """Public attributes an __init__ assigns on self, with their annotation when it has one."""
    found: dict[str, str] = {}
    for node in ast.walk(init):
        targets: list[ast.expr] = []
        annotation = ""
        if isinstance(node, ast.AnnAssign):
            targets, annotation = [node.target], ast.unparse(node.annotation)
        elif isinstance(node, ast.Assign):
            targets = list(node.targets)
        for target in targets:
            if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self"
                    and not target.attr.startswith("_") and (annotation or target.attr not in found)):
                found[target.attr] = annotation
    return [f"{name}: {kind}" if kind else name for name, kind in found.items()]


def _first_line(node: ast.AST) -> str:
    docstring = ast.get_docstring(node) if isinstance(node, (ast.ClassDef, ast.FunctionDef)) else None
    return f"  # {docstring.strip().splitlines()[0][:100]}" if docstring else ""


def public_api(source: str) -> str:
    """The compact public interface of one module, for code that uses it: each class with its bases, fields,
    enum members, the attributes __init__ sets, and its public methods and properties (signatures only), plus
    public functions. Private helpers and every body are left out. Unparseable source gives ''."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return ""
    lines: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            decorators = "".join(f"@{ast.unparse(d)} " for d in node.decorator_list)
            lines.append(f"{decorators}class {node.name}{f'({bases})' if bases else ''}:{_first_line(node)}")
            members = [t.id for child in node.body if isinstance(child, ast.Assign)
                       for t in child.targets if isinstance(t, ast.Name) and not t.id.startswith("_")]
            if members:
                lines.append(f"    members: {', '.join(members)}")
            for child in node.body:
                if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name) \
                        and not child.target.id.startswith("_"):
                    default = f" = {ast.unparse(child.value)}" if child.value is not None else ""
                    lines.append(f"    {child.target.id}: {ast.unparse(child.annotation)}{default}"[:160])
            for child in node.body:
                if isinstance(child, ast.FunctionDef) and child.name == "__init__":
                    lines += [f"    self.{attribute}" for attribute in _instance_attributes(child)]
            for child in node.body:
                if not isinstance(child, ast.FunctionDef) or (child.name.startswith("_") and child.name != "__init__"):
                    continue
                kinds = [ast.unparse(d) for d in child.decorator_list]
                prefix = "".join(f"@{k} " for k in kinds if k in ("property", "classmethod", "staticmethod"))
                returns = f" -> {ast.unparse(child.returns)}" if child.returns else ""
                lines.append(f"    {prefix}def {child.name}({ast.unparse(child.args)}){returns}{_first_line(child)}")
        elif isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
            lines.append(f"def {node.name}({ast.unparse(node.args)}){returns}{_first_line(node)}")
    return "\n".join(lines)


def signatures_from_design(design_class: DesignClass) -> str:
    """Signatures from the design model, for modules not generated yet."""
    lines = [f"class {design_class.name}:"]
    for attribute in design_class.attributes:
        lines.append(f"    {attribute.name}: {attribute.type}")
    for method in design_class.methods:
        params = "".join(f", {p.name}: {p.type}" for p in method.params)
        lines.append(f"    def {method.name}(self{params}) -> {method.returns}: ...")
    if len(lines) == 1:
        lines.append("    ...")
    return "\n".join(lines)


# ---------- the builder ----------

class ContextBuilder:
    """Builds context packs from one workspace."""

    def __init__(self, workspace: Workspace, max_chars: int = MAX_CONTEXT_CHARS) -> None:
        self.workspace = workspace
        self.max_chars = max_chars

    def build(self, agent: str, task: str | None = None, **kwargs) -> ContextPack:
        if agent == "requirements_analyst":
            return self.for_analyst(**kwargs)
        if agent == "designer":
            return self.for_designer(**kwargs)
        if agent == "developer":
            return self.for_developer(**kwargs)
        if agent == "tester":
            return self.for_tester_diagnosis(**kwargs) if task == "diagnose" else self.for_tester(**kwargs)
        if agent == "change_coordinator":
            return self.for_coordinator(**kwargs)
        raise ContextError(f"no context pack defined for agent '{agent}'")

    def for_analyst(self, answers: list[str] | None = None) -> ContextPack:
        sections = []
        document = self.workspace.load_requirements()
        if document is not None:
            sections.append(("Current requirements (requirements.json)", document.model_dump_json(indent=2)))
        if answers:
            sections.append(("Developer answers", "\n".join(f"- {a}" for a in answers)))
        return self._pack("requirements_analyst", None, sections)

    def for_designer(self, comment: str | None = None) -> ContextPack:
        self._require_approved_inputs("design")
        sections = [("Approved requirements (requirements.json)", self._requirements().model_dump_json(indent=2))]
        model = self.workspace.load_design()
        if model is not None:
            sections.append(("Current design (design/model.json)", model.to_json()))
            sections += self._behavior_sections(model)
        if comment:
            sections.append(("Developer comment", comment))
        return self._pack("designer", None, sections)

    def for_developer(self, modules: list[str] | None = None) -> ContextPack:
        self._require_approved_inputs("code")
        model = self._design()
        targets = self._select_classes(model, modules)
        sections = [("Approved design (design/model.json)", model.to_json())]
        sections += self._behavior_sections(model)
        sections.append(("Modules to generate", "\n".join(f"- {c.id} -> {c.module_path}" for c in targets)))
        for design_class in targets:
            source = self._read(design_class.module_path)
            if source is not None:
                sections.append((f"Current {design_class.module_path}", source))
        return self._pack("developer", None, sections)

    def for_tester(self, requirement_ids: list[str] | None = None, batch_note: str | None = None,
                   smoke: bool = True) -> ContextPack:
        """batch_note: this run writes one batch of a larger suite (test_batches.py): only its requirements, only the
        rejected files that test them, and the Streamlit smoke test only in the first batch (smoke)."""
        self._require_approved_inputs("tests")
        model = self._design()
        sections = [("Batch", batch_note)] if batch_note else []
        sections.append((
            "Requirements to test (acceptance criteria and worked examples)",
            self._acceptance(self._requirements(), requirement_ids),
        ))
        sections += self._behavior_sections(model)
        sections.append(("Method signatures (bodies hidden)", self._signatures(model)))
        previous = self._rejected_tests()
        if batch_note and requirement_ids:
            from finagent.orchestrator.test_batches import tagged_requirements
            previous = {p: c for p, c in previous.items() if tagged_requirements(c) & set(requirement_ids)}
        if previous:
            sections.append((
                "Your previous proposal, rejected for the feedback in the task: revise it (keep every file and test "
                "of it the feedback does not mention, change what it names)",
                "\n\n".join(f"### {path}\n{source}" for path, source in previous.items())))
        entry = self._streamlit_entry(model) if smoke else None
        if entry:
            sections.append(("Application entry (Streamlit)", (
                f"{entry} starts the application. Besides the requirement tests, write one smoke test that runs "
                "the real page without a browser: AppTest.from_file(str(Path(__file__).resolve().parents[1] / "
                f"\"{entry}\"), default_timeout=30) from streamlit.testing.v1, .run() it and assert "
                "not app.exception; then pick one page or form, interact with it the way a user would and assert "
                "again. Tag it with the requirement of the screen it opens.")))
        return self._pack("tester", "generate", sections)

    def _rejected_tests(self) -> dict[str, str]:
        """The rejected tests proposal while the latest review decision on tests is that rejection, else {}.

        A rejection discards the staged proposal, and the Tester wrote the next one from scratch: a fix that passed
        in one round was lost in the next, because the feedback named only the newest failures (December 2026
        browser journey, P7: 102.06 -> 102.1 corrected, then lost, so the same failure came back)."""
        from finagent.orchestrator.activity import ActivityLog
        from finagent.orchestrator.orchestrator import SUBMISSION_EVENTS     # the orchestrator imports this module

        folder = self.workspace.root / REJECTED_TESTS_DIR
        if not folder.is_dir():
            return {}
        latest = next((e for e in reversed(ActivityLog(self.workspace.events_path).read())
                       if e.event == "decision" and e.artifact == "tests" and e.action in SUBMISSION_EVENTS), None)
        if latest is None or latest.action != "reject":
            return {}
        return {path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
                for path in sorted(folder.rglob("*.py")) if path.is_file() and not path.is_symlink()}

    def _streamlit_entry(self, model: DesignModel) -> str | None:
        """The module that starts the Streamlit application, when the approved code has exactly one."""
        from finagent.orchestrator.deployment import find_entry    # deployment imports the orchestrator
        sources = {c.module_path: text for c in model.classes if (text := self._read(c.module_path)) is not None}
        path, kind, _ = find_entry(sources)
        return path if kind == "streamlit" else None

    def for_tester_diagnosis(self, failure: str, test_path: str | None = None,
                             modules: list[str] | None = None) -> ContextPack:
        self._require_approved_inputs("tests")
        model = self._design()
        sections = [("Failing test output", failure)]
        if test_path:
            source = self._read(test_path)
            if source is None:
                raise ContextError(f"test file {test_path} does not exist")
            sections.append((f"Test file {test_path}", source))
        sections.append(("Requirements (acceptance criteria and worked examples)",
                         self._acceptance(self._requirements(), None)))
        for design_class in self._select_classes(model, modules or []):
            source = self._read(design_class.module_path)
            if source is not None:  # bodies are allowed when diagnosing a failure
                sections.append((f"Implementation {design_class.module_path}", source))
        return self._pack("tester", "diagnose", sections)

    def for_coordinator(self, change_request: str) -> ContextPack:
        manifest = self.workspace.load_manifest()
        states = "\n".join(f"- {name}: {state}" for name, state in manifest.summary().items())
        sections = [
            ("Change request", change_request),
            ("Artifact states", f"Current baseline: {manifest.baseline}\n{states}"),
        ]
        document = self.workspace.load_requirements()
        if document is not None:
            sections.append(("Requirements index", "\n".join(
                f"- {r.id} [{r.priority}] {r.title}" for r in document.requirements)))
        model = self.workspace.load_design()
        if model is not None:
            lines = [f"- {u.id} {u.name}" for u in model.use_cases]
            lines += [f"- {c.id} -> {c.module_path}" for c in model.classes]
            lines += [f"- {b.id} ({b.file})" for b in model.behavior]
            sections.append(("Design index", "\n".join(lines)))
        return self._pack("change_coordinator", None, sections)

    # ---------- helpers ----------

    def _require_approved_inputs(self, artifact: str) -> None:
        blocking = self.workspace.load_manifest().blocking_inputs(artifact)
        if blocking:
            raise ContextError(f"cannot build context for {artifact}: input(s) not approved: {', '.join(blocking)}")

    def _requirements(self) -> RequirementsDocument:
        document = self.workspace.load_requirements()
        if document is None:
            raise ContextError("requirements.json is missing")
        return document

    def _design(self) -> DesignModel:
        model = self.workspace.load_design()
        if model is None:
            raise ContextError("design/model.json is missing")
        return model

    def _read(self, relpath: str) -> str | None:
        """Read a workspace file; refuses '..', absolute paths, protected areas and symlink escapes."""
        try:
            key = self.workspace.safe_relative(relpath)
        except WorkspaceError as exc:
            raise ContextError(f"refused to read {relpath!r}: {exc}") from exc
        path = self.workspace.root / key
        return path.read_text(encoding="utf-8") if path.is_file() else None

    @staticmethod
    def _select_classes(model: DesignModel, keys: list[str] | None) -> list[DesignClass]:
        if keys is None:
            return list(model.classes)
        selected = []
        for key in keys:
            match = next((c for c in model.classes if key in (c.id, c.name, c.module_path)), None)
            if match is None:
                raise ContextError(f"unknown module or class '{key}'")
            selected.append(match)
        return selected

    @staticmethod
    def _acceptance(document: RequirementsDocument, ids: list[str] | None) -> str:
        wanted = document.ids() if ids is None else ids
        unknown = [i for i in wanted if i not in document.ids()]
        if unknown:
            raise ContextError(f"unknown requirement id(s): {', '.join(unknown)}")
        items = []
        for requirement in document.requirements:
            if requirement.id in wanted:
                items.append({
                    "id": requirement.id,
                    "title": requirement.title,
                    "statement": requirement.statement,
                    "acceptance": [c.model_dump() for c in requirement.acceptance],
                    "examples": [e.model_dump(exclude_none=True) for e in requirement.examples],
                })
        return json.dumps(items, indent=2, ensure_ascii=False)

    def _behavior_sections(self, model: DesignModel) -> list[tuple[str, str]]:
        sections = []
        for diagram in model.behavior:
            content = self._read(diagram.file)
            if content is not None:
                label = "Sequence diagram" if diagram.kind == "sequence" else "Activity diagram"
                sections.append((f"{label} {diagram.id} ({diagram.file})", content))
        return sections

    def _signatures(self, model: DesignModel) -> str:
        blocks = []
        for design_class in model.classes:
            source = self._read(design_class.module_path)
            if source is None:
                text = signatures_from_design(design_class)
            else:
                try:
                    text = signatures_from_source(source)
                except SyntaxError as exc:
                    text = f"# could not parse: syntax error on line {exc.lineno}"
            blocks.append(f"# {design_class.module_path}\n{text}")
        return "\n\n".join(blocks)

    def _pack(self, agent: str, task: str | None, sections: list[tuple[str, str]]) -> ContextPack:
        pack = ContextPack(agent=agent, task=task,
                           sections=[ContextSection(title=t, content=c) for t, c in sections])
        if pack.chars > self.max_chars:
            largest = sorted(pack.sections, key=lambda s: len(s.content), reverse=True)[:3]
            detail = ", ".join(f"{s.title} ({len(s.content)})" for s in largest)
            raise ContextTooLarge(
                f"context for {agent} is {pack.chars} characters (limit {self.max_chars}); "
                f"largest sections: {detail}"
            )
        return pack
    