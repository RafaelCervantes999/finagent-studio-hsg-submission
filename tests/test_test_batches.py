"""P5 at scale: the Tester writes the suite in batches of related requirements (professor C6: "it holds up when the
project grows ... where it breaks, the limits are identified").

A real medium run (21 modules) exhausted the Tester's whole answer budget in one reply. Raising the ceiling only
moved the limit. Now the requirements are split deterministically into batches by use case (a batch never splits a
use case unless it alone is too large); the Tester runs once per batch with only that batch's requirements; every
batch is validated (requirement tags of its own batch only, no file another batch wrote, no test defined twice);
completed batches are kept, so a failed or truncated batch is retried alone; and only the complete merged suite is
staged, once, for the developer's review. A project small enough for one batch runs exactly as before."""
import json

import pytest

from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator import test_batches as tb
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.code_assembly import submit_code_proposal
from finagent.orchestrator.module_generation import ModuleGenerator
from tests.test_p5_test_run import MODULES, ScriptedClient, approve, final, orchestrator, runner

IDS = [f"REQ-{i:03d}" for i in range(1, 10)]
USE_CASES = [("UC-01", IDS[0:3]), ("UC-02", IDS[3:5]), ("UC-03", IDS[5:8])]          # REQ-009: no use case
EXPECTED = [IDS[0:3], IDS[3:5], IDS[5:9]]                                             # with at most 4 per batch


def requirements():
    return RequirementsDocument.model_validate({"project": "P", "requirements": [
        {"id": i, "title": f"Requirement {i}", "statement": f"The system shall do {i}.",
         "acceptance": [{"given": "a", "when": "b", "then": "c"}]} for i in IDS]})


def design():
    return DesignModel.model_validate({
        "project": "P", "actors": [{"id": "ACT-User", "name": "User"}],
        "use_cases": [{"id": u, "name": f"Use case {u}", "actors": ["ACT-User"], "traces": r} for u, r in USE_CASES],
        "classes": [
            {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": IDS,
             "methods": [{"name": "add", "params": [{"name": "expense", "type": "Expense"}], "returns": "None"}]},
            {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
             "attributes": [{"name": "amount", "type": "Decimal"}, {"name": "category", "type": "Category"}]},
            {"id": "CLS-Category", "name": "Category", "kind": "enum", "values": ["FOOD", "RENT"],
             "traces": ["REQ-001"]}]})


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(tb, "MAX_BATCH_REQUIREMENTS", 4)
    ws = Workspace.create(tmp_path / "s1", "P")
    ws.save_requirements(requirements())
    ws.save_design(design())
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    ws.save_manifest(manifest)
    activity = ActivityLog(ws.events_path)
    for path, content in MODULES.items():
        generator = ModuleGenerator(ws, runner(ws, ScriptedClient([final(path, content)])), activity)
        generator.generate_next()
        generator.accept_module(path)
    submit_code_proposal(ws)
    orchestrator(ws).approve("code")
    return ws


def batch_reply(number, ids, path=None, extra="", tags=None):
    tests = "".join(f'@pytest.mark.req("{t}")\ndef test_{t.replace("-", "_").lower()}():\n    assert True\n\n\n'
                    for t in (tags or ids))
    return {"action": "final", "summary": f"batch {number}", "result": {
        "files": [{"path": path or f"tests/test_batch_{number}.py", "content": "import pytest\n\n\n" + tests + extra}],
        "covers": list(ids)}}


def user_context(call):
    return [m["content"] for m in call["messages"] if m["role"] == "user"][0]


def staged_tests(ws):
    return sorted(p for p in ws.staged_files() if p.startswith("tests/"))


# ---------- the plan ----------

def test_batches_follow_the_use_cases_and_are_deterministic():
    plan = tb.plan_batches(requirements(), design(), max_requirements=4)
    assert [b.requirement_ids for b in plan] == EXPECTED
    assert [b.id for b in plan] == ["B01", "B02", "B03"]
    assert plan == tb.plan_batches(requirements(), design(), max_requirements=4)


def test_a_use_case_larger_than_a_batch_is_split_and_a_small_project_is_one_batch():
    plan = tb.plan_batches(requirements(), design(), max_requirements=2)
    assert all(len(b.requirement_ids) <= 2 for b in plan)
    assert [r for b in plan for r in b.requirement_ids] == IDS                       # each requirement exactly once
    assert len(tb.plan_batches(requirements(), design(), max_requirements=20)) == 1


