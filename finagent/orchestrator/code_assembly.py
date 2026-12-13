"""Final code assembly: from individually accepted modules to one code proposal for the final P4 review.

check_assembly() is read-only. It reports whether the complete proposal can be submitted:
  - every module of the plan derived from the approved design is accepted (its staged source still has
    the accepted SHA-256) or already approved code; none is in review, needs changes or is missing;
  - no other code file is staged (it would be approved without a module review);
  - every staged module is free of symbolic links and parses (ast, never imported or executed);
  - project imports resolve statically: "from src.<module> import <Name>" must name a planned or approved
    module that defines <Name> at top level. Plain imports of a planned module's name without "src."
    are reported as warnings.
submit_code_proposal() is the developer's explicit action: under the code run lock it re-runs the check,
refuses with actionable problems if anything is open, and otherwise moves code DRAFT -> IN_REVIEW with the
existing manifest transition. The accepted files stay exactly as accepted, in staging; the existing final
Approve applies them, records them and commits the baseline. No model call is made anywhere here.
"""
from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath

from pydantic import BaseModel, Field

from finagent.artifacts.code_compare import _checked, is_code_path
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.code_checks import conformance_findings, fin_lint, safety_findings, sequence_findings
from finagent.orchestrator.code_contracts import constructors, contract_problems
from finagent.orchestrator.module_generation import (
    ModuleGenerator,
    changes_requested,
    imported_modules,
    obsolete_modules,
    retiring_modules,
)
from finagent.orchestrator.orchestrator import CODE_PROPOSAL_SUBMITTED, OrchestratorError
from finagent.orchestrator.run_lock import RunLocked, run_lock


class AssemblyError(OrchestratorError):
    """The complete code proposal cannot be submitted yet."""


class AssemblyCheck(BaseModel):
    """Whether the accepted modules form a complete, consistent proposal."""

    planned: int = 0
    accepted: list[str] = Field(default_factory=list)      # staged, accepted in module review
    approved: list[str] = Field(default_factory=list)      # already approved code (earlier final approval)
    unresolved: dict[str, str] = Field(default_factory=dict)  # module path -> why it is not ready
    problems: list[str] = Field(default_factory=list)      # blocking, actionable
    warnings: list[str] = Field(default_factory=list)      # shown, not blocking
    obsolete: list[str] = Field(default_factory=list)      # approved modules whose class left the design, not retired
    retiring: list[str] = Field(default_factory=list)      # obsolete modules removed when this proposal is approved

    @property
    def ready(self) -> bool:
        return not self.unresolved and not self.problems and bool(self.accepted or self.retiring)


class SubmissionOutcome(BaseModel):
    """What was submitted for the final P4 review."""

    version: int
    files: list[str]
    warnings: list[str] = Field(default_factory=list)
    retiring: list[str] = Field(default_factory=list)


def _module_name(path: str) -> str:
    return PurePosixPath(path).stem


def _top_level_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {(alias.asname or alias.name).split(".")[0] for alias in node.names}
    return names


def _import_findings(path: str, tree: ast.Module, modules: dict[str, ast.Module]) -> tuple[list[str], list[str]]:
    """Problems and warnings for the project imports of one module; `modules` maps module name -> tree."""
    problems, warnings = [], []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            parts = node.module.split(".")
            if parts[0] == "src":
                target = parts[1] if len(parts) == 2 else None
                if target is None or target not in modules:
                    problems.append(f"{path} imports {node.module}, which is not a module of the plan")
                    continue
                defined = _top_level_names(modules[target])
                for alias in node.names:
                    if alias.name != "*" and alias.name not in defined:
                        problems.append(f"{path} imports {alias.name} from {node.module}, which does not define it")
            elif parts[0] in modules and len(parts) == 1:
                warnings.append(f"{path} imports {node.module} without the 'src.' prefix")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "src" and (len(parts) != 2 or parts[1] not in modules):
                    problems.append(f"{path} imports {alias.name}, which is not a module of the plan")
                elif parts[0] in modules and len(parts) == 1:
                    warnings.append(f"{path} imports {alias.name} without the 'src.' prefix")
    return problems, warnings


def _application_findings(sources: dict[str, str], accepted: list[str]) -> list[str]:
    """Whole-application problems that no single module review can see: calls to project classes that do not
    match their constructors (a module regenerated after its callers), and a Streamlit application that nothing
    starts (both trials shipped one; P6 would refuse it only much later)."""
    from finagent.orchestrator.deployment import find_entry      # deployment imports the orchestrator package
    problems = []
    known = constructors(sources)
    for path in accepted:
        problems += [f"{path} {problem}" for problem in contract_problems(sources.get(path, ""), known)]
    uses_streamlit = any(re.search(r"^\s*(import streamlit|from streamlit\b)", source, re.MULTILINE)
                         for source in sources.values())
    if uses_streamlit:
        entry, _, why = find_entry(sources)
        if entry is None:
            problems.append(f"the application cannot be started: {why}. Reopen the entry module and add it")
    return problems


