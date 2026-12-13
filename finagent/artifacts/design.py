"""Design model artifact (design/model.json) for FinAgent Studio.

Canonical source of the design (blueprint sections 08 and 09). Use-case, class,
component and deployment diagrams are rendered from it; sequence and activity
diagrams live in design/behavior/*.puml and are listed here so they can be checked.
Elements trace to requirement IDs, which is where computed traceability starts.
Relations use the JSON keys "from" and "to", as in the blueprint.
"""
from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from finagent.artifacts.requirements import REQ_ID_PATTERN

PASCAL = r"[A-Z][A-Za-z0-9]*"
ACTOR_ID = rf"^ACT-{PASCAL}$"
USE_CASE_ID = r"^UC-\d{2}$"
CLASS_ID = rf"^CLS-{PASCAL}$"
COMPONENT_ID = rf"^CMP-{PASCAL}$"
NODE_ID = rf"^NODE-{PASCAL}$"
BEHAVIOR_ID = r"^(SEQ|ACT-FLOW)-UC-\d{2}$"
CLASS_NAME = rf"^{PASCAL}$"
IDENTIFIER = r"^[a-z_][a-z0-9_]*$"
BEHAVIOR_FILE = r"^design/behavior/[a-z0-9_]+\.puml$"

ReqId = Annotated[str, Field(pattern=REQ_ID_PATTERN)]
ActorId = Annotated[str, Field(pattern=ACTOR_ID)]
ComponentId = Annotated[str, Field(pattern=COMPONENT_ID)]

ClassKind = Literal["class", "interface", "enum"]
Layer = Literal["domain", "service", "repository", "ui"]
RelationKind = Literal["association", "aggregation", "composition", "inheritance", "realization", "dependency"]


def module_name_for(class_name: str) -> str:
    """Naming rule from the blueprint: PaymentService -> payment_service, ARReport -> ar_report."""
    step = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", class_name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", step).lower()


