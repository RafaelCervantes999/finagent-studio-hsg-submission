"""P6 Deployment in the real app.py: prepare, smoke test, approve, launch, check health and stop through the buttons.
No model call; the app runs in the sandbox on 127.0.0.1."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator import deployment as d
from finagent.orchestrator.test_run import runner_python
from tests.test_p6_deployment import make_workspace

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def open_p6():
    app = AppTest.from_file(str(APP), default_timeout=120)
    app.run()
    app.radio(key="phase").set_value("P6").run()
    assert not app.exception
    return app


def click(app, key):
    app.button(key=key).click().run()
    assert not app.exception, [e.value for e in app.exception]
    return app


def keys(app):
    return {button.key: button for button in app.button}


def text(app):
    return " ".join([m.value for m in app.markdown] + [str(m.value) for m in app.success]
                    + [str(m.value) for m in app.error] + [str(c.value) for c in app.caption]
                    + [str(m.value) for m in app.info] + [str(m.value) for m in app.warning])


def test_prepare_is_disabled_until_the_tests_are_approved_and_passing(root):
    make_workspace(root, run=False)
    app = open_p6()
    assert keys(app)["prepare_deployment"].disabled
    assert "Waiting: run the approved tests in P5 Testing first." in text(app)


def test_the_whole_p6_cycle_through_the_interface(root):
    workspace = make_workspace(root)
    app = click(open_p6(), "prepare_deployment")
    assert workspace.load_manifest().state_of("deployment") == ArtifactState.IN_REVIEW
    assert "deploy_check passed" in text(app) and keys(app)["approve"].disabled
    app = click(app, "smoke_test")
    assert "passed" in text(app) and not keys(app)["approve"].disabled
    app = click(app, "approve")
    assert workspace.load_manifest().state_of("deployment") == ArtifactState.APPROVED
    assert {"launch_app", "check_health", "stop_app"} <= set(keys(app))
    app = click(app, "launch_app")
    try:
        status = d.deployment_status(workspace)
        assert status.running and status.healthy
        assert f'aria-label="SAVED DATA running"><dt>URL</dt><dd><a href="{status.deployment.url}"' in text(app)
        app = click(app, "check_health")
        assert "Healthy:" in text(app)
    finally:
        app = click(app, "stop_app")
    assert not d.deployment_status(workspace).running and "The app was stopped." in text(app)
    assert keys(app)["stop_app"].disabled and not keys(app)["launch_app"].disabled


def test_release_export_clean_up_and_history_through_the_interface(root):
    workspace = make_workspace(root)
    app = click(click(click(open_p6(), "prepare_deployment"), "smoke_test"), "approve")
    (release,) = d.releases(workspace)                       # the approval is a git baseline: a release
    assert app.selectbox(key="release_choice").value == release.baseline
    assert keys(app)["launch_app"].label == "Launch with Saved Data" and not keys(app)["cleanup_app"].disabled
    assert not app.get("download_button")                   # nothing to download before the export
    app = click(app, "export_package")
    assert "Exported deployment v1" in text(app) and d.export_path(workspace, 1).is_file()
    assert len(app.get("download_button")) == 1
    assert "verify_export" in keys(app)
    app = click(app, "cleanup_app")
    assert "Your data in runtime/app/data was kept." in text(app)
    history = " ".join(m.value for m in app.markdown)
    assert "exported" in history and "approved" in history and "cleaned up" in history


def test_cloud_publishing_through_the_interface(root, tmp_path, monkeypatch):
    """Repository -> confirmed push -> Streamlit URL -> verification -> confirmation, with fake GitHub and Cloud."""
    from finagent.orchestrator import publishing as p
    from tests.test_p6_deployment_completeness import release
    from tests.test_p6_publishing import APP_URL, FakeCloud, FakeGitHub

    (tmp_path / "remotes").mkdir()
    github = FakeGitHub(tmp_path / "remotes")
    monkeypatch.setattr(p, "GitHub", lambda: github)
    monkeypatch.setattr(p, "finagent_repository", lambda: "tester/finagent-studio-team")
    workspace = make_workspace(root)
    release(workspace)
    monkeypatch.setattr(p, "_http_get", FakeCloud(workspace))
    app = open_p6()
    assert keys(app)["create_repo"].disabled                            # needs the confirmation first
    app.text_input(key="repo_name").set_value("expense-tracker")
    app.checkbox(key="confirm_create_repo").check().run()
    app = click(app, "create_repo")
    assert "Created the private GitHub repository tester/expense-tracker" in text(app)
    p.deployment_chat(workspace, "Publish my approved application.")   # chat files a request only
    app = click(open_p6(), "review_request")
    assert "Review the publication of v1" in text(app) and keys(app)["publish_github"].disabled
    app.checkbox(key="confirm_publish").check().run()
    app = click(app, "publish_github")
    assert "GitHub confirmed the push" in text(app) and p.latest_publication(workspace).version == 1
    assert "review_request" not in keys(app)                            # the request was fulfilled
    app.text_input(key="app_url").set_value(APP_URL).run()
    app = click(app, "register_app")
    assert "Hosted app: live — " in text(app) and p.load_publishing(workspace).target.streamlit_url == APP_URL
    app = click(app, "confirm_rendered")
    assert p.latest_publication(workspace).confirmed_by_user and keys(app)["confirm_rendered"].disabled
    history = " ".join(m.value for m in app.markdown)
    assert "pushed to GitHub" in history and "Published in tester/expense-tracker@main" in history


def test_saved_data_blank_and_populated_demo_through_the_interface(root):
    from finagent.orchestrator import demo_data as demo
    from tests.test_p6_demo import GOOD_SEED, USER_RECORD, approved_workspace, reply, runner
    from tests.test_module_generation import ScriptedClient

    workspace = approved_workspace(root)
    saved_data = d.runtime_dir(workspace) / "app" / "data" / "expenses.json"
    saved_data.parent.mkdir(parents=True)
    saved_data.write_text(USER_RECORD)                                    # records the user entered earlier
    demo.generate_seed(workspace, runner(workspace, ScriptedClient([reply(GOOD_SEED)])))   # no AI call in the UI
    app = open_p6()
    buttons = keys(app)
    assert buttons["launch_app"].label == "Launch with Saved Data"
    assert buttons["launch_blank"].label == "Launch Blank Application" and not buttons["launch_blank"].disabled
    assert buttons["launch_demo"].label == "Launch Populated Demo" and not buttons["launch_demo"].disabled
    assert buttons["stop_demo"].disabled and buttons["restart_demo"].disabled and buttons["stop_blank"].disabled
    assert "Deployment environments" in text(app) and "Choose a runtime environment" in text(app)
    assert "validated in a sandboxed dry run (5 of 5 checks passed)" in text(app)
    app = click(app, "launch_app")
    try:
        app = click(app, "launch_blank")
        app = click(app, "launch_demo")
        status, saved, blank = demo.demo_status(workspace), d.deployment_status(workspace), demo.blank_status(workspace)
        assert status.healthy and saved.healthy and blank.healthy
        assert len({status.deployment.port, saved.deployment.port, blank.deployment.port}) == 3
        shown = text(app)
        assert f'aria-label="SAVED DATA running"><dt>URL</dt><dd><a href="{saved.deployment.url}"' in shown
        assert (f'aria-label="BLANK running"><dt>URL</dt><dd><a href="{blank.deployment.url}"' in shown
                and "It started with no records" in shown)
        assert (f'aria-label="DEMO running"><dt>URL</dt><dd><a href="{status.deployment.url}"' in shown
                and "Created 3 expenses" in shown)
        # a running environment offers Open instead of Launch (the launch buttons are not shown)
        assert {"launch_app", "launch_demo", "launch_blank"}.isdisjoint(keys(app))
        assert {b.url for b in app.get("link_button")} >= {saved.deployment.url, blank.deployment.url,
                                                           status.deployment.url}
        assert not (Path(blank.deployment.folder) / "project" / "data").exists()
        first = status.deployment.folder
        app = click(app, "restart_demo")
        assert demo.demo_status(workspace).deployment.folder != first and not Path(first).exists()
        app = click(app, "check_demo")
        assert "Healthy" in text(app)
        app = click(app, "check_blank")
        assert "Healthy: the BLANK copy" in text(app)
    finally:
        app = click(app, "stop_demo")
        app = click(app, "stop_blank")
        app = click(app, "stop_app")
    assert not demo.demo_status(workspace).running and not demo.blank_status(workspace).running
    assert "deleted with anything entered in it" in text(app) or "The app was stopped." in text(app)
    assert saved_data.read_text() == USER_RECORD                       # saved data never touched or seeded


def test_a_failed_demo_generation_shows_a_clear_error_and_leaves_the_blank_launch_alone(root):
    from finagent.orchestrator import demo_data as demo
    from tests.test_p6_demo import approved_workspace

    workspace = approved_workspace(root)       # no seed; replay mode has no recorded answer for it
    app = click(open_p6(), "launch_demo")
    shown = text(app)
    assert "could not be generated" in shown and "your saved data are unaffected" in shown, shown[-1500:]
    assert not demo.demo_status(workspace).running and demo.load_seed(workspace) is None
    assert not keys(app)["launch_app"].disabled and not keys(app)["launch_demo"].disabled
    assert not keys(app)["launch_blank"].disabled


def test_a_damaged_publishing_record_pauses_cloud_publishing_only(root):
    """Audit, December 2026 (fault injection): with an approved release, a damaged publishing/publishing.json
    raised a traceback for the whole P6 page, so nothing could be launched or exported. Now only cloud publishing
    is paused, with the file named; local launch and export still work."""
    workspace = make_workspace(root)
    click(click(click(open_p6(), "prepare_deployment"), "smoke_test"), "approve")
    (workspace.root / "publishing").mkdir(exist_ok=True)
    (workspace.root / "publishing" / "publishing.json").write_text("{")
    app = open_p6()
    shown = text(app)
    assert "publishing/publishing.json is damaged" in shown and "Nothing was sent to GitHub or Streamlit" in shown
    assert "The release trace cannot be shown" in shown
    app = click(app, "export_package")
    assert "Exported deployment v1" in text(app) and d.export_path(workspace, 1).is_file()
    try:
        app = click(app, "launch_app")
        assert d.deployment_status(workspace).running
    finally:
        d.stop_local(workspace)


def test_after_approving_tests_the_guidance_names_the_run_p6_still_needs(root):
    """Audit, December 2026 (live end-to-end run): the Tester's tests passed as a proposal and were approved; the
    approval and the header then said "prepare the deployment package in P6", where that button was disabled
    (P6 deploys only after a passing run of the approved tests). The guidance now follows the same gate."""
    from finagent.artifacts.workspace import file_sha256
    from finagent.orchestrator.test_run import run_tests
    from finagent.ui.session import approve_action
    from tests.test_p6_deployment import TESTS

    workspace = make_workspace(root, run=False)
    manifest = workspace.load_manifest()
    manifest.start_draft("tests")
    manifest.submit_for_review("tests")
    workspace.save_manifest(manifest)
    staged = workspace.staging_dir / "tests" / "test_expense.py"
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_text(TESTS, encoding="utf-8")
    proposal_run = run_tests(workspace)
    assert proposal_run.status == "passed" and proposal_run.source == "proposal"
    result = approve_action(workspace, "tests")
    assert result.level == "success", result.text
    assert "Next: run the approved tests in P5 Testing" in result.text and "prepare the deployment" not in result.text
    app = open_p6()
    assert keys(app)["prepare_deployment"].disabled
    assert any(str(m.value).startswith("Next: Before deploying: the last test run") for m in app.info)
    assert run_tests(workspace).status == "passed"
    app = open_p6()
    assert not keys(app)["prepare_deployment"].disabled
    assert any(str(m.value) == "Next: Prepare the deployment package in P6" for m in app.info)
    assert file_sha256(workspace.root / "tests" / "test_expense.py")


def test_a_rejected_package_points_at_prepare_package_not_at_an_agent_run(root):
    """December 2026 browser run: rejecting deployment v1 said "Run the phase again" and the header "answer the
    agent's questions or run the phase again"; P6 has neither, its button is Prepare package."""
    workspace = make_workspace(root)
    app = click(open_p6(), "prepare_deployment")
    app = click(app, "reject")
    assert workspace.load_manifest().state_of("deployment") == ArtifactState.DRAFT
    assert "Click Prepare package in P6 to build it again from the approved code and tests" in text(app)
    assert "Run the phase again" not in text(app) and "agent's questions" not in text(app)
    assert ("Next: Continue deployment: prepare the package again in P6 (Prepare package); it is built from the "
            "approved code and tests") in [str(m.value) for m in app.info]
    assert not keys(app)["prepare_deployment"].disabled

    app = click(app, "prepare_deployment")              # the same files again
    assert "Run the smoke test" in text(app) and keys(app)["approve"].disabled
    app = click(app, "smoke_test")
    app = click(app, "reject")
    app = click(app, "prepare_deployment")              # byte-identical package: the passing smoke test still counts
    assert "already covers exactly these files: approve or reject the package" in text(app)
    assert not keys(app)["approve"].disabled


