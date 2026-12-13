"""Retrying a failed phase, and refusing overlapping runs of the same phase.

Regression for "code: cannot go from FAILED to FAILED": two runs of the code phase overlapped
(Streamlit's fastReruns starts a new script run while the previous one is still waiting for the
model). The first run recorded FAILED; the second then tried FAILED -> FAILED.
Real workspace and agent specs, scripted model; no network calls."""
import json
import os
import threading
from types import SimpleNamespace

import pytest

from finagent.agents.definitions import ARTIFACT_MAX_TOKENS
from finagent.agents.runner import AgentRunner
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.orchestrator import Orchestrator, OrchestratorError
from finagent.orchestrator.run_lock import RunLocked, lock_path, run_lock
from finagent.tools.registry import ToolRegistry

EMPTY = ("", "length")                               # the model ran out of room before any content
CODE_RESULT = {"action": "final", "summary": "one module",
               "result": {"files": [{"path": "src/expense.py", "content": "class Expense:\n    pass\n"}]}}


class ScriptedClient:
    """Returns (content, finish_reason) replies in order; optionally waits before answering."""

    def __init__(self, replies, gate=None, entered=None):
        self.replies = [(json.dumps(r), "stop") if isinstance(r, dict) else r for r in replies]
        self.calls = 0
        self.gate, self.entered = gate, entered
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls += 1
        if self.entered is not None:
            self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(10), "test gate was never released"
        content, finish = self.replies.pop(0)
        choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish)
        return SimpleNamespace(choices=[choice], model="m", usage=None)


def approve(manifest, name):
    manifest.start_draft(name)
    manifest.submit_for_review(name)
    manifest.approve(name)


