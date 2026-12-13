"""P6 populated demo: the approved app, unchanged, started with realistic sample data in a temporary sandbox.

Two local launch modes exist in P6 (both on 127.0.0.1, neither is cloud publication):
- BLANK: the existing local deployment (deployment.launch_local): the approved release with the user's own data
  folder (runtime/app/data, empty at first); demo records never go there.
- DEMO (this module): the same approved release, started from a fresh temporary copy outside the workspace that a
  generated seed script has filled with demonstration data; labelled DEMO; the copy and its data are deleted when
  the demo stops. Restarting runs the seed again: fresh data.

The seed script is written by the Developer (one model run, a few attempts at most) from the approved requirements,
the design interfaces and the app's actual source, then validated before it is ever used:
1. statically, inside the run (the Developer corrects it in the same run): it parses; it imports only existing
   names of the app's modules and datetime/decimal/sys/typing; no file, process or dynamic-code calls; constructor
   calls match the real constructors (code_contracts); every method it calls exists in the app;
2. by a dry run in the OS sandbox on a throwaway copy of the release: every page of the blank app renders; the seed
   runs (exit code 0) through the app's own services; data was written; every page renders with the demo data
   without new errors; and every page meant to show records (an empty table, a "No ... yet" message or a key
   figure at zero before) shows the demo data; forms and exports without records are reported, never refused.
A failed dry run goes back to the Developer with what failed. The validated script is stored, with the release
fingerprint and its SHA-256, in runtime/demo_seed/ (git-ignored, never part of a baseline) and reused for every
demo launch of that release; a changed release or an edited script needs a new generation.

Isolation: the seed and the demo app run under the same sandbox as P5 tests (no network except the app's own
localhost port, no reading of the home folder, writing only in the temporary folder) with a minimal environment
(no API keys). Approved code, baselines, the saved data of the regular launch and the workspace's files are never
written.

Launch Blank Application uses the same temporary sandboxed copy without a seed: an empty dataset, labelled BLANK,
deleted when it stops. Launch with Saved Data (deployment.launch_local) keeps runtime/app/data between launches.
"""
from __future__ import annotations

import ast
import builtins
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from finagent.agents.definitions import build_system_prompt
from finagent.agents.runner import AgentRunner, AgentSpec
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.workspace import Workspace, atomic_write_text
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.code_contracts import constructors, contract_problems
from finagent.orchestrator.context import public_api
from finagent.orchestrator.demo_seed import SeedError, run_seed
from finagent.orchestrator.deployment import (
    ARTIFACT,
    DEFAULT_PORT,
    LAUNCHER,
    RENDER_TIMEOUT_SECONDS,
    START_TIMEOUT_SECONDS,
    DeploymentError,
    DeploymentStatus,
    LocalDeployment,
    SmokeCheck,
    _alive,
    _ensure_ignored,
    _environment,
    _free_port,
    _health,
    _process_started,
    _stop_group,
    _wait_healthy,
    _write_project,
    deploy_check,
    find_entry,
    package_fingerprint,
    release_files,
    runtime_dir,
)
from finagent.orchestrator.run_lock import RunLocked, run_lock
from finagent.orchestrator.sandbox import sandboxed
from finagent.orchestrator.test_run import runner_missing, runner_python

SEED_DIR = "demo_seed"                    # under runtime/: the validated seed script and its record
SEED_FILE = "seed_demo.py"
SEED_RECORD = "seed.json"
REJECTED_FILE = "rejected_seed.py"         # the last refused script, for diagnosis only
DEMO_STATE = "demo.json"                  # under runtime/: the running demo
DEMO_PREFIX = "finagent-demo-"            # the temporary folder of a running demo (outside the workspace)
DEMO_PORT = DEFAULT_PORT + 20
MAX_SEED_ATTEMPTS = 3
SEED_MAX_STEPS = 4
SEED_MAX_TOKENS = 64_000
WALK_TIMEOUT_SECONDS = 300
FULL_SOURCE_CHARS = 240_000               # app source shown in full up to this size, then interfaces only
ALLOWED_SEED_MODULES = {"__future__", "datetime", "decimal", "sys", "typing"}
FORBIDDEN_CALLS = {"open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "globals", "locals",
                   "vars", "setattr", "delattr", "memoryview"}
_STANDARD_METHODS = set().union(*(set(dir(t)) for t in (str, bytes, list, dict, set, tuple, int, float, bool, date,
                                                        datetime, timedelta, Decimal, sys)))


class DemoDataError(DeploymentError):
    """Demo data could not be generated or used; the approved app, the blank launch and your saved data are unaffected."""


class DemoSeedProposal(BaseModel):
    """The Developer's demo-data script."""

    script: str = Field(description="the complete Python script")
    summary: str = Field(description="one paragraph: what the demo data shows on which screens")
    covers: list[str] = Field(default_factory=list, description="requirement IDs the data makes visible")


