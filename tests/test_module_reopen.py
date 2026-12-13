"""Reopen one accepted module after the final P4 rejection (Step C-2b).

Real workspace, manifest, runner, gateway, orchestrator and assembly; scripted model. No network, nothing executed."""
import json
from types import SimpleNamespace

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.code_assembly import AssemblyError, check_assembly, submit_code_proposal
from finagent.orchestrator.module_generation import (
    ModuleGenerationError,
    ModuleGenerator,
    accepted_modules,
    accepted_paths,
    changes_requested,
    final_rejection,
)
from finagent.orchestrator.orchestrator import Orchestrator
from finagent.tools.registry import ToolRegistry

CATEGORY = 'from enum import Enum\n\n\nclass Category(Enum):\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
CATEGORY_V1 = 'class Category:\n    """Expense categories (REQ-001)."""\n\n    FOOD = "FOOD"\n    RENT = "RENT"\n'
EXPENSE = ('from decimal import Decimal\n\nfrom src.category import Category\n\n\nclass Expense:\n'
           '    """An expense in CHF (REQ-001)."""\n\n    def __init__(self, amount: Decimal, category: Category) -> None:\n'
           '        self.amount = amount\n        self.category = category\n')
SERVICE = ('from src.expense import Expense\n\n\nclass ExpenseService:\n    """Records expenses (REQ-001)."""\n\n'
           '    def __init__(self) -> None:\n        self.expenses: list[Expense] = []\n\n'
           '    def add(self, expense: Expense) -> None:\n        self.expenses.append(expense)\n')
SERVICE_V2 = ('from decimal import Decimal\n\nfrom src.expense import Expense\n\n\nclass ExpenseService:\n'
              '    """Records expenses with positive amounts (REQ-001)."""\n\n'
              '    def __init__(self) -> None:\n        self.expenses: list[Expense] = []\n\n'
              '    def add(self, expense: Expense) -> None:\n'
              '        if expense.amount <= Decimal("0"):\n            raise ValueError("amount must be positive")\n'
              '        self.expenses.append(expense)\n')
MODULES = {"src/category.py": CATEGORY, "src/expense.py": EXPENSE, "src/expense_service.py": SERVICE}
SERVICE_PATH = "src/expense_service.py"
FEEDBACK = "Reject zero and negative amounts with a ValueError."


def final(path, content):
    return {"action": "final", "summary": "module", "result": {"files": [{"path": path, "content": content}]}}


