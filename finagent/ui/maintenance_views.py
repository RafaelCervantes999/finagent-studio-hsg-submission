"""P7 Maintenance in the interface: actions (each returns one ActionResult) and HTML renderers.

Only analyse_action() and continue_action() can make AI requests (the Change Coordinator, or the agent of the next
phase); every other action is deterministic. Approvals of P1-P6 stay in their own phases' review cards. Every value
shown is HTML-escaped.
"""
from __future__ import annotations

import html

from finagent.artifacts.workspace import Workspace
from finagent.orchestrator import maintenance as m
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.changes import ChangeRecord
from finagent.orchestrator.trace_graph import KIND_LABELS, DriftReport, ImpactReport, ReleaseComparison
from finagent.ui.session import ActionResult, _chat, _safe, build_orchestrator
from pydantic import BaseModel

from finagent.ui.theme import pill, steps_html

STATUS_PILLS = {"draft": "DRAFT", "analyzing": "DRAFT", "needs_input": "STALE", "impact_review": "IN_REVIEW",
                "approved": "APPROVED", "implementing": "DRAFT", "testing": "DRAFT",
                "ready_for_deployment": "IN_REVIEW", "deployed": "APPROVED", "closed": "APPROVED",
                "rejected": "FAILED", "cancelled": "MISSING", "failed": "FAILED", "superseded": "MISSING",
                "planned": "IN_REVIEW", "done": "APPROVED"}
STEP_CHIPS = {"done": ("added", "DONE"), "unchanged": ("unchanged", "UNCHANGED"), "run": ("modified", "NEXT"),
              "choose": ("modified", "CHOOSE"), "in_progress": ("modified", "IN PROGRESS"),
              "waiting": ("unchanged", "WAITING"), "failed": ("removed", "FAILED"), "verify": ("modified", "VERIFY")}
LEVEL_CHIPS = {"definite": ("removed", "DEFINITE"), "potential": ("modified", "POTENTIAL"),
               "unknown": ("brand", "NEW / UNKNOWN"), "unaffected": ("unchanged", "UNAFFECTED")}
SEVERITY_CHIPS = {"error": ("removed", "ERROR"), "warning": ("modified", "WARNING"), "info": ("unchanged", "NOTE")}
E = html.escape


def status_pill(status: str) -> str:
    return pill(STATUS_PILLS.get(status, "NEUTRAL"), m.STATUS_LABELS.get(status, status).upper())


def chip(kind: str, label: str) -> str:
    return f'<span class="fa-chip fa-chip-{kind}">{E(label)}</span>'


def _ok(text: str, level: str = "success") -> ActionResult:
    return ActionResult(level=level, text=text)


def _say(workspace: Workspace, agent: str, text: str) -> None:
    _chat(build_orchestrator(workspace), agent, None, text)


# ---------- actions ----------

def create_request_action(workspace: Workspace, text: str, category: str | None, priority: str,
                          analyse: bool = False, mode: str | None = None) -> ActionResult:
    def action() -> ActionResult:
        if mode == "automatic" and analyse:
            from finagent.orchestrator import auto_maintenance as auto
            if auto.is_running(workspace):
                raise m.MaintenanceError("AI Automatic is already running in this workspace; wait for it to finish")
        record = m.create_request(workspace, text, category=category or None, priority=priority,
                                  activity_log=ActivityLog(workspace.events_path), mode=mode)
        if not analyse:
            return _ok(f"Request {record.id} created as a draft ({m.CATEGORY_LABELS[record.category]}, "
                       f"{m.MODE_LABELS.get(mode or 'manual')}). Run it when it is complete.")
        if mode == "automatic":
            from finagent.orchestrator import auto_maintenance as auto
            auto.start(workspace, record.id, build_orchestrator)
            return _ok(f"AI Automatic started for request {record.id}: follow its progress in the AI Maintenance "
                       "card. You can leave this page; the run continues.", "info")
        return analyse_action(workspace, record.id)
    return _safe(action, "Could not create the request")


def analyse_action(workspace: Workspace, request_id: str) -> ActionResult:
    """One Change Coordinator run (an AI request); the request goes to impact review."""
    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        record = m.analyze(workspace, orchestrator, request_id)
        if record.status == "impact_review":
            report = m.impact_of(record)
            counts = report.counts() if report else {}
            text = (f"The Change Coordinator proposed: {record.plan.summary} ({len(record.plan.tasks)} phase task(s); "
                    f"impact: {counts.get('definite', 0)} definite, {counts.get('potential', 0)} potential, "
                    f"{counts.get('unknown', 0)} new). Review the proposal below.")
            _chat(orchestrator, "change_coordinator", None, text)
            return _ok(text)
        if record.status == "needs_input":
            return _ok(f"The Change Coordinator needs more detail: {record.note}. Add a clarification, then analyse "
                       "again.", "warning")
        return _ok(f"The analysis did not finish: {record.history[-1].note}", "error")
    return _safe(action, "Could not analyse the request")


def clarify_action(workspace: Workspace, request_id: str, text: str) -> ActionResult:
    return _safe(lambda: (m.clarify(workspace, request_id, text),
                          _ok("Clarification added; the original request is kept. Analyse again."))[1],
                 "Could not add the clarification")