class DemoSeed(BaseModel):
    """The validated seed of one release (runtime/demo_seed/seed.json)."""

    id: str
    created_at: str
    deployment_version: int
    baseline: int | None = None
    fingerprint: str                      # package_fingerprint of the release it was validated against
    sha256: str                           # of the script: an edited script is never run
    summary: str = ""
    covers: list[str] = Field(default_factory=list)
    output: str = ""                      # the script's summary line in the dry run
    checks: list[SmokeCheck] = Field(default_factory=list)
    attempts: int = 1
    run_ids: list[str] = Field(default_factory=list)
    total_tokens: int = 0


# ---------- the seed contract (static, certain checks) ----------

def _top_level_names(source: str) -> set[str]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names |= {t.id for t in targets if isinstance(t, ast.Name)}
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split(".")[0] for a in node.names}
    return names


def _defined_names(sources: dict[str, str]) -> set[str]:
    """Every function, method and attribute name the app defines (what a seed may call on its objects)."""
    names: set[str] = set()
    for source in sources.values():
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
                names.add(node.attr)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names.add(node.target.id)
    return names


def seed_problems(script: str, sources: dict[str, str]) -> list[str]:
    """Why a seed script may not run against this app (empty: it may be dry-run)."""
    try:
        tree = ast.parse(script)
    except SyntaxError as exc:
        return [f"the script is not valid Python: line {exc.lineno}: {exc.msg}"]
    except ValueError as exc:
        return [f"the script is not valid Python: {exc}"]
    problems: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("src."):
            path = "src/" + node.module.removeprefix("src.").replace(".", "/") + ".py"
            if path not in sources:
                problems.append(f"line {node.lineno}: imports {node.module}, which is not a module of the app")
                continue
            missing = [a.name for a in node.names if a.name not in _top_level_names(sources[path])]
            if missing:
                problems.append(f"line {node.lineno}: {node.module} defines no {', '.join(missing)}")
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] not in ALLOWED_SEED_MODULES or node.level:
                problems.append(f"line {node.lineno}: imports {node.module or '.'}; only the app's src modules and "
                                f"{', '.join(sorted(ALLOWED_SEED_MODULES - {'__future__'}))} are allowed")
        elif isinstance(node, ast.Import):
            bad = [a.name for a in node.names if a.name.split(".")[0] not in ALLOWED_SEED_MODULES
                   and not a.name.startswith("src.")]
            if bad:
                problems.append(f"line {node.lineno}: imports {', '.join(bad)}; only the app's src modules and "
                                f"{', '.join(sorted(ALLOWED_SEED_MODULES - {'__future__'}))} are allowed")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
            problems.append(f"line {node.lineno}: calls {node.func.id}(); demo data is created through the app's "
                            "services only")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__") and node.attr.endswith("__"):
            problems.append(f"line {node.lineno}: uses {node.attr}; use the app's public API")
    known = _defined_names(sources) | _STANDARD_METHODS | set(dir(builtins)) | _top_level_names(script)
    unknown = sorted({n.func.attr for n in ast.walk(tree)
                      if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr not in known})
    if unknown:
        problems.append(f"calls {', '.join(unknown[:8])}, which no class of the app defines (use the exact method "
                        "names of the source)")
    problems += contract_problems(script, constructors(sources))
    return problems


# ---------- what the Developer sees and is told ----------

SEED_RULES = [
    "Write one complete Python script that fills an EMPTY copy of the application with realistic demonstration "
    "data. It runs with the application folder as working folder, so it imports the app as "
    "'from src.<module> import <Name>'.",
    "Build the app's objects exactly as its entry module does (its build method or constructor, as in the source "
    "shown), but never draw anything: never call run(), a render method or Streamlit.",
    "Create every record through the service methods a user's action calls (create, add, issue, record, ...), "
    "with the exact names, parameters and types of the source, so the app's own validation and calculations apply. "
    "Never write data files, never set attributes directly, never bypass a service.",
    "First ask a service whether the app already has data (for example a list method); if it has, stop with "
    "sys.exit('The app already has data; demo data is only added to an empty app.').",
    "Dates are relative to an as-of date: AS_OF = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else "
    "date.today(); every date is AS_OF - timedelta(days=N), spread over the last six months, and never in the "
    "future where the rules forbid it. Pass AS_OF wherever the API takes an as-of date.",
    "Deterministic: fixed lists of records, no randomness; identifiers come from the app.",
    "Make every screen informative: about 8 to 12 main records (for example clients, accounts, categories, "
    "budgets) and 20 to 40 transactions (for example invoices, expenses, payments, entries); every status, state, "
    "category and currency the requirements define; the edge cases they name (partial, overdue, cancelled or "
    "voided, over budget, ...); enough history for time-based views and rankings.",
    "Realistic and fictional: plausible names that are not real organisations or people, e-mail addresses on the "
    "reserved .example domain, amounts of the right size for each currency, and only values the validation rules "
    "in the source accept (lengths, ranges, decimal places, allowed codes).",
    "Imports: only names that exist in the app's modules, plus datetime, decimal, sys and typing. No file, "
    "network, process or environment access. No try/except that hides an error: a failing call must stop the "
    "script so it can be fixed.",
    "End by printing one line that summarises what was created (counts per kind and the main totals). The script "
    "must finish within a minute.",
    "You have no tools: reply with action 'final'. result.script is the complete script, result.summary says in "
    "one paragraph what the demo shows, result.covers lists the requirement IDs the data makes visible.",
]


