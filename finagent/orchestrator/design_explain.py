"""P2 "explain design": answer "why does this element exist?" from the saved design, without a model call.

The professor's P2 asks that the developer can discuss the diagrams, "for example asking why a choice was made".
Everything an honest answer needs is already saved and approved: the class's rationale and description, its
requirement traces, its relations, the use cases and behaviour diagrams of the same requirements, the module the plan
gives it, and the Designer's design rationale (design/rationale.md). This module assembles those facts; it never
invents a reason or an alternative that no artifact records.

find_element(model, message)            the element a question is about: an ID (CLS-, UC-, ACT-, CMP-, NODE-, SEQ-,
                                        ACT-FLOW-) or a name in the message, longest match first
explain_design(workspace, message, ...)  the answer; read-only: no file changes, no staging, no baseline. The design
                                        explained is the proposal under review when there is one, else the approved
                                        design. Logged as an explain_design decision in Activity.
"""
from __future__ import annotations

import re

from pydantic import ValidationError

from finagent.artifacts.design import DesignModel
from finagent.artifacts.design_rationale import DESIGN_RATIONALE, read_rationale
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.module_plan import build_module_plan

MAX_RATIONALE_LINES = 4
KIND_LABELS = (("actors", "Actor"), ("use_cases", "Use case"), ("classes", "Class"), ("components", "Component"),
               ("deployment", "Node"))


def relation_id(relation) -> str:
    """A relation has no ID in the model: this one is stable as long as its ends and kind stay the same."""
    return f"REL:{relation.source}->{relation.target}:{relation.kind}"


def element_options(model: DesignModel) -> dict[str, str]:
    """Stable element ID -> label ("Class · Expense (CLS-Expense)"), for every element the developer can select."""
    options = {}
    for group, label in KIND_LABELS[:3]:
        options.update({e.id: f"{label} · {e.name} ({e.id})" for e in getattr(model, group)})
    names = {c.id: c.name for c in model.classes}
    for r in model.relations:
        options[relation_id(r)] = (f"Relation · {names.get(r.source, r.source)} {r.label or r.kind} "
                                   f"{names.get(r.target, r.target)} ({r.kind})")
    for group, label in KIND_LABELS[3:]:
        options.update({e.id: f"{label} · {e.name} ({e.id})" for e in getattr(model, group)})
    options.update({b.id: f"Behaviour diagram · {b.id} ({b.kind}, {b.use_case})" for b in model.behavior})
    return options


def _elements(model: DesignModel) -> dict[str, str]:
    """Element ID -> display name, for every element a question can be about."""
    named = {}
    for group in (model.actors, model.use_cases, model.classes, model.components, model.deployment):
        named.update({e.id: e.name for e in group})
    named.update({b.id: b.id for b in model.behavior})
    return named


def find_element(model: DesignModel, message: str) -> str | None:
    """The element the message names, by ID or by name (whole words, longest first); None when none is named."""
    elements = _elements(model)
    for element_id in sorted(elements, key=len, reverse=True):
        if re.search(rf"(?<![\w-]){re.escape(element_id)}(?![\w-])", message):
            return element_id
    for element_id, name in sorted(elements.items(), key=lambda item: len(item[1]), reverse=True):
        if name and re.search(rf"\b{re.escape(name)}\b", message, re.IGNORECASE):
            return element_id
    return None


def _design(workspace: Workspace) -> tuple[DesignModel | None, str, str | None]:
    """(model, "proposed"/"approved", rationale) of the design the developer is looking at."""
    staged = workspace.staging_dir / "design" / "model.json"
    if staged.is_file():
        try:
            model = DesignModel.model_validate_json(staged.read_text(encoding="utf-8"))
            return model, "proposed", read_rationale(workspace.staging_dir / DESIGN_RATIONALE) or read_rationale(
                workspace.root / DESIGN_RATIONALE)
        except (ValidationError, ValueError):
            pass
    try:
        model = workspace.load_design()
    except (ValidationError, ValueError):
        model = None
    return model, "approved", read_rationale(workspace.root / DESIGN_RATIONALE)


