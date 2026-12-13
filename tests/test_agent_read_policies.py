"""read_artifact per agent: each agent keeps the access its workflow needs; the Tester keeps its stricter boundary.

Real workspace, manifest, registry and agent runner; scripted model, no network."""
import json

import pytest

from finagent.agents.definitions import agent_spec
from finagent.agents.runner import AgentRunner, AgentSpec
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.agent_tools import (
    IMPLEMENTATION_REFUSED,
    READ_POLICIES,
    ArtifactReadError,
    read_artifact,
    register_agent_tools,
)
from finagent.orchestrator.test_run import runner_python
from finagent.tools.registry import ToolRegistry
from tests.test_p5_test_run import TEST_PATH, ScriptedClient, make_workspace, propose_tests

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

ANALYST, DESIGNER, COORDINATOR, TESTER = (READ_POLICIES[a] for a in (
    "requirements_analyst", "designer", "change_coordinator", "tester"))
BODY = "self.expenses.append(expense)"
NEW_REQUIREMENT = {"id": "REQ-004", "title": "Budget alert", "statement": "The system shall warn over budget.",
                   "acceptance": [{"given": "a budget of 100", "when": "120 is spent", "then": "a warning shows"}]}
SEQUENCE = "@startuml\nactor User\nUser -> ExpenseService: add(expense)\n@enduml\n"


def draft(workspace, artifact):
    manifest = workspace.load_manifest()
    manifest.start_draft(artifact)
    workspace.save_manifest(manifest)


def draft_requirements(workspace):
    draft(workspace, "requirements")
    document = json.loads(workspace.requirements_path.read_text())
    document["requirements"].append(NEW_REQUIREMENT)
    workspace.stage("requirements.json", json.dumps(document))


def draft_design(workspace):
    draft(workspace, "design")
    model = json.loads(workspace.design_path.read_text())
    model["use_cases"] = [{"id": "UC-01", "name": "Record expense", "traces": ["REQ-001"]}]
    model["classes"].append({"id": "CLS-Budget", "name": "Budget", "layer": "domain", "traces": ["REQ-001"],
                             "methods": [{"name": "remaining", "params": [], "returns": "Decimal"}]})
    model["behavior"] = [{"id": "SEQ-UC-01", "kind": "sequence", "use_case": "UC-01",
                          "file": "design/behavior/seq_uc01.puml", "traces": ["REQ-001"]}]
    workspace.stage("design/model.json", json.dumps(model))
    workspace.stage("design/behavior/seq_uc01.puml", SEQUENCE)


@pytest.fixture
def approved(tmp_path):
    return propose_tests(make_workspace(tmp_path))


# ---------- Requirements Analyst ----------

def test_the_analyst_reads_its_requirements_draft_which_the_tester_may_not(approved):
    draft_requirements(approved)
    read = read_artifact(approved, ref="REQ-004", policy=ANALYST)
    assert (read["from"], read["requirement"]["title"]) == ("draft", "Budget alert")
    assert read_artifact(approved, "requirements", policy=ANALYST)["requirements"][-1] == "REQ-004 [must] Budget alert"
    with pytest.raises(ArtifactReadError, match="the requirements are not approved \\(state: DRAFT\\); the Tester"):
        read_artifact(approved, ref="REQ-001", policy=TESTER)


def test_the_analyst_reads_a_first_draft_before_anything_is_approved(tmp_path):
    workspace = Workspace.create(tmp_path / "new", "New")
    draft(workspace, "requirements")
    workspace.stage("requirements.json", json.dumps({"project": "New", "requirements": [NEW_REQUIREMENT]}))
    assert read_artifact(workspace, ref="REQ-004", policy=ANALYST)["from"] == "draft"
    index = read_artifact(workspace, policy=ANALYST)
    assert index == {"kinds": ["requirement", "use_case", "design"], "requirements": ["REQ-004"]}


@pytest.mark.parametrize("kind, ref", [("test", TEST_PATH), ("class", "CLS-Expense"), (None, "src/expense.py")])
def test_the_analyst_reads_no_tests_interfaces_or_code(approved, kind, ref):
    with pytest.raises(ArtifactReadError) as refused:
        read_artifact(approved, kind, ref, policy=ANALYST)
    assert "the Requirements Analyst cannot read" in str(refused.value) or IMPLEMENTATION_REFUSED in str(refused.value)


# ---------- Designer ----------