def seed_result_schema(sources: dict[str, str]) -> type[DemoSeedProposal]:
    """DemoSeedProposal whose script must pass seed_problems: the Developer corrects it in the same run."""

    class CheckedSeed(DemoSeedProposal):
        @model_validator(mode="after")
        def matches_the_app(self) -> "CheckedSeed":
            problems = seed_problems(self.script, sources)
            if problems:
                raise ValueError("the demo script does not match the application: " + "; ".join(problems[:8])
                                 + ". Reply again with the complete corrected script")
            return self

    CheckedSeed.__name__ = "DemoSeedProposal"
    return CheckedSeed


def seed_spec(sources: dict[str, str]) -> AgentSpec:
    schema = seed_result_schema(sources)
    prompt = build_system_prompt(
        "Developer", "write the demo-data script that fills the approved application with realistic sample data "
        "for a populated local demo (P6 Deployment).", (), SEED_RULES, schema)
    return AgentSpec(name="developer", system_prompt=prompt, tools=(), result_schema=schema,
                     max_steps=SEED_MAX_STEPS, max_tokens=SEED_MAX_TOKENS, reasoning_effort="high")


def seed_context(workspace: Workspace, sources: dict[str, str]) -> str:
    """Requirements, design interfaces and the app's actual source (the entry module and the domain, repository and
    service modules in full; the other pages' interfaces)."""
    from finagent.orchestrator.module_generation import _interface

    document = workspace.load_requirements()
    model = workspace.load_design()
    entry = find_entry(sources)[0]
    layers = {c.module_path: c.layer for c in model.classes}
    product = document.project if document is not None and document.project else workspace.project
    sections = [("Application", f"{product}; entry module {entry or 'unknown'}; the app keeps its data through its "
                                "own repositories, relative to the working folder")]
    if document is not None:
        items = [{"id": r.id, "title": r.title, "statement": r.statement,
                  "acceptance": [c.model_dump() for c in r.acceptance],
                  "examples": [e.model_dump(exclude_none=True) for e in r.examples]} for r in document.requirements]
        sections.append(("Approved requirements", json.dumps(items, indent=1, ensure_ascii=False)))
    sections.append(("Design classes", "\n\n".join(_interface(c) for c in model.classes)))
    budget = FULL_SOURCE_CHARS
    ordered = sorted(sources, key=lambda p: (p != entry, layers.get(p) == "ui", p))
    for path in ordered:
        source = sources[path]
        if (path == entry or layers.get(path) != "ui") and len(source) <= budget:
            budget -= len(source)
            sections.append((f"Source of {path}", source))
        else:
            sections.append((f"Interface of {path}", public_api(source)))
    return "\n\n".join(f"## {title}\n{body}" for title, body in sections)


# ---------- dry run: the seed against a throwaway copy of the release ----------

PAGE_WALK = """import json, sys
from streamlit.testing.v1 import AppTest
entry, timeout = sys.argv[1], float(sys.argv[2])


def navigation(at):
    for group in (at.sidebar.radio, at.sidebar.selectbox):
        if len(group):
            return group[0]
    return None


def page(at, name):
    tables = [len(frame.value) for frame in at.dataframe] + [len(table.value) for table in at.table]
    # apps also list records as text and buttons in columns, or only change a key figure's value
    elements = sum(len(group) for group in (at.markdown, at.text, at.button, at.code, at.json, at.caption))
    return {"page": name, "exceptions": [str(e.value)[:300] for e in at.exception],
            "errors": [str(e.value)[:300] for e in at.error], "rows": sum(tables), "metrics": len(at.metric),
            "elements": elements, "figures": [str(m.value) for m in at.metric],
            "uploaders": len(at.get("file_uploader")),
            "empty_tables": sum(1 for n in tables if n == 0),
            "messages": [str(m.value)[:200] for m in list(at.info) + list(at.warning)]}


first = AppTest.from_file(entry, default_timeout=timeout).run()
nav = navigation(first)
if nav is None or first.exception:
    pages = [page(first, "main")]
else:
    pages = []
    for option in list(nav.options):
        at = AppTest.from_file(entry, default_timeout=timeout).run()
        navigation(at).set_value(option).run()
        pages.append(page(at, str(option)))
print(json.dumps(pages))
"""


class SeedValidation(BaseModel):
    ok: bool
    checks: list[SmokeCheck] = Field(default_factory=list)
    output: str = ""
    summary_line: str = ""


def _walk(run: Path, project: Path, python: Path, env: dict[str, str]) -> list[dict]:
    script = run / "page_walk.py"
    script.write_text(PAGE_WALK, encoding="utf-8")
    command, _ = sandboxed([str(python), str(script), str(project / LAUNCHER), str(RENDER_TIMEOUT_SECONDS)], run,
                           python)
    try:
        done = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True,
                              timeout=WALK_TIMEOUT_SECONDS, check=False)
    except subprocess.TimeoutExpired as exc:
        raise SeedError(f"the pages did not render within {WALK_TIMEOUT_SECONDS} s") from exc
    lines = [line for line in done.stdout.splitlines() if line.startswith("[")]
    if not lines:
        raise SeedError("the page check produced no result: " + (done.stderr or done.stdout)[-400:])
    return json.loads(lines[-1])


