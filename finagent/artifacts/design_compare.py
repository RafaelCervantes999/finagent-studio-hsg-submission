"""Design comparison engine (WP4 Step 2b-5A).

compare_designs()     approved vs proposed DesignModel, matched by stable element IDs
                      (relations by source, target and kind): added, modified (with
                      readable detail lines), removed and unchanged, per element group,
                      plus code-generation implications and requirement traceability.
load_design_review()  the same for a real workspace: approved design/model.json, staged
                      staging/design/model.json, diagram files, the rationale, approved
                      requirement IDs, downstream artifacts and versions from the manifest.
                      Never raises for a missing or invalid proposal.
No Streamlit code here: the review interface only draws these results.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from finagent.artifacts.compare import KIND_ORDER, ChangeKind
from finagent.artifacts.design import DesignClass, DesignModel, module_name_for
from finagent.artifacts.design_rationale import DESIGN_RATIONALE, read_rationale
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.llm.structured import describe_validation_error

Group = Literal["class", "relation", "use_case", "actor", "component", "node", "behavior"]
GROUP_ORDER: tuple[Group, ...] = ("class", "relation", "use_case", "actor", "component", "node", "behavior")
GROUP_LABELS: dict[str, str] = {
    "class": "Classes",
    "relation": "Relations",
    "use_case": "Use cases",
    "actor": "Actors",
    "component": "Components",
    "node": "Deployment nodes",
    "behavior": "Behaviour diagrams",
}
DESIGN_MODEL = "design/model.json"
DOWNSTREAM = ("code", "tests", "deployment")
TEXT_FIELDS = {"description", "rationale"}
SKIP_FIELDS: dict[str, set[str]] = {
    "relation": {"source", "target", "kind"},          # part of the relation's key
    "use_case": {"id"}, "actor": {"id"}, "component": {"id"}, "node": {"id"}, "behavior": {"id"},
}
STRUCTURAL = ("attribute", "method added", "method changed", "method removed", "enum values", "kind:", "layer:")


class ElementChange(BaseModel):
    """What happened to one design element."""

    group: Group
    key: str                                   # element ID, or source->target:kind for relations
    label: str                                 # human-readable name
    kind: ChangeKind
    details: list[str] = Field(default_factory=list)
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None


class DesignComparison(BaseModel):
    """Approved vs proposed design."""

    approved_version: int | None = None
    proposed_version: int | None = None
    is_initial: bool = False
    changes: list[ElementChange] = Field(default_factory=list)
    implications: list[str] = Field(default_factory=list)
    coverage: dict[str, list[str]] = Field(default_factory=dict)   # REQ id -> design elements
    untraced_requirements: list[str] = Field(default_factory=list)
    unknown_requirements: list[str] = Field(default_factory=list)

    def by_group(self, group: Group) -> list[ElementChange]:
        return [c for c in self.changes if c.group == group]

    def by_kind(self, kind: ChangeKind, group: Group | None = None) -> list[ElementChange]:
        return [c for c in self.changes if c.kind == kind and (group is None or c.group == group)]

    def counts(self, group: Group | None = None) -> dict[str, int]:
        scope = self.changes if group is None else self.by_group(group)
        return {kind: sum(c.kind == kind for c in scope) for kind in KIND_ORDER}

    @property
    def has_changes(self) -> bool:
        return any(c.kind != "unchanged" for c in self.changes)


class DesignReview(BaseModel):
    """Everything the review interface needs for the design artifact."""

    status: Literal["no_proposal", "ok", "invalid"]
    approved_version: int | None = None
    proposed_version: int | None = None
    comparison: DesignComparison | None = None
    proposed: DesignModel | None = None
    approved: DesignModel | None = None
    rationale: str | None = None
    approved_rationale: str | None = None
    staged_diagrams: list[str] = Field(default_factory=list)
    downstream_stale: list[str] = Field(default_factory=list)
    error: str | None = None


# ---------- detail lines ----------

def _ids(values: list[str]) -> str:
    return ", ".join(values) if values else "none"


def _list_line(label: str, before: list[Any], after: list[Any]) -> str:
    added = [v for v in after if v not in before]
    removed = [v for v in before if v not in after]
    parts = ([f"added {', '.join(map(str, added))}"] if added else []) + \
            ([f"removed {', '.join(map(str, removed))}"] if removed else [])
    return f"{label}: {'; '.join(parts) if parts else 'reordered'}"


def _generic_details(before: BaseModel, after: BaseModel, skip: set[str]) -> list[str]:
    old, new = before.model_dump(), after.model_dump()
    lines = []
    for field, value in new.items():
        previous = old.get(field)
        if field in skip or previous == value:
            continue
        label = field.replace("_", " ")
        if isinstance(value, list):
            lines.append(_list_line(label, previous or [], value))
        elif field in TEXT_FIELDS:
            lines.append(f"{label} reworded" if previous and value else (f"{label} added" if value else f"{label} removed"))
        else:
            lines.append(f"{label}: {previous} → {value}")
    return lines


def class_details(before: DesignClass, after: DesignClass) -> list[str]:
    """Readable differences between two versions of the same class."""
    lines = _generic_details(before, after, {"id", "name", "attributes", "methods", "values"})
    old_attributes = {a.name: a.type for a in before.attributes}
    new_attributes = {a.name: a.type for a in after.attributes}
    lines += [f"attribute added: {n}: {t}" for n, t in new_attributes.items() if n not in old_attributes]
    lines += [f"attribute type changed: {n}: {old_attributes[n]} → {t}"
              for n, t in new_attributes.items() if n in old_attributes and old_attributes[n] != t]
    lines += [f"attribute removed: {n}: {t}" for n, t in old_attributes.items() if n not in new_attributes]

    old_methods = {m.name: m for m in before.methods}
    new_methods = {m.name: m for m in after.methods}
    for name, method in new_methods.items():
        if name not in old_methods:
            lines.append(f"method added: {method.signature()}")
            continue
        previous = old_methods[name]
        if previous.signature() != method.signature():
            lines.append(f"method changed: {previous.signature()} → {method.signature()}")
        if previous.traces != method.traces:
            lines.append(f"{name}() traces: {_ids(previous.traces)} → {_ids(method.traces)}")
        if previous.description != method.description:
            lines.append(f"{name}() description reworded")
    lines += [f"method removed: {m.signature()}" for name, m in old_methods.items() if name not in new_methods]

    if before.values != after.values:
        lines.append(_list_line("enum values", before.values, after.values))
    return lines


# ---------- comparison ----------

def _short(class_id: str) -> str:
    return class_id.removeprefix("CLS-")


def _entries(model: DesignModel | None) -> dict[str, list[tuple[str, str, BaseModel]]]:
    if model is None:
        return {group: [] for group in GROUP_ORDER}
    return {
        "class": [(c.id, c.name, c) for c in model.classes],
        "relation": [(f"{r.source}->{r.target}:{r.kind}", f"{_short(r.source)} → {_short(r.target)} ({r.kind})", r)
                     for r in model.relations],
        "use_case": [(u.id, f"{u.id} {u.name}", u) for u in model.use_cases],
        "actor": [(a.id, a.name, a) for a in model.actors],
        "component": [(c.id, c.name, c) for c in model.components],
        "node": [(n.id, n.name, n) for n in model.deployment],
        "behavior": [(b.id, f"{b.id} ({b.kind} diagram for {b.use_case})", b) for b in model.behavior],
    }


def _dump(element: BaseModel) -> dict[str, Any]:
    return element.model_dump(by_alias=True, exclude_none=True)


def _implications(changes: list[ElementChange], existing_modules: set[str] | None = None) -> list[str]:
    """What approval means for P4. `existing_modules` (the workspace's src/*.py) tells a changed class whose module
    exists, which must be regenerated, from one whose module was never generated (a design revised before P4)."""
    lines = []
    for change in changes:
        if change.group != "class":
            continue
        path = f"src/{module_name_for(change.label)}.py"
        if change.kind == "added":
            lines.append(f"New class {change.label}: module {path} will be generated in P4 Code.")
        elif change.kind == "removed":
            lines.append(f"Removed class {change.label}: module {path} will no longer be generated.")
        elif change.kind == "modified" and any(d.startswith(STRUCTURAL) for d in change.details):
            if existing_modules is None or path in existing_modules:
                lines.append(f"Changed class {change.label}: module {path} must be regenerated.")
            else:
                lines.append(f"Changed class {change.label}: module {path} is not generated yet; "
                             "P4 Code will generate it from this design.")
    return lines


def compare_designs(
    approved: DesignModel | None,
    proposed: DesignModel,
    approved_version: int | None = None,
    proposed_version: int | None = None,
    requirement_ids: list[str] | None = None,
    changed_diagrams: set[str] | frozenset[str] = frozenset(),
    existing_modules: set[str] | None = None,
) -> DesignComparison:
    """Compare by element ID, group by group; proposed order first, then removed elements."""
    old, new = _entries(approved), _entries(proposed)
    changes: list[ElementChange] = []
    for group in GROUP_ORDER:
        old_map = {key: element for key, _, element in old[group]}
        seen: set[str] = set()
        for key, label, element in new[group]:
            seen.add(key)
            previous = old_map.get(key)
            if previous is None:
                changes.append(ElementChange(group=group, key=key, label=label, kind="added", after=_dump(element)))
                continue
            details = (class_details(previous, element) if group == "class"
                       else _generic_details(previous, element, SKIP_FIELDS[group]))
            if group == "behavior" and key in changed_diagrams:
                details.append("diagram content changed")
            changes.append(ElementChange(group=group, key=key, label=label,
                                         kind="modified" if details else "unchanged", details=details,
                                         before=_dump(previous), after=_dump(element)))
        for key, label, element in old[group]:
            if key not in seen:
                changes.append(ElementChange(group=group, key=key, label=label, kind="removed", before=_dump(element)))

    comparison = DesignComparison(
        approved_version=approved_version if approved_version is not None else (approved.version if approved else None),
        proposed_version=proposed_version if proposed_version is not None else proposed.version,
        is_initial=approved is None,
        changes=changes,
        implications=_implications(changes, existing_modules),
    )
    if requirement_ids is not None:
        comparison.coverage = {req: proposed.elements_tracing(req) for req in requirement_ids}
        comparison.untraced_requirements = proposed.untraced_requirements(requirement_ids)
        comparison.unknown_requirements = proposed.unknown_trace_ids(requirement_ids)
    return comparison


# ---------- workspace loader ----------

def _changed_diagrams(workspace: Workspace, approved: DesignModel | None, proposed: DesignModel) -> set[str]:
    """Behaviour diagrams whose staged .puml text differs from the approved file."""
    if approved is None:
        return set()
    approved_ids = {b.id for b in approved.behavior}
    changed = set()
    for diagram in proposed.behavior:
        staged = workspace.staging_dir / diagram.file
        current = workspace.root / diagram.file
        if diagram.id in approved_ids and staged.exists():
            if not current.exists() or staged.read_text(encoding="utf-8") != current.read_text(encoding="utf-8"):
                changed.add(diagram.id)
    return changed


def load_design_review(workspace: Workspace) -> DesignReview:
    """Approved vs staged design for a workspace; versions come from the manifest."""
    manifest = workspace.load_manifest()
    record = manifest.artifacts.get("design")
    approved_version = record.approved_version if record else None
    proposed_version = record.version if record and record.state == ArtifactState.IN_REVIEW else None

    approved = None
    if approved_version is not None:
        try:
            approved = workspace.load_design()
        except ValidationError as exc:
            return DesignReview(status="invalid", approved_version=approved_version, proposed_version=proposed_version,
                                error=f"The approved design file is unreadable: {describe_validation_error(exc)}")
    base = {"approved_version": approved_version, "approved": approved,
            "approved_rationale": read_rationale(workspace.root / DESIGN_RATIONALE)}

    staged_path = workspace.staging_dir / DESIGN_MODEL
    if not staged_path.exists():
        return DesignReview(status="no_proposal", **base)
    try:
        proposed = DesignModel.model_validate_json(staged_path.read_text(encoding="utf-8"))
    except ValidationError as exc:
        return DesignReview(status="invalid", proposed_version=proposed_version, **base,
                            error=f"The proposed design is not valid: {describe_validation_error(exc)}")

    try:
        requirements = workspace.load_requirements()
    except ValidationError:
        requirements = None
    comparison = compare_designs(
        approved, proposed, approved_version,
        proposed_version if proposed_version is not None else proposed.version,
        requirement_ids=requirements.ids() if requirements else None,
        changed_diagrams=_changed_diagrams(workspace, approved, proposed),
        existing_modules={f"src/{f.name}" for f in (workspace.root / "src").glob("*.py")},
    )
    downstream = [name for name in DOWNSTREAM
                  if manifest.artifacts.get(name) and manifest.artifacts[name].state == ArtifactState.APPROVED]
    return DesignReview(
        status="ok", proposed_version=comparison.proposed_version, comparison=comparison, proposed=proposed,
        rationale=read_rationale(workspace.staging_dir / DESIGN_RATIONALE),
        staged_diagrams=[b.file for b in proposed.behavior if (workspace.staging_dir / b.file).exists()],
        downstream_stale=downstream, **base,
    )
