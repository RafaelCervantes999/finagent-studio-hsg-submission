"""P6 Deployment in the interface: prepare, smoke test, approve, then launch, check and stop the app locally.

prepare_deployment_action()  the Developer fills the deployment templates from the approved, tested code and
                             runs deploy_check; the package goes to the review card (no AI request)
smoke_test_action()          starts the package in review from deploy/run.sh in a sandboxed copy, checks it, stops it
launch_action()              Launch with Saved Data: starts the APPROVED package, or an earlier release
                             (rollback), on this computer (127.0.0.1, OS sandbox) with the user's own data folder,
                             kept between launches; a failing new release is replaced by the last working one
launch_blank_action()        Launch Blank Application: the same approved release with an empty dataset in a
                             temporary sandboxed copy, labelled BLANK; the saved data is never used or changed;
                             stop_blank_action() / blank_health_action() stop it (deleting the copy), check it
launch_demo_action()         Launch Populated Demo: the same approved release with generated, validated sample data
                             in a temporary sandboxed copy, labelled DEMO (one AI request when there is no valid
                             demo data for the release yet); restart_demo_action() / stop_demo_action() /
                             demo_health_action() restart it with fresh data, stop it (deleting the data), check it
health_action()              checks whether the local deployment is running and healthy
stop_action() / cleanup_action()  stops the local deployment / also removes its copy and log (data is kept)
export_action()              writes the portable package of a release to exports/ (for the download button)
verify_export_action()       installs that package in a clean folder and starts it (needs internet for pip)
checks_html() / smoke_html() / history_html()  results and the deployment history; every value is HTML-escaped
Approving or rejecting the package uses the existing review card (approve_action / reject_action); approval needs a
passing smoke test of exactly the files in review.
"""
from __future__ import annotations

import html

from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.deployment import (
    DeployCheck,
    SmokeRun,
    approval_block,
    cleanup_local,
    deployment_status,
    export_package,
    latest_smoke,
    launch_local,
    prepare_deployment,
    smoke_test,
    stop_local,
    verify_export,
)
from finagent.orchestrator.demo_data import (
    blank_status,
    demo_status,
    generate_seed,
    launch_blank,
    launch_demo,
    load_seed,
    restart_demo,
    stop_blank,
    stop_demo,
)
from finagent.ui.session import ActionResult, _chat, _safe, build_orchestrator


def _say(workspace: Workspace, agent: str, text: str) -> None:
    _chat(build_orchestrator(workspace), agent, "deployment", text)


def prepare_deployment_action(workspace: Workspace) -> ActionResult:
    """Stage the deployment package for review. No AI request."""

    def action() -> ActionResult:
        outcome = prepare_deployment(workspace, ActivityLog(workspace.events_path))
        if outcome.status == "in_review":
            warnings = f" Warnings: {'; '.join(outcome.check.warnings)}." if outcome.check and outcome.check.warnings \
                else ""
            # a passing smoke test of byte-identical files still counts (approval_block compares fingerprints):
            # after Reject and Prepare package the message asked for a smoke test Approve did not need
            smoke = latest_smoke(workspace) if approval_block(workspace) is None else None
            step = (f"Smoke test {smoke.id} already covers exactly these files: approve or reject the package."
                    if smoke is not None else "Run the smoke test, then approve or reject the package.")
            text = (f"The Developer prepared deployment v{outcome.version} ({', '.join(outcome.staged)}); "
                    f"deploy_check passed.{warnings} {step}")
            _say(workspace, "developer", text)
            return ActionResult(level="success", text=text)
        text = f"Preparing the deployment failed: {outcome.error}."
        text += f" Nothing was lost: {outcome.kept}." if outcome.kept else " Your approved artifacts are unchanged."
        _say(workspace, "orchestrator", text)
        return ActionResult(level="error", text=text)

    return _safe(action, "Could not prepare the deployment")


def smoke_test_action(workspace: Workspace) -> ActionResult:
    """Start the package from run.sh in a sandboxed copy, check it and stop it. No AI request."""

    def action() -> ActionResult:
        run = smoke_test(workspace, ActivityLog(workspace.events_path))
        failed = [c for c in run.checks if not c.ok]
        if run.status == "passed":
            checked = ("exited cleanly when its input ended (a command-line app)" if run.app_kind == "script"
                       else "answered its health check and stopped")
            text = (f"Smoke test {run.id} passed in {run.duration:.0f} s: the app started from deploy/run.sh and "
                    f"{checked}. You can approve the package.")
            level = "success"
        else:
            text = (f"Smoke test {run.id} failed: " + "; ".join(f"{c.name}: {c.detail or 'failed'}" for c in failed)
                    + ". The package cannot be approved; the approved artifacts are unchanged.")
            level = "error"
        _say(workspace, "orchestrator", text)
        return ActionResult(level=level, text=text)

    return _safe(action, "Could not run the smoke test")