def _data_files(project: Path) -> dict[str, str]:
    """The app's own files outside src/ and deploy/ (its data), with their SHA-256."""
    return {p.relative_to(project).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in project.rglob("*") if p.is_file() and p.relative_to(project).parts[0] not in ("src", "deploy")
            and "__pycache__" not in p.parts}


def _seed_env(home: Path, project: Path) -> dict[str, str]:
    return {**_environment(home, 0, None), "PYTHONPATH": str(project)}


def validate_seed(workspace: Workspace, script: str, *, python: Path | None = None,
                  as_of: date | None = None) -> SeedValidation:
    """Dry-run `script` against a temporary copy of the approved release, in the sandbox. Never writes the
    workspace."""
    python = python or runner_python()
    sources, files, _, _, _ = release_files(workspace, None)
    checks: list[SmokeCheck] = []
    output = ""
    with tempfile.TemporaryDirectory(prefix="finagent-seedcheck-") as temp:
        run = Path(temp).resolve()
        project, home = run / "project", run / "home"
        home.mkdir()
        _write_project(sources, files, project)
        env = _seed_env(home, project)
        seed = run / "kept" / SEED_FILE
        seed.parent.mkdir()
        seed.write_text(script, encoding="utf-8")
        try:
            blank = _walk(run, project, python, env)
        except SeedError as exc:
            checks.append(SmokeCheck(name="the blank app renders", ok=False, detail=str(exc)))
            return SeedValidation(ok=False, checks=checks)
        broken = [f"{p['page']}: {'; '.join(p['exceptions'])}" for p in blank if p["exceptions"]]
        checks.append(SmokeCheck(name="the blank app renders", ok=not broken,
                                 detail="; ".join(broken)[:400] or f"{len(blank)} page(s)"))
        before = _data_files(project)
        try:
            output = run_seed(seed, project, run, python, env, [as_of.isoformat()] if as_of else None)
            summary = output.strip().splitlines()[-1] if output.strip() else ""
            checks.append(SmokeCheck(name="the demo script runs through the app's services", ok=True,
                                     detail=summary[:300] or "no summary printed"))
        except SeedError as exc:
            checks.append(SmokeCheck(name="the demo script runs through the app's services", ok=False,
                                     detail=str(exc)[-1200:]))
            return SeedValidation(ok=False, checks=checks, output=str(exc))
        created = sorted(p for p, digest in _data_files(project).items() if before.get(p) != digest)
        checks.append(SmokeCheck(name="demo data was stored", ok=bool(created),
                                 detail=", ".join(created[:5]) or "the script stored nothing"))
        try:
            seeded = _walk(run, project, python, env)
        except SeedError as exc:
            checks.append(SmokeCheck(name="every page renders with the demo data", ok=False, detail=str(exc)))
            return SeedValidation(ok=False, checks=checks, output=output)
        broken = page_failures(blank, seeded)
        checks.append(SmokeCheck(name="every page renders with the demo data", ok=not broken,
                                 detail="; ".join(broken)[:600] or f"{len(seeded)} page(s) without errors"))
        checks.append(_shows_data(blank, seeded))
    summary = next((c.detail for c in checks if c.name.startswith("the demo script runs")), "")
    return SeedValidation(ok=all(c.ok for c in checks), checks=checks, output=output[-2000:], summary_line=summary)


# An st.error the demo data brings is a failure only when it reads like one. Apps also use st.error for alerts about
# the data itself ("2 invoice(s) are more than 30 days overdue and need action"): counted as failures, a realistic
# demo with overdue invoices was refused three times and the Populated Demo could not launch (December 2026 browser
# run, Freelance Invoice Tracker).
FAILURE_TEXT = re.compile(r"\b(errors?|exceptions?|traceback|failed|failure|could not|couldn't|cannot|can't|unable|"
                          r"invalid|not valid|corrupt\w*|missing|went wrong)\b", re.IGNORECASE)


def page_failures(blank: list[dict], seeded: list[dict]) -> list[str]:
    """Pages broken by the demo data: an exception, or an st.error that reads like a failure and the blank app did
    not already show."""
    shown = {(page["page"], error) for page in blank for error in page["errors"]}
    broken = []
    for page in seeded:
        new = [e for e in page["errors"] if (page["page"], e) not in shown and FAILURE_TEXT.search(e)]
        if page["exceptions"] or new:
            broken.append(f"{page['page']}: {'; '.join(page['exceptions'] or new)}")
    return broken


EMPTY_STATE = re.compile(r"\b(no|none|nothing|empty|yet|zero)\b", re.IGNORECASE)


def _empty_messages(page: dict) -> int:
    return sum(1 for message in page.get("messages", []) if EMPTY_STATE.search(message))


def _record_page(blank: dict, seeded: dict) -> bool:
    """A page meant to show records: blank, it shows an empty state (an empty table, a "No ... yet" message, a key
    figure at zero); or it shows table rows once data exists. Forms, settings and exports without one are not."""
    zero_figure = any(not re.search(r"[1-9]", figure) for figure in blank.get("figures", []))
    return bool(blank.get("empty_tables") or _empty_messages(blank) or zero_figure or seeded["rows"])


