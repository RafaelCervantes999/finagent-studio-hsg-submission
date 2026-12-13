"""Downstream updates after a corrected requirement: the Designer updates P2, the affected approved modules go back
to the Developer in P4, reuse needs an explicit confirmation, and P5 stays stale until a current run.

Real workspace, manifest, orchestrator, module generator and runner environment; scripted model, no network."""
import json

import pytest

from finagent.artifacts.manifest import ArtifactState
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.code_assembly import AssemblyError, check_assembly, submit_code_proposal
from finagent.orchestrator.module_generation import ModuleGenerator, ModuleGenerationError, retiring_modules
from finagent.orchestrator.orchestrator import OrchestratorError
from finagent.orchestrator.requirement_fixes import (
    RequirementCorrectionError,
    affected_modules,
    design_approval_block,
    design_scope,
    downstream_steps,
    keep_unchanged,
    obsolete_code,
    pending_downstream,
    revise_modules,
    sync_requirement_changes,
    update_design,
)
from finagent.orchestrator.test_fixes import fix_records
from finagent.orchestrator.test_run import (
    TestRunError,
    latest_run,
    resubmit_stale_tests,
    run_freshness,
    run_tests,
    runner_python,
)
from tests.test_p5_requirement_fix import FAILING_ID, change, corrected_and_approved, diagnosed  # noqa: F401
from tests.test_p5_test_run import EXPENSE, SERVICE, ScriptedClient, final, orchestrator, runner

pytestmark = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

SERVICE_PATH = "src/expense_service.py"
SERVICE_FIXED = SERVICE.replace(
    "    def add(self, expense: Expense) -> None:\n",
    "    def add(self, expense: Expense) -> None:\n        if expense.amount < 0:\n"
    "            raise ValueError(\"a negative amount is refused\")\n")


def design_reply(workspace, category_values=None, new_class=False, drop_category=False):
    """The approved design with add() described for REQ-002; optionally an unrelated change, a new class, or
    CLS-Category removed (Expense then keeps its category as a plain string)."""
    model = json.loads(workspace.design_path.read_text())
    model.pop("version", None)
    if drop_category:
        model["classes"] = [c for c in model["classes"] if c["id"] != "CLS-Category"]
        for c in model["classes"]:
            for attribute in c["attributes"]:
                if attribute["type"] == "Category":
                    attribute["type"] = "str"
    classes = {c["id"]: c for c in model["classes"]}
    classes["CLS-ExpenseService"]["methods"][0].update(
        description="Raises ValueError for a negative amount.", traces=["REQ-002"])
    if category_values:
        classes["CLS-Category"]["values"] = category_values
    if new_class:
        model["classes"].append({"id": "CLS-AmountPolicy", "name": "AmountPolicy", "traces": ["REQ-002"],
                                 "methods": [{"name": "check", "params": [{"name": "amount", "type": "Decimal"}],
                                              "returns": "None"}]})
    return {"action": "final", "summary": "design update",
            "result": {"model": model, "rationale": "add() refuses negative amounts."}}


def state(workspace, artifact):
    return workspace.load_manifest().artifacts[artifact]


def steps(workspace):
    return {s.artifact: s for s in downstream_steps(workspace, pending_downstream(workspace))}


def files(workspace, prefix="src/"):
    return {p: r.sha256 for p, r in workspace.load_manifest().files.items() if p.startswith(prefix)}


# ---------- P2: the Designer updates only what the requirement needs ----------

