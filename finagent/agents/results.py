"""Typed final results of the FinAgent agents (blueprint section 04).

The AgentRunner validates each agent's 'final' result against its schema
(RequirementsDocument from WP2 for the Analyst; the models below for the others).
An invalid result goes back to the agent as an observation so it can correct it.
File contents are kept exactly as written (no whitespace stripping).
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from finagent.artifacts.design import BEHAVIOR_FILE, DesignModel
from finagent.artifacts.messages import REF_RE, WORKERS
from finagent.artifacts.requirements import REQ_ID_PATTERN

Route = Literal["developer", "rewrite_test", "requirements_analyst", "environment"]
ChangeOrigin = Literal["requirement", "design", "code", "bug"]
Worker = Literal["requirements_analyst", "designer", "developer", "tester"]


class _Result(BaseModel):
    model_config = ConfigDict(frozen=True)


_CLASS_NAME = re.compile(r"^[A-Z][A-Za-z0-9]*$")
REF_FORMATS = ("use requirement IDs (REQ-001), use cases (UC-01), class IDs (CLS-Invoice), methods "
               "(Invoice.apply_payment), test names (test_total), artifact names (code) or workspace files "
               "(src/invoice.py, tests/test_invoice.py); name a test by its file and its name separately, not file::name")


def _normal_refs(refs: list[str]) -> list[str]:
    """Unambiguous spellings of a valid reference, as a model writes them: a pytest node ID
    ("tests/test_app.py::test_run", "src/app.py::App.run") becomes its file and its valid names (a helper such as
    _stub has no reference and is left out), a bare class name ("ExpenseApp") its class ID. In the S1 recording
    (December 2026) 16 of 60 model calls were retries for these spellings."""
    normal: list[str] = []
    for ref in refs:
        if REF_RE.match(ref) or ".." in ref:
            normal.append(ref)
        elif "::" in ref and REF_RE.match(ref.split("::", 1)[0]):
            head, *names = ref.split("::")
            normal += [head] + [n for n in names if REF_RE.match(n)]
        elif _CLASS_NAME.match(ref):
            normal.append(f"CLS-{ref}")
        else:
            normal.append(ref)
    return list(dict.fromkeys(normal))


def _check_refs(refs: list[str]) -> list[str]:
    refs = _normal_refs(refs)
    bad = [ref for ref in refs if ".." in ref or not REF_RE.match(ref)]
    if bad:
        raise ValueError(f"unknown reference format: {', '.join(bad)} ({REF_FORMATS})")
    return refs


def _check_path(path: str, roots: tuple[str, ...]) -> None:
    parts = path.split("/")
    if (path.startswith("/") or "\\" in path or ".." in parts or len(parts) < 2
            or parts[0] not in roots or not parts[-1]):
        allowed = ", ".join(f"{root}/" for root in roots)
        raise ValueError(f"path {path!r} must be a relative file path under {allowed}")


def _check_unique(paths: list[str]) -> None:
    duplicates = sorted({p for p in paths if paths.count(p) > 1})
    if duplicates:
        raise ValueError(f"duplicate file path(s): {', '.join(duplicates)}")


class GeneratedFile(_Result):
    """A proposed workspace file; it is staged, never written directly."""

    path: str = Field(min_length=1, description="Workspace-relative path, e.g. src/invoice.py")
    content: str = Field(min_length=1, description="Complete file content")


class BehaviorFile(_Result):
    """A PlantUML sequence or activity diagram belonging to the design."""

    path: str = Field(pattern=BEHAVIOR_FILE, description="e.g. design/behavior/seq_uc03.puml")
    content: str = Field(min_length=1, description="PlantUML text from @startuml to @enduml")

    @field_validator("content")
    @classmethod
    def is_plantuml(cls, content: str) -> str:
        if "@startuml" not in content or "@enduml" not in content:
            raise ValueError("diagram content must contain @startuml and @enduml")
        return content


class DesignProposal(_Result):
    """Designer result: the design model plus its behaviour diagrams."""

    model: DesignModel
    behavior_files: list[BehaviorFile] = Field(default_factory=list)
    rationale: str = Field(min_length=1, description="Short explanation of the main design choices")

    @model_validator(mode="after")
    def every_declared_diagram_has_a_file(self) -> "DesignProposal":
        declared = {diagram.file for diagram in self.model.behavior}
        delivered = [f.path for f in self.behavior_files]
        _check_unique(delivered)
        missing = sorted(declared - set(delivered))
        extra = sorted(set(delivered) - declared)
        if missing or extra:
            raise ValueError(f"behaviour files must match the model; missing: {missing or 'none'}, "
                             f"not declared: {extra or 'none'}")
        return self

    @model_validator(mode="after")
    def plain_return_values_are_described(self) -> "DesignProposal":
        vague = undescribed_returns(self.model)
        if vague:
            raise ValueError(
                "say what each of these methods returns in its description, starting with 'Returns' (for example "
                "'Returns the path of the written CSV file.' or 'Returns True when the budget is exceeded.'); the "
                f"return type alone is ambiguous: {', '.join(vague[:20])}" + (" ..." if len(vague) > 20 else ""))
        return self


# Plain return types say nothing about what the value is: export_month_csv(...) -> str was a file path to the Tester
# and a confirmation message to the Developer, round after round (December 2026 browser journey, P7). The design
# must say it in the method description ("Returns the path of the written CSV file.").
PLAIN_RETURN = re.compile(r"^(str|int|float|Decimal|bytes|bool|dict|list|tuple|Any|object|"
                          r"(dict|list|tuple|set)\[[^\]]*\])$")


def undescribed_returns(model) -> list[str]:
    """CLS-X.method for every method with a plain return type whose description does not say what it returns."""
    return [f"{c.id}.{m.name}" for c in model.classes for m in c.methods
            if PLAIN_RETURN.match(m.returns.replace(" ", "")) and "return" not in (m.description or "").lower()]


class CodeProposal(_Result):
    """Developer result: source files only (the deployment files are prepared in P6)."""

    files: list[GeneratedFile] = Field(min_length=1)
    notes: str | None = None

    @model_validator(mode="after")
    def files_are_source(self) -> "CodeProposal":
        for generated in self.files:
            _check_path(generated.path, ("src",))
        _check_unique([f.path for f in self.files])
        return self


class TestProposal(_Result):
    """Tester result when generating tests."""

    __test__ = False  # tell pytest this is not a test class

    files: list[GeneratedFile] = Field(min_length=1)
    covers: list[str] = Field(min_length=1, description="Requirement IDs covered, e.g. ['REQ-007']")

    @field_validator("covers")
    @classmethod
    def covers_requirement_ids(cls, covers: list[str]) -> list[str]:
        bad = [c for c in covers if not re.match(REQ_ID_PATTERN, c)]
        if bad:
            raise ValueError(f"covers must list requirement IDs, got: {', '.join(bad)}")
        return covers

    @model_validator(mode="after")
    def files_are_tagged_test_modules(self) -> "TestProposal":
        for generated in self.files:
            _check_path(generated.path, ("tests",))
            name = generated.path.rsplit("/", 1)[-1]
            if not (name.startswith("test_") and name.endswith(".py")):
                raise ValueError(f"{generated.path}: test files must be named test_*.py")
            if "@pytest.mark.req(" not in generated.content:
                raise ValueError(f"{generated.path}: every test file needs @pytest.mark.req(...) markers")
        _check_unique([f.path for f in self.files])
        return self


class FailureDiagnosis(_Result):
    """Tester result when diagnosing a failing test."""

    route: Route
    diagnosis: str = Field(min_length=1, description="One sentence")
    refs: list[str] = Field(default_factory=list)
    proposed_fix: str | None = None

    @field_validator("refs")
    @classmethod
    def refs_are_known(cls, refs: list[str]) -> list[str]:
        return _check_refs(refs)


class ChangeTask(_Result):
    agent: Worker
    instruction: str = Field(min_length=1)
    refs: list[str] = Field(default_factory=list)

    @field_validator("refs")
    @classmethod
    def refs_are_known(cls, refs: list[str]) -> list[str]:
        return _check_refs(refs)


class ChangePlan(_Result):
    """Change Coordinator result: what changes, in which order, with which risks."""

    origin: ChangeOrigin
    summary: str = Field(min_length=1)
    affected: list[str] = Field(default_factory=list, description="IDs and files affected (from impact_query)")
    tasks: list[ChangeTask] = Field(min_length=1)
    risks: list[str] = Field(default_factory=list)
    # P7 proposal details (optional, so earlier plans stay valid)
    solution: str | None = Field(default=None, description="How the change will be made, in two or three sentences")
    assumptions: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list, description="What the change deliberately leaves out")
    complexity: Literal["low", "medium", "high"] | None = None
    compatibility: str | None = Field(default=None, description="Effect on existing data, features and users")

    @field_validator("affected")
    @classmethod
    def affected_are_known(cls, affected: list[str]) -> list[str]:
        return _check_refs(affected)

    @model_validator(mode="after")
    def tasks_follow_dependency_order(self) -> "ChangePlan":
        tasks = list(self.tasks)
        if self.origin == "bug":
            if tasks[0].agent != "tester":
                raise ValueError("for a bug, the first task is the tester writing a reproducing test")
            tasks = tasks[1:]  # the reproducing test comes first; the rest follows dependency order
        order = [WORKERS.index(task.agent) for task in tasks]
        if order != sorted(order):
            raise ValueError("tasks must follow dependency order: " + " -> ".join(WORKERS))
        return self
    
    