def _populated(blank: dict, seeded: dict) -> bool:
    return (seeded["rows"] > blank["rows"] or seeded.get("elements", 0) > blank.get("elements", 0)
            or seeded.get("figures", []) != blank.get("figures", []) or _empty_messages(seeded) < _empty_messages(blank))


def _shows_data(blank: list[dict], seeded: list[dict]) -> SmokeCheck:
    """Every page meant to show records shows the demo data (more rows, records listed as text and buttons, changed
    key figures, empty-state messages gone). Pages without records (forms, exports) are reported, never refused."""
    before = {p["page"]: p for p in blank}
    populated, empty, other, uploads = [], [], [], []
    for page in seeded:
        old = before.get(page["page"], {"rows": 0, "elements": 0, "figures": [], "messages": []})
        if _populated(old, page):
            populated.append(page["page"])
        elif page.get("uploaders") or old.get("uploaders"):
            uploads.append(page["page"])     # filled from the user's file; the seed may not write files
        elif _record_page(old, page):
            empty.append(page["page"])
        else:
            other.append(page["page"])
    rows_before, rows_after = sum(p["rows"] for p in blank), sum(p["rows"] for p in seeded)
    detail = (f"{len(populated)} of {len(seeded)} page(s) populated" + (f" ({', '.join(populated)})" if populated
                                                                        else "")
              + f"; {rows_after} table rows (blank app: {rows_before})"
              + (f"; NOT populated, still showing their empty state: {', '.join(empty)}" if empty else "")
              + (f"; no records expected (forms or exports): {', '.join(other)}" if other else "")
              + (f"; upload pages (filled from the user's file): {', '.join(uploads)}" if uploads else ""))
    return SmokeCheck(name="the pages show the demo data", ok=bool(populated) and not empty, detail=detail)


# ---------- generating and storing the seed ----------

def seed_dir(workspace: Workspace) -> Path:
    return runtime_dir(workspace) / SEED_DIR


def load_seed(workspace: Workspace) -> DemoSeed | None:
    path = seed_dir(workspace) / SEED_RECORD
    if not path.is_file():
        return None
    try:
        return DemoSeed.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError:
        return None


def seed_script(workspace: Workspace) -> str | None:
    path = seed_dir(workspace) / SEED_FILE
    return path.read_text(encoding="utf-8") if path.is_file() else None


def _approved_release(workspace: Workspace) -> tuple[dict[str, str], dict[str, str], int, int | None, str]:
    manifest = workspace.load_manifest()
    if manifest.state_of(ARTIFACT) != ArtifactState.APPROVED:
        raise DemoDataError("only an approved deployment can be launched; approve the package first")
    sources, files, _, version, baseline = release_files(workspace, None)
    check = deploy_check(workspace, files)
    if not check.ok:
        raise DemoDataError("the approved package no longer matches the code: " + "; ".join(check.problems))
    if check.kind != "streamlit":
        raise DemoDataError("the populated demo needs a Streamlit app; this app is a script")
    return sources, files, version, baseline, package_fingerprint(workspace, files)


def seed_problem(workspace: Workspace) -> str | None:
    """Why the stored seed cannot be used for the approved release (None: it can)."""
    seed, script = load_seed(workspace), seed_script(workspace)
    if seed is None or script is None:
        return "no demo data has been generated yet"
    if hashlib.sha256(script.encode()).hexdigest() != seed.sha256:
        return "the stored demo script was changed after it was validated"
    try:
        _, files, _, _, _ = release_files(workspace, None)
    except DeploymentError as exc:
        return str(exc)
    if package_fingerprint(workspace, files) != seed.fingerprint:
        return "the approved release changed since the demo data was generated"
    return None