def design_on_screen(workspace: Workspace) -> DesignModel | None:
    """The design the developer is looking at: the proposal under review, else the approved design."""
    return _design(workspace)[0]


def _requirement_titles(workspace: Workspace) -> dict[str, str]:
    try:
        document = workspace.load_requirements()
    except (ValidationError, ValueError):
        document = None
    return {r.id: r.title for r in document.requirements} if document else {}


def _reqs(ids: list[str], titles: dict[str, str]) -> str:
    return "; ".join(f"{i} {titles[i]}" if i in titles else f"{i} (not in the requirements)" for i in ids) or "none"


def _rationale_lines(rationale: str | None, names: list[str]) -> list[str]:
    """The sentences/lines of the design rationale that mention the element."""
    if not rationale:
        return []
    lines = [line.strip(" -*") for line in rationale.splitlines() if line.strip()]
    return [line for line in lines
            if any(re.search(rf"\b{re.escape(n)}\b", line, re.IGNORECASE) for n in names if n)][:MAX_RATIONALE_LINES]


def _related_by_requirements(model: DesignModel, reqs: set[str], titles: dict[str, str]) -> list[str]:
    lines = []
    use_cases = [f"{u.id} {u.name}" for u in model.use_cases if reqs & set(u.traces)]
    if use_cases:
        lines.append("Use cases of the same requirements: " + "; ".join(use_cases) + ".")
    diagrams = [f"{b.id} ({b.kind}, {b.file})" for b in model.behavior if reqs & set(b.traces)]
    if diagrams:
        lines.append("Behaviour diagrams of the same requirements: " + "; ".join(diagrams) + ".")
    return lines


def _explain_class(model: DesignModel, class_id: str, titles: dict[str, str]) -> tuple[list[str], list[str]]:
    c = next(x for x in model.classes if x.id == class_id)
    names = {x.id: x.name for x in model.classes}
    lines = [f"**{c.name} ({c.id}, {c.kind}, {c.layer} layer)**"]
    lines.append(f"Responsibility: {c.rationale or 'no rationale was saved for this class'}")
    reqs = set(c.traces) | {r for m in c.methods for r in m.traces}
    lines.append(f"Requirements served: {_reqs(sorted(reqs), titles)}.")
    if c.methods:
        lines.append("Methods: " + "; ".join(f"{m.name}()" + (f" for {', '.join(m.traces)}" if m.traces else "")
                                             for m in c.methods) + ".")
    relations = [f"{names.get(r.source, r.source)} {r.label or 'uses'} {names.get(r.target, r.target)} ({r.kind})"
                 for r in model.relations if class_id in (r.source, r.target)]
    lines.append("Relations (dependencies): " + ("; ".join(relations) if relations else "none") + ".")
    lines += _related_by_requirements(model, reqs, titles)
    try:
        lines.append(f"Code module: {build_module_plan(model).task_for(class_id).path}.")
    except KeyError:
        pass
    return lines, [c.name, c.id]


