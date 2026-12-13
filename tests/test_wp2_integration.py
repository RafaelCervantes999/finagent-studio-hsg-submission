"""End-to-end test of the WP2 done criterion from the blueprint:
create a workspace, generate and approve a requirements artifact, produce baseline-1.
Joins WP1 (gateway, cache, event log) and WP2 (schemas, manifest, workspace, git).
Uses a fake LLM client and real git in temporary folders; no network.
"""
import json
import shutil
from types import SimpleNamespace

import pytest

from finagent.artifacts.baseline import BaselineStore, approve_and_baseline
from finagent.artifacts.manifest import ArtifactState
from finagent.artifacts.messages import HandoffMessage
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog
from finagent.llm.gateway import LLMGateway
from finagent.llm.types import ChatMessage

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

MODEL = "deepseek/deepseek-v4.1-flash-1017"
FAKE_KEY = "test-key-123-not-real"

ANALYST_REPLY = {
    "project": "Personal Expense Tracker",
    "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "priority": "must",
         "statement": "The system shall record an expense with date, amount in CHF, category and note.",
         "acceptance": [{"given": "an empty expense list",
                         "when": "an expense of 15.49 CHF in category subscriptions is added",
                         "then": "the list shows one expense of 15.49 CHF"}]},
        {"id": "REQ-002", "title": "Budget warning", "priority": "must",
         "statement": "The system shall warn when spending in a category exceeds its monthly budget.",
         "acceptance": [{"given": "a food budget of 200.00 CHF", "when": "food spending reaches 215.50 CHF",
                         "then": "a warning shows 15.50 CHF over budget"}],
         "examples": [{"inputs": {"budget": "200.00 CHF", "spent": "215.50 CHF"},
                       "expected": {"over_budget": "15.50 CHF"}, "note": "computed with decimal_calc"}]},
        {"id": "REQ-003", "title": "Export to CSV", "priority": "could",
         "statement": "The system shall export the expenses of one month to a CSV file."},
    ],
}


class AnalystClient:
    """Fake model playing the Requirements Analyst."""

    def __init__(self):
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls += 1
        choice = SimpleNamespace(message=SimpleNamespace(content=json.dumps(ANALYST_REPLY)), finish_reason="stop")
        usage = SimpleNamespace(prompt_tokens=900, completion_tokens=400, total_tokens=1300,
                                completion_tokens_details=SimpleNamespace(reasoning_tokens=80), cost=0.0002)
        return SimpleNamespace(choices=[choice], model=MODEL, usage=usage)


class ExplodingClient:
    def __init__(self):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        raise AssertionError("replay must never call the API")


def generate_requirements(workspace, mode, client):
    """The Requirements Analyst's call, using the workspace's cache and event log."""
    gateway = LLMGateway(
        config=LLMConfig(api_key=FAKE_KEY, mode=mode),
        client=client,
        cache_dir=workspace.cache_dir,
        event_log=EventLog(workspace.events_path),
    )
    messages = [
        ChatMessage(role="system", content="You are the Requirements Analyst agent in FinAgent Studio."),
        ChatMessage(role="user", content="Idea: a personal expense tracker in CHF with monthly budgets."),
    ]
    return gateway.complete_structured(messages, RequirementsDocument, agent="requirements_analyst")


def test_wp2_done_criterion(tmp_path):
    # 1. Create a workspace
    workspace = Workspace.create(tmp_path / "s1_expense_tracker", "Personal Expense Tracker")
    store = BaselineStore(workspace)

    # 2. Generate and save a requirements artifact as a draft
    manifest = workspace.load_manifest()
    manifest.start_draft("requirements")
    workspace.save_manifest(manifest)
    result = generate_requirements(workspace, "record", AnalystClient())
    workspace.save_requirements(result.value)

    # 3. Submit for review and approve; 4. baseline-1 is created
    manifest = workspace.load_manifest()
    manifest.submit_for_review("requirements")
    workspace.save_manifest(manifest)
    baseline, made_stale = approve_and_baseline(workspace, store, "requirements")
    assert (baseline.number, made_stale) == (1, [])

    # 5. Verify approved state, files and git history
    manifest = workspace.load_manifest()
    record = manifest.artifacts["requirements"]
    assert (record.state, record.version, record.approved_version) == (ArtifactState.APPROVED, 1, 1)
    assert manifest.baseline == 1
    assert workspace.load_requirements() == result.value
    assert "## REQ-002 Budget warning" in workspace.requirements_markdown_path.read_text()

    assert [b.message for b in store.history()] == ["approve requirements v1"]
    assert store.is_clean()
    tracked = store.tracked_files()
    for path in ["requirements.json", "requirements.md", "manifest.json", "workspace.json",
                 ".gitignore", "events.jsonl"]:
        assert path in tracked, path
    assert any(path.startswith("llm_cache/") for path in tracked)
    committed = json.loads(store._run("show", "baseline-1:requirements.json"))
    assert [r["id"] for r in committed["requirements"]] == ["REQ-001", "REQ-002", "REQ-003"]

    (event,) = EventLog(workspace.events_path).read()
    assert event.agent == "requirements_analyst" and event.status == "ok"

    # The design gate is now open, and the Analyst hands over to the Designer
    assert manifest.inputs_approved("design")
    handoff = HandoffMessage(
        sender="requirements_analyst", recipient="designer", intent="artifact_ready",
        refs=["requirements", *result.value.ids()],
        reason="Requirements v1 approved at baseline-1",
        payload={"version": 1, "baseline": 1},
    )
    assert HandoffMessage.model_validate_json(handoff.to_json()) == handoff


def test_recorded_requirements_replay_from_the_workspace_cache(tmp_path):
    workspace = Workspace.create(tmp_path / "s1_expense_tracker", "Personal Expense Tracker")
    recorded = generate_requirements(workspace, "record", AnalystClient())
    replayed = generate_requirements(workspace, "replay", ExplodingClient())
    assert replayed.value == recorded.value
    assert replayed.attempts[0].from_cache is True
    