def test_a_new_release_is_selected_and_the_running_older_one_is_named(root):
    """December 2026 browser run (P7 redeployment): after deployment v2 was approved the Release choice still held
    v1 from the earlier launch, the only launch button read "Roll back to v1" (disabled, v1 was running) and nothing
    said that v2 waited for a Stop and a launch."""
    workspace = make_workspace(root)
    app = click(click(click(open_p6(), "prepare_deployment"), "smoke_test"), "approve")
    app = click(app, "launch_app")
    try:
        assert d.deployment_status(workspace).deployment.deployment_version == 1
        app = click(click(click(app, "prepare_deployment"), "smoke_test"), "approve")
        newest, older = d.releases(workspace)
        assert (newest.version, older.version) == (2, 1)
        assert app.selectbox(key="release_choice").value == newest.baseline
        assert keys(app)["launch_app"].label == "Launch with Saved Data" and keys(app)["launch_app"].disabled
        assert ("Deployment v2 is approved; the app still runs v1. Stop it, then Launch with Saved Data to run v2; "
                "your data is kept.") in [str(m.value) for m in app.info]
        app = click(app, "stop_app")
        app = click(app, "launch_app")
        assert d.deployment_status(workspace).deployment.deployment_version == 2
        assert not any("the app still runs" in str(m.value) for m in app.info)
    finally:
        click(app, "stop_app")