class ScriptedClient:
    def __init__(self, replies=()):
        self.replies = [json.dumps(r) if isinstance(r, dict) else r for r in replies]
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(message=SimpleNamespace(content=self.replies.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="m", usage=None)


def approve(manifest, name):
    manifest.start_draft(name)
    manifest.submit_for_review(name)
    manifest.approve(name)


def make_workspace(root, slug="s1"):
    workspace = Workspace.create(root / slug, "Personal Expense Tracker")
    workspace.save_requirements(RequirementsDocument.model_validate({"project": "P", "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
         "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]}]}))
    workspace.save_design(DesignModel.model_validate({"project": "P", "classes": [
        {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": ["REQ-001"],
         "methods": [{"name": "add", "params": [{"name": "expense", "type": "Expense"}], "returns": "None"}]},
        {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
         "attributes": [{"name": "amount", "type": "Decimal"}, {"name": "category", "type": "Category"}]},
        {"id": "CLS-Category", "name": "Category", "kind": "enum", "values": ["FOOD", "RENT"], "traces": ["REQ-001"]},
    ]}))
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    workspace.save_manifest(manifest)
    return workspace


def runner(workspace, client=None):
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client or ScriptedClient(),
                         cache_dir=workspace.cache_dir)
    return AgentRunner(gateway, ToolRegistry(), ActivityLog(workspace.events_path))


def generator(workspace, client=None):
    return ModuleGenerator(workspace, runner(workspace, client), ActivityLog(workspace.events_path))


def orchestrator(workspace, client=None):
    return Orchestrator(workspace, runner(workspace, client), activity_log=ActivityLog(workspace.events_path))


def accepted_everything(workspace):
    """Every module generated and accepted (category after one change request, so it has round r1)."""
    generator(workspace, ScriptedClient([final("src/category.py", CATEGORY_V1)])).generate_next()
    generator(workspace).request_changes("src/category.py", "Use a Python Enum.")
    generator(workspace, ScriptedClient([final("src/category.py", CATEGORY)])).regenerate_module("src/category.py")
    generator(workspace).accept_module("src/category.py")
    for path in ("src/expense.py", SERVICE_PATH):
        generator(workspace, ScriptedClient([final(path, MODULES[path])])).generate_next()
        generator(workspace).accept_module(path)
    return workspace


def rejected(workspace, comment="The service must validate positive amounts."):
    submit_code_proposal(workspace)
    orchestrator(workspace).reject("code", comment)
    return workspace


def staged(workspace):
    return {path: (workspace.staging_dir / path).read_bytes() for path in workspace.staged_files()}


def code_record(workspace):
    return workspace.load_manifest().artifacts["code"]


@pytest.fixture
def workspace(tmp_path):
    return rejected(accepted_everything(make_workspace(tmp_path)))


# ---------- reopening ----------

def test_reopening_marks_only_that_module_needs_changes_without_a_model_call(workspace, monkeypatch):
    before_files, before_hashes = staged(workspace), accepted_modules(workspace)
    record = code_record(workspace)

    def no_model(*args, **kwargs):
        raise AssertionError("reopening must not call the model")

    monkeypatch.setattr(LLMGateway, "complete", no_model)
    monkeypatch.setattr(LLMGateway, "complete_structured", no_model)
    outcome = generator(workspace).reopen_module(SERVICE_PATH, f"  {FEEDBACK}  ")
    assert (outcome.path, outcome.position, outcome.total_modules) == (SERVICE_PATH, 3, 3)
    assert outcome.previous == "module_history/src/expense_service.py.r1"
    assert (workspace.root / outcome.previous).read_text() == SERVICE       # the accepted version is kept

    review = changes_requested(workspace)[SERVICE_PATH]
    assert (review.feedback, review.previous, review.digest) == (FEEDBACK, outcome.previous, before_hashes[SERVICE_PATH])
    assert accepted_paths(workspace) == {"src/category.py", "src/expense.py"}
    assert staged(workspace) == before_files                                 # nothing in staging changed yet
    for path in ("src/category.py", "src/expense.py"):
        assert accepted_modules(workspace)[path] == before_hashes[path]
    assert code_record(workspace) == record                                  # no manifest change
    event = [e for e in ActivityLog(workspace.events_path).read() if e.action == "module_changes_requested"][-1]
    assert event.status == "reopened" and event.refs == [SERVICE_PATH, outcome.previous]


def test_reopening_continues_the_revision_history_of_the_module(workspace):
    outcome = generator(workspace).reopen_module("src/category.py", "Add an OTHER category.")
    assert outcome.previous == "module_history/src/category.py.r2"
    assert (workspace.root / "module_history/src/category.py.r1").read_text() == CATEGORY_V1   # round 1 kept
    assert (workspace.root / "module_history/src/category.py.r2").read_text() == CATEGORY


def test_an_existing_history_file_is_never_overwritten(workspace):
    stray = workspace.root / "module_history/src/expense_service.py.r1"
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_text("# kept\n")
    outcome = generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)
    assert outcome.previous == "module_history/src/expense_service.py.r2"
    assert stray.read_text() == "# kept\n"


@pytest.mark.parametrize("feedback", ["", "   ", "x" * 4001])
def test_feedback_is_required_and_bounded(workspace, feedback):
    with pytest.raises(ModuleGenerationError):
        generator(workspace).reopen_module(SERVICE_PATH, feedback)
    assert changes_requested(workspace) == {} and accepted_paths(workspace) == set(MODULES)


def test_only_accepted_modules_of_the_plan_can_be_reopened(workspace):
    with pytest.raises(ModuleGenerationError, match="not a module of the approved design"):
        generator(workspace).reopen_module("src/other.py", FEEDBACK)
    with pytest.raises(ModuleGenerationError, match="not a module of the approved design"):
        generator(workspace).reopen_module("../outside.py", FEEDBACK)
    assert changes_requested(workspace) == {}


def test_only_one_module_is_open_at_a_time(workspace):
    generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)
    with pytest.raises(ModuleGenerationError, match="src/expense_service.py is still open"):
        generator(workspace).reopen_module("src/expense.py", "Something else.")
    with pytest.raises(ModuleGenerationError, match="still open"):
        generator(workspace).reopen_module(SERVICE_PATH, "Again.")
    assert accepted_paths(workspace) == {"src/category.py", "src/expense.py"}


def test_reopening_is_refused_without_a_final_rejection(tmp_path):
    never_submitted = accepted_everything(make_workspace(tmp_path, "draft"))
    with pytest.raises(ModuleGenerationError, match="only be reopened after the final code review rejected"):
        generator(never_submitted).reopen_module(SERVICE_PATH, FEEDBACK)

    in_review = accepted_everything(make_workspace(tmp_path, "review"))
    submit_code_proposal(in_review)
    with pytest.raises(ModuleGenerationError, match="waiting for review"):
        generator(in_review).reopen_module(SERVICE_PATH, FEEDBACK)
    assert accepted_paths(in_review) == set(MODULES)


def test_the_final_rejection_is_read_from_the_log_and_survives_a_restart(workspace):
    event = final_rejection(Workspace.open(workspace.root))
    assert event is not None and event.observation == "The service must validate positive amounts."
    generator(Workspace.open(workspace.root)).reopen_module(SERVICE_PATH, FEEDBACK)
    assert SERVICE_PATH in changes_requested(Workspace.open(workspace.root))


def test_the_next_module_and_submission_wait_for_the_reopened_module(workspace):
    generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)
    with pytest.raises(ModuleGenerationError, match="needs changes"):
        generator(workspace).generate_next()
    check = check_assembly(workspace)
    assert not check.ready and check.unresolved == {SERVICE_PATH: "needs changes"}
    with pytest.raises(AssemblyError, match="src/expense_service.py needs changes"):
        submit_code_proposal(workspace)
    assert code_record(workspace).state == ArtifactState.DRAFT