def test_the_designer_updates_the_design_with_the_change_brief(diagnosed):
    corrected_and_approved(diagnosed)
    client = ScriptedClient([design_reply(diagnosed)])
    outcome = update_design(diagnosed, orchestrator(diagnosed, client))
    assert outcome.status == "in_review" and state(diagnosed, "design").state == ArtifactState.IN_REVIEW
    request = "\n".join(m["content"] for m in client.calls[0]["messages"])
    for text in ("Requirement REQ-002 was corrected", "raising ValueError", "Design elements tracing it: "
                 "CLS-ExpenseService", "keep every other element exactly as it is"):
        assert text in request
    record = pending_downstream(diagnosed)
    assert design_scope(diagnosed, record) == []                                 # only the traced class changed
    assert steps(diagnosed)["design"].step == "in_progress"
    with pytest.raises(RequirementCorrectionError, match="the design cannot be updated now"):
        update_design(diagnosed, orchestrator(diagnosed))
    with pytest.raises(RequirementCorrectionError, match=r"cannot be kept now: it is being updated in P2 \(IN_REVIEW\)"):
        keep_unchanged(diagnosed, orchestrator(diagnosed), "design", True)

    orchestrator(diagnosed).approve("design")
    design = steps(diagnosed)["design"]
    assert (design.step, design.kept, design.note) == ("done", False, "updated and approved as v2")
    assert steps(diagnosed)["code"].step == "choose"
    assert affected_modules(diagnosed, record) == {SERVICE_PATH: "CLS-ExpenseService traces REQ-002"}
    events = [e.action for e in ActivityLog(diagnosed.events_path).read()]
    assert "design_update_requested" in events


def test_an_unrelated_design_change_is_flagged_and_its_module_is_offered(diagnosed):
    corrected_and_approved(diagnosed)
    update_design(diagnosed, orchestrator(diagnosed, ScriptedClient([design_reply(diagnosed, ["FOOD", "RENT",
                                                                                              "TRAVEL"])])))
    record = pending_downstream(diagnosed)
    scope = design_scope(diagnosed, record)
    assert len(scope) == 1 and "Category" in scope[0]                           # shown to the reviewer in P2
    assert design_approval_block(diagnosed) == ("REQ-002", scope)
    with pytest.raises(OrchestratorError, match="also changes elements that do not trace REQ-002: Category"):
        orchestrator(diagnosed).approve("design")                               # never without a confirmation
    assert state(diagnosed, "design").state == ArtifactState.IN_REVIEW
    orchestrator(diagnosed).approve("design", confirmed_scope=True)
    confirmed = [e for e in ActivityLog(diagnosed.events_path).read() if e.action == "design_scope_confirmed"]
    assert len(confirmed) == 1 and confirmed[0].refs == ["REQ-002"] and "Category" in confirmed[0].message
    assert affected_modules(diagnosed, record) == {
        "src/category.py": "CLS-Category changed in the design update",
        "src/expense.py": "indirect: imports src/category.py",                  # uses the changed class
        SERVICE_PATH: "CLS-ExpenseService traces REQ-002"}


# ---------- P4: the affected modules go back to the Developer; the others stay approved ----------

def test_affected_modules_are_revised_regenerated_and_approved_then_p5_reruns(diagnosed):
    corrected_and_approved(diagnosed)
    orch = orchestrator(diagnosed)
    keep_unchanged(diagnosed, orch, "design", True)
    others = {p: h for p, h in files(diagnosed).items() if p != SERVICE_PATH}
    with pytest.raises(RequirementCorrectionError, match="choose at least one module"):
        revise_modules(diagnosed, None, [])
    with pytest.raises(RequirementCorrectionError, match="is not a module of the approved design"):
        revise_modules(diagnosed, None, ["src/nothing.py"])

    assert revise_modules(diagnosed, None, [SERVICE_PATH], "Raise ValueError.") == [SERVICE_PATH]
    code = state(diagnosed, "code")
    assert (code.state, code.version) == (ArtifactState.DRAFT, 2)
    generator = ModuleGenerator(diagnosed, None)
    assert generator.needs_changes_paths(generator.plan()) == [SERVICE_PATH]
    assert (diagnosed.root / "module_history/src/expense_service.py.r1").read_text() == SERVICE
    assert steps(diagnosed)["code"].step == "in_progress"
    with pytest.raises(RequirementCorrectionError, match="the code cannot be revised now"):
        revise_modules(diagnosed, None, [SERVICE_PATH])

    # The existing Developer workflow: regenerate with the brief, accept, submit, approve
    client = ScriptedClient([final(SERVICE_PATH, SERVICE_FIXED)])
    activity = ActivityLog(diagnosed.events_path)
    assert ModuleGenerator(diagnosed, runner(diagnosed, client), activity).regenerate_module(SERVICE_PATH).status \
        == "staged"
    request = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert "Requirement REQ-002 was corrected" in request and "Developer note: Raise ValueError." in request
    ModuleGenerator(diagnosed, None, activity).accept_module(SERVICE_PATH)
    submit_code_proposal(diagnosed)
    orch.approve("code")
    assert {p: h for p, h in files(diagnosed).items() if p != SERVICE_PATH} == others   # untouched modules
    assert (diagnosed.root / SERVICE_PATH).read_text() == SERVICE_FIXED
    current = steps(diagnosed)
    assert (current["code"].step, current["code"].kept, current["tests"].step) == ("done", False, "rerun")
    assert state(diagnosed, "tests").state == ArtifactState.STALE                # P5 stays stale

    # P5: the earlier run says nothing about the new requirement; only a current run lets the tests through
    assert "the approved requirements changed since this run (requirements v1 -> v2)" in run_freshness(
        diagnosed, latest_run(diagnosed))
    with pytest.raises(TestRunError, match="run the tests against the current code first"):
        resubmit_stale_tests(diagnosed)
    run = run_tests(diagnosed)
    assert run.inputs == {"requirements": 2, "design": 1} and run_freshness(diagnosed, run) is None
    resubmit_stale_tests(diagnosed)
    orch.approve("tests")
    sync_requirement_changes(diagnosed)
    record = fix_records(diagnosed)[-1]
    assert (record.artifact, record.status, record.verified_by) == ("requirements", "verified", run.id)
    assert pending_downstream(diagnosed) is None