def generate_seed(workspace: Workspace, runner: AgentRunner, activity_log: ActivityLog | None = None, *,
                  python: Path | None = None) -> DemoSeed:
    """The Developer writes the demo script; it is validated statically (in the run) and by a dry run; a failed
    dry run goes back to the Developer (MAX_SEED_ATTEMPTS in all). Stores and returns the validated seed."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    sources, _, version, baseline, fingerprint = _approved_release(workspace)
    python = python or runner_python()
    if not python.is_file():
        raise DemoDataError(runner_missing(python))
    context = seed_context(workspace, sources)
    request = ("Write the demo-data script for this application. Reply with action 'final'; result.script is the "
               "complete script.")
    previous, problem, run_ids, tokens = None, "", [], 0
    for attempt in range(1, MAX_SEED_ATTEMPTS + 1):
        extra = "" if previous is None else (f"\n\n## Your previous script (attempt {attempt - 1})\n{previous}\n\n"
                                             f"## Why it was refused in the dry run\n{problem}\n"
                                             "Fix exactly these problems and reply with the complete script.")
        run = runner.run(seed_spec(sources), request, context=context + extra)
        run_ids.append(run.run_id)
        tokens += run.usage.total_tokens or 0
        if run.status != "final":
            problem = run.error or ("the Developer asked: " + "; ".join(run.questions or [])) or run.status
            if run.status == "failed" and not run.steps and not run.usage.total_tokens:
                break                   # no answer from the model at all (unreachable, replay miss): retrying is
            continue                    # pointless and, live, would spend the budget on two more full runs
        try:
            proposal = DemoSeedProposal.model_validate(run.result)
        except ValidationError as exc:
            problem = f"invalid result: {exc.errors()[0]['msg']}"
            continue
        static = seed_problems(proposal.script, sources)
        if static:
            previous, problem = proposal.script, "; ".join(static)
            continue
        validation = validate_seed(workspace, proposal.script, python=python)
        if not validation.ok:
            previous = proposal.script
            problem = "; ".join(f"{c.name}: {c.detail}" for c in validation.checks if not c.ok)
            continue
        seed = DemoSeed(id="seed-" + run.run_id[:8], created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        deployment_version=version, baseline=baseline, fingerprint=fingerprint,
                        sha256=hashlib.sha256(proposal.script.encode()).hexdigest(), summary=proposal.summary,
                        covers=proposal.covers, output=validation.summary_line, checks=validation.checks,
                        attempts=attempt, run_ids=run_ids, total_tokens=tokens)
        _ensure_ignored(workspace)
        folder = seed_dir(workspace)
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write_text(folder / SEED_FILE, proposal.script)
        atomic_write_text(folder / SEED_RECORD, seed.model_dump_json(indent=2) + "\n")
        activity_log.record(event="decision", agent="developer", action="demo_data_generated", artifact=ARTIFACT,
                            version=version, baseline=baseline, ok=True, refs=[seed.id, *run_ids],
                            total_tokens=tokens,
                            observation=f"demo script validated in a dry run (attempt {attempt} of "
                                        f"{MAX_SEED_ATTEMPTS}): {validation.summary_line}")
        return seed
    reason = _reason(problem)
    if previous is not None:            # kept for diagnosis only: never run, and a launch only uses SEED_FILE
        folder = seed_dir(workspace)
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write_text(folder / REJECTED_FILE, f"# Rejected: {reason}\n\n{previous}")
    activity_log.record(event="decision", agent="developer", action="demo_data_failed", artifact=ARTIFACT,
                        version=version, baseline=baseline, ok=False, refs=run_ids, total_tokens=tokens,
                        error=reason[:300])
    tried = len(run_ids)
    raise DemoDataError(f"Demo data could not be generated after {tried} attempt{'s' if tried != 1 else ''}. "
                        "Last problem: "
                        f"{reason}. The approved app, the blank launch and your saved data are unaffected; you "
                        "can generate again or launch the app blank or with your saved data.")


def _reason(problem: str, limit: int = 400) -> str:
    """A failure in one line for the user: a traceback becomes its first line plus the exception it ended with
    (the Developer still receives the whole traceback)."""
    lines = [line.strip() for line in problem.strip().splitlines() if line.strip()]
    if not lines:
        return "unknown problem"
    if len(lines) > 1 and any(line.startswith("Traceback") for line in lines):
        head = lines[0].removesuffix(":")
        return f"{head}: {lines[-1]}"[:limit]
    return " ".join(lines)[:limit]


# ---------- running the demo and the blank copy ----------
#
# Both run the approved release unchanged in a fresh temporary sandboxed copy outside the workspace, labelled inside
# the app, and delete the copy (and everything entered) when they stop. The demo first runs the validated seed; the
# blank copy starts with no data at all. The saved-data launch (deployment.launch_local) is separate and untouched.

def _pill(color: str, text: str) -> str:
    return (f'<div style="position:fixed;top:0.6rem;left:50%;transform:translateX(-50%);z-index:1000001;'
            f'background:{color};color:#ffffff;padding:0.2rem 0.95rem;border-radius:999px;font-weight:700;'
            f'font-size:0.8rem;letter-spacing:0.04em;box-shadow:0 1px 4px rgba(0,0,0,0.25)">{text}</div>')


DEMO_BANNER = _pill("#b45309", "DEMO &middot; sample data &middot; deleted when the demo stops")
BLANK_BANNER = _pill("#475569", "BLANK &middot; empty copy &middot; nothing is kept when it stops")

DEMO_LAUNCHER = '''"""FinAgent Studio {label} launch: shows the {label} label, then runs the approved app unchanged."""
import runpy
from pathlib import Path

import streamlit as st

st.markdown({banner!r}, unsafe_allow_html=True)
runpy.run_path(str(Path({project!r}) / {launcher!r}), run_name="__main__")
'''
BLANK_STATE = "blank.json"                # under runtime/: the running blank copy
BLANK_PREFIX = "finagent-blank-"
BLANK_PORT = DEFAULT_PORT + 40


class _Kind(BaseModel):
    name: Literal["demo", "blank"]
    label: str
    state: str
    prefix: str
    port: int
    banner: str
    what: str                             # how the data is described to the user


KINDS = {
    "demo": _Kind(name="demo", label="DEMO", state=DEMO_STATE, prefix=DEMO_PREFIX, port=DEMO_PORT,
                  banner=DEMO_BANNER, what="sample data"),
    "blank": _Kind(name="blank", label="BLANK", state=BLANK_STATE, prefix=BLANK_PREFIX, port=BLANK_PORT,
                   banner=BLANK_BANNER, what="data entered"),
}


def _state_path(workspace: Workspace, kind: str = "demo") -> Path:
    return runtime_dir(workspace) / KINDS[kind].state


def _load_state(workspace: Workspace, kind: str = "demo") -> LocalDeployment | None:
    path = _state_path(workspace, kind)
    if not path.is_file():
        return None
    try:
        return LocalDeployment.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError:
        return None


def _ours(state: LocalDeployment) -> bool:
    if not _alive(state.pid):
        return False
    return state.process_started is None or _process_started(state.pid) == state.process_started


def _remove_folder(folder: str) -> None:
    """Delete a temporary launch folder: only one this module created (name and location are checked)."""
    path = Path(folder)
    if path.name.startswith((DEMO_PREFIX, BLANK_PREFIX)) \
            and path.resolve().parent == Path(tempfile.gettempdir()).resolve() and path.is_dir():
        shutil.rmtree(path, ignore_errors=True)


def _status(workspace: Workspace, kind: str) -> DeploymentStatus:
    state = _load_state(workspace, kind)
    if state is None:
        return DeploymentStatus(running=False)
    if not _ours(state):
        return DeploymentStatus(running=False, deployment=state, stale=True,
                                note=f"the {kind} copy at {state.url} is no longer running (it stopped, crashed or "
                                     "the computer restarted); launch it again")
    answer = _health(state.port)
    return DeploymentStatus(running=True, healthy=answer == "ok", health=answer, deployment=state)


def demo_status(workspace: Workspace) -> DeploymentStatus:
    return _status(workspace, "demo")


def blank_status(workspace: Workspace) -> DeploymentStatus:
    return _status(workspace, "blank")


def _clear_stale(workspace: Workspace, activity_log: ActivityLog, state: LocalDeployment, kind: str = "demo") -> None:
    _remove_folder(state.folder)
    _state_path(workspace, kind).unlink(missing_ok=True)
    activity_log.record(event="decision", agent="orchestrator", action=f"deployment_{kind}_stale_cleared",
                        artifact=ARTIFACT, version=state.deployment_version, baseline=state.baseline,
                        observation=f"{KINDS[kind].label}: {state.url} was no longer running; its temporary copy "
                                    f"and {KINDS[kind].what} were deleted")


def launch_demo(workspace: Workspace, activity_log: ActivityLog | None = None, *,
                generate: Callable[[], DemoSeed] | None = None, regenerate: bool = False,
                python: Path | None = None, port: int | None = None,
                start_timeout: float = START_TIMEOUT_SECONDS) -> DeploymentStatus:
    """Start the approved release as a populated DEMO: generate the seed if there is no valid one (or `regenerate`),
    run it in a fresh temporary sandboxed copy, then start the app there with the DEMO label."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    python = python or runner_python()
    try:
        with run_lock(workspace.root, "deployment_demo"):
            return _launch(workspace, "demo", activity_log, python, port, start_timeout,
                           generate=generate, regenerate=regenerate)
    except RunLocked as exc:
        raise DemoDataError(str(exc)) from exc