def test_the_designer_reads_its_design_draft_and_interfaces_from_the_design(approved):
    draft_design(approved)
    budget = read_artifact(approved, ref="CLS-Budget", policy=DESIGNER)
    assert budget["signatures_from"] == "draft design"
    assert "def remaining(self) -> Decimal: ..." in budget["signatures"]
    service = read_artifact(approved, ref="CLS-ExpenseService", policy=DESIGNER)
    assert "def add(self, expense: Expense) -> None: ..." in service["signatures"] and BODY not in str(service)
    diagram = read_artifact(approved, ref="SEQ-UC-01", policy=DESIGNER)
    assert (diagram["from"], diagram["content"]) == ("draft", SEQUENCE)
    assert read_artifact(approved, ref="UC-01", policy=DESIGNER)["use_case"]["name"] == "Record expense"
    assert read_artifact(approved, ref="REQ-002", policy=DESIGNER)["from"] == "approved"
    with pytest.raises(ArtifactReadError, match="the design is not approved"):
        read_artifact(approved, ref="CLS-Budget", policy=TESTER)               # the Tester never sees the draft


def test_the_designer_reads_approved_requirements_only_and_no_tests(approved):
    draft_requirements(approved)
    with pytest.raises(ArtifactReadError, match="the Designer reads the approved requirements only"):
        read_artifact(approved, ref="REQ-001", policy=DESIGNER)
    with pytest.raises(ArtifactReadError, match="the Designer cannot read test artifacts"):
        read_artifact(approved, ref=TEST_PATH, policy=DESIGNER)


# ---------- Change Coordinator ----------

def test_the_coordinator_reads_drafts_tests_and_signatures_but_no_bodies(approved):
    draft_requirements(approved)
    assert read_artifact(approved, ref="REQ-004", policy=COORDINATOR)["from"] == "draft"
    assert read_artifact(approved, ref="CLS-ExpenseService", policy=COORDINATOR)["signatures_from"] == \
        "approved code, bodies hidden"
    assert read_artifact(approved, ref=TEST_PATH, policy=COORDINATOR)["from"] == "proposal"
    for kind, ref in ((None, "src/expense_service.py"), ("code", "CLS-ExpenseService")):
        with pytest.raises(ArtifactReadError, match="implementation source is not available"):
            read_artifact(approved, kind, ref, policy=COORDINATOR)


# ---------- each agent gets its own version through the registry and the runner ----------

def test_the_registry_gives_each_agent_its_own_read_artifact(approved):
    draft_requirements(approved)
    tools = register_agent_tools(ToolRegistry(), approved)
    assert tools.run("read_artifact", {"id": "REQ-004"}, agent="requirements_analyst").output["from"] == "draft"
    tester = tools.run("read_artifact", {"id": "REQ-004"}, agent="tester")
    assert not tester.ok and "not approved" in tester.error
    assert tools.run("read_artifact", {"id": "REQ-004"}, agent="developer").error == \
        "unknown tool 'read_artifact' for developer"
    assert tools.run("read_trace", {}, agent="designer").ok is False
    assert set(tools.describe(["read_artifact", "read_trace", "run_tests"])) == {"read_artifact", "read_trace",
                                                                                "run_tests"}


@pytest.mark.parametrize("agent, expected", [("designer", "draft design"), ("tester", "approved code, bodies hidden")])
def test_the_runner_calls_the_version_of_the_running_agent(approved, agent, expected):
    if agent == "designer":
        draft_design(approved)
    client = ScriptedClient([{"action": "tool", "tool": "read_artifact", "args": {"id": "CLS-ExpenseService"},
                              "why": "check the interface"},
                             {"action": "final", "summary": "done", "result": {}}])
    activity = ActivityLog(approved.events_path)
    runner = AgentRunner(LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                                    cache_dir=approved.cache_dir),
                         register_agent_tools(ToolRegistry(), approved, activity), activity)
    result = runner.run(AgentSpec(name=agent, system_prompt="x", tools=("read_artifact",)), "Look.")
    assert result.status == "final"
    observation = client.calls[1]["messages"][-1]["content"]
    assert f'"signatures_from": "{expected}"' in observation and BODY not in observation


def test_every_agent_that_lists_read_artifact_has_a_policy():
    listed = {name for name in ("requirements_analyst", "designer", "developer", "tester", "change_coordinator")
              if "read_artifact" in agent_spec(name).tools}
    assert listed == set(READ_POLICIES)