def test_the_fix_stays_awaiting_downstream_until_every_artifact_is_approved(diagnosed):
    corrected_and_approved(diagnosed)
    keep_unchanged(diagnosed, orchestrator(diagnosed), "design", True)
    revise_modules(diagnosed, None, [SERVICE_PATH])
    assert fix_records(diagnosed)[-1].status == "awaiting_downstream"
    assert change(diagnosed, pending_downstream(diagnosed).change_id).status == "approved"


# ---------- reuse is an explicit, recorded decision ----------

def test_reuse_needs_an_explicit_confirmation_and_is_recorded_as_reuse(diagnosed):
    corrected_and_approved(diagnosed)
    orch = orchestrator(diagnosed)
    with pytest.raises(RequirementCorrectionError, match="confirm that you checked the design"):
        keep_unchanged(diagnosed, orch, "design")
    assert state(diagnosed, "design").state == ArtifactState.STALE
    keep_unchanged(diagnosed, orch, "design", acknowledged=True)
    design = steps(diagnosed)["design"]
    assert design.kept and "reused unchanged by your decision (not regenerated)" in design.note
    event = [e for e in ActivityLog(diagnosed.events_path).read() if e.action == "kept_unchanged"][-1]
    assert "confirmed design v1 still satisfies the corrected REQ-002" in event.why
    assert "reused unchanged" in event.observation


def test_code_cannot_be_reused_when_the_updated_design_adds_a_module(diagnosed):
    corrected_and_approved(diagnosed)
    update_design(diagnosed, orchestrator(diagnosed, ScriptedClient([design_reply(diagnosed, new_class=True)])))
    orchestrator(diagnosed).approve("design")
    assert steps(diagnosed)["code"].step == "choose"
    with pytest.raises(RequirementCorrectionError, match=r"modules that are not code yet \(src/amount_policy.py\)"):
        keep_unchanged(diagnosed, orchestrator(diagnosed), "code", True)
    assert SERVICE_PATH in affected_modules(diagnosed, pending_downstream(diagnosed))
    assert "src/amount_policy.py" not in affected_modules(diagnosed, pending_downstream(diagnosed))


# ---------- a class removed in P2: its module is retired, never left behind silently ----------

EXPENSE_WITHOUT_CATEGORY = EXPENSE.replace("from src.category import Category\n\n\n", "\n").replace(
    "category: Category", "category: str")


def without_category(workspace):
    corrected_and_approved(workspace)
    update_design(workspace, orchestrator(workspace, ScriptedClient([design_reply(workspace, drop_category=True)])))
    orchestrator(workspace).approve("design", confirmed_scope=True)             # removing a class is out of scope
    return pending_downstream(workspace)