def approve_proposal_action(workspace: Workspace, request_id: str, note: str = "") -> ActionResult:
    def action() -> ActionResult:
        m.approve_proposal(workspace, request_id, note, ActivityLog(workspace.events_path))
        return _ok(f"Proposal of {request_id} approved. No phase was approved: start the implementation, and review "
                   "each phase in its own page.")
    return _safe(action, "Could not approve the proposal")


def reject_proposal_action(workspace: Workspace, request_id: str, feedback: str) -> ActionResult:
    return _safe(lambda: (m.reject_proposal(workspace, request_id, feedback, ActivityLog(workspace.events_path)),
                          _ok(f"Request {request_id} rejected; your feedback is kept with it.", "info"))[1],
                 "Could not reject the proposal")


def revision_action(workspace: Workspace, request_id: str, feedback: str) -> ActionResult:
    """Feedback, then a revised analysis (an AI request)."""
    def action() -> ActionResult:
        m.request_revision(workspace, request_id, feedback)
        return analyse_action(workspace, request_id)
    return _safe(action, "Could not request a revised analysis")


def cancel_action(workspace: Workspace, request_id: str, reason: str) -> ActionResult:
    def action() -> ActionResult:
        record = m.cancel(workspace, request_id, reason, ActivityLog(workspace.events_path))
        waiting = [a for a in m.ARTIFACTS if m.left_open(workspace, a)]
        extra = (" Approved versions are kept; restore the start version below if you want it back."
                 if set(m.restorable(workspace, record)) - set(waiting) else "")
        if waiting:
            extra += (f" Its proposal still waits in {', '.join(f'{m.PHASE_CODES[a]} {a}' for a in waiting)}: "
                      "Restore start version discards it.")
        return _ok(f"Request {request_id} cancelled.{extra}", "info")
    return _safe(action, "Could not cancel the request")


def reopen_action(workspace: Workspace, request_id: str) -> ActionResult:
    return _safe(lambda: (m.reopen(workspace, request_id), _ok(f"Request {request_id} reopened as a draft."))[1],
                 "Could not reopen the request")


def supersede_action(workspace: Workspace, old_id: str, new_id: str) -> ActionResult:
    return _safe(lambda: (m.supersede(workspace, old_id, new_id),
                          _ok(f"Request {old_id} is superseded by {new_id}; both stay on record.", "info"))[1],
                 "Could not supersede the request")


def details_action(workspace: Workspace, request_id: str, category: str | None, priority: str | None) -> ActionResult:
    def action() -> ActionResult:
        record = m.set_details(workspace, request_id, category, priority)
        return _ok(f"Request {request_id}: {m.CATEGORY_LABELS[record.category]}, priority {record.priority} "
                   "(recorded in its history).", "info")
    return _safe(action, "Could not change the details")


def refresh_impact_action(workspace: Workspace, request_id: str) -> ActionResult:
    def action() -> ActionResult:
        record = m.refresh_impact(workspace, request_id)
        return _ok(f"Impact computed again on the current approved state: {record.history[-1].note}.", "info")
    return _safe(action, "Could not refresh the impact")


def continue_action(workspace: Workspace, request_id: str, note: str = "") -> ActionResult:
    """The next step that needs no decision (may be an AI request: a phase's agent)."""
    def action() -> ActionResult:
        orchestrator = build_orchestrator(workspace)
        text = m.continue_request(workspace, orchestrator, request_id, note)
        _chat(orchestrator, "orchestrator", None, f"Request {request_id}: {text}")
        return _ok(text, "info" if "waits" in text or "review" in text else "success")
    return _safe(action, "Could not continue the request")


def keep_action(workspace: Workspace, request_id: str, artifact: str, acknowledged: bool) -> ActionResult:
    def action() -> ActionResult:
        m.keep_unchanged(workspace, build_orchestrator(workspace), request_id, artifact, acknowledged)
        return _ok(f"The {artifact} was kept unchanged and approved again for request {request_id}.")
    return _safe(action, "Could not keep it unchanged")


def close_action(workspace: Workspace, request_id: str) -> ActionResult:
    def action() -> ActionResult:
        m.close(workspace, request_id, activity_log=ActivityLog(workspace.events_path))
        return _ok(f"Request {request_id} verified and closed.")
    return _safe(action, "Could not close the request")


def restore_action(workspace: Workspace, request_id: str, confirmed: bool) -> ActionResult:
    def action() -> ActionResult:
        number = m.restore(workspace, build_orchestrator(workspace), request_id, confirmed)
        return _ok(f"The start version is back as new approved versions (baseline-{number}); the versions made by "
                   "the request stay in the history.")
    return _safe(action, "Could not restore the start version")


def drift_exception_action(workspace: Workspace, fingerprints: list[str], reason: str) -> ActionResult:
    def action() -> ActionResult:
        count = m.add_drift_exception(workspace, fingerprints, reason, ActivityLog(workspace.events_path))
        return _ok(f"{count} difference(s) recorded as documented exceptions (still listed as accepted).", "info")
    return _safe(action, "Could not record the exception")