class _Element(BaseModel):
    """Shared settings: immutable, whitespace stripped, fields usable by name or JSON alias."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True, populate_by_name=True)


class Actor(_Element):
    id: str = Field(pattern=ACTOR_ID, description="e.g. ACT-ARClerk")
    name: str = Field(min_length=1, description="e.g. 'AR clerk'")
    kind: Literal["human", "system"] = "human"
    description: str | None = None


class UseCase(_Element):
    id: str = Field(pattern=USE_CASE_ID, description="e.g. UC-03")
    name: str = Field(min_length=1, description="e.g. 'Record payment'")
    actors: list[ActorId] = Field(default_factory=list, description="Actor IDs taking part")
    traces: list[ReqId] = Field(default_factory=list, description="Requirement IDs this use case covers")
    description: str | None = None


class Attribute(_Element):
    name: str = Field(pattern=IDENTIFIER, description="snake_case, e.g. due_date")
    type: str = Field(min_length=1, description="Python type, e.g. 'Money', 'date', 'list[Payment]'")


class Parameter(_Element):
    name: str = Field(pattern=IDENTIFIER, description="snake_case parameter name")
    type: str = Field(min_length=1, description="Python type")


class Method(_Element):
    name: str = Field(pattern=IDENTIFIER, description="snake_case, e.g. apply_payment")
    params: list[Parameter] = Field(default_factory=list)
    returns: str = Field(default="None", min_length=1, description="Return type, e.g. 'Money'")
    traces: list[ReqId] = Field(default_factory=list)
    description: str | None = None

    def signature(self) -> str:
        params = ", ".join(f"{p.name}: {p.type}" for p in self.params)
        return f"{self.name}({params}) -> {self.returns}"


class DesignClass(_Element):
    id: str = Field(pattern=CLASS_ID, description="CLS- followed by the class name, e.g. CLS-Invoice")
    name: str = Field(pattern=CLASS_NAME, description="PascalCase, e.g. Invoice")
    kind: ClassKind = "class"
    layer: Layer = Field(default="domain", description="'domain', 'service', 'repository' or 'ui'")
    attributes: list[Attribute] = Field(default_factory=list)
    methods: list[Method] = Field(default_factory=list)
    values: list[str] = Field(default_factory=list, description="Enum values; only for kind 'enum'")
    traces: list[ReqId] = Field(default_factory=list)
    rationale: str | None = Field(default=None, description="Why this class exists, one sentence")

    @model_validator(mode="after")
    def check_consistency(self) -> "DesignClass":
        if self.id != f"CLS-{self.name}":
            raise ValueError(f"class id must be CLS-{self.name}, got {self.id}")
        for label, names in (("attribute", [a.name for a in self.attributes]),
                             ("method", [m.name for m in self.methods])):
            duplicates = sorted({n for n in names if names.count(n) > 1})
            if duplicates:
                raise ValueError(f"{self.id}: duplicate {label}(s): {', '.join(duplicates)}")
        if self.kind == "enum" and not self.values:
            raise ValueError(f"{self.id}: an enum needs at least one value")
        if self.kind != "enum" and self.values:
            raise ValueError(f"{self.id}: only enums may have values")
        return self

    @property
    def module_path(self) -> str:
        return f"src/{module_name_for(self.name)}.py"

    def method(self, name: str) -> Method:
        for method in self.methods:
            if method.name == name:
                return method
        raise KeyError(f"{self.name} has no method {name}")


class Relation(_Element):
    source: str = Field(alias="from", pattern=CLASS_ID, description="Class ID where the relation starts")
    target: str = Field(alias="to", pattern=CLASS_ID, description="Class ID where the relation ends")
    kind: RelationKind = "association"
    label: str | None = None
    source_multiplicity: str | None = Field(default=None, description="e.g. '1'")
    target_multiplicity: str | None = Field(default=None, description="e.g. '*'")


class Component(_Element):
    id: str = Field(pattern=COMPONENT_ID, description="e.g. CMP-StreamlitUI")
    name: str = Field(min_length=1)
    description: str | None = None
    depends_on: list[ComponentId] = Field(default_factory=list)


class Node(_Element):
    id: str = Field(pattern=NODE_ID, description="e.g. NODE-Laptop")
    name: str = Field(min_length=1)
    runs: list[ComponentId] = Field(default_factory=list, description="Component IDs deployed here")


class BehaviorDiagram(_Element):
    id: str = Field(pattern=BEHAVIOR_ID, description="SEQ-UC-03 (sequence) or ACT-FLOW-UC-03 (activity)")
    kind: Literal["sequence", "activity"]
    use_case: str = Field(pattern=USE_CASE_ID)
    file: str = Field(pattern=BEHAVIOR_FILE, description="e.g. design/behavior/seq_uc03.puml")
    traces: list[ReqId] = Field(default_factory=list)

    @model_validator(mode="after")
    def id_matches_kind_and_use_case(self) -> "BehaviorDiagram":
        expected_kind = "sequence" if self.id.startswith("SEQ-") else "activity"
        if self.kind != expected_kind:
            raise ValueError(f"{self.id} must have kind '{expected_kind}'")
        use_case_in_id = re.search(r"UC-\d{2}$", self.id).group()
        if self.use_case != use_case_in_id:
            raise ValueError(f"{self.id} must belong to use case {use_case_in_id}")
        return self


class DesignModel(_Element):
    """The whole design/model.json artifact."""

    project: str = Field(min_length=1)
    version: int = Field(default=1, ge=1)
    actors: list[Actor] = Field(default_factory=list)
    use_cases: list[UseCase] = Field(default_factory=list)
    classes: list[DesignClass] = Field(default_factory=list)
    relations: list[Relation] = Field(default_factory=list)
    components: list[Component] = Field(default_factory=list)
    deployment: list[Node] = Field(default_factory=list)
    behavior: list[BehaviorDiagram] = Field(default_factory=list)

    @model_validator(mode="after")
    def references_are_consistent(self) -> "DesignModel":
        problems: list[str] = []
        all_ids = [e.id for group in (self.actors, self.use_cases, self.classes,
                                      self.components, self.deployment, self.behavior) for e in group]
        duplicates = sorted({i for i in all_ids if all_ids.count(i) > 1})
        if duplicates:
            problems.append(f"duplicate element id(s): {', '.join(duplicates)}")

        actor_ids = {a.id for a in self.actors}
        use_case_ids = {u.id for u in self.use_cases}
        class_ids = {c.id for c in self.classes}
        component_ids = {c.id for c in self.components}

        for use_case in self.use_cases:
            problems += [f"{use_case.id} refers to unknown actor {a}" for a in use_case.actors if a not in actor_ids]
        for relation in self.relations:
            for end in (relation.source, relation.target):
                if end not in class_ids:
                    problems.append(f"relation {relation.source} -> {relation.target} refers to unknown class {end}")
        for component in self.components:
            problems += [f"{component.id} depends on unknown component {d}"
                         for d in component.depends_on if d not in component_ids]
        for node in self.deployment:
            problems += [f"{node.id} runs unknown component {c}" for c in node.runs if c not in component_ids]
        for diagram in self.behavior:
            if diagram.use_case not in use_case_ids:
                problems.append(f"{diagram.id} belongs to unknown use case {diagram.use_case}")

        if problems:
            raise ValueError("design model problems: " + "; ".join(problems))
        return self

    # ---------- lookups ----------

    def get_class(self, key: str) -> DesignClass:
        """Find a class by ID (CLS-Invoice) or name (Invoice)."""
        for design_class in self.classes:
            if key in (design_class.id, design_class.name):
                return design_class
        raise KeyError(f"no class {key}")

    def module_paths(self) -> dict[str, str]:
        """Class ID -> module path, from the naming rule."""
        return {c.id: c.module_path for c in self.classes}

    # ---------- traceability ----------

    def elements_tracing(self, requirement_id: str) -> list[str]:
        """Use cases, classes, methods (Class.method) and diagrams that trace to a requirement."""
        found: list[str] = []
        found += [u.id for u in self.use_cases if requirement_id in u.traces]
        for design_class in self.classes:
            if requirement_id in design_class.traces:
                found.append(design_class.id)
            found += [f"{design_class.name}.{m.name}" for m in design_class.methods if requirement_id in m.traces]
        found += [b.id for b in self.behavior if requirement_id in b.traces]
        return found

    def traced_requirements(self) -> set[str]:
        traced: set[str] = set()
        for element in (*self.use_cases, *self.classes, *self.behavior):
            traced.update(element.traces)
        for design_class in self.classes:
            for method in design_class.methods:
                traced.update(method.traces)
        return traced

    def untraced_requirements(self, requirement_ids: list[str]) -> list[str]:
        """Requirements with no design element (input for coverage_check)."""
        traced = self.traced_requirements()
        return [r for r in requirement_ids if r not in traced]

    def unknown_trace_ids(self, requirement_ids: list[str]) -> list[str]:
        """Requirement IDs used in the design that do not exist in requirements.json."""
        return sorted(self.traced_requirements() - set(requirement_ids))

    # ---------- serialisation ----------

    def to_json(self) -> str:
        """model.json content with the blueprint keys ("from"/"to" for relations)."""
        return self.model_dump_json(by_alias=True, indent=2)
    