def _design_findings(workspace: Workspace, plan, check: "AssemblyCheck", trees: dict[str, ast.Module]) -> None:
    """The Blueprint's code checks on the modules of this submission: conformance_check and safety_scan block it;
    sequence_check and fin_lint are reported as warnings (see code_checks)."""
    model = workspace.load_design()
    layers = {task.path: task.layer for task in plan.tasks}
    modules: dict[str, tuple[str, str]] = {}
    for task in plan.tasks:
        if task.path in check.accepted and _module_name(task.path) in trees:
            source_path, reason = _checked(workspace, workspace.staging_dir, task.path)
            if reason is None:
                modules[task.path] = (task.class_name, source_path.read_text(encoding="utf-8"))
    if model is None or not modules:
        return
    check.problems += [f"{finding}: the code must follow the approved design; send the module back to the Developer"
                       for finding in conformance_findings(model, modules)]
    for path, (_, source) in modules.items():
        check.problems += [f"{path}: unsafe code, {finding}" for finding in safety_findings(source)]
        check.warnings += [f"{path}: {note}" for note in fin_lint(source, layers.get(path, ""))]
    behavior = workspace.root / "design" / "behavior"
    diagrams = {p.name: p.read_text(encoding="utf-8") for p in sorted(behavior.glob("*.puml"))} \
        if behavior.is_dir() else {}
    check.warnings += [f"sequence diagram {finding}" for finding in sequence_findings(diagrams, modules)]


def check_assembly(workspace: Workspace) -> AssemblyCheck:
    """Read-only completeness, integrity and static import check of the accepted modules."""
    generator = ModuleGenerator(workspace, runner=None)
    plan = generator.plan()
    approved = generator.approved_paths(plan)
    accepted = generator.accepted_paths(plan)
    in_review = set(generator.pending_paths())
    sent_back = set(changes_requested(workspace))
    check = AssemblyCheck(planned=len(plan.tasks), approved=sorted(approved, key=plan.paths.index),
                          accepted=sorted(accepted - approved, key=plan.paths.index))

    for task in plan.tasks:
        if task.path in approved or task.path in accepted:
            continue
        if task.path in sent_back:
            check.unresolved[task.path] = "needs changes"
        elif task.path in in_review:
            check.unresolved[task.path] = "waiting for review"
        else:
            check.unresolved[task.path] = "not generated yet"

    staged_code = [p for p in workspace.staged_files() if is_code_path(p)]
    for path in staged_code:
        if path not in plan.paths:
            check.problems.append(f"{path} is staged but is not a module of the approved design; "
                                  "it would be approved without a module review")

    trees: dict[str, ast.Module] = {}
    for path in plan.paths:
        base = workspace.staging_dir if path in accepted else workspace.root if path in approved else None
        if base is None:
            continue
        source_path, reason = _checked(workspace, base, path)
        if reason:
            check.problems.append(f"{path}: {reason}")
            continue
        try:
            trees[_module_name(path)] = ast.parse(source_path.read_text(encoding="utf-8"), filename=path)
        except (SyntaxError, ValueError, UnicodeDecodeError) as exc:
            check.problems.append(f"{path} is not valid Python: {exc}")

    for path in check.accepted:
        tree = trees.get(_module_name(path))
        if tree is not None:
            problems, warnings = _import_findings(path, tree, trees)
            check.problems += problems
            check.warnings += warnings
    if not check.unresolved and trees:
        sources = {path: ast.unparse(trees[_module_name(path)]) for path in plan.paths if _module_name(path) in trees}
        check.problems += _application_findings(sources, check.accepted)
    _design_findings(workspace, plan, check, trees)

    # Classes removed from the design: their modules must not stay in the application unnoticed
    leaving = obsolete_modules(workspace, plan)
    check.retiring = [p for p in retiring_modules(workspace) if p in leaving]
    check.obsolete = [p for p in leaving if p not in check.retiring]
    for path in check.obsolete:
        check.problems.append(f"{path} is approved code, but its class is no longer in the approved design; retire "
                              "it in P4 so it does not stay in the application")
    for path in check.approved:
        source_path, reason = _checked(workspace, workspace.root, path)
        if reason is None:
            for gone in sorted(imported_modules(source_path.read_text(encoding="utf-8")) & set(leaving)):
                check.problems.append(f"{path} imports {gone}, whose class is no longer in the approved design; "
                                      f"send {path} back to the Developer")
    if not check.accepted and not check.unresolved and not check.retiring:
        check.problems.append("every planned module is already approved code; there is nothing new to submit")
    return check


def submit_code_proposal(workspace: Workspace, activity_log: ActivityLog | None = None) -> SubmissionOutcome:
    """Submit the accepted modules as the complete code proposal: code DRAFT -> IN_REVIEW. No model call."""
    try:
        with run_lock(workspace.root, "code"):
            return _submit(workspace, activity_log or ActivityLog(workspace.events_path))
    except RunLocked as exc:
        raise AssemblyError(str(exc)) from exc


def _submit(workspace: Workspace, activity_log: ActivityLog) -> SubmissionOutcome:
    manifest = workspace.load_manifest()
    blocking = manifest.blocking_inputs("code")
    if blocking:
        raise AssemblyError(f"cannot submit code: input(s) not approved: {', '.join(blocking)}")
    if manifest.state_of("code") != ArtifactState.DRAFT:
        raise AssemblyError(f"code is {manifest.state_of('code')}, not DRAFT; only a draft can be submitted")
    check = check_assembly(workspace)
    if not check.ready:
        reasons = [f"{path} {why}" for path, why in check.unresolved.items()] + check.problems
        raise AssemblyError("the code proposal is not complete: " + "; ".join(reasons))
    record = manifest.submit_for_review("code")
    workspace.save_manifest(manifest)
    activity_log.record(event="decision", agent="developer", action=CODE_PROPOSAL_SUBMITTED, artifact="code",
                        version=record.version, refs=check.accepted + check.retiring,
                        observation=f"{len(check.accepted)} accepted module(s) submitted for the final review"
                        + (f"; retiring at approval: {', '.join(check.retiring)}" if check.retiring else ""))
    return SubmissionOutcome(version=record.version, files=check.accepted, warnings=check.warnings,
                             retiring=check.retiring)