def drift_request_action(workspace: Workspace, fingerprints: list[str], option: str, note: str = "") -> ActionResult:
    def action() -> ActionResult:
        active = m.active_request(workspace)
        if active is not None and option == "A":             # its own drift blocks its closing: fix it inside it
            return _ok(m.resolve_drift_in_request(workspace, fingerprints, note, ActivityLog(workspace.events_path)))
        if active is not None:
            raise m.MaintenanceError(
                f"request {active.id} is being implemented (one change at a time): resolve its drift with A (the "
                "code follows the design, inside that request) or C (documented exception); B can follow as its "
                "own request once it is closed")
        record = m.remediation_request(workspace, fingerprints, option, note, ActivityLog(workspace.events_path))
        side = "the code follows the design" if option == "A" else "the design follows the code"
        return _ok(f"Request {record.id} created ({side}); review its proposal in the request card.")
    return _safe(action, "Could not create the remediation request")


def restore_file_action(workspace: Workspace, path: str) -> ActionResult:
    def action() -> ActionResult:
        kept = m.restore_approved_file(workspace, path, ActivityLog(workspace.events_path))
        return _ok(f"{path} is back to its approved version; your edited copy is kept in {kept}.", "info")
    return _safe(action, "Could not restore the file")


def restore_baseline_action(workspace: Workspace, number: int, confirmed: bool, reason: str = "") -> ActionResult:
    def action() -> ActionResult:
        new = m.restore_baseline(workspace, build_orchestrator(workspace), number, confirmed, reason.strip())
        return _ok(f"baseline-{number} is restored as the new baseline-{new}; every later version stays in the "
                   "history. Prepare and approve a new deployment in P6 to release it.")
    return _safe(action, "Could not restore the baseline")


def accept_edits_action(workspace: Workspace, paths: list[str], reason: str = "") -> ActionResult:
    def action() -> ActionResult:
        version = m.accept_manual_edits(workspace, build_orchestrator(workspace), paths, reason)
        return _ok(f"The hand edits are proposed as code v{version}; review and approve them in P4.")
    return _safe(action, "Could not propose the hand edits")


# ---------- HTML ----------

def dashboard_html(records: list[ChangeRecord]) -> str:
    counts: dict[str, int] = {}
    for record in records:
        counts[record.status] = counts.get(record.status, 0) + 1
    open_count = sum(n for s, n in counts.items() if s in m.OPEN)
    parts = [f'<span class="fa-chip fa-chip-brand"><span class="fa-chip-key">Open</span>{open_count}</span>']
    parts += [f'<span class="fa-chip"><span class="fa-chip-key">{E(m.STATUS_LABELS[s])}</span>{n}</span>'
              for s, n in counts.items()]
    return f'<div class="fa-meta" role="list" aria-label="Maintenance requests">{" ".join(parts)}</div>'


LIFECYCLE = (("draft", "Draft"), ("analyzing", "Analysis"), ("impact_review", "Impact review"),
             ("approved", "Approved"), ("implementing", "Implementing"), ("testing", "Testing"),
             ("ready_for_deployment", "Ready to deploy"), ("deployed", "Deployed"), ("closed", "Closed"))
LIFECYCLE_INDEX = {status: index for index, (status, _) in enumerate(LIFECYCLE)} | {"needs_input": 1}


def lifecycle_html(record: ChangeRecord) -> str:
    """Where the request stands on its path (draft -> closed). A rejected, cancelled, failed or superseded request
    is shown stopped at the last step it reached."""
    steps = [label for _, label in LIFECYCLE]
    if record.status == "closed":
        return steps_html(steps, len(steps))
    if record.status in LIFECYCLE_INDEX:
        current = LIFECYCLE_INDEX[record.status]
        return steps_html(steps, current)
    reached = [LIFECYCLE_INDEX[h.status] for h in record.history if h.status in LIFECYCLE_INDEX]
    return steps_html(steps, max(reached) if reached else 0, m.STATUS_LABELS.get(record.status, record.status))


def request_html(record: ChangeRecord) -> str:
    rows = [lifecycle_html(record) if record.kind == "maintenance" else "",
            f'<div class="fa-card-sub">{status_pill(record.status)} '
            f'<span class="fa-req-id">{E(record.id)}</span> '
            f'{E(m.CATEGORY_LABELS.get(record.category or "", record.category or ""))} · priority '
            f'{E(record.priority or "-")} · created {E((record.created_at or record.timestamp)[:16])}</div>',
            f'<div class="fa-summary-note"><b>Original request:</b> {E(record.request)}</div>']
    for text in record.revisions:
        rows.append(f'<div class="fa-summary-note"><b>Added later:</b> {E(text)}</div>')
    if record.start:
        versions = ", ".join(f"{a} v{v}" for a, v in record.start.versions.items() if v)
        rows.append(f'<div class="fa-summary-note">Starts from baseline-{record.start.baseline}'
                    + (f", release v{record.start.release}" if record.start.release else "")
                    + f" ({E(versions)})</div>")
    if record.release:
        rows.append(f'<div class="fa-summary-note">Shipped in release v{E(str(record.release["deployment_version"]))}'
                    f' (baseline-{E(str(record.release["baseline"]))})</div>')
    if record.superseded_by or record.supersedes:
        rows.append(f'<div class="fa-summary-note">'
                    + (f"Superseded by {E(record.superseded_by)}. " if record.superseded_by else "")
                    + (f"Supersedes {E(record.supersedes)}." if record.supersedes else "") + "</div>")
    if record.status == "needs_input" and record.note:
        rows.append(f'<div class="fa-summary-note"><b>Questions:</b> {E(record.note)}</div>')
    return "".join(rows)


