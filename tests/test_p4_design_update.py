"""P4 after the design changed under approved code: the code is STALE and every planned module is approved, so
Generate next module, Submit and Reopen are all unavailable. The developer must be able to send the modules of the
changed design back to the Developer (no model call), regenerate and accept them, and approve the new code version.

Bug found in a real run (ben_p1_p3_test): requirements v3 -> design v2 approved -> P4 "Needs update" with no action.
Real workspace, manifest, orchestrator, git baselines and module generator; scripted model, no network."""
import json
import shutil
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.module_generation import ModuleGenerator
from finagent.orchestrator.orchestrator import Orchestrator
from finagent.ui import session
from finagent.ui.modules import design_update, module_progress, revise_for_design_action, submit_code_action
from tests.test_p5_test_run import SERVICE, ScriptedClient, final, make_workspace, runner

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

APP = Path(__file__).resolve().parents[1] / "app.py"
SERVICE_PATH = "src/expense_service.py"
SERVICE_V2 = SERVICE.replace("        self.expenses.append(expense)\n",
                             "        if expense.amount < 0:\n            raise ValueError(\"negative amount\")\n"
                             "        self.expenses.append(expense)\n")


def orchestrator(workspace, client=None):
    activity = ActivityLog(workspace.events_path)
    return Orchestrator(workspace, runner(workspace, client), baselines=BaselineStore(workspace),
                        activity_log=activity)


def change_design(workspace):
    """Approve design v2 in which only CLS-ExpenseService changed: the approved code v1 becomes STALE."""
    model = json.loads(workspace.design_path.read_text())
    model.pop("version", None)
    service = next(c for c in model["classes"] if c["id"] == "CLS-ExpenseService")
    service["methods"][0]["description"] = "Raises ValueError for a negative amount."
    manifest = workspace.load_manifest()
    manifest.start_draft("design")
    workspace.save_manifest(manifest)
    workspace.stage("design/model.json", json.dumps(model))
    manifest = workspace.load_manifest()
    manifest.submit_for_review("design")
    workspace.save_manifest(manifest)
    orchestrator(workspace).approve("design")


@pytest.fixture
def stale(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    workspace = make_workspace(tmp_path / "workspaces")      # requirements, design v1 and code v1 approved
    BaselineStore(workspace).commit_baseline("approve code v1")
    change_design(workspace)
    yield workspace
    session.set_client_factory(None)


def test_the_dead_end_is_recognised_and_the_changed_class_is_suggested(stale):
    manifest = stale.load_manifest()
    assert manifest.state_of("code") == ArtifactState.STALE and manifest.blocking_inputs("code") == []
    progress = module_progress(stale)
    assert progress.complete and not progress.accepted and not progress.reopenable   # the dead end itself

    update = design_update(stale)
    assert update is not None
    assert (update.built_on, update.current) == (1, 2)
    assert set(update.modules) == {"src/category.py", "src/expense.py", SERVICE_PATH}
    assert list(update.changed) == [SERVICE_PATH]                                    # only its class changed
    assert "CLS-ExpenseService" in update.changed[SERVICE_PATH]


def test_no_design_update_while_the_code_is_current(tmp_path):
    workspace = make_workspace(tmp_path / "workspaces")
    assert design_update(workspace) is None


def test_sending_modules_back_makes_no_model_call_and_reopens_only_them(stale):
    client = ScriptedClient()
    session.set_client_factory(lambda: client)
    result = revise_for_design_action(stale, [SERVICE_PATH], "Keep add() small.")
    assert result.level == "success", result.text
    assert client.calls == []                                                       # no AI request yet
    assert stale.load_manifest().state_of("code") == ArtifactState.DRAFT
    progress = module_progress(stale)
    assert progress.needs_changes == [SERVICE_PATH]
    assert set(progress.approved) == {"src/category.py", "src/expense.py"}          # the others stay approved
    assert design_update(stale) is None                                             # the revision is open now


def test_choosing_no_module_is_refused(stale):
    result = revise_for_design_action(stale, [], "")
    assert result.level == "error"
    assert stale.load_manifest().state_of("code") == ArtifactState.STALE


def test_the_revised_code_is_approved_on_the_new_design(stale):
    assert revise_for_design_action(stale, [SERVICE_PATH]).level == "success"
    activity = ActivityLog(stale.events_path)
    generator = ModuleGenerator(stale, runner(stale, ScriptedClient([final(SERVICE_PATH, SERVICE_V2)])), activity)
    outcome = generator.regenerate_module(SERVICE_PATH)
    assert outcome.status == "staged", outcome.error
    generator.accept_module(SERVICE_PATH)
    assert submit_code_action(stale).level == "success"
    orchestrator(stale).approve("code")
    record = stale.load_manifest().artifacts["code"]
    assert (record.state, record.version, record.based_on["design"]) == (ArtifactState.APPROVED, 2, 2)
    assert "negative amount" in (stale.root / SERVICE_PATH).read_text()


# ---------- in the real app.py ----------

def open_p4():
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.run()
    app.radio(key="phase").set_value("P4").run()
    assert not app.exception
    return app


def test_p4_offers_the_revision_for_the_design_update(stale):
    session.set_client_factory(lambda: ScriptedClient())
    app = open_p4()
    keys = {b.key for b in app.button}
    assert "p4_design_revise" in keys
    assert app.multiselect(key="comment_p4_design_modules").value == [SERVICE_PATH]  # the changed class's module

    app.button(key="p4_design_revise").click().run()
    assert not app.exception
    assert stale.load_manifest().state_of("code") == ArtifactState.DRAFT
    assert "regenerate_module" in {b.key for b in app.button}                       # the existing P4 flow resumes
    assert "p4_design_revise" not in {b.key for b in app.button}


def test_p4_does_not_offer_it_for_current_code(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    make_workspace(tmp_path / "workspaces")
    app = open_p4()
    assert "p4_design_revise" not in {b.key for b in app.button}
