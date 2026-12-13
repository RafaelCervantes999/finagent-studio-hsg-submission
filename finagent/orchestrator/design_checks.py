"""The Designer's check tools: validate_design and coverage_check (blueprint section 07).

validate_design checks a design draft before the Designer delivers it: the model schema and its references, the
behaviour files against the model (every declared diagram has a file, participants are design classes, every
message to a class names one of its methods, and the PlantUML syntax of each diagram, checked with the same local,
sandboxed PlantUML that draws it; without PlantUML the syntax is reported as not checked) and traceability against the approved requirements (unknown IDs,
must requirements without a design element). coverage_check lists the requirements without a design element.
Both only read: the draft comes in the arguments, the requirements from the workspace.
"""
from __future__ import annotations

import re
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError

from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator import uml_render
from finagent.tools.registry import Tool

MAX_PROBLEMS = 40
PARTICIPANT = re.compile(r'^\s*(?:participant|boundary|control|entity|database|collections|queue)\s+'
                         r'(?:"([^"]+)"|(\w+))\s+as\s+(\w+)', re.MULTILINE)
# A call: "A -> B: name(" (solid arrow); returns use the dashed "-->" and are not calls
MESSAGE = re.compile(r"^\s*(\w+)\s*(?<!-)->>?\s*(\w+)\s*:\s*([a-z_][a-z0-9_]*)\s*\(", re.MULTILINE)
USAGE = ('send {"model": <the design model object>, "behavior_files": [{"path": ..., "content": ...}]}, the same '
         "shape as your final result")


class DesignDraftArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: dict[str, Any] | None = Field(default=None, validation_alias=AliasChoices("model", "design"))
    behavior_files: list[dict[str, Any]] = Field(default_factory=list,
                                                 validation_alias=AliasChoices("behavior_files", "diagrams"))


def _errors(exc: ValidationError) -> list[str]:
    return [f"{'.'.join(str(p) for p in e['loc']) or 'model'}: {e['msg']}" for e in exc.errors()[:MAX_PROBLEMS]]


def _requirements(workspace: Workspace) -> tuple[list[str], set[str]]:
    """Approved requirement IDs and the IDs of the must requirements."""
    document = workspace.load_requirements()
    if document is None or workspace.load_manifest().state_of("requirements") != ArtifactState.APPROVED:
        return [], set()
    return document.ids(), {r.id for r in document.must_requirements()}


def _model(args: DesignDraftArgs, workspace: Workspace) -> tuple[DesignModel | None, list[str]]:
    if args.model is None:
        model = workspace.load_design()
        return model, ([] if model is not None else [f"no design draft given and no approved design; {USAGE}"])
    try:
        return DesignModel.model_validate(args.model), []
    except ValidationError as exc:
        return None, _errors(exc)


def diagram_problems(model: DesignModel, files: dict[str, str]) -> list[str]:
    """Declared diagrams without a file (and files not declared), participants that are not design classes, and
    messages to a class that name none of its methods."""
    problems: list[str] = []
    declared = {d.file for d in model.behavior}
    problems += [f"{path}: declared in the model but no file delivered" for path in sorted(declared - set(files))]
    problems += [f"{path}: file not declared in model.behavior" for path in sorted(set(files) - declared)]
    classes = {c.name: c for c in model.classes}
    for path, content in sorted(files.items()):
        if "@startuml" not in content or "@enduml" not in content:
            problems.append(f"{path}: must contain @startuml and @enduml")
        aliases: dict[str, str] = {}
        for label, word, alias in PARTICIPANT.findall(content):
            name = label or word
            if alias.startswith("CLS_"):
                if alias[4:] not in classes:
                    problems.append(f"{path}: participant {alias} is not a design class")
                elif name != alias[4:]:
                    problems.append(f'{path}: participant "{name}" as {alias}: the name must equal the class name')
                aliases[alias] = alias[4:]
        for _, target, method in MESSAGE.findall(content):
            name = aliases.get(target) or (target[4:] if target.startswith("CLS_") else None)
            if name in classes and method not in {m.name for m in classes[name].methods}:
                problems.append(f"{path}: message {target}: {method}() is not a method of {name}")
    return problems


def validate_design(workspace: Workspace, args: DesignDraftArgs) -> dict:
    model, problems = _model(args, workspace)
    if model is None:
        return {"ok": False, "problems": problems[:MAX_PROBLEMS], "hint": USAGE}
    warnings: list[str] = []
    files = {str(f.get("path", "")): str(f.get("content", "")) for f in args.behavior_files}
    syntax = "no behaviour diagrams to check"
    if args.model is not None:
        problems += diagram_problems(model, files)
        if files and uml_render.plantuml_path() is None:
            syntax = "not checked: PlantUML is not installed on this computer"
        elif files:
            syntax = "checked with PlantUML"
            for path, content in sorted(files.items()):
                where = uml_render.syntax_problem(content)
                if where:
                    problems.append(f"{path}: PlantUML syntax error at {where}")
        from finagent.agents.results import undescribed_returns    # the same rule the final answer must pass
        problems += [f"{ref}: say what it returns in its description, starting with 'Returns'"
                     for ref in undescribed_returns(model)]
    ids, must = _requirements(workspace)
    if ids:
        problems += [f"{r} is not an approved requirement" for r in model.unknown_trace_ids(ids)]
        untraced = model.untraced_requirements(ids)
        problems += [f"must requirement {r} has no design element" for r in untraced if r in must]
        warnings += [f"requirement {r} has no design element" for r in untraced if r not in must]
    else:
        warnings.append("no approved requirements to check traceability against")
    return {"ok": not problems, "problems": problems[:MAX_PROBLEMS], "warnings": warnings[:MAX_PROBLEMS],
            "classes": len(model.classes), "use_cases": len(model.use_cases), "diagrams": len(model.behavior),
            "syntax": syntax}


def coverage_check(workspace: Workspace, args: DesignDraftArgs) -> dict:
    model, problems = _model(args, workspace)
    if model is None:
        return {"ok": False, "problems": problems[:MAX_PROBLEMS], "hint": USAGE}
    ids, _ = _requirements(workspace)
    return {"requirements": len(ids), "without_design_element": model.untraced_requirements(ids),
            "unknown_requirement_ids": model.unknown_trace_ids(ids),
            "elements": {r: model.elements_tracing(r) for r in ids}}


def validate_design_tool(workspace: Workspace) -> Tool:
    return Tool(name="validate_design", args_model=DesignDraftArgs,
                function=lambda args: validate_design(workspace, args),
                description=f"check a design draft (schema, IDs, relations, diagrams, traceability): {USAGE}")


def coverage_check_tool(workspace: Workspace) -> Tool:
    return Tool(name="coverage_check", args_model=DesignDraftArgs,
                function=lambda args: coverage_check(workspace, args),
                description="list approved requirements without a design element; send the draft as for "
                            "validate_design, or nothing to check the approved design")