def proposal_html(record: ChangeRecord) -> str:
    plan = record.plan
    if plan is None:
        return '<div class="fa-summary-note">No proposal yet.</div>'
    items = [f"<li><b>Summary:</b> {E(plan.summary)}</li>"]
    if plan.solution:
        items.append(f"<li><b>Solution:</b> {E(plan.solution)}</li>")
    items.append("<li><b>Phases:</b> " + E(" → ".join(
        f"{m.PHASE_CODES[m.AGENT_ARTIFACT[t.agent]]} {t.agent.replace('_', ' ')}: {t.instruction}" for t in plan.tasks))
        + "</li>")
    for label, values in (("Risks", plan.risks), ("Assumptions", plan.assumptions), ("Not included", plan.exclusions)):
        if values:
            items.append(f"<li><b>{label}:</b> {E('; '.join(values))}</li>")
    if plan.compatibility:
        items.append(f"<li><b>Compatibility:</b> {E(plan.compatibility)}</li>")
    if plan.complexity:
        items.append(f"<li><b>Complexity:</b> {E(plan.complexity)}</li>")
    return f'<ul class="fa-list">{"".join(items)}</ul>'


def impact_html(report: ImpactReport | None, show_unaffected: bool = False) -> str:
    if report is None:
        return '<div class="fa-summary-note">Not analysed yet.</div>'
    rows = []
    for kind, label in KIND_LABELS.items():
        items = [i for i in report.items if i.kind == kind and (show_unaffected or i.level != "unaffected")]
        if not items:
            continue
        unaffected = sum(1 for i in report.items if i.kind == kind and i.level == "unaffected")
        entries = "".join(f'<li>{chip(*LEVEL_CHIPS[i.level])} <span class="fa-req-id">{E(i.id)}</span> '
                          f'<span class="fa-muted">{E("; ".join(i.reasons[:2]))}</span></li>' for i in items[:40])
        more = f'<li class="fa-muted">{unaffected} unaffected</li>' if unaffected and not show_unaffected else ""
        rows.append(f'<div class="fa-summary-note"><b>{E(label)}</b></div><ul class="fa-rows">{entries}{more}</ul>')
    counts = report.counts()
    head = ('<div class="fa-card-sub">' + " ".join(chip(*LEVEL_CHIPS[level]) + f" {counts[level]}"
                                                  for level in ("definite", "potential", "unknown", "unaffected"))
            + "</div>")
    return head + "".join(rows)


def progress_html(steps: list) -> str:
    rows = []
    for step in steps:
        kind, label = STEP_CHIPS[step.step]
        since = (f"v{step.start_version} → v{step.version}" if step.start_version and step.version != step.start_version
                 else f"v{step.version}")
        planned = " · in the plan" if step.planned else ""
        rows.append(f'<li>{chip(kind, label)} <span class="fa-req-id">{E(step.phase)} {E(step.artifact)} '
                    f'{E(since)}</span> <span class="fa-muted">{E(step.state)}{planned} — {E(step.note)}</span></li>')
    return f'<ul class="fa-rows">{"".join(rows)}</ul>'


def history_html(record: ChangeRecord) -> str:
    rows = [f'<li><span class="fa-req-id">{E(h.at[:19].replace("T", " "))}</span> {E(h.actor)}: '
            f'<b>{E(h.action.replace("_", " "))}</b> → {E(m.STATUS_LABELS.get(h.status or "", h.status or ""))}'
            + (f' <span class="fa-muted">{E(h.note)}</span>' if h.note else "") + "</li>"
            for h in record.history]
    return f'<ul class="fa-rows">{"".join(rows)}</ul>'


def verification_html(result) -> str:
    rows = [f'<li>{chip("added", "OK") if ok else chip("removed", "NO")} {E(name)} '
            f'<span class="fa-muted">{E(detail)}</span></li>' for name, ok, detail in result.checks]
    return f'<ul class="fa-rows">{"".join(rows)}</ul>'


def comparison_html(comparison: ReleaseComparison) -> str:
    rows = []
    for name, groups in (("Requirements", comparison.requirements), ("Design", comparison.design)):
        items = [f'{chip(kind, kind.upper())} {E(label)}' for kind in ("added", "modified", "removed")
                 for label in groups.get(kind, [])]
        rows.append(f'<li><b>{name}</b>: ' + (", ".join(items) if items else '<span class="fa-muted">unchanged'
                                                                              '</span>') + "</li>")
    for name, files in comparison.files.items():
        status = {"added": "added", "modified": "modified", "removed": "removed"}
        items = [f'{chip(status[f.status], f.status.upper())} {E(f.path)}' for f in files]
        rows.append(f'<li><b>{E(name.capitalize())}</b>: ' + (", ".join(items) if items else
                                                               '<span class="fa-muted">unchanged</span>') + "</li>")
    versions = [f"{E(a)} v{b or '-'} → v{c or '-'}" for a, (b, c) in comparison.versions.items() if b != c]
    if versions:
        rows.append(f'<li><b>Versions</b>: {", ".join(versions)}</li>')
    return f'<ul class="fa-rows">{"".join(rows)}</ul>'


