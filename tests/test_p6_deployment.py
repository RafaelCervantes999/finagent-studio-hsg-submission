"""P6 Deployment: the approved, tested app becomes a runnable package (run.sh, requirements.txt, .env.example, README),
checked by deploy_check, smoke tested from run.sh in the sandbox, approved as a baseline, then launched, health checked
and stopped locally. Real workspace, git baselines and runner interpreter; no model call, no network."""
import os
import time

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, WorkspaceError, file_sha256
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator import deployment as d
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.orchestrator import Orchestrator, OrchestratorError
from finagent.orchestrator.test_run import run_tests, runner_python
from finagent.tools.registry import ToolRegistry
from finagent.ui.testing_views import run_tests_action
from finagent.ui.deployment_views import (
    health_action,
    launch_action,
    prepare_deployment_action,
    smoke_test_action,
    stop_action,
)

needs_runner = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

EXPENSE = ('from decimal import Decimal\n\n\nclass Expense:\n    """An expense in CHF (REQ-001)."""\n\n'
           '    def __init__(self, amount: Decimal) -> None:\n        self.amount = amount\n')
APP = ('import streamlit as st\n\nfrom src.expense import Expense\n\n\nclass ExpenseApp:\n'
       '    """The page (REQ-001)."""\n\n    def run(self) -> None:\n        st.title("Expense Tracker")\n'
       '        st.write(len([Expense(1)]))\n\n\ndef main() -> None:\n    ExpenseApp().run()\n\n\n'
       'if __name__ == "__main__":\n    main()\n')
TESTS = ('from decimal import Decimal\n\nimport pytest\n\nfrom src.expense import Expense\n\n\n'
         '@pytest.mark.req("REQ-001")\ndef test_an_expense_keeps_its_amount():\n'
         '    assert Expense(Decimal("12.50")).amount == Decimal("12.50")\n')