# ---------- regenerate, accept, resubmit ----------

def test_full_cycle_reopen_regenerate_accept_resubmit_and_approve(workspace):
    other = {p: (workspace.staging_dir / p).read_bytes() for p in ("src/category.py", "src/expense.py")}
    other_hashes = {p: accepted_modules(workspace)[p] for p in other}
    generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)

    client = ScriptedClient([final(SERVICE_PATH, SERVICE_V2)])
    outcome = generator(workspace, client).regenerate_module(SERVICE_PATH)
    assert outcome.status == "staged" and outcome.staged == SERVICE_PATH and len(client.calls) == 1
    prompt = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert FEEDBACK in prompt and "Previous implementation of src/expense_service.py" in prompt
    assert SERVICE in prompt                                                  # the accepted source it revises
    assert (workspace.staging_dir / SERVICE_PATH).read_text() == SERVICE_V2
    assert generator(workspace).pending_paths() == [SERVICE_PATH]            # the replacement waits for review
    assert not check_assembly(workspace).ready

    generator(workspace).accept_module(SERVICE_PATH)
    for path, content in other.items():                                       # other modules never touched
        assert (workspace.staging_dir / path).read_bytes() == content
        assert accepted_modules(workspace)[path] == other_hashes[path]
    assert accepted_paths(workspace) == set(MODULES)
    assert final_rejection(workspace) is not None                             # still revising after the rejection

    submission = submit_code_proposal(workspace)
    assert submission.files == list(MODULES) and code_record(workspace).state == ArtifactState.IN_REVIEW
    assert final_rejection(workspace) is None
    assert orchestrator(workspace).assembled_proposal_in_review()
    applied = orchestrator(workspace).approve("code").applied
    assert sorted(applied) == sorted(MODULES) and code_record(workspace).state == ArtifactState.APPROVED
    assert (workspace.root / SERVICE_PATH).read_text() == SERVICE_V2
    assert (workspace.root / "src/category.py").read_text() == CATEGORY
    assert (workspace.root / "src/expense.py").read_text() == EXPENSE
    assert (workspace.root / "module_history/src/expense_service.py.r1").read_text() == SERVICE
    assert (workspace.root / "module_history/src/category.py.r1").read_text() == CATEGORY_V1
    assert workspace.load_manifest().blocking_inputs("tests") == []


def test_the_replacement_can_be_sent_back_again_before_it_is_accepted(workspace):
    generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)
    generator(workspace, ScriptedClient([final(SERVICE_PATH, SERVICE)])).regenerate_module(SERVICE_PATH)
    second = generator(workspace).request_changes(SERVICE_PATH, "Still no validation.")
    assert second.previous == "module_history/src/expense_service.py.r2"
    generator(workspace, ScriptedClient([final(SERVICE_PATH, SERVICE_V2)])).regenerate_module(SERVICE_PATH)
    generator(workspace).accept_module(SERVICE_PATH)
    assert check_assembly(workspace).ready


def test_a_failed_regeneration_keeps_the_accepted_source_and_the_feedback(workspace):
    generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)
    outcome = generator(workspace, ScriptedClient(["not json"] * 3)).regenerate_module(SERVICE_PATH)
    assert outcome.status == "failed"
    assert (workspace.staging_dir / SERVICE_PATH).read_text() == SERVICE
    assert changes_requested(workspace)[SERVICE_PATH].feedback == FEEDBACK
    assert accepted_paths(workspace) == {"src/category.py", "src/expense.py"}
    assert code_record(workspace).state == ArtifactState.DRAFT


def test_a_replacement_that_renames_the_design_class_is_sent_back_in_the_same_run(workspace):
    """conformance_check: a regenerated module must still define its design class, so a rename that would break
    the dependent imports never reaches the review (the import check of the assembly is covered separately)."""
    renamed = CATEGORY.replace("class Category(", "class ExpenseCategory(")
    generator(workspace).reopen_module("src/category.py", "Rename the class.")
    client = ScriptedClient([final("src/category.py", renamed), final("src/category.py", CATEGORY)])
    outcome = generator(workspace, client).regenerate_module("src/category.py")
    assert outcome.status != "failed" and len(client.calls) == 2
    assert "does not define the design class Category" in client.calls[1]["messages"][-1]["content"]
    generator(workspace).accept_module("src/category.py")
    assert check_assembly(workspace).ready