def versions_html(rows: list) -> str:
    items = []
    for row in rows[:40]:
        release = f' {chip("brand", f"RELEASE v{row.release}")}' if row.release else ""
        requests = f' <span class="fa-muted">requests: {E(", ".join(row.requests))}</span>' if row.requests else ""
        items.append(f'<li><span class="fa-req-id">baseline-{row.baseline}</span>{release} {E(row.message)}'
                     f'{" · " + E(row.date[:16]) if row.date else ""}{requests}</li>')
    return f'<ul class="fa-rows">{"".join(items)}</ul>'


# ---------- P7 page layout (December 2026 redesign): header, section heads, metrics, summaries, request list ----------

def open_count(records: list[ChangeRecord]) -> int:
    return sum(1 for r in records if r.status in m.OPEN)


def header_html(count: int) -> str:
    """The compact P7 header: wrench icon, title, subtitle and the number of open requests."""
    from finagent.ui.theme import icon

    return (f'<div class="fa-maint-head"><span class="fa-maint-icon">{icon("wrench")}</span>'
            '<div class="fa-maint-text"><div class="fa-maint-title">P7 Maintenance</div>'
            '<div class="fa-maint-sub">Plan, review, and track change requests to the approved application.</div>'
            f'</div><span class="fa-maint-count">{count} open</span></div>')


def section_head_html(name: str, title: str, subtitle: str, extra: str = "") -> str:
    """A card head: icon in a tinted square, title and subtitle, an optional count on the right."""
    from finagent.ui.theme import icon

    right = f'<span class="fa-maint-meta">{E(extra)}</span>' if extra else ""
    return (f'<div class="fa-sec-head fa-maint-sec"><span class="fa-sec-icon">{icon(name)}</span>'
            f'<div class="fa-maint-sec-text"><div class="fa-sec-title">{E(title)}</div>'
            + (f'<div class="fa-sec-sub">{E(subtitle)}</div>' if subtitle else "") + f'</div>{right}</div>')


def drift_metrics_html(report: DriftReport) -> str:
    """Errors, warnings, notes and checked modules, from the same counts as drift_html."""
    from finagent.ui.theme import icon

    counts = report.counts()
    cards = (("alert_circle", "Errors", counts["error"], "bad" if counts["error"] else "zero"),
             ("alert_circle", "Warnings", counts["warning"], "changes" if counts["warning"] else "zero"),
             ("question", "Notes", counts["info"], "review" if counts["info"] else "zero"),
             ("cube", "Checked modules", report.scanned_modules, "good" if report.clean else ""))
    items = "".join(f'<div class="fa-stat fa-stat-{tone}"><span class="fa-stat-icon">{icon(name)}</span><div>'
                    f'<div class="fa-stat-value">{value}</div><div class="fa-stat-label">{label}</div></div></div>'
                    for name, label, value, tone in cards)
    if report.clean:
        status = "The code matches the approved design" + (
            f" ({counts['info']} minor note(s): code details the design does not list)" if counts["info"] else "")
    else:
        status = f"{len(report.findings) - counts['info']} difference(s) to review"
    accepted = f" {len(report.accepted)} documented exception(s)." if report.accepted else ""
    return (f'<div class="fa-stat-wrap"><div class="fa-stats fa-maint-stats">{items}</div></div>'
            f'<div class="fa-maint-line">{E(status)}. Checked against design v{report.design_version or "-"}.'
            f'{accepted}</div>')


def drift_findings_html(report: DriftReport) -> str:
    rows = [f'<li>{chip(*SEVERITY_CHIPS[f.severity])} <span class="fa-req-id">{E(f.element)}</span> '
            f'<span class="fa-muted">{E(f.detail)}</span></li>' for f in report.findings[:60]]
    rows += [f'<li>{chip("unchanged", "ACCEPTED")} <span class="fa-req-id">{E(f.element)}</span> '
             f'<span class="fa-muted">{E(f.detail)}</span></li>' for f in report.accepted]
    return f'<ul class="fa-rows">{"".join(rows)}</ul>'


DRIFT_OPTIONS = (("A", "Code follows the design", "the Developer changes the code to match the approved design "
                  "(a maintenance request, or inside the open one: P4 review, tests and release)."),
                 ("B", "Design follows the code", "the design is updated to describe the code (a maintenance "
                  "request reviewed in Design & Refinement)."),
                 ("C", "Documented exception", "the difference is kept on purpose and recorded with your reason; "
                  "nothing changes."))


def drift_options_html() -> str:
    items = "".join(f'<li><span class="fa-maint-opt">{k}</span><span><b>{E(title)}:</b> {E(text)}</span></li>'
                    for k, title, text in DRIFT_OPTIONS)
    return f'<ul class="fa-maint-opts">{items}</ul>'