def launch_action(workspace: Workspace, baseline: int | None = None) -> ActionResult:
    """Launch the approved release (baseline None) or an earlier one: a rollback."""

    def action() -> ActionResult:
        status = launch_local(workspace, ActivityLog(workspace.events_path), baseline=baseline)
        deployment = status.deployment
        url = deployment.url if deployment else ""
        what = (f"v{deployment.deployment_version}" + (" (an earlier release: rollback)" if deployment.rollback else "")
                if deployment else "The app")
        if status.note:
            text = f"{status.note.split(' Last output')[0]} {what} is running at {url}."
            level = "warning"
        elif status.healthy:
            text = f"{what} is running at {url} (only this computer can open it). Stop it here when you are done."
            level = "success"
        else:
            text = f"{what} was started ({url or 'no address'}) but did not report healthy: {status.health!r}."
            level = "warning"
        _say(workspace, "orchestrator", text)
        return ActionResult(level=level, text=text)

    return _safe(action, "Could not launch the app")


def _demo_generator(workspace: Workspace):
    """Seed generation with the interface's runner (one Developer run; a dry run validates the script)."""
    holder: dict = {}

    def generate():
        before = load_seed(workspace)
        seed = generate_seed(workspace, build_orchestrator(workspace).runner, ActivityLog(workspace.events_path))
        holder["seed"] = seed if before is None or before.id != seed.id else None
        return seed

    return generate, holder


def _demo_result(workspace: Workspace, status, holder: dict, verb: str) -> ActionResult:
    deployment = status.deployment
    seed = holder.get("seed")
    made = (f"The Developer generated the demo data and it passed its dry run (attempt {seed.attempts}, "
            f"{seed.total_tokens:,} tokens). " if seed is not None else "")
    # The seed's own summary is a sentence of its own ("Seeded 9 categories, ..."): spliced in after "with" it read
    # "running at ... with Seeded 9 categories" (December 2026 browser journey); it often ends with "." too.
    summary = (deployment.note or "").strip().rstrip(" .")
    data = f"with sample data. Demo data: {summary}" if summary else "with sample data"
    if status.healthy:
        text = (f"{made}DEMO of v{deployment.deployment_version} {verb} at {deployment.url} {data}. It runs the "
                "same approved code as the blank and saved-data launches; this data is temporary and is deleted when you stop the demo.")
        level = "success"
    else:
        text = f"{made}The demo was started ({deployment.url}) but did not report healthy: {status.health!r}."
        level = "warning"
    _say(workspace, "orchestrator", text)
    return ActionResult(level=level, text=text)


def launch_demo_action(workspace: Workspace, regenerate: bool = False) -> ActionResult:
    """Launch Populated Demo: generate (once per release) and validate the demo data, then start the demo."""

    def action() -> ActionResult:
        generate, holder = _demo_generator(workspace)
        status = launch_demo(workspace, ActivityLog(workspace.events_path), generate=generate, regenerate=regenerate)
        return _demo_result(workspace, status, holder, "is running")

    return _safe(action, "Could not launch the populated demo")


def restart_demo_action(workspace: Workspace) -> ActionResult:
    """Stop the demo (its data is deleted) and start it again with fresh sample data."""

    def action() -> ActionResult:
        generate, holder = _demo_generator(workspace)
        status = restart_demo(workspace, ActivityLog(workspace.events_path), generate=generate)
        return _demo_result(workspace, status, holder, "restarted with fresh data")

    return _safe(action, "Could not restart the demo")


def stop_demo_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        stopped = stop_demo(workspace, ActivityLog(workspace.events_path))
        text = ("The demo was stopped and its temporary sample data was deleted." if stopped
                else "The demo was not running.")
        _say(workspace, "orchestrator", text)
        return ActionResult(level="info", text=text)

    return _safe(action, "Could not stop the demo")


def launch_blank_action(workspace: Workspace) -> ActionResult:
    """Launch Blank Application: the approved release with an empty dataset, in a temporary sandboxed copy."""

    def action() -> ActionResult:
        status = launch_blank(workspace, ActivityLog(workspace.events_path))
        running = status.deployment
        if status.healthy:
            text = (f"BLANK copy of v{running.deployment_version} is running at {running.url} with an empty dataset. "
                    "Your saved data is not used or changed; anything entered here is deleted when you stop it.")
            level = "success"
        else:
            text = f"The blank copy was started ({running.url}) but did not report healthy: {status.health!r}."
            level = "warning"
        _say(workspace, "orchestrator", text)
        return ActionResult(level=level, text=text)

    return _safe(action, "Could not launch the blank application")