def make_workspace(root, slug="s1"):
    workspace = Workspace.create(root / slug, "Personal Expense Tracker")
    workspace.save_requirements(RequirementsDocument.model_validate({"project": "P", "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense.",
         "acceptance": [{"given": "no expenses", "when": "one is added", "then": "it is listed"}]}]}))
    workspace.save_design(DesignModel.model_validate({"project": "P", "classes": [
        {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"]}]}))
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    workspace.save_manifest(manifest)
    return workspace


def orchestrator(workspace, client):
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir, event_log=EventLog(workspace.events_path))
    activity = ActivityLog(workspace.events_path)
    return Orchestrator(workspace, AgentRunner(gateway, ToolRegistry(), activity), activity_log=activity)


def state(workspace, name="code"):
    return workspace.load_manifest().state_of(name)


def fail_decisions(workspace):
    return [e for e in ActivityLog(workspace.events_path).read() if e.event == "decision" and e.action == "fail"]


@pytest.fixture
def workspace(tmp_path):
    return make_workspace(tmp_path)


# ---------- retry after a finished failed run ----------

def test_a_failed_code_phase_can_be_retried_successfully(workspace):
    # high -> medium -> low (the output limit is already the provider's maximum): three attempts, then a clear failure
    failed = orchestrator(workspace, ScriptedClient([EMPTY, EMPTY, EMPTY])).run_phase("code")
    assert failed.status == "failed"
    assert failed.error == ("step 1: No valid JSON after 3 attempt(s): the model used its whole output budget "
                            f"({ARTIFACT_MAX_TOKENS} tokens) for reasoning and returned no answer.")
    assert state(workspace) == ArtifactState.FAILED and workspace.staged_files() == []

    retry = orchestrator(workspace, ScriptedClient([CODE_RESULT])).run_phase("code")
    assert (retry.status, retry.version, retry.staged) == ("in_review", 1, ["src/expense.py"])
    assert state(workspace) == ArtifactState.IN_REVIEW
    assert workspace.load_manifest().artifacts["code"].failure_reason is None
    assert state(workspace, "requirements") == state(workspace, "design") == ArtifactState.APPROVED
    assert not lock_path(workspace.root, "code").exists()


def test_a_second_failure_is_recorded_without_a_transition_error(workspace):
    orchestrator(workspace, ScriptedClient([EMPTY, EMPTY])).run_phase("code")
    second = orchestrator(workspace, ScriptedClient([EMPTY, EMPTY])).run_phase("code")
    assert second.status == "failed" and state(workspace) == ArtifactState.FAILED
    assert len(fail_decisions(workspace)) == 2                       # both attempts stay traceable
    assert workspace.staged_files() == []                            # nothing misleading was staged
    assert state(workspace, "design") == ArtifactState.APPROVED


# ---------- overlapping runs ----------

def test_an_overlapping_run_is_refused_and_cannot_corrupt_the_first(workspace):
    gate, entered = threading.Event(), threading.Event()
    first_client = ScriptedClient([EMPTY, EMPTY], gate=gate, entered=entered)
    outcome = {}
    first = threading.Thread(target=lambda: outcome.setdefault(
        "first", orchestrator(workspace, first_client).run_phase("code")))
    first.start()
    assert entered.wait(10)                                          # the first run is waiting for the model

    second_client = ScriptedClient([CODE_RESULT])
    with pytest.raises(OrchestratorError, match="another run of this phase is still in progress"):
        orchestrator(workspace, second_client).run_phase("code")
    assert second_client.calls == 0                                  # the refused run never called the model

    gate.set()
    first.join(10)
    assert outcome["first"].status == "failed" and state(workspace) == ArtifactState.FAILED
    assert len(fail_decisions(workspace)) == 1 and workspace.staged_files() == []
    assert not lock_path(workspace.root, "code").exists()

    retry = orchestrator(workspace, ScriptedClient([CODE_RESULT])).run_phase("code")
    assert retry.status == "in_review"


def test_the_lock_is_released_when_a_run_raises(workspace, monkeypatch):
    runner_orchestrator = orchestrator(workspace, ScriptedClient([]))

    def broken_context(*args, **kwargs):
        raise RuntimeError("context failure")

    monkeypatch.setattr(runner_orchestrator, "_context", broken_context)
    with pytest.raises(RuntimeError, match="context failure"):
        runner_orchestrator.run_phase("code")
    assert not lock_path(workspace.root, "code").exists()
    assert orchestrator(workspace, ScriptedClient([CODE_RESULT])).run_phase("code").status == "in_review"


def test_different_phases_and_workspaces_do_not_block_each_other(tmp_path):
    alpha = make_workspace(tmp_path, "a_alpha")
    beta = make_workspace(tmp_path, "b_beta")
    with run_lock(alpha.root, "code"):
        assert orchestrator(beta, ScriptedClient([CODE_RESULT])).run_phase("code").status == "in_review"
        with run_lock(alpha.root, "tests"):
            pass                                                     # another phase of alpha is free
        with pytest.raises(RunLocked):
            with run_lock(alpha.root, "code"):
                pass


# ---------- the lock file itself ----------

def test_stale_locks_from_finished_processes_are_taken_over(workspace):
    path = lock_path(workspace.root, "code")
    path.write_text(json.dumps({"pid": 2 ** 22 + 12345, "token": "old", "started_at": 0}))
    assert orchestrator(workspace, ScriptedClient([CODE_RESULT])).run_phase("code").status == "in_review"
    assert not path.exists()


def test_a_live_lock_is_never_removed_by_someone_else(workspace):
    path = lock_path(workspace.root, "code")
    with run_lock(workspace.root, "code"):
        held = path.read_text()
        with pytest.raises(RunLocked):
            with run_lock(workspace.root, "code"):
                pass
        assert path.read_text() == held                              # the refused attempt left it alone
    assert not path.exists()


def test_the_lock_file_stays_out_of_git_and_out_of_the_proposal(workspace):
    path = lock_path(workspace.root, "code")
    assert path.parent == workspace.root and path.name.endswith(".tmp")
    assert "*.tmp" in (workspace.root / ".gitignore").read_text().splitlines()
    with run_lock(workspace.root, "code"):
        assert workspace.staged_files() == []
        assert json.loads(path.read_text())["pid"] == os.getpid()
        