def comparison_summary_html(comparison: ReleaseComparison) -> str:
    """One compact row: Requirements, Design, Code, Tests, Deployment and Versions, each Unchanged or its counts."""
    def counted(groups: dict[str, int]) -> str:
        parts = [f"{n} {kind}" for kind in ("added", "modified", "removed") if (n := groups.get(kind, 0))]
        return " · ".join(parts) if parts else "Unchanged"

    areas = [("Requirements", counted({k: len(v) for k, v in comparison.requirements.items()})),
             ("Design", counted({k: len(v) for k, v in comparison.design.items()}))]
    for name in ("code", "tests", "deployment"):
        files = comparison.files.get(name, [])
        areas.append((name.capitalize(), counted({kind: sum(1 for f in files if f.status == kind)
                                                  for kind in ("added", "modified", "removed")})))
    changed = sum(1 for before, after in comparison.versions.values() if before != after)
    areas.append(("Versions", f"{changed} changed" if changed else "Unchanged"))
    items = "".join(f'<div class="fa-maint-sum{" fa-maint-sum-same" if value == "Unchanged" else ""}">'
                    f'<div class="fa-maint-sum-label">{label}</div><div class="fa-maint-sum-value">{E(value)}</div>'
                    "</div>" for label, value in areas)
    return f'<div class="fa-maint-sums">{items}</div>'


def requests_list_html(records: list[ChangeRecord]) -> str:
    """The compact request list: ID, description, category, priority, status and date (newest first as given)."""
    rows = []
    for r in records:
        category = m.CATEGORY_LABELS.get(r.category or "", "") or ("Correction" if r.kind == "change" else "")
        rows.append(f'<li class="fa-maint-req"><span class="fa-req-id">{E(r.id)}</span>'
                    f'<span class="fa-maint-req-title">{E(r.title or r.request[:80])}</span>'
                    f'<span class="fa-muted">{E(category)}</span>'
                    f'<span class="fa-muted">{E(r.priority or "-")}</span>{status_pill(r.status)}'
                    f'<span class="fa-muted">{E((r.created_at or r.timestamp)[:10])}</span></li>')
    return f'<ul class="fa-maint-reqs">{"".join(rows)}</ul>'


def empty_requests_html() -> str:
    from finagent.ui.theme import icon

    return (f'<div class="fa-maint-empty"><span class="fa-maint-empty-icon">{icon("clipboard")}</span>'
            '<div class="fa-maint-empty-title">No maintenance requests yet.</div>'
            '<div class="fa-maint-empty-sub">Create a change above or use the Chat tab.</div></div>')


# ---------- execution modes (December 2026): AI Automatic and Manual (step by step) ----------

MODES = {
    "automatic": ("zap", "AI Automatic", "Let the agents analyse, implement, test, and release your change.",
                  ("Faster", "End-to-end", "Minimal intervention"), True),
    "manual": ("sliders", "Manual (Step by step)", "Review and approve each phase before continuing.",
               ("Full control", "Detailed review", "Phase approvals"), False),
}
MODE_NOTES = {
    "automatic": ("In AI Automatic mode, Create & analyse authorizes the agents to implement, test and release this "
                  "change when it is low risk (for example a colour or a label). Riskier changes (requirements, "
                  "design, financial calculations, stored data, security) stop for your review before anything "
                  "changes."),
    "manual": "In Manual mode, you review and approve each phase in the Maintenance workflow card.",
}


def mode_card_html(mode: str, selected: bool) -> str:
    """One selectable execution-mode card (the click target is the button laid over it, see app CSS)."""
    from finagent.ui.theme import icon

    name, title, subtitle, badges, recommended = MODES[mode]
    tag = '<span class="fa-mode-rec">Recommended</span>' if recommended else ""
    chips = "".join(f'<span class="fa-mode-badge">{icon("check")}{E(b)}</span>' for b in badges)
    state = "selected" if selected else "not selected"
    return (f'<div class="fa-mode{" fa-mode-on" if selected else ""}" aria-hidden="true">'
            f'<span class="fa-mode-dot"></span><span class="fa-mode-icon">{icon(name)}</span>'
            f'<div class="fa-mode-text"><div class="fa-mode-title">{E(title)}{tag}</div>'
            f'<div class="fa-mode-sub">{E(subtitle)}</div><div class="fa-mode-badges">{chips}</div></div>'
            f'<span class="fa-sr">{state}</span></div>')


AUTO_HEADS = {"running": ("loader", "AI Maintenance in progress", "running"),
              "completed": ("check_circle", "Maintenance completed successfully", "done"),
              "failed": ("alert_circle", "AI Maintenance stopped", "failed"),
              "interrupted": ("alert_circle", "AI Maintenance was interrupted", "failed"),
              "needs_review": ("review", "Your review is needed", "attention"),
              "needs_input": ("question", "The Change Coordinator needs more detail", "attention")}
STEP_STATES = {"waiting": ("Waiting", "clock"), "running": ("Running", "loader"), "completed": ("Completed", "check"),
               "failed": ("Failed", "close"), "attention": ("Review needed", "alert"), "skipped": ("Skipped", "next")}