def stop_blank_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        stopped = stop_blank(workspace, ActivityLog(workspace.events_path))
        text = ("The blank copy was stopped and deleted with anything entered in it." if stopped
                else "The blank copy was not running.")
        _say(workspace, "orchestrator", text)
        return ActionResult(level="info", text=text)

    return _safe(action, "Could not stop the blank application")


def blank_health_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        status = blank_status(workspace)
        if not status.running:
            return ActionResult(level="info", text=status.note or "The blank copy is not running.")
        if status.healthy:
            return ActionResult(level="success", text=f"Healthy: the BLANK copy at {status.deployment.url} answers "
                                                      "its health check.")
        return ActionResult(level="warning", text=f"The blank copy runs but {status.deployment.url} does not answer "
                                                  f"its health check ({status.health or 'no answer'}).")

    return _safe(action, "Could not check the blank application")


def demo_health_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        status = demo_status(workspace)
        if not status.running:
            return ActionResult(level="info", text=status.note or "The demo is not running.")
        if status.healthy:
            return ActionResult(level="success", text=f"Healthy: the DEMO at {status.deployment.url} answers its "
                                                      "health check.")
        return ActionResult(level="warning", text=f"The demo process runs but {status.deployment.url} does not answer "
                                                  f"its health check ({status.health or 'no answer'}).")

    return _safe(action, "Could not check the demo")


def health_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        status = deployment_status(workspace)
        if not status.running:
            return ActionResult(level="info", text=status.note or "The app is not running.")
        url = status.deployment.url
        if status.healthy:
            return ActionResult(level="success", text=f"Healthy: {url} answers its health check.")
        return ActionResult(level="warning", text=f"The app process runs but {url} does not answer its health check "
                                                  f"({status.health or 'no answer'}).")

    return _safe(action, "Could not check the app")


def stop_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        stopped = stop_local(workspace, ActivityLog(workspace.events_path))
        text = "The app was stopped." if stopped else "The app was not running."
        _say(workspace, "orchestrator", text)
        return ActionResult(level="info", text=text)

    return _safe(action, "Could not stop the app")


def cleanup_action(workspace: Workspace) -> ActionResult:
    def action() -> ActionResult:
        removed = cleanup_local(workspace, ActivityLog(workspace.events_path))
        text = ("Cleaned up the local deployment (" + ", ".join(removed) + "). Your data in runtime/app/data was kept."
                if removed else "There was nothing to clean up. Your data in runtime/app/data was kept.")
        _say(workspace, "orchestrator", text)
        return ActionResult(level="info", text=text)

    return _safe(action, "Could not clean up the local deployment")