DESIGN = {"project": "P", "classes": [
    {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"], "attributes": [{"name": "amount", "type": "Decimal"}]},
    {"id": "CLS-ExpenseApp", "name": "ExpenseApp", "layer": "ui", "traces": ["REQ-001"],
     "methods": [{"name": "run", "returns": "None"}]}],
    "components": [{"id": "CMP-StreamlitUI", "name": "Streamlit UI"}, {"id": "CMP-Domain", "name": "Domain"}],
    "deployment": [{"id": "NODE-Laptop", "name": "Laptop", "runs": ["CMP-StreamlitUI", "CMP-Domain"]}]}


def approve(manifest, name):
    manifest.start_draft(name)
    manifest.submit_for_review(name)
    manifest.approve(name)


def make_workspace(root, app=APP, run=True):
    """Requirements, design, code and tests approved (files written as if approved), and a passing P5 run."""
    workspace = Workspace.create(root / "ws", "Personal Expense Tracker")
    workspace.save_requirements(RequirementsDocument.model_validate({"project": "P", "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
         "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]}]}))
    workspace.save_design(DesignModel.model_validate(DESIGN))
    files = {"src/expense.py": EXPENSE, "src/expense_app.py": app, "tests/test_expense.py": TESTS}
    manifest = Manifest()
    for name in ("requirements", "design", "code", "tests"):
        approve(manifest, name)
    for path, content in files.items():
        (workspace.root / path).write_text(content, encoding="utf-8")
        manifest.record_file(path, file_sha256(workspace.root / path))
    workspace.save_manifest(manifest)
    if run:
        assert run_tests(workspace).status == "passed"
    return workspace


def orchestrator(workspace, baselines=False):
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), cache_dir=workspace.cache_dir)
    store = BaselineStore(workspace) if baselines else None
    return Orchestrator(workspace, AgentRunner(gateway, ToolRegistry()), baselines=store,
                        activity_log=ActivityLog(workspace.events_path))


def state(workspace):
    return workspace.load_manifest().state_of("deployment")


@pytest.fixture
def workspace(tmp_path):
    if not runner_python().is_file():            # make_workspace runs the approved tests with the runner
        pytest.skip("the runner environment is not installed")
    return make_workspace(tmp_path)


# ---------- reading the code and filling the templates (no subprocess) ----------

def test_the_entry_point_dependencies_and_environment_come_from_the_code():
    sources = {"src/expense.py": EXPENSE, "src/expense_app.py": APP,
               "src/settings.py": 'import os\nLIMIT = os.getenv("BUDGET_LIMIT", "100")\nKEY = os.environ["FX_KEY"]\n'}
    assert d.find_entry(sources)[:2] == ("src/expense_app.py", "streamlit")
    assert d.third_party_imports(sources) == {"streamlit"}
    assert d.environment_variables(sources) == ["BUDGET_LIMIT", "FX_KEY"]
    script = {"src/main.py": 'def main():\n    print("ok")\n\n\nif __name__ == "__main__":\n    main()\n'}
    assert d.find_entry(script)[:2] == ("src/main.py", "script")


def test_a_streamlit_module_that_never_starts_the_page_is_reported():
    entry, kind, problem = d.find_entry({"src/app.py": "import streamlit as st\n\n\ndef main():\n    st.title('x')\n"})
    assert entry is None and 'if __name__ == "__main__": main()' in problem


def test_the_package_is_filled_from_the_approved_code_and_design(tmp_path):
    workspace = make_workspace(tmp_path, run=False)
    files = d.build_package(workspace)
    assert set(files) == set(d.PACKAGE_FILES)
    run_sh = files[d.RUN_SH]
    assert run_sh.startswith("#!/usr/bin/env bash") and "streamlit run deploy/streamlit_app.py" in run_sh
    assert '"src/expense_app.py"' in files[d.LAUNCHER]            # the launcher runs the approved entry point
    assert '--server.address "$APP_HOST"' in run_sh and "APP_HOST:-127.0.0.1" in run_sh   # local only by default
    assert files[d.REQUIREMENTS_TXT].splitlines()[1] == f"streamlit=={d.runner_pins()['streamlit']}"
    assert "APP_PORT=8501" in files[d.ENV_EXAMPLE]
    readme = files[d.README]
    assert "REQ-001: Record an expense" in readme and "bash deploy/run.sh" in readme
    assert "Streamlit UI (CMP-StreamlitUI)" in readme and "Runs on Laptop (NODE-Laptop)" in readme
    assert d.deploy_check(workspace, files).ok


def test_deploy_check_finds_what_would_break_the_deployment(tmp_path):
    workspace = make_workspace(tmp_path, run=False)
    (workspace.root / "src/fx.py").write_text('import os\nimport pandas\nRATE = os.getenv("FX_API_KEY")\n')
    files = d.build_package(workspace)
    files[d.REQUIREMENTS_TXT] = "# nothing\n"
    files[d.ENV_EXAMPLE] = "OPENROUTER_API_KEY=sk-not-allowed\n"
    del files[d.README]
    model = workspace.load_design()
    model.deployment[0].runs.remove("CMP-Domain")
    workspace.save_design(model)
    problems = " | ".join(d.deploy_check(workspace, files).problems)
    assert "missing deployment file(s): deploy/README.md" in problems
    assert "imports pandas, which is not an allowed package" in problems
    assert "imports streamlit but deploy/requirements.txt does not list it" in problems
    assert "reads FX_API_KEY but deploy/.env.example does not list it" in problems
    assert "must not contain a value for OPENROUTER_API_KEY" in problems
    assert "component CMP-Domain (Domain) runs on no deployment node" in problems


def test_the_developer_can_call_deploy_check_as_a_tool(workspace):
    tool = d.deploy_check_tool(workspace)
    assert tool.function(d.DeployCheckArgs()) == {"ok": False, "problems": [
        "there is no deployment package yet (P6 prepares it)"]}
    d.prepare_deployment(workspace)
    assert tool.function(d.DeployCheckArgs())["ok"] is True


# ---------- the gate and the review ----------

def test_deployment_needs_approved_tests_and_a_passing_run_of_them(tmp_path):
    workspace = make_workspace(tmp_path, run=False)
    assert d.tested_code_block(workspace) == "run the approved tests in P5 Testing first"
    with pytest.raises(d.DeploymentError, match="run the approved tests in P5 Testing first"):
        d.prepare_deployment(workspace)
    manifest = workspace.load_manifest()
    manifest.start_draft("tests")                      # tests being revised: not approved
    workspace.save_manifest(manifest)
    assert d.tested_code_block(workspace) == "approve first: tests"
    assert state(workspace) is None


@needs_runner
def test_a_failing_test_run_blocks_the_deployment(tmp_path):
    workspace = make_workspace(tmp_path, run=False)
    (workspace.root / "tests/test_expense.py").write_text(TESTS.replace('Decimal("12.50")\n', 'Decimal("1")\n'))
    manifest = workspace.load_manifest()
    manifest.record_file("tests/test_expense.py", file_sha256(workspace.root / "tests/test_expense.py"))
    workspace.save_manifest(manifest)
    result = run_tests_action(workspace)                 # Run tests in P5, as the browser does
    assert result.level == "warning" and "fix the code in P4 or revise the test" in result.text
    assert "send the failures back" not in result.text   # that button exists only for proposed tests
    block = d.tested_code_block(workspace)
    assert "did not pass" in block and "fix the code in P4 or revise the test, then run the tests again" in block


@needs_runner
def test_prepare_stages_the_package_for_review_without_touching_the_workspace(workspace):
    outcome = d.prepare_deployment(workspace)
    assert (outcome.status, outcome.version, sorted(outcome.staged)) == ("in_review", 1, sorted(d.PACKAGE_FILES))
    assert state(workspace) == ArtifactState.IN_REVIEW
    assert not (workspace.root / "deploy" / "run.sh").exists()            # nothing applied before approval
    assert d.approval_block(workspace) == "run the smoke test first"
    with pytest.raises(OrchestratorError, match="cannot be approved yet: run the smoke test first"):
        orchestrator(workspace).approve("deployment")
    assert state(workspace) == ArtifactState.IN_REVIEW
    assert "runtime/" in (workspace.root / ".gitignore").read_text()


def test_the_p6_folders_are_never_writable_by_agents(workspace):
    for path in ("deploy_runs/smoke-001.json", "runtime/deployment.json"):
        with pytest.raises(WorkspaceError, match="protected"):
            workspace.stage(path, "{}")


@needs_runner
def test_a_package_that_fails_deploy_check_fails_cleanly_and_an_approved_one_stays(workspace, monkeypatch):
    real = d.build_package
    monkeypatch.setattr(d, "build_package", lambda ws: {**real(ws), d.ENV_EXAMPLE: "API_KEY=secret\n"})
    first = d.prepare_deployment(workspace)
    assert first.status == "failed" and "must not contain a value for API_KEY" in first.error
    assert state(workspace) == ArtifactState.FAILED and workspace.staged_files() == []
    monkeypatch.setattr(d, "build_package", real)
    d.prepare_deployment(workspace)
    assert d.smoke_test(workspace).status == "passed"
    orchestrator(workspace).approve("deployment")
    approved = (workspace.root / d.RUN_SH).read_text()
    monkeypatch.setattr(d, "build_package", lambda ws: {**real(ws), d.ENV_EXAMPLE: "API_KEY=secret\n"})
    again = d.prepare_deployment(workspace)
    assert again.status == "failed" and again.kept == "deployment v1 is APPROVED again, unchanged"
    assert state(workspace) == ArtifactState.APPROVED and (workspace.root / d.RUN_SH).read_text() == approved


def test_code_never_takes_the_deployment_files_in_review(workspace):
    workspace.stage(d.RUN_SH, "#!/bin/sh\n")
    assert orchestrator(workspace).staged_for("code") == []
    assert orchestrator(workspace).staged_for("deployment") == [d.RUN_SH]


# ---------- smoke test, approval and the local deployment (real processes in the sandbox) ----------

@needs_runner
def test_smoke_test_then_approval_commits_the_package_as_a_baseline(workspace):
    BaselineStore(workspace).commit_baseline("initial")
    d.prepare_deployment(workspace)
    smoke = d.smoke_test(workspace)
    assert smoke.status == "passed", smoke.checks
    names = [c.name for c in smoke.checks if c.ok]
    assert names == ["deploy_check", "starts from deploy/run.sh", "health check", "page served", "stops cleanly",
                     "page renders without errors"]
    assert "Expense Tracker" in smoke.checks[-1].detail and smoke.isolation in ("os-sandbox", "process")
    assert (workspace.root / d.SMOKE_RUNS_DIR / f"{smoke.id}.json").is_file()
    outcome = orchestrator(workspace, baselines=True).approve("deployment")
    assert state(workspace) == ArtifactState.APPROVED and outcome.baseline == 2
    assert sorted(outcome.applied) == sorted(d.PACKAGE_FILES)
    assert os.access(workspace.root / d.RUN_SH, os.X_OK)
    assert set(d.PACKAGE_FILES) <= set(BaselineStore(workspace).tracked_files())
    assert BaselineStore(workspace).changed_files(1) and not d.runtime_dir(workspace).exists()


@needs_runner
def test_a_changed_package_needs_a_new_smoke_test(workspace):
    d.prepare_deployment(workspace)
    assert d.smoke_test(workspace).status == "passed"
    (workspace.staging_dir / d.README).write_text("# edited\n")
    assert d.approval_block(workspace) == "the package or the code changed since the last smoke test: run it again"


@needs_runner
def test_an_app_that_crashes_on_its_page_fails_the_smoke_test_and_cannot_be_approved(tmp_path):
    workspace = make_workspace(tmp_path, app=APP.replace('st.title("Expense Tracker")', 'raise RuntimeError("boom")'))
    d.prepare_deployment(workspace)
    smoke = d.smoke_test(workspace)
    assert smoke.status == "failed"
    failed = [c for c in smoke.checks if not c.ok]
    assert [c.name for c in failed] == ["page renders without errors"] and "boom" in failed[0].detail
    assert "failed" in d.approval_block(workspace)
    assert state(workspace) == ArtifactState.IN_REVIEW                    # nothing approved, nothing lost


@needs_runner
def test_the_approved_app_is_launched_health_checked_and_stopped(workspace):
    d.prepare_deployment(workspace)
    d.smoke_test(workspace)
    orchestrator(workspace).approve("deployment")
    status = d.launch_local(workspace)
    try:
        deployment = status.deployment
        assert status.running and status.healthy and deployment.url.startswith("http://127.0.0.1:")
        assert d.deployment_status(workspace).healthy
        with pytest.raises(d.DeploymentError, match="already running"):
            d.launch_local(workspace)
        assert (d.runtime_dir(workspace) / "app" / "src" / "expense_app.py").is_file()
    finally:
        assert d.stop_local(workspace)
    time.sleep(0.5)
    assert not d.deployment_status(workspace).running and d._health(deployment.port) is None
    assert d.stop_local(workspace) is False
    actions = [e.action for e in ActivityLog(workspace.events_path).read() if e.artifact == "deployment"]
    assert actions[-2:] == ["deployment_launched", "deployment_stopped"]


@needs_runner
def test_a_launched_app_outlives_the_studio_process_that_started_it(workspace):
    """December 2026 browser journey: after a Studio restart P6 said the app "is no longer running". A normal
    restart (Ctrl+C) must leave the app running, and the new Studio process must recognise and stop it."""
    import subprocess
    import sys
    d.prepare_deployment(workspace)
    d.smoke_test(workspace)
    orchestrator(workspace).approve("deployment")
    launcher = ("import os, signal, sys\nfrom finagent.artifacts.workspace import Workspace\n"
                "from finagent.orchestrator import deployment as d\n"
                "status = d.launch_local(Workspace.open(sys.argv[1]))\nassert status.healthy, status\n"
                "os.killpg(os.getpgid(0), signal.SIGINT)\n")        # Ctrl+C: the terminal's whole process group
    ended = subprocess.run([sys.executable, "-c", launcher, str(workspace.root)], capture_output=True, text=True,
                           timeout=120, check=False, start_new_session=True)   # its own group, not pytest's
    assert ended.returncode != 0 and "KeyboardInterrupt" in ended.stderr     # the launcher really was interrupted
    try:
        status = d.deployment_status(workspace)                              # a new process: the restarted Studio
        assert status.running and status.healthy, status
    finally:
        assert d.stop_local(workspace)
    time.sleep(0.5)
    assert not d.deployment_status(workspace).running


@needs_runner
def test_an_app_that_never_becomes_healthy_is_stopped_and_reported(workspace, monkeypatch):
    d.prepare_deployment(workspace)
    d.smoke_test(workspace)
    orchestrator(workspace).approve("deployment")
    (workspace.root / d.RUN_SH).write_text("#!/usr/bin/env bash\n# streamlit run deploy/streamlit_app.py\nsleep 30\n")
    with pytest.raises(d.DeploymentError, match="did not become healthy within 2 s and was stopped"):
        d.launch_local(workspace, start_timeout=2)
    assert not d.deployment_status(workspace).running
    assert state(workspace) == ArtifactState.APPROVED


def test_only_an_approved_package_can_be_launched(workspace):
    with pytest.raises(d.DeploymentError, match="only an approved deployment can be used"):
        d.launch_local(workspace)


def test_a_new_code_or_tests_version_makes_the_deployment_stale(workspace):
    manifest = workspace.load_manifest()
    approve(manifest, "deployment")
    approve(manifest, "tests")                                  # tests v2 approved
    assert manifest.state_of("deployment") == ArtifactState.STALE


# ---------- the interface actions ----------

@needs_runner
def test_the_interface_actions_walk_the_whole_p6_cycle(workspace, monkeypatch):
    monkeypatch.setattr("finagent.ui.session.build_orchestrator", lambda ws: orchestrator(ws))
    monkeypatch.setattr("finagent.ui.deployment_views.build_orchestrator", lambda ws: orchestrator(ws))
    assert prepare_deployment_action(workspace).level == "success"
    smoke = smoke_test_action(workspace)
    assert smoke.level == "success" and "passed" in smoke.text
    from finagent.ui.session import approve_action
    assert approve_action(workspace, "deployment").level == "success"
    launched = launch_action(workspace)
    try:
        assert launched.level == "success" and "http://127.0.0.1:" in launched.text
        assert health_action(workspace).text.startswith("Healthy: http://127.0.0.1:")
    finally:
        assert stop_action(workspace).text == "The app was stopped."
    assert health_action(workspace).text == "The app is not running."