def test_after_a_second_rejection_another_module_can_be_reopened(workspace):
    generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)
    generator(workspace, ScriptedClient([final(SERVICE_PATH, SERVICE_V2)])).regenerate_module(SERVICE_PATH)
    generator(workspace).accept_module(SERVICE_PATH)
    rejected(workspace, "Now the expense needs a description.")
    assert final_rejection(workspace).observation == "Now the expense needs a description."
    outcome = generator(workspace).reopen_module("src/expense.py", "Add a description attribute.")
    assert outcome.previous == "module_history/src/expense.py.r1"
    assert (workspace.staging_dir / SERVICE_PATH).read_text() == SERVICE_V2           # earlier replacement kept


# ---------- isolation ----------

def test_reopening_never_touches_another_workspace(tmp_path, workspace):
    other = rejected(accepted_everything(make_workspace(tmp_path, "other")))
    other_files = staged(other)
    generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)
    assert changes_requested(other) == {} and accepted_paths(other) == set(MODULES)
    assert staged(other) == other_files
    assert not (other.root / "module_history/src/expense_service.py.r1").exists()


# ---------- a revision changes only what the feedback asks (S3 Treasury run, 2026-12-07) ----------
# A one-line fix (drop an unsupported chart argument) came back as a rewritten module: methods removed, signatures
# and messages changed, nothing asked for. The prompt now says to change nothing else, and the review lists what
# the revision removed or changed in the previous version, so the developer sees it before accepting.

SERVICE_DRIFTED = ('from decimal import Decimal\n\nfrom src.expense import Expense\n\n\nclass ExpenseService:\n'
                   '    """Records expenses with positive amounts (REQ-001)."""\n\n'
                   '    def __init__(self) -> None:\n        self.expenses: list[Expense] = []\n\n'
                   '    def add(self, expense: Expense, checked: bool = True) -> None:\n'
                   '        if checked and expense.amount <= Decimal("0"):\n'
                   '            raise ValueError("amount must be positive")\n'
                   '        self.expenses.append(expense)\n')


def test_the_revision_prompt_asks_to_change_nothing_else(workspace):
    generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)
    client = ScriptedClient([final(SERVICE_PATH, SERVICE_V2)])
    generator(workspace, client).regenerate_module(SERVICE_PATH)
    prompt = "\n".join(m["content"] for m in client.calls[0]["messages"])
    assert "Change only what the feedback requires" in prompt


def test_a_revision_that_only_adds_what_was_asked_has_no_unrequested_changes(workspace):
    generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)
    outcome = generator(workspace, ScriptedClient([final(SERVICE_PATH, SERVICE_V2)])).regenerate_module(SERVICE_PATH)
    assert not [n for n in outcome.notes if "did not ask for" in n]


def test_a_revision_that_changes_a_signature_is_reported(workspace):
    generator(workspace).reopen_module(SERVICE_PATH, FEEDBACK)
    outcome = generator(workspace, ScriptedClient([final(SERVICE_PATH, SERVICE_DRIFTED)])).regenerate_module(
        SERVICE_PATH)
    notes = [n for n in outcome.notes if "did not ask for" in n]
    assert len(notes) == 1 and "ExpenseService.add" in notes[0] and "signature" in notes[0]


def test_a_message_split_over_lines_or_built_from_constants_is_not_reported_as_reworded():
    """S3 live-FX change: "...from 0 to 60." became "...from " f"{MIN} to {MAX}." and quotes were added around a
    name: the same message, reported as dropped. A reworded message (different wording) is still reported."""
    from finagent.orchestrator.module_generation import unrequested_changes
    before = ('def check(days):\n    raise ValueError("Please enter the collections delay as a whole number of days '
              'from 0 to 60.")\n\n\ndef missing(pair):\n    raise KeyError(f"No FX rate is available for {pair}.")\n')
    split = ('LOW, HIGH = 0, 60\n\n\ndef check(days):\n    raise ValueError("Please enter the collections delay as a '
             'whole number of days from "\n                     f"{LOW} to {HIGH}.")\n\n\n'
             'def missing(pair):\n    raise KeyError(f"No FX rate is available for {pair}.")\n')
    assert unrequested_changes(before, split) is None
    reworded = split.replace("No FX rate is available for", "Missing rate for")
    note = unrequested_changes(before, reworded)
    assert note is not None and "No FX rate is available for" in note and "collections delay" not in note
