"""Module plan: the order in which the Developer implements the approved design, one module per call.

Derived deterministically from design/model.json; nothing is hardcoded for a particular application.
- One module per design class, at the blueprint path src/<snake_name>.py.
- A class depends on another when a design relation starts at it (association, aggregation,
  composition, inheritance, realization and dependency all point from the class that uses to the
  class that is used), or when one of its attribute, parameter or return types names that class.
- Modules are ordered so that every dependency comes first. Among modules that are ready at the same
  time the order is: enums and exception classes, then the layers domain, repository, service, ui, then
  class name.
- Mutual dependencies (for example a two-way association) cannot be fully ordered. The cycle is broken
  at the module that ranks first by the same rule, and the plan names it, so nothing is hidden.
next_task() returns the first module that is not done yet; which modules are done is decided by the
caller (for example: approved in the manifest, or accepted in review).
This module reads nothing from disk and makes no network calls.
"""
from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

from finagent.artifacts.design import DesignClass, DesignModel

LAYER_ORDER = {"domain": 0, "repository": 1, "service": 2, "ui": 3}
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ModuleTask(BaseModel):
    """One module the Developer implements in one call."""

    model_config = ConfigDict(frozen=True)

    position: int = Field(ge=1)
    class_id: str
    class_name: str
    path: str
    layer: str
    depends_on: list[str] = Field(default_factory=list)      # class IDs, in plan order
    requirements: list[str] = Field(default_factory=list)    # REQ IDs traced by the class or its methods


class ModulePlan(BaseModel):
    """All modules of the approved design, in implementation order."""

    model_config = ConfigDict(frozen=True)

    design_version: int | None = None
    tasks: list[ModuleTask] = Field(default_factory=list)
    cycle_breaks: list[str] = Field(default_factory=list)    # class IDs scheduled before a dependency

    @property
    def paths(self) -> list[str]:
        return [task.path for task in self.tasks]

    def task_for(self, key: str) -> ModuleTask:
        """Task by class ID, class name or module path."""
        for task in self.tasks:
            if key in (task.class_id, task.class_name, task.path):
                return task
        raise KeyError(f"no module for '{key}' in the plan")


def _type_names(design_class: DesignClass) -> set[str]:
    texts = [a.type for a in design_class.attributes]
    for method in design_class.methods:
        texts += [p.type for p in method.params] + [method.returns]
    return {name for text in texts for name in _NAME.findall(text)}


def dependencies(model: DesignModel) -> dict[str, set[str]]:
    """Class ID -> IDs of the classes it depends on (never itself)."""
    by_name = {c.name: c.id for c in model.classes}
    known = set(by_name.values())
    result: dict[str, set[str]] = {c.id: set() for c in model.classes}
    for relation in model.relations:
        if relation.source in known and relation.target in known and relation.source != relation.target:
            result[relation.source].add(relation.target)
    for design_class in model.classes:
        result[design_class.id] |= {by_name[n] for n in _type_names(design_class)
                                    if n in by_name and by_name[n] != design_class.id}
    return result


def is_exception_class(design_class: DesignClass) -> bool:
    """An exception class of the design (by the Python naming convention). Other classes raise it without a
    relation or a type naming it, so it must be generated before them (Trial #2: InvoiceLine was generated before
    ValidationError and guessed its constructor wrongly)."""
    return design_class.kind == "class" and design_class.name.endswith(("Error", "Exception"))


def entry_class(model: DesignModel) -> str | None:
    """The class whose module starts the application: the one user-interface class no other class depends on.

    P6 (deployment.find_entry) packages an app only when exactly one module runs when executed, so the Developer
    must know which module that is. None when the design has no such class or several (nothing is guessed)."""
    depends = dependencies(model)
    used = set().union(*depends.values()) if depends else set()
    candidates = [c.id for c in model.classes if c.layer == "ui" and c.kind != "enum" and c.id not in used]
    return candidates[0] if len(candidates) == 1 else None


def _rank(design_class: DesignClass) -> tuple[int, int, str]:
    first = design_class.kind == "enum" or is_exception_class(design_class)
    return (0 if first else 1, LAYER_ORDER.get(design_class.layer, 9), design_class.name)


def build_module_plan(model: DesignModel) -> ModulePlan:
    """Every design class as one module, dependencies first, deterministic."""
    by_id = {c.id: c for c in model.classes}
    depends = dependencies(model)
    remaining = set(by_id)
    ordered: list[str] = []
    cycle_breaks: list[str] = []
    while remaining:
        ready = [cid for cid in remaining if not (depends[cid] & remaining)]
        if ready:
            chosen = min(ready, key=lambda cid: _rank(by_id[cid]))
        else:
            chosen = min(remaining, key=lambda cid: _rank(by_id[cid]))
            cycle_breaks.append(chosen)
        ordered.append(chosen)
        remaining.remove(chosen)

    position_of = {cid: index for index, cid in enumerate(ordered)}
    tasks = []
    for index, cid in enumerate(ordered, start=1):
        design_class = by_id[cid]
        traced = set(design_class.traces) | {t for m in design_class.methods for t in m.traces}
        tasks.append(ModuleTask(
            position=index, class_id=cid, class_name=design_class.name, path=design_class.module_path,
            layer=design_class.layer, depends_on=sorted(depends[cid], key=position_of.__getitem__),
            requirements=sorted(traced)))
    return ModulePlan(design_version=model.version, tasks=tasks, cycle_breaks=cycle_breaks)


def next_task(plan: ModulePlan, done_paths: set[str] | frozenset[str]) -> ModuleTask | None:
    """The first module in plan order that is not done yet; None when every module is done."""
    return next((task for task in plan.tasks if task.path not in done_paths), None)