def launch_blank(workspace: Workspace, activity_log: ActivityLog | None = None, *, python: Path | None = None,
                 port: int | None = None, start_timeout: float = START_TIMEOUT_SECONDS) -> DeploymentStatus:
    """Start the approved release with an empty dataset in a fresh temporary sandboxed copy, labelled BLANK. The
    saved-data launch and its data are not touched; this copy is deleted when it stops."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    python = python or runner_python()
    try:
        with run_lock(workspace.root, "deployment_blank"):
            return _launch(workspace, "blank", activity_log, python, port, start_timeout)
    except RunLocked as exc:
        raise DemoDataError(str(exc)) from exc


def _launch(workspace: Workspace, kind: str, activity_log: ActivityLog, python: Path, port: int | None,
            start_timeout: float, *, generate: Callable[[], DemoSeed] | None = None,
            regenerate: bool = False) -> DeploymentStatus:
    spec = KINDS[kind]
    current = _status(workspace, kind)
    if current.running:
        raise DemoDataError(f"the {kind} copy is already running at {current.deployment.url}: restart or stop it "
                            "first")
    if current.stale and current.deployment is not None:
        _clear_stale(workspace, activity_log, current.deployment, kind)
    sources, files, version, baseline, _ = _approved_release(workspace)
    if not python.is_file():
        raise DemoDataError(runner_missing(python))
    seed = None
    if kind == "demo":
        problem = seed_problem(workspace)
        if regenerate or problem is not None:
            if generate is None:
                raise DemoDataError(f"cannot start the demo: {problem or 'new demo data was requested'}")
            generate()
            problem = seed_problem(workspace)
            if problem is not None:
                raise DemoDataError(f"cannot start the demo: {problem}")
        seed, script = load_seed(workspace), seed_script(workspace)
        static = seed_problems(script, sources)
        if static:
            raise DemoDataError("the stored demo script no longer matches the app: " + "; ".join(static[:4]))
    refs = [seed.id] if seed is not None else []
    folder = Path(tempfile.mkdtemp(prefix=spec.prefix)).resolve()
    try:
        project, home = folder / "project", folder / "home"
        home.mkdir()
        _write_project(sources, files, project)
        summary = "no records: an empty dataset"
        if seed is not None:
            try:
                output = run_seed(seed_dir(workspace) / SEED_FILE, project, folder, python, _seed_env(home, project))
            except SeedError as exc:
                raise DemoDataError(f"the demo data could not be created: {str(exc)[-500:]}. Generate new demo data, "
                                    "or launch the app blank or with your saved data") from exc
            summary = output.strip().splitlines()[-1] if output.strip() else seed.output
        wrapper = folder / f"{kind}_launcher.py"
        wrapper.write_text(DEMO_LAUNCHER.format(label=spec.label, banner=spec.banner, project=str(project),
                                                launcher=LAUNCHER), encoding="utf-8")
        port = _free_port(port or spec.port)
        command, isolation = sandboxed(
            [str(python), "-m", "streamlit", "run", str(wrapper), "--server.address", "127.0.0.1", "--server.port",
             str(port), "--server.headless", "true", "--browser.gatherUsageStats", "false"],
            folder, python, allow_localhost=True)
        env = {**_environment(home, port, python), "PYTHONPATH": str(project)}
        log_path = folder / "app.log"
        with log_path.open("w") as log_file:
            process = subprocess.Popen(command, cwd=project, env=env, stdout=log_file, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, start_new_session=True)
        answer = _wait_healthy(process, port, start_timeout)
        if answer is None:
            _stop_group(process)
            tail = log_path.read_text(encoding="utf-8", errors="replace").strip()[-400:]
            raise DemoDataError(f"the {kind} copy did not become healthy within {start_timeout:.0f} s and was "
                                f"stopped. Last output: {tail or '(none)'}")
    except DemoDataError as exc:
        _remove_folder(str(folder))
        activity_log.record(event="decision", agent="orchestrator", action=f"deployment_{kind}_launch_failed",
                            artifact=ARTIFACT, version=version, baseline=baseline, ok=False, refs=refs,
                            error=str(exc)[:300])
        raise
    state = LocalDeployment(pid=process.pid, port=port, url=f"http://127.0.0.1:{port}",
                            started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            deployment_version=version, baseline=baseline, folder=str(folder), isolation=isolation,
                            process_started=_process_started(process.pid), mode=kind,
                            seed=seed.id if seed is not None else None, note=summary[:300])
    _ensure_ignored(workspace)
    atomic_write_text(_state_path(workspace, kind), state.model_dump_json(indent=2) + "\n")
    data = f"with sample data from {seed.id}: {summary}" if seed is not None else "with an empty dataset"
    activity_log.record(event="decision", agent="orchestrator", action=f"deployment_{kind}_launched",
                        artifact=ARTIFACT, version=version, baseline=baseline, ok=True, refs=refs,
                        observation=f"{spec.label}: {state.url} (isolation: {isolation}) {data}"[:300])
    return DeploymentStatus(running=True, healthy=answer == "ok", health=answer, deployment=state)


def _stop(workspace: Workspace, kind: str, activity_log: ActivityLog | None) -> bool:
    activity_log = activity_log or ActivityLog(workspace.events_path)
    state = _load_state(workspace, kind)
    if state is None:
        return False
    if not _ours(state):
        _clear_stale(workspace, activity_log, state, kind)
        return False
    _stop_group(state.pid)
    _remove_folder(state.folder)
    _state_path(workspace, kind).unlink(missing_ok=True)
    activity_log.record(event="decision", agent="orchestrator", action=f"deployment_{kind}_stopped",
                        artifact=ARTIFACT, version=state.deployment_version, baseline=state.baseline, ok=True,
                        refs=[state.seed] if state.seed else [],
                        observation=f"{KINDS[kind].label}: stopped {state.url}; its temporary copy and "
                                    f"{KINDS[kind].what} were deleted")
    return True


def stop_demo(workspace: Workspace, activity_log: ActivityLog | None = None) -> bool:
    """Stop the demo and delete its temporary copy and data. False when no demo was running."""
    return _stop(workspace, "demo", activity_log)


def stop_blank(workspace: Workspace, activity_log: ActivityLog | None = None) -> bool:
    """Stop the blank copy and delete it with anything entered. False when it was not running."""
    return _stop(workspace, "blank", activity_log)


def restart_demo(workspace: Workspace, activity_log: ActivityLog | None = None, **kwargs) -> DeploymentStatus:
    """Stop the demo (deleting its data) and start it again with freshly created sample data."""
    activity_log = activity_log or ActivityLog(workspace.events_path)
    stop_demo(workspace, activity_log)
    return launch_demo(workspace, activity_log, **kwargs)


def demo_log(workspace: Workspace, chars: int = 3000, kind: str = "demo") -> str:
    state = _load_state(workspace, kind)
    if state is None:
        return ""
    path = Path(state.folder) / "app.log"
    return path.read_text(encoding="utf-8", errors="replace")[-chars:] if path.is_file() else ""