def test_a_removed_class_is_retired_with_the_revision_and_removed_only_at_approval(diagnosed):
    record = without_category(diagnosed)
    category = (diagnosed.root / "src/category.py").read_text()
    assert obsolete_code(diagnosed) == ["src/category.py"]
    assert affected_modules(diagnosed, record) == {
        "src/expense.py": "CLS-Expense changed in the design update", SERVICE_PATH: "CLS-ExpenseService traces REQ-002"}
    with pytest.raises(RequirementCorrectionError, match="no longer has a class for src/category.py; retire it"):
        keep_unchanged(diagnosed, orchestrator(diagnosed), "code", True)
    with pytest.raises(RequirementCorrectionError, match="src/expense.py is not an obsolete module"):
        revise_modules(diagnosed, None, [], retire=["src/expense.py"])

    revise_modules(diagnosed, None, ["src/expense.py"], retire=["src/category.py"])
    assert retiring_modules(diagnosed) == ["src/category.py"] and state(diagnosed, "code").state == ArtifactState.DRAFT
    assert (diagnosed.root / "src/category.py").read_text() == category        # nothing deleted before approval
    client = ScriptedClient([final("src/expense.py", EXPENSE_WITHOUT_CATEGORY)])
    ModuleGenerator(diagnosed, runner(diagnosed, client)).regenerate_module("src/expense.py")
    request = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert "Removed from the design (do not import them): src/category.py" in request
    ModuleGenerator(diagnosed, None).accept_module("src/expense.py")
    check = check_assembly(diagnosed)
    assert check.ready and check.retiring == ["src/category.py"] and check.obsolete == []
    assert submit_code_proposal(diagnosed).retiring == ["src/category.py"]

    outcome = orchestrator(diagnosed).approve("code")
    assert outcome.retired == ["src/category.py"]
    assert not (diagnosed.root / "src/category.py").exists()
    assert "src/category.py" not in diagnosed.load_manifest().files
    assert (diagnosed.root / "module_history/src/category.py.r1").read_text() == category
    retired = [e for e in ActivityLog(diagnosed.events_path).read() if e.action == "module_retired"]
    assert [e.refs for e in retired] == [["src/category.py", "module_history/src/category.py.r1"]]
    assert obsolete_code(diagnosed) == [] and retiring_modules(diagnosed) == []
    assert steps(diagnosed)["code"].step == "done" and state(diagnosed, "tests").state == ArtifactState.STALE


def test_obsolete_modules_and_their_importers_block_the_submission(diagnosed):
    without_category(diagnosed)
    revise_modules(diagnosed, None, [SERVICE_PATH])                             # the obsolete module is not retired
    ModuleGenerator(diagnosed, runner(diagnosed, ScriptedClient([final(SERVICE_PATH, SERVICE_FIXED)]))) \
        .regenerate_module(SERVICE_PATH)
    ModuleGenerator(diagnosed, None).accept_module(SERVICE_PATH)
    check = check_assembly(diagnosed)
    assert check.obsolete == ["src/category.py"] and not check.ready
    assert any("src/category.py is approved code, but its class is no longer in the approved design" in p
               for p in check.problems)
    assert any("src/expense.py imports src/category.py" in p for p in check.problems)   # an approved importer
    with pytest.raises(AssemblyError, match="retire it in P4"):
        submit_code_proposal(diagnosed)

    # Retiring in P4 directly (the same path the P4 card uses); the importer still has to be revised
    generator = ModuleGenerator(diagnosed, None)
    with pytest.raises(ModuleGenerationError, match="is not an obsolete module"):
        generator.retire_obsolete([SERVICE_PATH])
    generator.retire_obsolete(["src/category.py"])
    check = check_assembly(diagnosed)
    assert check.retiring == ["src/category.py"] and check.obsolete == []
    assert [p for p in check.problems if "category" in p] == [
        "src/expense.py imports src/category.py, whose class is no longer in the approved design; send "
        "src/expense.py back to the Developer"]