def auto_head_html(record: ChangeRecord) -> str:
    from finagent.ui.theme import icon

    state = record.automation or {}
    name, title, tone = AUTO_HEADS.get(state.get("status", "running"), AUTO_HEADS["running"])
    failed = state.get("failed_step")
    if state.get("status") in ("failed", "interrupted") and failed:
        from finagent.orchestrator.auto_maintenance import STEP_LABELS
        title += f" at “{STEP_LABELS.get(failed, failed)}”"
    return (f'<div class="fa-auto-head fa-auto-{tone}"><span class="fa-auto-icon">{icon(name)}</span>'
            f'<div class="fa-maint-text"><div class="fa-maint-title">{E(title)}</div>'
            f'<div class="fa-maint-sub"><span class="fa-req-id">{E(record.id)}</span> {E(record.title or "")}'
            f' · AI Automatic</div></div></div>')


def auto_steps_html(record: ChangeRecord) -> str:
    """The six steps with their real status and message, and the share completed."""
    from finagent.ui.theme import icon

    steps = (record.automation or {}).get("steps", [])
    done = sum(1 for s in steps if s["status"] in ("completed", "skipped"))
    share = int(round(100 * done / len(steps))) if steps else 0
    rows = []
    for index, step in enumerate(steps, 1):
        label, name = STEP_STATES.get(step["status"], STEP_STATES["waiting"])
        message = f'<div class="fa-auto-msg">{E(step.get("message") or "")}</div>' if step.get("message") else ""
        rows.append(f'<li class="fa-auto-step fa-auto-step-{step["status"]}"><span class="fa-auto-mark">{icon(name)}'
                    f'</span><div class="fa-auto-body"><div class="fa-auto-line"><span class="fa-auto-num">{index}'
                    f'</span><span class="fa-auto-label">{E(step["label"])}</span><span class="fa-auto-state">'
                    f'{E(label)}</span></div>{message}</div></li>')
    bar = (f'<div class="fa-auto-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" '
           f'aria-valuenow="{share}" aria-label="AI maintenance progress"><span style="width:{share}%"></span></div>'
           f'<div class="fa-auto-share">{done} of {len(steps)} steps completed</div>')
    return f'{bar}<ol class="fa-auto-steps">{"".join(rows)}</ol>'


def auto_summary_html(record: ChangeRecord) -> str:
    """The success summary, from what the run recorded (changes, test run, release, versions, AI calls)."""
    summary = (record.automation or {}).get("summary") or {}
    items = [f"<li><b>Change:</b> {E(summary.get('plan') or record.title or '')}</li>"]
    for change in summary.get("changes", []):
        values = ", ".join(f"{a} → {b}" + (f" ({n}×)" if n > 1 else "") for a, b, n in change.get("replacements", [])[:6])
        kind = "values only, no logic changed" if change.get("literal_only") else "code changed"
        items.append(f"<li><b>File:</b> <code>{E(change['path'])}</code> — {change['changed_lines']} line(s), "
                     f"{E(kind)}" + (f": {E(values)}" if values else "") + "</li>")
    if summary.get("not_required"):
        items.append(f"<li><b>Not required:</b> {E(', '.join(summary['not_required']))} (kept unchanged)</li>")
    if summary.get("tests"):
        items.append(f"<li><b>Tests:</b> {E(summary['tests'])}</li>")
    if summary.get("smoke"):
        items.append(f"<li><b>Release validation:</b> {E(summary['smoke'])}</li>")
    release = summary.get("release") or record.release
    if release:
        items.append(f"<li><b>New approved version:</b> release v{E(str(release['deployment_version']))} "
                     f"(baseline-{E(str(release['baseline']))})</li>")
    versions = [f"{a} v{b} → v{c}" for a, (b, c) in (summary.get("versions") or {}).items() if b != c]
    if versions:
        items.append(f"<li><b>Versions:</b> {E(', '.join(versions))}</li>")
    calls = summary.get("llm_calls") or {}
    if calls:
        items.append("<li><b>AI calls:</b> " + E(", ".join(f"{agent.replace('_', ' ')} {n}"
                                                          for agent, n in calls.items())) + "</li>")
    items.append(f"<li><b>Status:</b> {E(m.STATUS_LABELS.get(record.status, record.status))}</li>")
    return f'<ul class="fa-list fa-auto-summary">{"".join(items)}</ul>'


# ---------- Maintenance workflow — Manual: one row per phase, derived from the records ----------

PHASE_TITLES = {"proposal": "Change proposal", "requirements": "Requirements", "design": "Design & Refinement",
                "code": "Code", "tests": "Testing", "deployment": "Deployment"}
AGENTS = {"requirements": "Requirements Analyst", "design": "Designer", "code": "Developer", "tests": "Tester"}


class WorkflowRow(BaseModel):
    key: str
    phase: str
    status: str            # done, current, waiting, not_required, failed, busy
    label: str
    action: str


def _proposal_row(record: ChangeRecord) -> WorkflowRow:
    title = PHASE_TITLES["proposal"]
    status = record.status
    if status in ("draft", "failed"):
        return WorkflowRow(key="proposal", phase=title, status="current", label="Not analysed", action="Analyse")
    if status == "analyzing":
        return WorkflowRow(key="proposal", phase=title, status="busy", label="Analysing",
                           action="The Change Coordinator is working")
    if status == "needs_input":
        return WorkflowRow(key="proposal", phase=title, status="current", label="Needs your input",
                           action="Answer the questions")
    if status == "impact_review":
        return WorkflowRow(key="proposal", phase=title, status="current", label="In review",
                           action="Review & approve")
    return WorkflowRow(key="proposal", phase=title, status="done", label="Approved", action="View proposal")


