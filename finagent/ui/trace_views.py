"""Requirement traceability (professor criterion C5: navigate from a requirement to the diagrams to the code).

requirement_links() follows the computed trace graph (finagent/orchestrator/trace_graph.py) from one requirement:
use cases, sequence and activity diagrams, design classes and methods, the code modules implementing them, the
tests marked with the requirement and their latest results, and the deployment. Nothing is stored: every link comes
from the approved files (design traces, the module naming rule, @pytest.mark.req markers).
trace_matrix() is the same for every requirement, one row each, for the coverage overview.
render_traceability() shows both in the Traceability tab.
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field

from finagent.artifacts.requirements import Requirement
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.test_fixes import fix_records
from finagent.orchestrator.test_run import TestRun, latest_run, list_runs, load_run
from finagent.orchestrator.trace_graph import TraceGraph, build_trace_graph


@dataclass
class RequirementLinks:
    requirement: Requirement
    use_cases: list[tuple[str, str]] = field(default_factory=list)      # (id, name)
    diagrams: list[tuple[str, str]] = field(default_factory=list)       # (id, file)
    classes: list[tuple[str, str]] = field(default_factory=list)        # (id, name)
    methods: list[str] = field(default_factory=list)                    # Class.method
    modules: list[str] = field(default_factory=list)                    # src/... paths
    tests: list[tuple[str, str]] = field(default_factory=list)          # (test id, latest outcome or "not run")
    test_files: list[str] = field(default_factory=list)
    status: str = "untested"                                            # latest run: passed / failed / untested
    deployed: bool = False
    history: list[str] = field(default_factory=list)                    # P5 diagnoses and fixes, oldest first


def _targets(graph: TraceGraph, source: str, kind: str, rel: str | None = None) -> list[str]:
    return sorted({e.target for e in graph.out(source)
                   if graph.nodes[e.target].kind == kind and (rel is None or e.rel == rel)})


def requirement_links(workspace: Workspace, requirement: Requirement, graph: TraceGraph | None = None,
                      run: TestRun | None = None, history: bool = True) -> RequirementLinks:
    graph = graph if graph is not None else build_trace_graph(workspace)
    run = run if run is not None else latest_run(workspace)
    req = requirement.id
    links = RequirementLinks(requirement=requirement)
    use_cases = _targets(graph, req, "use_case")
    links.use_cases = [(u, graph.nodes[u].label) for u in use_cases]
    diagrams = set(_targets(graph, req, "behavior"))
    for use_case in use_cases:
        diagrams.update(_targets(graph, use_case, "behavior"))
    links.diagrams = [(d, graph.nodes[d].label) for d in sorted(diagrams)]
    methods = _targets(graph, req, "method")
    classes = set(_targets(graph, req, "class"))
    classes.update(e.source for m in methods for e in graph.into(m) if e.rel == "member")
    links.classes = [(c, graph.nodes[c].label) for c in sorted(classes)]
    links.methods = methods
    modules = {t for c in classes for t in _targets(graph, c, "module", "implements")}
    modules.update(t for m in methods for t in _targets(graph, m, "module", "implements"))
    links.modules = sorted(modules)
    links.test_files = _targets(graph, req, "test")
    links.deployed = any(e.target == "deployment" for m in modules for e in graph.out(m))
    if run is not None:
        cases = [c for c in run.cases if req in c.requirements]
        links.tests = [(c.nodeid, c.outcome) for c in cases]
        result = next((r for r in run.requirements if r.id == req), None)
        links.status = result.status if result else ("untested" if not cases else links.status)
    links.history = requirement_history(workspace, req) if history else []   # the matrix does not show it
    return links


FIX_TARGETS = {"code": "the Developer: module", "tests": "the Tester: test file",
               "requirements": "the Requirements Analyst: requirement"}
FIX_STATUS = {"in_progress": "in progress", "awaiting_downstream": "waiting for the downstream phases",
              "awaiting_rerun": "fixed, waiting for a test run", "verified": "verified", "still_failing":
              "still failing", "withdrawn": "withdrawn"}


def requirement_history(workspace: Workspace, req: str) -> list[str]:
    """The requirement's P5 failure history, oldest run first: each Tester diagnosis of one of its tests, then each
    fix sent back for one of its tests (or for the requirement itself). A test belongs to a requirement through the
    requirement IDs its run recorded; a fix whose run is gone is not attributed by guessing."""
    runs = [r for r in (load_run(workspace, run_id) for run_id in list_runs(workspace)) if r is not None]
    requirements_of = {(r.id, c.nodeid): c.requirements for r in runs for c in r.cases}
    lines = []
    for run in runs:
        for nodeid, d in run.diagnoses.items():
            if req in requirements_of.get((run.id, nodeid), []):
                lines.append(f"{run.id} · {nodeid}: diagnosed by the Tester (route: {d.route}): {d.diagnosis}"
                             + (f" Proposed fix: {d.proposed_fix}" if d.proposed_fix else ""))
    for fix in fix_records(workspace):
        if (fix.artifact == "requirements" and fix.path == req) or req in requirements_of.get((fix.run_id,
                                                                                                fix.nodeid), []):
            lines.append(f"{fix.run_id} · {fix.nodeid}: sent to {FIX_TARGETS.get(fix.artifact, fix.artifact)} "
                         f"{fix.path} ({fix.artifact} v{fix.version}) — {FIX_STATUS.get(fix.status, fix.status)}"
                         + (f" by {fix.verified_by}" if fix.verified_by else ""))
    return lines


def trace_matrix(workspace: Workspace) -> list[dict[str, str]]:
    """One row per requirement: how far it reaches (counts) and its latest test result."""
    document = workspace.load_requirements()
    if document is None:
        return []
    graph, run = build_trace_graph(workspace, document=document), latest_run(workspace)
    rows = []
    for requirement in document.requirements:
        links = requirement_links(workspace, requirement, graph, run, history=False)
        rows.append({"Requirement": requirement.id, "Title": requirement.title, "Priority": requirement.priority,
                     "Use cases": len(links.use_cases), "Diagrams": len(links.diagrams),
                     "Classes": len(links.classes), "Modules": len(links.modules),
                     "Tests": len(links.tests) or len(links.test_files), "Last result": links.status,
                     "Deployed": "yes" if links.deployed else "no"})
    return rows


def _e(text: object) -> str:
    return html.escape(str(text))


def _items(values: list[str], empty: str) -> str:
    if not values:
        return f'<span class="fa-muted">{_e(empty)}</span>'
    return '<ul class="fa-list">' + "".join(f"<li>{v}</li>" for v in values) + "</ul>"


def links_html(links: RequirementLinks) -> str:
    r = links.requirement
    criteria = "".join(f"<li>Given {_e(c.given)}, when {_e(c.when)}, then {_e(c.then)}</li>" for c in r.acceptance)
    outcome = {"passed": "✓", "failed": "✗"}
    parts = [
        f'<div class="fa-req"><span class="fa-req-id">{_e(r.id)}</span> <b>{_e(r.title)}</b> '
        f'<span class="fa-muted">· {_e(r.priority)} · last test result: {_e(links.status)}</span>'
        f"<div>{_e(r.statement)}</div>" + (f'<ul class="fa-list">{criteria}</ul>' if criteria else "") + "</div>",
        "<b>P1/P2 use cases</b>" + _items([f"{_e(u)} {_e(n)}" for u, n in links.use_cases], "none traced"),
        "<b>P2/P3 diagrams</b>" + _items([f"{_e(d)} <span class='fa-muted'>{_e(f)}</span>" for d, f in links.diagrams],
                                         "none traced"),
        "<b>P2 design classes and methods</b>" + _items(
            [_e(n) for _, n in links.classes] + [f"<code>{_e(m)}()</code>" for m in links.methods], "none traced"),
        "<b>P4 code</b>" + _items([f"<code>{_e(m)}</code>" for m in links.modules], "no module yet"),
        "<b>P5 tests</b>" + _items([f"{outcome.get(o, '·')} <code>{_e(t.split('::')[-1])}</code> "
                                    f"<span class='fa-muted'>{_e(t.split('::')[0])} · {_e(o)}</span>"
                                    for t, o in links.tests]
                                   or [f"<code>{_e(f)}</code> <span class='fa-muted'>not run yet</span>"
                                       for f in links.test_files], "no test marked with this requirement"),
        "<b>P5 failures and fixes</b>" + _items([_e(line) for line in links.history],
                                                "no failure diagnosed or fixed"),
        "<b>P6 deployment</b>" + _items(["in the approved deployment package"] if links.deployed else [],
                                        "not deployed yet"),
    ]
    return "".join(f'<div style="margin:.4rem 0">{p}</div>' for p in parts)


def render_traceability(workspace: Workspace) -> None:
    """Coverage matrix, then one requirement followed through every phase, with its diagram and code."""
    import streamlit as st

    from finagent.ui.design_views import svg_block

    try:
        document = workspace.load_requirements()
    except ValueError as exc:
        st.warning(f"The requirements cannot be read: {exc}")
        return
    if document is None or not document.requirements:
        st.caption("No requirements yet: the traceability view starts after P1.")
        return
    st.markdown("**Requirement traceability** — from each requirement to its diagrams, code, tests and deployment "
                "(computed from the approved files)")
    import pandas as pd

    rows = trace_matrix(workspace)     # a static table: the dataframes on the page stay the activity tables
    st.table(pd.DataFrame(rows).set_index("Requirement") if rows else pd.DataFrame())
    by_id = {r.id: r for r in document.requirements}
    req_id = st.selectbox("Follow a requirement", list(by_id), key=f"trace_req_{workspace.root.name}",
                          format_func=lambda i: f"{i} · {by_id[i].title}")
    links = requirement_links(workspace, by_id[req_id])
    st.markdown(links_html(links), unsafe_allow_html=True)
    if links.diagrams:
        from finagent.orchestrator.uml_render import render_svg

        files = dict(links.diagrams)
        diagram_id = next(iter(files))
        if len(files) > 1:
            diagram_id = st.selectbox("Diagram", list(files), key=f"trace_diagram_{workspace.root.name}")
        file = workspace.root / files[diagram_id]
        if file.is_file():
            with st.expander(f"Diagram {diagram_id}", icon=":material/schema:"):
                svg, problem = render_svg(file.read_text(encoding="utf-8"))
                if svg:
                    st.markdown(svg_block(svg), unsafe_allow_html=True)
                if problem:
                    st.caption(problem)
    for module in links.modules:
        source = workspace.root / module
        if source.is_file():
            with st.expander(f"Code {module}", icon=":material/code:"):
                st.code(source.read_text(encoding="utf-8"), language="python")