# ---------- running the batches ----------

def test_the_tester_runs_once_per_batch_and_one_merged_suite_is_staged(workspace):
    client = ScriptedClient([batch_reply(n + 1, ids) for n, ids in enumerate(EXPECTED)])
    outcome = orchestrator(workspace, client).run_phase("tests")
    assert outcome.status == "in_review", outcome.error
    assert len(client.calls) == 3
    for n, (call, ids) in enumerate(zip(client.calls, EXPECTED)):
        context = user_context(call)
        assert f"Batch {n + 1} of 3" in context
        assert all(i in context for i in ids)
        assert all(f'"id": "{i}"' in context for i in ids)
        assert all(f'"id": "{i}"' not in context for i in IDS if i not in ids)   # only this batch's requirements
    assert staged_tests(workspace) == ["tests/test_batch_1.py", "tests/test_batch_2.py", "tests/test_batch_3.py"]
    assert workspace.load_manifest().state_of("tests") == ArtifactState.IN_REVIEW
    assert not (workspace.staging_dir / tb.BATCH_DIR).exists()                      # progress is cleared


def test_a_failed_batch_is_retried_alone_and_nothing_partial_is_staged(workspace):
    client = ScriptedClient([batch_reply(1, EXPECTED[0]), "not json at all"])
    outcome = orchestrator(workspace, client).run_phase("tests")
    assert outcome.status == "failed" and "Batch 2 of 3" in outcome.error
    assert "1 completed batch" in outcome.error
    assert staged_tests(workspace) == []                                            # never a partial suite
    assert workspace.load_manifest().state_of("tests") != ArtifactState.IN_REVIEW

    retry = ScriptedClient([batch_reply(2, EXPECTED[1]), batch_reply(3, EXPECTED[2])])
    outcome = orchestrator(workspace, retry).run_phase("tests")
    assert outcome.status == "in_review", outcome.error
    assert len(retry.calls) == 2                                                    # batch 1 was not run again
    assert "Batch 2 of 3" in user_context(retry.calls[0])
    assert len(staged_tests(workspace)) == 3


def test_completed_batches_are_not_reused_when_the_inputs_changed(workspace):
    orchestrator(workspace, ScriptedClient([batch_reply(1, EXPECTED[0]), "broken"])).run_phase("tests")
    document = requirements()
    changed = document.requirements[0].model_copy(update={"statement": "The system shall do something else."})
    workspace.save_requirements(document.model_copy(update={"requirements": [changed, *document.requirements[1:]]}))
    client = ScriptedClient([batch_reply(n + 1, ids) for n, ids in enumerate(EXPECTED)])
    assert orchestrator(workspace, client).run_phase("tests").status == "in_review"
    assert len(client.calls) == 3


@pytest.mark.parametrize("reply, problem", [
    (batch_reply(2, EXPECTED[1], tags=["REQ-004", "REQ-001"]), "REQ-001"),            # a requirement of batch 1
    (batch_reply(2, EXPECTED[1], path="tests/test_batch_1.py"), "tests/test_batch_1.py"),   # batch 1's file
    (batch_reply(2, EXPECTED[1], extra='@pytest.mark.req("REQ-004")\ndef test_req_004():\n    assert True\n'),
     "test_req_004"),                                                                # defined twice
])
def test_an_invalid_batch_is_refused_and_the_others_are_kept(workspace, reply, problem):
    client = ScriptedClient([batch_reply(1, EXPECTED[0]), reply])
    outcome = orchestrator(workspace, client).run_phase("tests")
    assert outcome.status == "failed" and problem in outcome.error and "Batch 2 of 3" in outcome.error
    assert staged_tests(workspace) == []
    progress = json.loads((workspace.staging_dir / tb.BATCH_DIR / "progress.json").read_text(encoding="utf-8"))
    assert list(progress["done"]) == ["B01"]


def test_a_targeted_tester_run_is_never_batched(workspace):
    client = ScriptedClient([batch_reply(1, ["REQ-004"])])
    outcome = orchestrator(workspace, client).run_phase("tests", requirement_ids=["REQ-004"])
    assert outcome.status == "in_review" and len(client.calls) == 1
    assert "Batch 1 of" not in user_context(client.calls[0])