def _current_action(workspace: Workspace, record: ChangeRecord, step) -> tuple[str, str]:
    """(status label, action) of the phase to work on now."""
    artifact, state = step.artifact, step.state
    if step.step == "failed":
        return "Failed", "Retry"
    if step.step == "choose":
        return "Decision needed", "Keep unchanged or update"
    if step.step == "run":
        if artifact == "deployment" and step.action == "request_test_run":
            return "Ready", "Run the approved tests first"
        if artifact == "deployment":
            return "Ready", "Prepare the release"
        changed = m.changed_requirements(workspace, record)
        if artifact == "tests" and not (changed["added"] or changed["modified"]):
            from finagent.orchestrator.test_run import latest_run, run_freshness
            run = latest_run(workspace)
            if run is not None and run.status == "passed" and not run_freshness(workspace, run):
                return "Tests passed", "Approve tests"      # the panel offers Approve tests after a passing run
            return "Ready", "Run tests"
        return "Ready", f"Start: run the {AGENTS.get(artifact, artifact)}"
    if state == "IN_REVIEW":
        return "In review", {"tests": "Run tests, then approve", "deployment": "Smoke test, then approve"}.get(
            artifact, "Review & approve")
    if artifact == "code":
        return "In progress", "Review the next module"
    return "Rejected" if state == "DRAFT" else "In progress", f"Run the {AGENTS.get(artifact, 'agent')} again"


def workflow_rows(workspace: Workspace, record: ChangeRecord) -> list[WorkflowRow]:
    """Every phase of the request from the real state: the manifest (progress) and the request's status. Exactly
    one row is current (the next action) unless an agent is working or everything is done."""
    rows = [_proposal_row(record)]
    manifest = workspace.load_manifest()
    present = [a for a in m.ARTIFACTS if a in manifest.artifacts]
    if record.status in m.ACTIVE:
        steps = m.progress(workspace, record)
        current = m.current_step(steps)
        for step in steps:
            title = PHASE_TITLES[step.artifact]
            if step.step == "done":
                rows.append(WorkflowRow(key=step.artifact, phase=title, status="done", label="Approved",
                                        action=f"v{step.version} · View changes"))
            elif step.step == "unchanged":
                rows.append(WorkflowRow(key=step.artifact, phase=title, status="not_required", label="Not required",
                                        action=f"Kept as v{step.version}"))
            elif current is not None and step.artifact == current.artifact:
                label, action = _current_action(workspace, record, step)
                rows.append(WorkflowRow(key=step.artifact, phase=title, status="failed" if step.step == "failed"
                                        else "current", label=label, action=action))
            else:
                rows.append(WorkflowRow(key=step.artifact, phase=title, status="waiting", label="Waiting",
                                        action=""))
    else:
        planned = m.planned_artifacts(record) if record.plan else set()
        first = next((a for a in present if a in planned), None)
        for artifact in present:
            title = PHASE_TITLES[artifact]
            if record.plan is None:
                rows.append(WorkflowRow(key=artifact, phase=title, status="waiting", label="Waiting", action=""))
            elif artifact not in planned:
                rows.append(WorkflowRow(key=artifact, phase=title, status="not_required", label="Not required",
                                        action="Kept unchanged"))
            elif record.status == "approved" and artifact == first:
                rows.append(WorkflowRow(key=artifact, phase=title, status="current", label="Ready",
                                        action="Start implementation"))
            else:
                rows.append(WorkflowRow(key=artifact, phase=title, status="waiting", label="Planned", action=""))
    blocker = None
    for row in rows:                                   # "Waiting for <the open phase just before it>"
        if row.status == "waiting" and not row.action:
            row.action = f"Waiting for {SHORT_NAMES.get(blocker, 'the analysis')}"
        if row.status in ("current", "busy", "waiting", "failed"):
            blocker = row.key
    return rows


SHORT_NAMES = {"proposal": "the proposal", "requirements": "requirements", "design": "design", "code": "code",
               "tests": "tests", "deployment": "deployment"}
WORKFLOW_MARKS = {"done": "check", "current": "next", "waiting": "clock", "not_required": "close", "failed": "alert",
                  "busy": "loader"}


def workflow_table_html(rows: list[WorkflowRow]) -> str:
    from finagent.ui.theme import icon

    body = "".join(
        f'<tr class="fa-wf-{r.status}"{" aria-current=\"step\"" if r.status == "current" else ""}>'
        f'<td><span class="fa-wf-mark">{icon(WORKFLOW_MARKS[r.status])}</span>{E(r.phase)}</td>'
        f'<td><span class="fa-wf-status">{E(r.label)}</span></td><td class="fa-wf-action">{E(r.action)}</td></tr>'
        for r in rows)
    return (f'<table class="fa-wf" aria-label="Maintenance workflow"><thead><tr><th scope="col">Phase</th>'
            f'<th scope="col">Status</th><th scope="col">Action</th></tr></thead><tbody>{body}</tbody></table>')