def test_a_demo_launch_in_progress_disables_p6_and_a_second_launch_is_ignored(root):
    """December 2026 (Expense Tracker, P6): the first Launch Populated Demo asked the Developer for demo data, about a
    minute. A click during it started a new page run with every P6 button enabled; a second launch failed with
    "another run of this phase is still in progress" and the page kept that error, although the first launch had
    started the demo."""
    from finagent.orchestrator import demo_data as demo
    from finagent.orchestrator.run_lock import lock_path
    from tests.test_p6_demo import approved_workspace
    from tests.test_run_progress_app import hold

    workspace = approved_workspace(root)
    app = open_p6()
    assert not keys(app)["launch_demo"].disabled                      # the page as the user sees it
    hold(workspace.root, "deployment_demo")                           # meanwhile the first launch is working
    app = click(app, "launch_demo")                                   # a click on the button shown enabled
    assert "another run of this phase" not in text(app) and "Could not launch" not in text(app)
    assert not demo.demo_status(workspace).running and demo.load_seed(workspace) is None   # nothing started
    assert "Preparing the populated demo is still in progress (started" in text(app)
    for key in ("launch_demo", "regenerate_demo", "launch_blank", "launch_app", "stop_app", "cleanup_app",
                "export_package"):
        assert keys(app)[key].disabled, key
    lock_path(workspace.root, "deployment_demo").unlink()             # the first launch finished
    app.run()
    assert "still in progress" not in text(app) and not keys(app)["launch_demo"].disabled