def _explain(model: DesignModel, element_id: str, titles: dict[str, str]) -> tuple[list[str], list[str]]:
    """(lines, names to look up in the rationale) for one element."""
    if any(c.id == element_id for c in model.classes):
        return _explain_class(model, element_id, titles)
    if (r := next((x for x in model.relations if relation_id(x) == element_id), None)) is not None:
        classes = {c.id: c for c in model.classes}
        ends = [classes[i] for i in (r.source, r.target) if i in classes]
        reqs = sorted({t for c in ends for t in c.traces})
        names = [classes[i].name if i in classes else i for i in (r.source, r.target)]
        multiplicity = (f" Multiplicity: {r.source_multiplicity or '?'} to {r.target_multiplicity or '?'}."
                        if r.source_multiplicity or r.target_multiplicity else "")
        return [f"**{names[0]} {r.label or 'uses'} {names[1]} ({r.kind})**",
                f"A {r.kind} from {r.source} to {r.target}.{multiplicity}",
                f"Requirements of the two classes: {_reqs(reqs, titles)}.",
                *[f"{c.name}: {c.rationale or 'no rationale was saved'}" for c in ends]], names
    if (u := next((x for x in model.use_cases if x.id == element_id), None)) is not None:
        actors = {a.id: a.name for a in model.actors}
        lines = [f"**{u.name} ({u.id}, use case)**", f"Description: {u.description or 'none saved'}",
                 f"Actors: {', '.join(actors.get(a, a) for a in u.actors) or 'none'}.",
                 f"Requirements served: {_reqs(u.traces, titles)}."]
        lines += [f"Behaviour diagram: {b.id} ({b.kind}, {b.file})." for b in model.behavior if b.use_case == u.id]
        classes = [c.name for c in model.classes if set(u.traces) & (set(c.traces) | {r for m in c.methods
                                                                                         for r in m.traces})]
        lines.append(f"Classes implementing its requirements: {', '.join(classes) or 'none'}.")
        return lines, [u.name, u.id]
    if (b := next((x for x in model.behavior if x.id == element_id), None)) is not None:
        lines = [f"**{b.id} ({b.kind} diagram, {b.file})**",
                 f"It shows the behaviour of use case {b.use_case}; requirements: {_reqs(b.traces, titles)}."]
        return lines, [b.id, b.use_case]
    if (a := next((x for x in model.actors if x.id == element_id), None)) is not None:
        cases = [f"{u.id} {u.name}" for u in model.use_cases if a.id in u.actors]
        return [f"**{a.name} ({a.id}, {a.kind} actor)**", f"Description: {a.description or 'none saved'}",
                f"Takes part in: {'; '.join(cases) or 'no use case'}."], [a.name, a.id]
    if (c := next((x for x in model.components if x.id == element_id), None)) is not None:
        names = {x.id: x.name for x in model.components}
        nodes = [n.name for n in model.deployment if c.id in n.runs]
        return [f"**{c.name} ({c.id}, component)**", f"Description: {c.description or 'none saved'}",
                f"Depends on: {', '.join(names.get(d, d) for d in c.depends_on) or 'nothing'}.",
                f"Runs on: {', '.join(nodes) or 'no deployment node'}."], [c.name, c.id]
    n = next(x for x in model.deployment if x.id == element_id)
    names = {x.id: x.name for x in model.components}
    return [f"**{n.name} ({n.id}, deployment node)**",
            f"Runs: {', '.join(names.get(r, r) for r in n.runs) or 'nothing'}."], [n.name, n.id]


def explain_design(workspace: Workspace, message: str, element_id: str | None = None,
                   activity_log: ActivityLog | None = None) -> str:
    """Why the element (selected, or named in the message) exists, from the saved design. Read-only."""
    model, which, rationale = _design(workspace)
    if model is None:
        return "There is no design yet: run P2 Design first, then ask about its classes or diagrams."
    titles = _requirement_titles(workspace)
    target = element_id if element_id in element_options(model) else find_element(model, message)
    if target is None:
        lines = [f"**The {which} design (v{model.version})**: {len(model.use_cases)} use cases, "
                 f"{len(model.classes)} classes, {len(model.relations)} relations, {len(model.components)} "
                 f"components, {len(model.behavior)} behaviour diagrams."]
        lines.append(f"Designer rationale: {rationale}" if rationale else "No design rationale was saved.")
        lines.append("Name a class, use case, component, node or diagram (or select it) to see why it exists.")
    else:
        lines, names = _explain(model, target, titles)
        lines.insert(0, f"From the {which} design (v{model.version}):")
        recorded = _rationale_lines(rationale, names)
        lines.append("From the design rationale: " + " ".join(recorded) if recorded else
                     "No alternative was recorded for this choice. To get one, ask the Designer for a change "
                     "(a new proposal you review in P2/P3).")
    if activity_log is not None:
        activity_log.record(event="decision", agent="designer", action="explain_design", artifact="design",
                            refs=[target] if target else [], why="answered from the saved design (no model call)")
    return "\n\n".join(lines)