def export_action(workspace: Workspace, baseline: int | None = None) -> ActionResult:
    def action() -> ActionResult:
        result = export_package(workspace, baseline, ActivityLog(workspace.events_path))
        text = (f"Exported deployment v{result.version} as {result.path.rsplit('/', 1)[-1]} ({len(result.files)} files"
                + (f"; left out {', '.join(result.excluded)}" if result.excluded else "")
                + "). It holds no API keys, .env file or data. Download it below.")
        _say(workspace, "orchestrator", text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not export the package")


def verify_export_action(workspace: Workspace, path: str) -> ActionResult:
    """Clean install from PyPI in a temporary folder, then start the package in the sandbox. No AI request."""

    def action() -> ActionResult:
        run = verify_export(workspace, path, activity_log=ActivityLog(workspace.events_path))
        if run.status == "passed":
            text = (f"Verification {run.id} passed in {run.duration:.0f} s: the exported v{run.deployment_version} "
                    "installed its pinned requirements in a fresh environment and started on its own.")
            level = "success"
        else:
            text = (f"Verification {run.id} failed: "
                    + "; ".join(f"{c.name}: {c.detail or 'failed'}" for c in run.checks if not c.ok) + ".")
            level = "error"
        _say(workspace, "orchestrator", text)
        return ActionResult(level=level, text=text)

    return _safe(action, "Could not verify the exported package")


ACTION_LABELS = {
    "deploy_check": "deploy_check", "submit_for_review": "prepared for review", "smoke_test": "smoke test",
    "approve": "approved", "reject": "rejected", "fail": "preparation failed", "run_failed_restored": "restored",
    "deployment_launched": "launched (saved data)", "deployment_rollback": "rolled back", "deployment_launch_failed": "launch failed",
    "deployment_stopped": "stopped", "deployment_stale_cleared": "stale record cleared",
    "deployment_cleaned": "cleaned up", "deployment_exported": "exported", "export_verified": "export verified",
    "github_repository_created": "GitHub repository created", "github_repository_linked": "GitHub repository linked",
    "github_repository_unlinked": "repository link removed", "release_pushed": "pushed to GitHub",
    "cloud_rollback_pushed": "rollback pushed to GitHub", "cloud_checked": "hosted app checked",
    "streamlit_app_registered": "Streamlit app registered", "cloud_app_confirmed": "hosted app confirmed by you",
    "cloud_action_requested": "requested in chat", "cloud_request_dismissed": "request dismissed",
    "demo_data_generated": "demo data generated", "demo_data_failed": "demo data failed",
    "deployment_demo_launched": "demo launched", "deployment_demo_launch_failed": "demo launch failed",
    "deployment_demo_stopped": "demo stopped", "deployment_demo_stale_cleared": "stale demo cleared",
    "deployment_blank_launched": "launched (blank)", "deployment_blank_launch_failed": "blank launch failed",
    "deployment_blank_stopped": "blank stopped", "deployment_blank_stale_cleared": "stale blank cleared",
}


def history_html(events: list) -> str:
    rows = []
    for event in events:
        ok = event.ok if event.ok is not None else (None if event.status is None else event.status == "passed")
        chip = '<span class="fa-chip fa-chip-unchanged">INFO</span>' if ok is None else _chip(ok)
        where = (f" v{event.version}" if event.version else "") + (f" baseline-{event.baseline}" if event.baseline
                                                                     else "")
        detail = event.observation or event.error or event.message or ""
        rows.append(f'<div class="fa-summary-note">{chip} {html.escape(event.timestamp[:19].replace("T", " "))} '
                    f'<b>{html.escape(ACTION_LABELS.get(event.action, event.action or ""))}</b>{html.escape(where)}'
                    + (f": {html.escape(detail[:240])}" if detail else "") + "</div>")
    return "".join(rows) or '<div class="fa-summary-note">No deployment activity yet.</div>'


def _chip(ok: bool) -> str:
    return ('<span class="fa-chip fa-chip-added">OK</span>' if ok
            else '<span class="fa-chip fa-chip-removed">FAILED</span>')


def checks_html(check: DeployCheck) -> str:
    rows = [f'<div class="fa-summary-note">{_chip(check.ok)} deploy_check: entry point '
            f'{html.escape(check.entry or "none")} ({html.escape(check.kind or "unknown")}), '
            f'dependencies {html.escape(", ".join(f"{n} {v}" for n, v in check.packages.items()) or "none")}, '
            f'environment variables {html.escape(", ".join(check.variables) or "none")}</div>']
    rows += [f'<div class="fa-summary-note">{_chip(False)} {html.escape(p)}</div>' for p in check.problems]
    rows += [f'<div class="fa-summary-note"><span class="fa-chip fa-chip-unchanged">NOTE</span> {html.escape(w)}'
             '</div>' for w in check.warnings]
    return "".join(rows)


def smoke_html(run: SmokeRun, current: bool) -> str:
    head = (f'<div class="fa-summary-note">{_chip(run.status == "passed")} {"Verification" if run.kind == "export" else "Smoke test"} {html.escape(run.id)} '
            f'({"exported" if run.kind == "export" else html.escape(run.source)} package v{run.deployment_version}, {run.duration:.1f} s, isolation '
            f'{html.escape(run.isolation)})' + ("" if current else " — outdated: the package or code changed since")
            + "</div>")
    rows = [f'<div class="fa-summary-note">{_chip(c.ok)} {html.escape(c.name)}'
            + (f": {html.escape(c.detail)}" if c.detail else "") + "</div>" for c in run.checks]
    return head + "".join(rows)


# ---------- cloud publishing (GitHub repository -> Streamlit Community Cloud) ----------

def create_repository_action(workspace: Workspace, name: str, visibility: str, confirmed: bool) -> ActionResult:
    from finagent.orchestrator.publishing import create_repository

    def action() -> ActionResult:
        target = create_repository(workspace, name.strip(), visibility, confirmed=confirmed,
                                   activity_log=ActivityLog(workspace.events_path))
        text = (f"Created the {target.visibility} GitHub repository {target.repository} ({target.url}). Nothing is in "
                "it yet: review and confirm the first publication.")
        _say(workspace, "developer", text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not create the repository")


def link_repository_action(workspace: Workspace, full_name: str) -> ActionResult:
    from finagent.orchestrator.publishing import link_repository

    def action() -> ActionResult:
        target = link_repository(workspace, full_name, activity_log=ActivityLog(workspace.events_path))
        text = f"Linked the {target.visibility} repository {target.repository}; releases will be published there."
        _say(workspace, "developer", text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not link the repository")


def unlink_repository_action(workspace: Workspace) -> ActionResult:
    from finagent.orchestrator.publishing import unlink_repository

    def action() -> ActionResult:
        unlink_repository(workspace, ActivityLog(workspace.events_path))
        return ActionResult(level="info", text="The repository link was removed in FinAgent only; nothing changed on "
                                               "GitHub or Streamlit. The publication history is kept.")

    return _safe(action, "Could not remove the link")


def plan_action(workspace: Workspace, baseline: int | None):
    """(ActionResult, plan or None): what publishing would change; reads the repository, writes nothing."""
    from finagent.orchestrator.publishing import plan_publication

    holder = {}

    def action() -> ActionResult:
        plan = plan_publication(workspace, baseline)
        holder["plan"] = plan
        if not plan.ok:
            return ActionResult(level="error", text="This release cannot be published: " + "; ".join(plan.problems))
        if plan.up_to_date:
            return ActionResult(level="info", text=f"{plan.repository} already holds exactly release v{plan.version}.")
        return ActionResult(level="info", text=f"Review the publication of v{plan.version} below, then confirm it.")

    result = _safe(action, "Could not prepare the publication")
    return result, holder.get("plan")


def publish_action(workspace: Workspace, plan, confirmed: bool) -> ActionResult:
    from finagent.orchestrator.deployment import TERMINAL_COMMAND, release_kind
    from finagent.orchestrator.publishing import load_publishing, publish_release

    def action() -> ActionResult:
        publication = publish_release(workspace, plan, confirmed=confirmed,
                                      activity_log=ActivityLog(workspace.events_path))
        target = load_publishing(workspace).target
        what = "Rolled back" if publication.kind == "rollback" else "Published"
        cli = release_kind(workspace) == "script"
        text = (f"{what} release v{publication.version} to {publication.repository} (branch {publication.branch}, "
                f"commit {publication.commit[:12]}); GitHub confirmed the push. "
                + (f"It is a command-line app: others clone the repository and run {TERMINAL_COMMAND}." if cli else
                   "This is not yet a verified cloud update: Streamlit redeploys from the branch within a few "
                   "minutes; click Verify hosted app." if target and target.streamlit_url else
                   "Next: create the app once at share.streamlit.io with the values shown, then register its URL."))
        _say(workspace, "developer", text)
        return ActionResult(level="success", text=text)

    return _safe(action, "Could not publish")


def _cloud_result(check) -> ActionResult:
    level = {"live": "success", "outdated": "warning", "sign_in_required": "warning"}.get(check.status, "error")
    if check.status == "outdated" and check.failure:
        level = "error"
    if check.status == "live" and check.release_matches is None:
        level = "warning"
    return ActionResult(level=level, text=f"Hosted app: {check.status.replace('_', ' ')} — {check.detail}")


def register_url_action(workspace: Workspace, url: str, visibility: str) -> ActionResult:
    from finagent.orchestrator.publishing import register_streamlit_url

    def action() -> ActionResult:
        check = register_streamlit_url(workspace, url, visibility, activity_log=ActivityLog(workspace.events_path))
        result = _cloud_result(check)
        _say(workspace, "orchestrator", "Registered the Streamlit app. " + result.text)
        return result

    return _safe(action, "Could not register the app")


def verify_cloud_action(workspace: Workspace, wait: float = 45) -> ActionResult:
    from finagent.orchestrator.publishing import wait_for_cloud

    def action() -> ActionResult:
        result = _cloud_result(wait_for_cloud(workspace, timeout=wait, activity_log=ActivityLog(workspace.events_path)))
        _say(workspace, "orchestrator", result.text)
        return result

    return _safe(action, "Could not check the hosted app")


def confirm_rendered_action(workspace: Workspace) -> ActionResult:
    from finagent.orchestrator.publishing import confirm_rendered

    def action() -> ActionResult:
        publication = confirm_rendered(workspace, ActivityLog(workspace.events_path))
        return ActionResult(level="success", text=f"Recorded: you confirmed the hosted app works (release "
                                                  f"v{publication.version}).")

    return _safe(action, "Could not record the confirmation")


def dismiss_cloud_request_action(workspace: Workspace) -> ActionResult:
    from finagent.orchestrator.publishing import dismiss_cloud_request

    def action() -> ActionResult:
        dismiss_cloud_request(workspace, ActivityLog(workspace.events_path))
        return ActionResult(level="info", text="The request was dismissed; nothing was published or launched.")

    return _safe(action, "Could not dismiss the request")


def _note(text: str, chip: str = "") -> str:
    return f'<div class="fa-summary-note">{chip}{" " if chip else ""}{text}</div>'


def readiness_html(items) -> str:
    rows = []
    for item in items:
        chip = _chip(item.ok) if item.ok or item.required else '<span class="fa-chip fa-chip-unchanged">TO DO</span>'
        rows.append(_note(f"{html.escape(item.name)}: {html.escape(item.detail)}", chip))
    return "".join(rows)


def plan_html(plan) -> str:
    rows = [_note(f"Release v{plan.version}" + (f" (baseline-{plan.baseline})" if plan.baseline else "")
                  + f" → {html.escape(plan.repository)} ({plan.visibility} repository), branch "
                  f"{html.escape(plan.branch)}, main file {html.escape(plan.main_file)}"
                  + (" — a rollback to an earlier release" if plan.kind == "rollback" else ""),
                  '<span class="fa-chip fa-chip-unchanged">PLAN</span>')]
    rows += [_note(html.escape(problem), _chip(False)) for problem in plan.problems]
    if plan.ok:
        rows.append(_note("Only release files; no credentials, .env, data or FinAgent records", _chip(True)))
    for label, names, css in (("add", plan.added, "added"), ("change", plan.changed, "modified"),
                              ("remove", plan.removed, "removed")):
        if names:
            rows.append(_note(f"{len(names)} to {label}: " + html.escape(", ".join(names[:30]))
                              + (" ..." if len(names) > 30 else ""), f'<span class="fa-chip fa-chip-{css}">'
                              f'{label.upper()}</span>'))
    rows += [_note(html.escape(warning), '<span class="fa-chip fa-chip-unchanged">NOTE</span>')
             for warning in plan.warnings]
    return "".join(rows)


def cloud_check_html(check) -> str:
    chip = _chip(check.status == "live") if check.status != "sign_in_required" else \
        '<span class="fa-chip fa-chip-unchanged">SIGN-IN</span>'
    parts = [f"{html.escape(check.status.replace('_', ' '))}, checked {html.escape(check.checked_at[:19])} UTC: "
             f"{html.escape(check.detail)}"]
    return _note(" ".join(parts), chip)


def trace_html(traces) -> str:
    if not traces:
        return _note("No approved release yet.")
    rows = []
    for t in traces:
        inputs = ", ".join(f"{name} v{version}" for name, version in t.inputs.items()) or "unknown"
        lines = [f"<b>Release v{t.version}</b> = baseline-{t.baseline} ({t.commit[:10]})"
                 + (" — approved now" if t.current else "") + (f", approved {html.escape(t.approved_at[:16])}"
                                                               if t.approved_at else ""),
                 f"Built from: {html.escape(inputs)}",
                 f"P5 tests: {html.escape(t.test_run or 'no run recorded')}",
                 f"Smoke test: {html.escape(t.smoke or 'none')}"
                 + (f"; clean-install verification: {html.escape(', '.join(t.exports))}" if t.exports else "")]
        if t.local:
            lines.append("On this computer: " + html.escape("; ".join(t.local[-4:])))
        for pub in t.publications:
            cloud = (f"; hosted: {pub.cloud.status.replace('_', ' ')}" if pub.cloud else "; hosted: not checked")
            lines.append(f"{'Rolled back to' if pub.kind == 'rollback' else 'Published'} in "
                         f"{html.escape(pub.repository)}@{html.escape(pub.branch)} {pub.commit[:12]} "
                         f"({html.escape(pub.pushed_at[:16])}){html.escape(cloud)}"
                         + ("; confirmed working by you" if pub.confirmed_by_user else ""))
        rows.append('<div class="fa-summary-note">' + "<br>".join(lines) + "</div>")
    return "".join(rows)


# ---------- launch modes (P6) ----------

MODES = (("saved", "Saved data", "Keeps the records you enter between launches, versions and clean-ups."),
         ("blank", "Blank", "A fresh, empty copy to try the app from zero; deleted when you stop it."),
         ("demo", "Demo", "A copy filled with realistic sample records; deleted when you stop it."))


def modes_html(running: dict[str, bool]) -> str:
    """The three ways to open the approved app, side by side, each with its colour and whether it runs now."""
    tiles = []
    for kind, name, text in MODES:
        on = running.get(kind, False)
        tiles.append(f'<div class="fa-mode fa-mode-{kind}"><div class="fa-mode-name">'
                     f'<span class="fa-dot{" fa-dot-on" if on else ""}"></span>{html.escape(name)}'
                     f'<span class="fa-muted">{"running" if on else "stopped"}</span></div>'
                     f'<div class="fa-mode-text">{html.escape(text)}</div></div>')
    return ('<div class="fa-summary-note"><b>Three ways to open the approved app</b>, all on this computer only '
            '(127.0.0.1), in the OS sandbox, running the same approved code. Blank and Demo never touch your saved '
            f'data.</div><div class="fa-modes">{"".join(tiles)}</div>')


def running_html(label: str, deployment, healthy: bool, health: str | None, extra: str = "") -> str:
    """Where a launched copy runs, as one strip of labelled facts (address, health, release, start, isolation)."""
    url = html.escape(deployment.url)
    state = "healthy" if healthy else f"not answering ({health or 'no answer'})"
    release = f"v{deployment.deployment_version}" + (f" · baseline-{deployment.baseline}" if deployment.baseline else "")
    if getattr(deployment, "rollback", False):
        release += " · earlier release (rollback)"
    started = (deployment.started_at or "")[:16].replace("T", " ")
    facts = [("Health", state), ("Release", release), ("Started", f"{started} UTC" if started else "unknown"),
             ("Isolation", deployment.isolation or "unknown")]
    items = "".join(f'<span class="fa-run-fact">{name} <b>{html.escape(value)}</b></span>' for name, value in facts)
    note = f'<span class="fa-run-fact">{html.escape(extra)}</span>' if extra else ""
    return (f'<div class="fa-run"><span class="fa-dot {"fa-dot-on" if healthy else "fa-dot-warn"}"></span>'
            f'<b>{html.escape(label)}</b> running at <a href="{url}" target="_blank">{url}</a>{items}{note}</div>')


# ---------- P6 overview, environment cards and cloud steps (pure HTML; values come from real state) ----------

ENVIRONMENTS = {"saved": ("Saved Data", "saved", "Your own records, kept between launches, versions and clean-ups."),
                "blank": ("Blank Application", "blank", "A fresh, empty copy to try the app from zero."),
                "demo": ("Populated Demo", "demo", "A copy filled with validated, realistic sample records.")}
CLOUD_STEPS = ("Repository", "Release", "Streamlit Cloud", "Register & check")


def overview_blocks_html(blocks: list[tuple[str, str, str, str, str]]) -> str:
    """The P6 header's summary row: (icon, label, value, detail, tone) per block; tone good|warn|muted|plain."""
    from finagent.ui.theme import icon

    items = "".join(
        f'<div class="fa-ov fa-ov-{tone}"><span class="fa-ov-icon">{icon(name)}</span><div class="fa-ov-body">'
        f'<div class="fa-ov-label">{html.escape(label)}</div><div class="fa-ov-value">{html.escape(value)}</div>'
        f'<div class="fa-ov-detail">{html.escape(detail)}</div></div></div>'
        for name, label, value, detail, tone in blocks)
    return f'<div class="fa-ov-wrap"><div class="fa-ov-row">{items}</div></div>'


def release_block(state: str | None, current) -> tuple[str, str, str, str, str]:
    """Release: the approved deployment version and baseline, and whether it can be deployed now."""
    value = f"v{current.version} (baseline-{current.baseline})" if current is not None else "No release yet"
    detail, tone = {"APPROVED": ("Ready to deploy", "good"), "IN_REVIEW": ("New package in review", "warn"),
                    "STALE": ("Inputs changed: prepare again", "warn"), "FAILED": ("Last preparation failed", "warn"),
                    "DRAFT": ("Being prepared", "warn")}.get(state or "", ("Prepare the package first", "muted"))
    return ("tag", "Release", value, detail, tone)


def environments_block(running: dict[str, bool], approved: bool) -> tuple[str, str, str, str, str]:
    on = [ENVIRONMENTS[k][0].split()[0] for k in ENVIRONMENTS if running.get(k)]
    if on:
        return ("laptop", "Local environments", f"{len(on)} running", " · ".join(on), "good")
    if approved:
        return ("laptop", "Local environments", f"{len(ENVIRONMENTS)} available", "Saved · Blank · Demo", "plain")
    return ("laptop", "Local environments", "Not available", "Approve the package first", "muted")


def cloud_block(state, cli: bool) -> tuple[str, str, str, str, str]:
    """Cloud publishing from the publishing record only (no network): set up, pushed, registered, verified."""
    host = "GitHub" if cli else "Streamlit Community Cloud"
    if state is None:
        return ("cloud", "Cloud publishing", "Paused", "Its record cannot be read", "warn")
    target = state.target
    latest = state.publications[-1] if state.publications else None
    if target is None:
        return ("cloud", "Cloud publishing", "Ready", f"{host} · not set up yet", "plain")
    if latest is None:
        return ("cloud", "Cloud publishing", "Repository linked", f"{target.repository} · nothing pushed", "plain")
    check = latest.cloud
    if cli or not target.streamlit_url:
        return ("cloud", "Cloud publishing", f"v{latest.version} on GitHub",
                "Repository " + target.repository if cli else "Streamlit app not registered", "good" if cli else "plain")
    if check is not None and check.status == "live" and check.release_matches:
        return ("cloud", "Cloud publishing", f"v{latest.version} live", "Verified on Streamlit", "good")
    return ("cloud", "Cloud publishing", f"v{latest.version} pushed",
            "Hosted app " + (check.status.replace("_", " ") if check is not None else "not verified yet"), "warn")


def package_block(version: int | None, exported: bool) -> tuple[str, str, str, str, str]:
    if version is None:
        return ("package", "Portable package", "Not available", "Approve a release first", "muted")
    return ("package", "Portable package", f"v{version} exported" if exported else "Ready",
            "Self-contained export", "good" if exported else "plain")


def environments_head_html() -> str:
    from finagent.ui.theme import icon

    return (f'<div class="fa-sec-head"><span class="fa-sec-icon">{icon("laptop")}</span><div>'
            '<div class="fa-sec-title">Deployment environments</div>'
            '<div class="fa-sec-sub">Choose a runtime environment and launch the approved app. Local only '
            '(127.0.0.1), in the OS sandbox, with the same approved code.</div></div></div>')


def env_head_html(kind: str, running: bool, healthy: bool = True) -> str:
    """An environment card's head: its icon, name, one-line purpose and RUNNING / STOPPED."""
    from finagent.ui.theme import icon

    name, glyph, text = ENVIRONMENTS[kind]
    badge = (('<span class="fa-env-badge fa-env-on">RUNNING</span>' if healthy
              else '<span class="fa-env-badge fa-env-warn">NOT ANSWERING</span>') if running
             else '<span class="fa-env-badge">STOPPED</span>')
    return (f'<div class="fa-env-head"><span class="fa-env-icon fa-env-icon-{kind}">{icon(glyph)}</span>'
            f'<div class="fa-env-title">{html.escape(name)}</div>{badge}</div>'
            f'<div class="fa-env-text">{html.escape(text)}</div>')


def env_facts_html(label: str, deployment, healthy: bool, health: str | None, extra: str = "") -> str:
    """A running copy's address, health and release as a compact list (the narrow card's version of running_html)."""
    url = html.escape(deployment.url)
    release = f"v{deployment.deployment_version}" + (f" · baseline-{deployment.baseline}" if deployment.baseline else "")
    if getattr(deployment, "rollback", False):
        release += " · rollback"
    started = (deployment.started_at or "")[:16].replace("T", " ")
    rows = [("URL", f'<a href="{url}" target="_blank">{url}</a>'),
            ("Health", html.escape("healthy" if healthy else f"not answering ({health or 'no answer'})")),
            ("Release", html.escape(release)), ("Started", html.escape(f"{started} UTC" if started else "unknown"))]
    if extra:
        rows.append(("Data", html.escape(extra)))
    items = "".join(f"<dt>{name}</dt><dd>{value}</dd>" for name, value in rows)
    return (f'<dl class="fa-env-facts" aria-label="{html.escape(label)} running">{items}</dl>')


def cloud_steps_html(current: int, done: set[int], count: int = len(CLOUD_STEPS)) -> str:
    """The cloud publishing steps in a row (four; two for a command-line app, which is not hosted on Streamlit):
    done ones checked, the shown one highlighted."""
    from finagent.ui.theme import icon

    items = []
    for number, name in enumerate(CLOUD_STEPS[:count], 1):
        css = "fa-cstep-now" if number == current else "fa-cstep-done" if number in done else ""
        mark = icon("check") if number in done and number != current else str(number)
        items.append(f'<li class="{" ".join(filter(None, ("fa-cstep", css)))}"><span class="fa-cstep-n">{mark}</span>'
                     f'<span class="fa-cstep-name">{html.escape(name)}</span></li>')
    return f'<ol class="fa-csteps" aria-label="Cloud publishing steps">{"".join(items)}</ol>'


def cloud_progress(state, cli: bool) -> tuple[int, set[int]]:
    """The first step still to do (1..4) and the steps already done, from the publishing record."""
    if state is None or state.target is None:
        return 1, set()
    if not state.publications:
        return 2, {1}
    if cli:
        return 2, {1, 2}
    latest = state.publications[-1]
    if not state.target.streamlit_url:
        return 3, {1, 2}
    check = latest.cloud
    verified = check is not None and check.status == "live" and bool(check.release_matches)
    return 4, {1, 2, 3} | ({4} if verified and latest.confirmed_by_user else set())


def file_chips_html(paths: list[str]) -> str:
    from finagent.ui.theme import icon

    return '<div class="fa-file-chips">' + "".join(
        f'<span class="fa-file-chip">{icon("file")}{html.escape(p)}</span>' for p in paths) + "</div>"
