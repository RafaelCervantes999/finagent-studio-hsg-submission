"""P7 Maintenance: requests, the Change Coordinator with impact_query / drift_scan / git_diff, impact levels, drift
detection and remediation, proposal review, coordinated phase updates through the existing gates, state integrity
(conflicts, interruption, cancellation and restore), version history and chat. Real workspace and git; the model is
scripted (no network)."""
import json
import shutil
import sys
from types import SimpleNamespace

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, file_sha256
from finagent.llm.config import LLMConfig
from finagent.llm.events import EventLog
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator import maintenance as m
from finagent.orchestrator import trace_graph as t
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.agent_tools import register_agent_tools
from finagent.orchestrator.changes import ChangeLog, ChangeRecord
from finagent.orchestrator.orchestrator import Orchestrator, OrchestratorError
from finagent.tools.registry import ToolRegistry
from tests.test_change_requests import ScriptedClient, final
from tests.test_p5_test_run_app import root  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

REQUIREMENTS = {"project": "Personal Expense Tracker", "requirements": [
    {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
     "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]},
    {"id": "REQ-002", "title": "Show total spending", "statement": "The system shall show the total spending.",
     "acceptance": [{"given": "two expenses", "when": "the total is shown", "then": "it is their sum"}]},
    {"id": "REQ-003", "title": "Choose a category", "statement": "The system shall offer expense categories.",
     "acceptance": [{"given": "the form", "when": "it opens", "then": "categories are offered"}]}]}
DESIGN = {"project": "Personal Expense Tracker",
          "use_cases": [{"id": "UC-01", "name": "Record expense", "traces": ["REQ-001"]},
                        {"id": "UC-02", "name": "See total", "traces": ["REQ-002"]}],
          "classes": [
              {"id": "CLS-Expense", "name": "Expense", "layer": "domain", "traces": ["REQ-001"],
               "attributes": [{"name": "amount", "type": "Decimal"}, {"name": "category", "type": "str"}]},
              {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": ["REQ-002"],
               "methods": [{"name": "add", "params": [{"name": "expense", "type": "Expense"}], "returns": "None",
                            "traces": ["REQ-001"]},
                           {"name": "total", "returns": "Decimal", "traces": ["REQ-002"], "description": "Returns the sum of all amounts."}]},
              {"id": "CLS-CategoryCatalog", "name": "CategoryCatalog", "layer": "domain", "traces": ["REQ-003"],
               "methods": [{"name": "names", "returns": "list[str]", "description": "Returns the category names."}]},
              {"id": "CLS-ExpenseApp", "name": "ExpenseApp", "layer": "ui", "traces": ["REQ-001", "REQ-002"],
               "methods": [{"name": "run", "returns": "None"}]}],
          "relations": [{"from": "CLS-ExpenseService", "to": "CLS-Expense", "kind": "association"},
                        {"from": "CLS-ExpenseApp", "to": "CLS-ExpenseService", "kind": "association"}],
          "behavior": [{"id": "SEQ-UC-01", "kind": "sequence", "use_case": "UC-01",
                        "file": "design/behavior/seq_uc01.puml", "traces": ["REQ-001"]}]}
SOURCES = {
    "src/expense.py": ('from decimal import Decimal\n\n\nclass Expense:\n    def __init__(self, amount: Decimal, '
                       'category: str) -> None:\n        self.amount = amount\n        self.category = category\n'),
    "src/expense_service.py": ('from decimal import Decimal\n\nfrom src.expense import Expense\n\n\n'
                               'class ExpenseService:\n    def __init__(self) -> None:\n        self.items = []\n\n'
                               '    def add(self, expense: Expense) -> None:\n        self.items.append(expense)\n\n'
                               '    def total(self) -> Decimal:\n        return sum((e.amount for e in self.items), '
                               'Decimal("0"))\n'),
    "src/category_catalog.py": ('class CategoryCatalog:\n    def names(self) -> list[str]:\n'
                                '        return ["Food", "Transport"]\n'),
    "src/expense_app.py": ('from decimal import Decimal\n\nfrom src.expense import Expense\n'
                           'from src.expense_service import ExpenseService\n\n\nclass ExpenseApp:\n'
                           '    def run(self) -> None:\n        service = ExpenseService()\n'
                           '        service.add(Expense(Decimal("12.50"), "Food"))\n        print(service.total())\n'),
}
TESTS = {
    "tests/test_expense.py": ('from decimal import Decimal\n\nimport pytest\n\nfrom src.expense import Expense\n\n\n'
                              '@pytest.mark.req("REQ-001")\ndef test_amount():\n'
                              '    assert Expense(Decimal("1"), "Food").amount == Decimal("1")\n'),
    "tests/test_service.py": ('from decimal import Decimal\n\nimport pytest\n\nfrom src.expense import Expense\n'
                              'from src.expense_service import ExpenseService\n\n\n@pytest.mark.req("REQ-002")\n'
                              'def test_total():\n    service = ExpenseService()\n'
                              '    service.add(Expense(Decimal("2"), "Food"))\n    assert service.total() == '
                              'Decimal("2")\n'),
    "tests/test_catalog.py": ('import pytest\n\nfrom src.category_catalog import CategoryCatalog\n\n\n'
                              '@pytest.mark.req("REQ-003")\ndef test_names():\n    assert "Food" in '
                              'CategoryCatalog().names()\n'),
}
BUDGET_PLAN = {
    "origin": "requirement", "summary": "Add monthly budgets with a warning when spending exceeds the budget",
    "affected": ["REQ-004", "CLS-Budget", "CLS-ExpenseService", "CLS-ExpenseApp"],
    "tasks": [
        {"agent": "requirements_analyst", "instruction": "Add REQ-004 monthly budget", "refs": ["REQ-004"]},
        {"agent": "designer", "instruction": "Add CLS-Budget; ExpenseService compares spending",
         "refs": ["CLS-Budget", "CLS-ExpenseService"]},
        {"agent": "developer", "instruction": "Implement the budget", "refs": ["CLS-Budget"]},
        {"agent": "tester", "instruction": "Test REQ-004", "refs": ["REQ-004"]}],
    "risks": ["existing expenses must stay unchanged"],
    "solution": "A Budget per month and a comparison in ExpenseService", "complexity": "medium",
    "compatibility": "existing expense records are unchanged", "exclusions": ["no yearly budgets"],
}


def approve_all(manifest):
    for name in ("requirements", "design", "code", "tests"):
        manifest.start_draft(name)
        manifest.submit_for_review(name)
        manifest.approve(name)


def build_workspace(path):
    """The Expense Tracker approved as baseline-1: requirements, design, code and tests (no deployment)."""
    workspace = Workspace.create(path, "Personal Expense Tracker")
    workspace.save_requirements(RequirementsDocument.model_validate(REQUIREMENTS))
    workspace.save_design(DesignModel.model_validate(DESIGN))
    (workspace.root / "design/behavior").mkdir(parents=True, exist_ok=True)
    (workspace.root / "design/behavior/seq_uc01.puml").write_text("@startuml\n@enduml\n")
    manifest = Manifest()
    approve_all(manifest)
    for path, content in {**SOURCES, **TESTS}.items():
        (workspace.root / path).parent.mkdir(parents=True, exist_ok=True)
        (workspace.root / path).write_text(content, encoding="utf-8")
        manifest.record_file(path, file_sha256(workspace.root / path))
    workspace.save_manifest(manifest)
    BaselineStore(workspace).commit_baseline("approve the application v1")
    return workspace


@pytest.fixture
def setup(tmp_path):
    return wired(build_workspace(tmp_path / "ws"))


def wired(workspace):
    store = BaselineStore(workspace)
    client = ScriptedClient()
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir, event_log=EventLog(workspace.events_path))
    activity = ActivityLog(workspace.events_path)
    tools = register_agent_tools(ToolRegistry(), workspace, activity)
    orchestrator = Orchestrator(workspace, AgentRunner(gateway, tools, activity), baselines=store,
                                activity_log=activity)
    return orchestrator, workspace, client


def tool_call(name, args):
    return {"action": "tool", "tool": name, "args": args, "why": f"calling {name}"}


def approved_hashes(workspace):
    return {p: file_sha256(workspace.root / p) for p in workspace.load_manifest().files} | {
        "requirements.json": file_sha256(workspace.requirements_path),
        "design/model.json": file_sha256(workspace.design_path), "manifest": file_sha256(workspace.manifest_path)}


def analysed(orchestrator, workspace, client, text="Add a monthly spending budget with a warning", plan=BUDGET_PLAN):
    record = m.create_request(workspace, text)
    client.add(tool_call("impact_query", {"refs": ["REQ-002", "CLS-ExpenseService"]}), final(plan))
    return m.analyze(workspace, orchestrator, record.id)


# ---------- 1. requests: fields, categories, history ----------

def test_a_request_records_every_field_and_classifies_its_category(setup):
    _, workspace, _ = setup
    record = m.create_request(workspace, "Add monthly budgets per month. Warn when they are exceeded.", priority="high")
    assert (record.kind, record.status, record.category, record.priority) == ("maintenance", "draft", "new_feature",
                                                                             "high")
    assert record.title == "Add monthly budgets per month." and record.workspace == "Personal Expense Tracker"
    assert record.start.baseline == 1 and record.start.versions["code"] == 1 and record.created_at
    assert [h.action for h in record.history] == ["created"]
    assert m.classify("Fix the expense filtering bug") == "bug_fix"
    assert m.classify("Change the application currency") == "modification"
    assert m.classify("Upgrade the streamlit dependency") == "dependency_update"
    assert m.classify("Remove the export feature") == "feature_removal"
    assert m.classify("Refactor the service layer") == "refactoring"
    assert m.classify("Add a monthly budget; warn when spending exceeds the configured limit.") == "new_feature"
    assert m.classify("Change the server port in the deployment") == "deployment_configuration"
    record = m.set_details(workspace, record.id, category="security", priority="critical")
    assert (record.category, record.priority) == ("security", "critical")
    assert record.history[-1].note == "category: new_feature -> security; priority: high -> critical"
    with pytest.raises(m.MaintenanceError):
        m.create_request(workspace, "   ")


def test_legacy_change_records_stay_readable(setup):
    _, workspace, _ = setup
    log = ChangeLog(workspace.changes_path)
    log.save(ChangeRecord(request="old style", status="planned"))
    (legacy,) = log.all()
    assert legacy.kind == "change" and legacy.history == [] and m.requests(workspace) == []
    assert m.requests(workspace, include_changes=True)[0].request == "old style"


# ---------- 2. the Change Coordinator: tools, structured proposal, read-only ----------

def test_the_coordinator_uses_its_tools_and_returns_a_structured_proposal_without_changing_anything(setup):
    orchestrator, workspace, client = setup
    before = approved_hashes(workspace)
    record = m.create_request(workspace, "Add a monthly spending budget with a warning")
    client.add(tool_call("impact_query", {"refs": ["REQ-002", "CLS-ExpenseService"]}),
               tool_call("drift_scan", {}), tool_call("git_diff", {"from_baseline": 1}), final(BUDGET_PLAN))
    record = m.analyze(workspace, orchestrator, record.id)
    assert record.status == "impact_review" and record.plan.solution.startswith("A Budget")
    assert record.plan.exclusions == ["no yearly budgets"] and record.plan.complexity == "medium"
    observations = [msg["content"] for call in client.calls[1:] for msg in call["messages"] if msg["role"] == "user"]
    assert any('"definite"' in o and "CLS-ExpenseService" in o for o in observations)        # impact_query ran
    assert any('"scanned_modules": 4' in o for o in observations)                             # drift_scan ran
    assert any('"from_baseline": 1' in o for o in observations)                               # git_diff ran
    assert "Suggested references" in client.context_of(0) and "## Maintenance" in client.context_of(0)
    assert approved_hashes(workspace) == before                                                # read-only
    assert [h.action for h in record.history] == ["created", "analysis_started", "analyzed"]
    report = m.impact_of(record)
    assert "CLS-Budget" in report.ids("unknown") and "CLS-ExpenseService" in report.ids("definite")
    assert record.impact["fingerprint"] == m.state_fingerprint(workspace)


def test_an_interrupted_analysis_returns_to_draft_and_a_stuck_one_is_recovered(setup):
    orchestrator, workspace, client = setup
    record = m.create_request(workspace, "Add budgets")

    def boom(**kwargs):
        raise KeyboardInterrupt("closed")
    client.chat.completions.create = boom
    with pytest.raises(BaseException):
        m.analyze(workspace, orchestrator, record.id)
    stuck = m.get(workspace, record.id)
    assert stuck.status in ("analyzing", "draft")
    m._save(workspace, stuck, "analysis_started", "analyzing")                  # a crash left it analyzing
    assert m.recover_interrupted(workspace) == [record.id]
    recovered = m.get(workspace, record.id)
    assert recovered.status == "draft" and "interrupted" in recovered.history[-1].note


def test_a_failing_analysis_keeps_the_request_as_draft(setup):
    orchestrator, workspace, client = setup
    record = m.create_request(workspace, "Add budgets")
    client.add(*["not json"] * 6)
    record = m.analyze(workspace, orchestrator, record.id)
    assert record.status == "draft" and record.history[-1].action == "analysis_failed"


def test_questions_from_the_coordinator_become_needs_input_and_clarifications_keep_the_original(setup):
    orchestrator, workspace, client = setup
    record = m.create_request(workspace, "Change the application currency")
    client.add({"action": "ask_user", "questions": ["Which currency should replace CHF?"], "summary": "unclear"})
    record = m.analyze(workspace, orchestrator, record.id)
    assert record.status == "needs_input" and "Which currency" in record.note
    record = m.clarify(workspace, record.id, "Use EUR for new expenses; keep CHF records as they are")
    assert record.request == "Change the application currency" and record.revisions == [
        "Use EUR for new expenses; keep CHF records as they are"]
    client.add(final({**BUDGET_PLAN, "summary": "Switch to EUR"}))
    record = m.analyze(workspace, orchestrator, record.id)
    assert record.status == "impact_review" and "Use EUR" in client.context_of(-1)


# ---------- 3. impact analysis ----------

def test_impact_levels_cover_every_phase_with_reasons(setup):
    _, workspace, _ = setup
    report = t.impact_query(workspace, ["CLS-Expense", "CLS-Budget"])
    definite, potential = report.ids("definite"), report.ids("potential")
    # tests importing the changed module test it directly
    assert {"CLS-Expense", "src/expense.py", "tests/test_expense.py", "tests/test_service.py"} <= set(definite)
    # transitive: the service depends on Expense and imports it; the app imports the service
    assert {"CLS-ExpenseService", "src/expense_service.py", "src/expense_app.py"} <= set(potential)
    assert "REQ-001" in potential                                  # implemented by the changed class: re-verify
    assert {"CLS-CategoryCatalog", "src/category_catalog.py", "tests/test_catalog.py", "REQ-003"} <= set(
        report.ids("unaffected"))
    assert report.ids("unknown") == ["CLS-Budget"]
    item = next(i for i in report.items if i.id == "src/expense_service.py")
    assert any("imports src/expense.py" in r or "depends on" in r for r in item.reasons)
    req = t.impact_query(workspace, ["REQ-002"])
    assert {"UC-02", "CLS-ExpenseService", "ExpenseService.total", "tests/test_service.py"} <= set(
        req.ids("definite"))


def test_impact_reaches_the_deployment_package(setup):
    _, workspace, _ = setup
    (workspace.root / "deploy").mkdir(exist_ok=True)
    (workspace.root / "deploy/run.sh").write_text("#!/bin/sh\n")
    report = t.impact_query(workspace, ["Expense.amount"])
    assert "deployment" in report.ids("potential") and "CLS-Expense" in report.ids("definite")


def test_suggested_references_match_the_words_of_the_request(setup):
    _, workspace, _ = setup
    refs = [r for r, _ in t.suggest_refs(workspace, "show the total spending per category")]
    assert refs[0] == "REQ-002" and "REQ-003" in refs


# ---------- 4. drift detection ----------

def test_a_clean_workspace_has_no_drift(setup):
    _, workspace, _ = setup
    report = t.drift_scan(workspace)
    assert report.clean and report.scanned_modules == 4 and report.counts()["error"] == 0


def test_drift_finds_missing_renamed_and_changed_methods_extra_classes_and_hand_edits(setup):
    _, workspace, _ = setup
    service = workspace.root / "src/expense_service.py"
    service.write_text(SOURCES["src/expense_service.py"].replace("def total(self)", "def grand_total(self)")
                       .replace("def add(self, expense: Expense)", "def add(self, expense: Expense, note: str)")
                       + "\n\nclass Helper:\n    pass\n")
    (workspace.root / "src/category_catalog.py").write_text("class Other:\n    pass\n")
    (workspace.root / "src/extra.py").write_text("X = 1\n")
    report = t.drift_scan(workspace)
    kinds = {(f.kind, f.element) for f in report.findings}
    assert ("renamed_method", "ExpenseService.total") in kinds
    assert ("signature", "ExpenseService.add") in kinds
    assert ("extra_class", "Helper") in kinds and ("missing_class", "CLS-CategoryCatalog") in kinds
    assert ("manual_edit", "src/expense_service.py") in kinds and ("untracked_file", "src/extra.py") in kinds
    assert ("extra_module", "src/extra.py") in kinds and not report.clean
    assert all(f.fingerprint for f in report.findings)


def test_drift_exception_c_keeps_the_finding_visible_as_accepted(setup):
    _, workspace, _ = setup
    (workspace.root / "src/category_catalog.py").write_text(SOURCES["src/category_catalog.py"]
                                                            + "\n    def extra(self) -> int:\n        return 1\n")
    finding = next(f for f in t.drift_scan(workspace).findings if f.kind == "extra_method")
    with pytest.raises(m.MaintenanceError):
        m.add_drift_exception(workspace, [finding.fingerprint], "")
    assert m.add_drift_exception(workspace, [finding.fingerprint], "helper kept on purpose") == 1
    report = t.drift_scan(workspace)
    assert finding.fingerprint in [f.fingerprint for f in report.accepted]
    assert finding.fingerprint not in [f.fingerprint for f in report.findings]
    assert json.loads((workspace.root / t.EXCEPTIONS_FILE).read_text())[0]["reason"] == "helper kept on purpose"
    assert "drift_exception" in [e.action for e in ActivityLog(workspace.events_path).read()]


def test_drift_remediation_a_and_b_become_reviewed_requests_and_a_restores_hand_edits(setup):
    orchestrator, workspace, _ = setup
    service = workspace.root / "src/expense_service.py"
    service.write_text(SOURCES["src/expense_service.py"].replace("def total(self)", "def sum_all(self)"))
    findings = t.drift_scan(workspace).findings
    fingerprints = [f.fingerprint for f in findings if f.kind != "manual_edit"]
    a = m.remediation_request(workspace, fingerprints, "A")
    assert a.status == "impact_review" and a.category == "technical_debt"
    assert [t.agent for t in a.plan.tasks] == ["developer", "tester"]
    b = m.remediation_request(workspace, fingerprints, "B")
    assert b.category == "design_correction" and [t.agent for t in b.plan.tasks] == ["designer"]
    assert service.read_text().count("sum_all") == 1                 # nothing changed silently
    kept = m.restore_approved_file(workspace, "src/expense_service.py")
    assert "def total(self)" in service.read_text() and "sum_all" in (workspace.root / kept).read_text()
    assert t.drift_scan(workspace).clean


def test_a_remediation_request_fits_the_request_limit_whatever_the_signatures(setup):
    """S2 recording, December 2026: the request text is written from the drift findings (design and code
    signatures). A long signature made it longer than the request limit and Studio answered "shorten it", although
    the developer never wrote that text: drift repair could not start."""
    _, workspace, _ = setup
    service = workspace.root / "src/expense_service.py"
    params = ", ".join(f"filter_parameter_with_a_long_descriptive_name_{i}: int = 0" for i in range(120))
    service.write_text(SOURCES["src/expense_service.py"].replace("def total(self)", f"def total(self, {params})"))
    fingerprints = [f.fingerprint for f in t.drift_scan(workspace).findings if f.kind != "manual_edit"]
    assert sum(len(f.detail) + len(f.code or "") for f in t.drift_scan(workspace).findings) > m.MAX_REQUEST_CHARS
    b = m.remediation_request(workspace, fingerprints, "B", "keep the filters " * 100)
    assert len(b.request) <= m.MAX_REQUEST_CHARS and b.category == "design_correction"
    assert "(more details in P7 Design / code drift)" in b.request and "Note: keep the filters" in b.request


def test_remediation_requests_accept_drift_on_class_constants(setup):
    """S2 recording, December 2026: a class constant in the code (Client.DEFAULT_TERMS_DAYS) is drift the design does
    not list. Its name is no valid task reference, so creating the B request failed with "unknown reference
    format" and the drift could not be repaired."""
    _, workspace, _ = setup
    service = workspace.root / "src/expense_service.py"
    service.write_text(SOURCES["src/expense_service.py"].replace("class ExpenseService:\n",
                                                                 "class ExpenseService:\n    DEFAULT_LIMIT: int = 30\n\n"))
    constant = next(f for f in t.drift_scan(workspace).findings if f.element == "ExpenseService.DEFAULT_LIMIT")
    b = m.remediation_request(workspace, [constant.fingerprint], "B")
    assert b.plan.tasks[0].refs == ["CLS-ExpenseService"] and "DEFAULT_LIMIT" in b.request
    a = m.remediation_request(workspace, [constant.fingerprint], "A")
    assert a.plan.tasks[0].refs == ["src/expense_service.py"]


def test_drift_remediation_b_accepts_hand_edits_only_through_the_p4_review(setup):
    orchestrator, workspace, _ = setup
    service = workspace.root / "src/expense_service.py"
    edited = SOURCES["src/expense_service.py"] + "    # reviewed by hand\n"
    service.write_text(edited)
    with pytest.raises(m.MaintenanceError, match="say why"):
        m.accept_manual_edits(workspace, orchestrator, ["src/expense_service.py"])
    version = m.accept_manual_edits(workspace, orchestrator, ["src/expense_service.py"], "comment kept by hand")
    assert workspace.load_manifest().state_of("code") == ArtifactState.IN_REVIEW and version == 2
    (logged,) = [c for c in ChangeLog(workspace.changes_path).all() if c.title == "Manual edit: src/expense_service.py"]
    assert "comment kept by hand" in logged.request and logged.history[0].action == "manual_edit_detected"
    assert service.read_text() == SOURCES["src/expense_service.py"]  # approved file until P4 approves
    orchestrator.approve("code")
    assert service.read_text() == edited and t.drift_scan(workspace).clean


def test_b_for_a_hand_edit_goes_through_p4_first_and_its_request_then_starts(setup):
    """S2 recording, December 2026: B was offered for a hand edit, its request was created and approved, and could
    never start: first "files changed outside FinAgent", then, once the edit was approved in P4 as advised, "the
    application changed since this analysis"."""
    orchestrator, workspace, _ = setup
    service = workspace.root / "src/expense_service.py"
    service.write_text(SOURCES["src/expense_service.py"].replace(
        "def total(self) -> Decimal:", "def total(self, category: str = \"\") -> Decimal:"))
    everything = [f.fingerprint for f in t.drift_scan(workspace).findings]
    with pytest.raises(m.MaintenanceError, match="first propose the edit for P4 review"):
        m.remediation_request(workspace, everything, "B")
    assert not m.requests(workspace)                                         # no request that cannot start
    m.accept_manual_edits(workspace, orchestrator, ["src/expense_service.py"], "category filter added by hand")
    orchestrator.approve("code")
    remaining = t.drift_scan(workspace).findings
    assert {f.kind for f in remaining if f.severity != "info"} == {"signature"}
    record = m.remediation_request(workspace, [f.fingerprint for f in remaining], "B")
    record = m.approve_proposal(workspace, record.id)
    assert m.start_implementation(workspace, record.id).status == "implementing"


# ---------- 5. proposal review ----------

def test_review_actions_follow_the_lifecycle_and_keep_the_history(setup):
    orchestrator, workspace, client = setup
    record = analysed(orchestrator, workspace, client)
    with pytest.raises(m.MaintenanceError, match="say why"):
        m.reject_proposal(workspace, record.id, " ")
    record = m.request_revision(workspace, record.id, "Also show the remaining budget")
    assert record.status == "draft" and record.revisions[-1].endswith("remaining budget")
    client.add(final({**BUDGET_PLAN, "summary": "Budgets with remaining amount"}))
    record = m.analyze(workspace, orchestrator, record.id)
    assert record.plans[0].summary == BUDGET_PLAN["summary"] and record.plan.summary == "Budgets with remaining amount"
    assert "The previous proposal" in client.context_of(-1)
    record = m.reject_proposal(workspace, record.id, "not now")
    assert record.status == "rejected"
    record = m.reopen(workspace, record.id)
    assert record.status == "draft"
    record = m.cancel(workspace, record.id, "duplicate")
    with pytest.raises(m.MaintenanceError, match="already Cancelled"):
        m.cancel(workspace, record.id, "again")
    actions = [h.action for h in m.get(workspace, record.id).history]
    assert actions == ["created", "analysis_started", "analyzed", "revision_requested", "analysis_started",
                       "analyzed", "proposal_rejected", "reopened", "cancelled"]
    assert len(ChangeLog(workspace.changes_path)._entries()) >= len(actions)       # append-only


def test_approving_the_proposal_approves_no_phase(setup):
    orchestrator, workspace, client = setup
    before = workspace.load_manifest().summary()
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)
    assert record.status == "approved" and workspace.load_manifest().summary() == before
    with pytest.raises(m.MaintenanceError):
        m.approve_proposal(workspace, record.id)


def test_supersede_links_both_requests(setup):
    orchestrator, workspace, client = setup
    old = analysed(orchestrator, workspace, client)
    new = m.create_request(workspace, "Add monthly and yearly budgets")
    m.supersede(workspace, old.id, new.id)
    assert m.get(workspace, old.id).status == "superseded" and m.get(workspace, old.id).superseded_by == new.id
    assert m.get(workspace, new.id).supersedes == old.id


# ---------- 6. state integrity ----------

def test_a_proposal_analysed_on_an_older_state_cannot_be_approved(setup):
    orchestrator, workspace, client = setup
    record = analysed(orchestrator, workspace, client)
    manifest = workspace.load_manifest()
    manifest.record_file("src/expense.py", "0" * 64)
    workspace.save_manifest(manifest)
    assert m.impact_outdated(workspace, m.get(workspace, record.id))
    with pytest.raises(m.MaintenanceError, match="revised analysis"):
        m.approve_proposal(workspace, record.id)


def test_only_one_request_is_implemented_at_a_time_and_hand_edits_block_the_start(setup):
    orchestrator, workspace, client = setup
    first = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)
    second = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, "Fix totals").id)
    (workspace.root / "src/expense.py").write_text(SOURCES["src/expense.py"] + "# edit\n")
    with pytest.raises(m.MaintenanceError, match="outside FinAgent"):
        m.start_implementation(workspace, first.id)
    (workspace.root / "src/expense.py").write_text(SOURCES["src/expense.py"])
    m.start_implementation(workspace, first.id)
    with pytest.raises(m.MaintenanceError, match="one change at a time"):
        m.start_implementation(workspace, second.id)


# ---------- 7. coordinated updates through the phase gates ----------

NEW_REQUIREMENTS = {**REQUIREMENTS, "requirements": [*REQUIREMENTS["requirements"], {
    "id": "REQ-004", "title": "Monthly budget", "statement": "The system shall warn when spending exceeds the monthly "
    "budget.", "acceptance": [{"given": "a budget of 100", "when": "spending is 120", "then": "a warning is shown"}]}]}
NEW_DESIGN = {**DESIGN, "classes": [*DESIGN["classes"], {
    "id": "CLS-Budget", "name": "Budget", "layer": "domain", "traces": ["REQ-004"],
    "attributes": [{"name": "limit", "type": "Decimal"}],
    "methods": [{"name": "exceeded", "params": [{"name": "spent", "type": "Decimal"}], "returns": "bool", "description": "Returns True when spent exceeds the budget."}]}],
    "use_cases": [*DESIGN["use_cases"], {"id": "UC-03", "name": "Set budget", "traces": ["REQ-004"]}]}
BUDGET = ('from decimal import Decimal\n\n\nclass Budget:\n    def __init__(self, limit: Decimal) -> None:\n'
          '        self.limit = limit\n\n    def exceeded(self, spent: Decimal) -> bool:\n'
          '        return spent > self.limit\n')
BUDGET_TEST = ('from decimal import Decimal\n\nimport pytest\n\nfrom src.budget import Budget\n\n\n'
               '@pytest.mark.req("REQ-004")\ndef test_warning():\n    assert Budget(Decimal("100")).exceeded(Decimal("120"))\n')


def design_result(model):
    return {"model": model, "behavior_files": [{"path": "design/behavior/seq_uc01.puml",
                                                "content": "@startuml\n@enduml\n"}], "rationale": "Budgets."}


def module_result(path, content):
    return final({"files": [{"path": path, "content": content}]})


def test_the_full_lifecycle_runs_through_every_gate_and_preserves_unaffected_artifacts(setup):
    orchestrator, workspace, client = setup
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)
    untouched = {p: file_sha256(workspace.root / p) for p in ("src/category_catalog.py", "tests/test_catalog.py")}

    client.add(final(NEW_REQUIREMENTS))                                       # P1: the analyst adds REQ-004
    assert "proposed" in m.continue_request(workspace, orchestrator, record.id)
    assert m.get(workspace, record.id).status == "implementing"
    assert "Maintenance request" in client.context_of(-1) and "Keep every other requirement" in client.context_of(-1)
    with pytest.raises(m.MaintenanceError, match="closes after deployment"):
        m.close(workspace, record.id)
    orchestrator.approve("requirements")                                      # the P1 gate
    steps = {s.artifact: s.step for s in m.progress(workspace, m.get(workspace, record.id))}
    assert steps["requirements"] == "done" and steps["design"] == "run" and steps["code"] == "waiting"

    client.add(final(design_result(NEW_DESIGN)))                              # P2: the designer adds CLS-Budget
    m.continue_request(workspace, orchestrator, record.id)
    orchestrator.approve("design")

    note = m.continue_request(workspace, orchestrator, record.id)              # P4: targeted revision
    assert "src/budget.py" in note
    from finagent.orchestrator.module_generation import ModuleGenerator
    from finagent.orchestrator.module_plan import next_task
    generator = ModuleGenerator(workspace, orchestrator.runner, orchestrator.activity_log)
    revised = []
    for _ in range(10):                       # sent-back modules are regenerated first, then the new class
        plan = generator.plan()
        sent_back = generator.needs_changes_paths(plan)
        task = next_task(plan, generator.done_paths(plan))
        if not sent_back and task is None:
            break
        path = sent_back[0] if sent_back else task.path
        client.add(module_result(path, BUDGET if path == "src/budget.py" else (workspace.root / path).read_text()))
        assert path in m.continue_request(workspace, orchestrator, record.id)
        generator.accept_module(path)
        revised.append(path)
    assert "src/budget.py" in revised and "src/category_catalog.py" not in revised   # targeted
    note = m.continue_request(workspace, orchestrator, record.id)
    assert "submitted for review" in note, note
    orchestrator.approve("code")

    client.add(final({"files": [{"path": "tests/test_budget.py", "content": BUDGET_TEST}], "covers": ["REQ-004"]}))
    note = m.continue_request(workspace, orchestrator, record.id)
    assert "tests v2 proposed" in note, (note, client.calls[-1]["messages"][-1]["content"][:1500])
    assert "REQ-004" in client.context_of(-1)
    assert m.get(workspace, record.id).status == "testing"
    from finagent.orchestrator.test_run import run_tests, runner_python
    if not runner_python().is_file():
        return                                               # approving the tests needs a run of exactly these files
    assert run_tests(workspace).status == "passed"
    orchestrator.approve("tests")
    if runner_python().is_file():                            # the approved tests run again (as P6 requires)
        assert run_tests(workspace).status == "passed"
    m.sync(workspace)
    record = m.get(workspace, record.id)
    assert record.status == "deployed"                       # no P6 in this workspace: nothing left to release
    assert {p: file_sha256(workspace.root / p) for p in untouched} == untouched
    approvals = [h.note for h in record.history if h.note and "approved" in h.note]
    assert any("P1 requirements v2 approved" in n for n in approvals) and any("P4 code v2" in n for n in approvals)
    if runner_python().is_file():
        closed = m.close(workspace, record.id)
        assert closed.status == "closed" and "verified" in closed.history[-1].note
    changes = m.request_changes(workspace, record)
    assert "REQ-004 Monthly budget" in changes.requirements["added"]
    assert any(f.path == "src/budget.py" and f.status == "added" for f in changes.files["code"])
    rows = m.version_history(workspace)
    assert rows[0].baseline == workspace.load_manifest().baseline and record.id in {r for row in rows
                                                                                    for r in row.requests}
    assert [row.baseline for row in rows if record.id in row.requests] == [5, 4, 3, 2]   # never the start baseline-1
    assert not [h for h in record.history if h.action == "phase_approved" and not h.note]  # no empty progress lines


def test_a_requirements_proposal_outside_the_request_needs_an_explicit_confirmation(setup):
    orchestrator, workspace, client = setup
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)
    changed = json.loads(json.dumps(NEW_REQUIREMENTS))
    changed["requirements"][2]["statement"] = "The system shall offer ten categories."      # REQ-003: outside
    client.add(final(changed))
    m.continue_request(workspace, orchestrator, record.id)
    assert m.scope_problems(workspace, "requirements") == (record.id, ["REQ-003 modified"])
    with pytest.raises(OrchestratorError, match="does not cover"):
        orchestrator.approve("requirements")
    orchestrator.approve("requirements", confirmed_scope=True)
    assert "maintenance_scope_confirmed" in [e.action for e in ActivityLog(workspace.events_path).read()]


def test_a_tests_proposal_that_drops_approved_tests_needs_an_explicit_confirmation(setup):
    """S1 recording, December 2026: a sent-back tests proposal replaced two approved test files with shorter ones;
    15 approved tests and the only tests of two requirements disappeared, and the proposal was approved without a
    word about it."""
    orchestrator, workspace, client = setup
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)
    record = m.start_implementation(workspace, record.id)
    manifest = workspace.load_manifest()
    manifest.start_draft("tests")
    manifest.submit_for_review("tests")
    workspace.save_manifest(manifest)
    budget_test = '\n\n@pytest.mark.req("REQ-004")\ndef test_budget():\n    assert True\n'
    workspace.stage("tests/test_service.py", "import pytest\n" + budget_test)          # test_total is gone
    assert m.scope_problems(workspace, "tests") == (record.id, [
        "removes 1 approved test(s): tests/test_service.py::test_total", "leaves REQ-002 without any test"])
    with pytest.raises(OrchestratorError, match="removes 1 approved test"):
        orchestrator.approve("tests")
    assert workspace.load_manifest().state_of("tests") == ArtifactState.IN_REVIEW       # nothing approved
    workspace.stage("tests/test_service.py", TESTS["tests/test_service.py"] + budget_test)   # keeps test_total
    assert m.scope_problems(workspace, "tests") is None
    from finagent.orchestrator.test_run import run_tests, runner_python
    if not runner_python().is_file():
        return                                               # approving the tests needs a run of exactly these files
    run_tests(workspace)
    orchestrator.approve("tests")
    assert workspace.load_manifest().state_of("tests") == ArtifactState.APPROVED


def test_p5_shows_the_dropped_tests_and_approving_needs_the_confirmation(root):
    """The same check in app.py: the P5 review names the dropped tests and Approve waits for the confirmation."""
    from tests.test_p5_test_run_app import open_p5
    orchestrator, workspace, client = wired(build_workspace(root / "expense"))
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)
    m.start_implementation(workspace, record.id)
    manifest = workspace.load_manifest()
    manifest.start_draft("tests")
    manifest.submit_for_review("tests")
    workspace.save_manifest(manifest)
    workspace.stage("tests/test_service.py", "import pytest\n")
    from finagent.orchestrator.test_run import run_tests, runner_python
    tested = runner_python().is_file()
    if tested:
        run_tests(workspace)                                 # then only the confirmation is missing
    app = open_p5()
    assert any("removes 1 approved test(s): tests/test_service.py::test_total" in w.value
               and "leaves REQ-002 without any test" in w.value for w in app.warning)
    assert app.button(key="approve").disabled
    app.checkbox(key="comment_design_scope_ack").check().run()
    assert app.button(key="approve").disabled is not tested and not app.exception


def test_a_stale_design_the_request_does_not_need_can_be_kept_unchanged_with_confirmation(setup):
    orchestrator, workspace, client = setup
    plan = {**BUDGET_PLAN, "tasks": [BUDGET_PLAN["tasks"][0], BUDGET_PLAN["tasks"][3]]}
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, plan=plan).id)
    client.add(final(NEW_REQUIREMENTS))
    m.continue_request(workspace, orchestrator, record.id)
    orchestrator.approve("requirements")
    step = next(s for s in m.progress(workspace, m.get(workspace, record.id)) if s.artifact == "design")
    assert step.step == "choose" and step.state == "STALE"
    with pytest.raises(m.MaintenanceError, match="confirm"):
        m.keep_unchanged(workspace, orchestrator, record.id, "design", acknowledged=False)
    m.keep_unchanged(workspace, orchestrator, record.id, "design", acknowledged=True)
    assert workspace.load_manifest().state_of("design") == ArtifactState.APPROVED
    assert "kept_unchanged" in [h.action for h in m.get(workspace, record.id).history]


def test_cancel_keeps_the_approved_versions_and_restore_brings_back_the_start_as_a_new_baseline(setup):
    orchestrator, workspace, client = setup
    original = workspace.requirements_path.read_text()
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)
    client.add(final(NEW_REQUIREMENTS))
    m.continue_request(workspace, orchestrator, record.id)
    orchestrator.approve("requirements")                                       # baseline 2: REQ-004 approved
    record = m.cancel(workspace, record.id, "the budget feature is postponed")
    assert "REQ-004" in workspace.requirements_path.read_text()                # nothing reverted silently
    assert m.restorable(workspace, record) == ["requirements", "design", "code", "tests"]
    with pytest.raises(m.MaintenanceError, match="confirm"):
        m.restore(workspace, orchestrator, record.id)
    number = m.restore(workspace, orchestrator, record.id, confirmed=True)
    manifest = workspace.load_manifest()
    assert workspace.requirements_path.read_text() == original and number == 3
    assert manifest.artifacts["requirements"].approved_version == 3                # 1 -> 2 -> restored as 3
    assert all(manifest.state_of(a) == ArtifactState.APPROVED for a in ("design", "code", "tests"))
    history = BaselineStore(workspace).history()
    assert [b.number for b in history] == [1, 2, 3] and "restore baseline-1" in history[-1].message
    assert t.drift_scan(workspace).clean


# ---------- 8. versions and releases ----------

def test_git_diff_and_release_comparison_show_what_changed(setup):
    orchestrator, workspace, client = setup
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)
    client.add(final(NEW_REQUIREMENTS))
    m.continue_request(workspace, orchestrator, record.id)
    orchestrator.approve("requirements")
    diff = t.git_diff(workspace, 1, 2, "requirements.json")
    assert [f.path for f in diff.files] == ["requirements.json"] and "REQ-004" in diff.diff
    comparison = t.compare_releases(workspace, 1, 2)
    assert comparison.requirements["added"] == ["REQ-004 Monthly budget"]
    assert comparison.versions["requirements"] == (1, 2)
    assert "Requirements: added 1" in m.comparison_text(comparison)


# ---------- 9. chat ----------

def test_chat_topics_answer_from_the_records(setup):
    orchestrator, workspace, client = setup
    assert m.chat_topic("Show my pending maintenance requests", None, True) == "pending"
    assert m.chat_topic("What requirements will be affected?", None, True) == "affected"
    assert m.chat_topic("Analyze the impact of this change", None, True) == "impact"
    assert m.chat_topic("Check whether the code matches the design", None, True) == "drift"
    assert m.chat_topic("Continue implementing the approved change", None, True) == "continue"
    assert m.chat_topic("What changed between releases?", None, True) == "releases"
    assert m.chat_topic("Fix the expense filtering bug", "maintenance", True) == "request"
    assert m.chat_topic("Add a requirement for CSV export", "requirements", True) is None
    assert m.chat_topic("Roll back to the previous release", "maintenance", True) is None   # deployment chat

    client.add(final(BUDGET_PLAN))
    note = orchestrator.handle_message("Add monthly budgets with a warning", current_phase="maintenance").note
    assert "Review it in P7" in note and "definite" in note
    note = orchestrator.handle_message("Show my pending maintenance requests").note
    assert "Impact review" in note
    note = orchestrator.handle_message("What requirements will be affected?").note
    assert "REQ-002" in note
    assert "matches the approved design" in orchestrator.handle_message(
        "Check whether the code matches the design").note
    assert "No approved request" in orchestrator.handle_message("Continue implementing the approved change").note
    assert "no approved release" in orchestrator.handle_message("What changed between releases?").note
    routes = [e.action for e in ActivityLog(workspace.events_path).read() if e.agent == "router"]
    assert set(routes) == {"route:maintenance"}


# ---------- 10. P6: a new release, the previous one still recoverable ----------

def test_a_code_fix_ships_as_a_new_release_and_the_previous_release_stays_recoverable(tmp_path):
    from finagent.orchestrator import deployment as d
    from finagent.orchestrator.module_generation import ModuleGenerator
    from finagent.orchestrator.test_run import resubmit_stale_tests, run_tests, runner_python
    from tests.test_p6_deployment import EXPENSE, make_workspace
    from tests.test_p6_deployment_completeness import release

    if not runner_python().is_file():
        pytest.skip("the runner environment is not installed")
    workspace = make_workspace(tmp_path)
    release(workspace)                                                         # release v1 (baseline-1)
    client = ScriptedClient()
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir, event_log=EventLog(workspace.events_path))
    activity = ActivityLog(workspace.events_path)
    orchestrator = Orchestrator(workspace, AgentRunner(gateway, register_agent_tools(ToolRegistry(), workspace,
                                                                                     activity), activity),
                                baselines=BaselineStore(workspace), activity_log=activity)
    plan = {"origin": "code", "summary": "Document that amounts are Decimal",
            "affected": ["src/expense.py"],
            "tasks": [{"agent": "developer", "instruction": "Fix the docstring", "refs": ["src/expense.py"]},
                      {"agent": "tester", "instruction": "The existing test covers it", "refs": []}]}
    record = m.create_request(workspace, "Fix the expense docstring bug")
    assert record.category == "bug_fix" and record.start.release == 1
    client.add(final(plan))
    record = m.approve_proposal(workspace, m.analyze(workspace, orchestrator, record.id).id)

    assert "src/expense.py" in m.continue_request(workspace, orchestrator, record.id)   # sent back (code-only)
    fixed = EXPENSE.replace("(REQ-001).", "(REQ-001); amounts are Decimal.")
    client.add(module_result("src/expense.py", fixed))
    m.continue_request(workspace, orchestrator, record.id)
    ModuleGenerator(workspace, orchestrator.runner, activity).accept_module("src/expense.py")
    assert "submitted" in m.continue_request(workspace, orchestrator, record.id)
    orchestrator.approve("code")
    assert workspace.load_manifest().state_of("deployment") == ArtifactState.STALE      # STALE propagation
    assert "Run tests now" in m.continue_request(workspace, orchestrator, record.id)    # no new requirement
    assert run_tests(workspace).status == "passed"
    resubmit_stale_tests(workspace)
    orchestrator.approve("tests")
    assert m.get(workspace, record.id).status in ("ready_for_deployment",) or m.sync(workspace)
    assert m.get(workspace, record.id).status == "ready_for_deployment"
    assert "prepared" in m.continue_request(workspace, orchestrator, record.id)          # P6 package
    assert d.smoke_test(workspace).status == "passed"
    orchestrator.approve("deployment")                                         # release v2
    m.sync(workspace)
    record = m.close(workspace, record.id)
    assert record.status == "closed" and record.release["deployment_version"] == 2
    assert m.release_requests(workspace)[2][0].id == record.id
    v2, v1 = d.releases(workspace)
    assert (v2.version, v1.version) == (2, 1)
    sources = d.release_files(workspace, v1.baseline)[0]                       # the previous release, from git
    assert sources["src/expense.py"] == EXPENSE and "amounts are Decimal" in (workspace.root / "src/expense.py").read_text()
    rows = {r.baseline: r for r in m.version_history(workspace)}
    assert rows[v2.baseline].release == 2 and rows[v1.baseline].release == 1
    assert "Release v2" in m.maintenance_chat(workspace, orchestrator, "What changed between releases?", "releases")


# ---------- 11. origins: bug (reproducing test first), design; rollback to any baseline ----------

REPRO_TEST = ('from decimal import Decimal\n\nimport pytest\n\nfrom src.expense import Expense\n'
              'from src.expense_service import ExpenseService\n\n\n@pytest.mark.req("REQ-002")\n'
              'def test_total_of_no_expenses_is_zero():\n    assert ExpenseService().total() == Decimal("0")\n')


def test_sent_back_test_failures_reach_the_tester_complete(setup, monkeypatch):
    """S1 recording, December 2026: in P7 only the first line of the review reached the Tester ("Test run run-014 of
    the proposed tests: 61 passed, 3 failed."), without the failures, the diagnoses or the note that two approved
    files fail, and "Do not rewrite other tests" forbade the fix: the same 3 failures came back for 6 rounds."""
    from finagent.orchestrator.test_run import OUTSIDE_PROPOSAL_NOTE
    orchestrator, workspace, client = setup
    record = analysed(orchestrator, workspace, client)
    feedback = ("Test run run-014 of the proposed tests: 61 passed, 3 failed.\n"
                "- tests/test_add_expense.py::test_offered_categories failed: AssertionError: Subscriptions missing\n"
                "  Diagnosis (rewrite_test): the test still expects seven default categories\n"
                f"{OUTSIDE_PROPOSAL_NOTE}: tests/test_add_expense.py. A failure in such a file stays ...")
    sent = []
    monkeypatch.setattr(m, "reviewer_feedback", lambda ws, artifact: feedback)
    monkeypatch.setattr(m, "changed_requirements", lambda ws, rec: {"added": [], "modified": ["REQ-001"], "removed": []})
    monkeypatch.setattr(orchestrator, "run_phase", lambda artifact, instruction, **kw: sent.append(instruction)
                        or SimpleNamespace(status="in_review", artifact=artifact, version=2))
    step = m.PhaseStep(artifact="tests", phase="P5", state="DRAFT", version=1, step="run", note="")
    m._perform(workspace, orchestrator, record, step, "run_tests", "check the budget totals")
    for line in feedback.splitlines():
        assert line in sent[0]
    assert "Developer note: check the budget totals" in sent[0]
    assert "Exception: include a corrected complete version of each failing approved test file" in sent[0]
    monkeypatch.setattr(m, "reviewer_feedback", lambda ws, artifact: "Test run run-002: 1 failed.")
    m._perform(workspace, orchestrator, record, step, "run_tests")
    assert sent[1].endswith("Do not rewrite other tests.\nThe reviewer rejected the previous proposal: "
                            "Test run run-002: 1 failed.")     # unchanged without the note: recordings still replay


def test_a_bug_starts_with_a_reproducing_test_before_the_fix(setup):
    orchestrator, workspace, client = setup
    plan = {"origin": "bug", "summary": "Totals are wrong", "affected": ["REQ-002", "src/expense_service.py"],
            "tasks": [{"agent": "tester", "instruction": "Reproduce the wrong total", "refs": ["REQ-002"]},
                      {"agent": "developer", "instruction": "Fix total()", "refs": ["src/expense_service.py"]}]}
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, "Fix the totals bug", plan).id)
    steps = {s.artifact: s.step for s in m.progress(workspace, m.get(workspace, record.id))}
    assert steps["tests"] == "run" and steps["code"] == "waiting" and steps["requirements"] == "unchanged"
    client.add(final({"files": [{"path": "tests/test_total_bug.py", "content": REPRO_TEST}], "covers": ["REQ-002"]}))
    note = m.continue_request(workspace, orchestrator, record.id)
    assert "should fail" in note and "it must FAIL on the current code" in client.context_of(-1)
    from finagent.orchestrator.test_run import run_tests, runner_python
    if not runner_python().is_file():
        return                                               # approving the tests needs a run of exactly these files
    run_tests(workspace)
    orchestrator.approve("tests")                                             # the reproducing test is approved
    steps = {s.artifact: s.step for s in m.progress(workspace, m.get(workspace, record.id))}
    assert steps["tests"] == "done" and steps["code"] == "run"                # now the fix
    assert "src/expense_service.py" in m.continue_request(workspace, orchestrator, record.id)


def test_a_reproducing_test_that_passes_on_the_buggy_code_is_flagged(setup):
    """December 2026 browser run: the reproducing tests of a bug request passed 54 of 54 on the buggy code (they
    tested a method that was already right), were approved like any tests, and P7 marked P5 done."""
    from finagent.orchestrator.test_run import run_tests, runner_python
    orchestrator, workspace, client = setup
    plan = {"origin": "bug", "summary": "Totals are wrong", "affected": ["REQ-002", "src/expense_service.py"],
            "tasks": [{"agent": "tester", "instruction": "Reproduce the wrong total", "refs": ["REQ-002"]},
                      {"agent": "developer", "instruction": "Fix total()", "refs": ["src/expense_service.py"]}]}
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, "Fix the totals bug", plan).id)
    client.add(final({"files": [{"path": "tests/test_total_bug.py", "content": REPRO_TEST}], "covers": ["REQ-002"]}))
    m.continue_request(workspace, orchestrator, record.id)
    assert m.reproduction_problem(workspace) is None                          # not run yet: nothing to say
    if not runner_python().is_file():
        return
    run = run_tests(workspace)
    assert run.status == "passed"                                             # total() of nothing is already 0
    problem = m.reproduction_problem(workspace)
    assert problem.startswith(f"the reproducing tests of change request {record.id} pass on the current code "
                              f"({run.id}: ") and "so they do not show the bug" in problem
    tests_step = next(s for s in m.progress(workspace, m.get(workspace, record.id)) if s.artifact == "tests")
    assert f"WARNING: {problem}" in tests_step.note

    failing = REPRO_TEST.replace('== Decimal("0")', '== Decimal("1")')       # a test that does show a bug
    orchestrator.reject("tests", "It passes: it does not show the bug.")
    client.add(final({"files": [{"path": "tests/test_total_bug.py", "content": failing}], "covers": ["REQ-002"]}))
    m.continue_request(workspace, orchestrator, record.id)
    assert run_tests(workspace).status == "failed"
    assert m.reproduction_problem(workspace) is None


def test_a_bug_reproduced_before_the_fix_loop_fixed_the_code_is_not_flagged(setup):
    """S3 Treasury run (2026-12-07): the reproducing test failed on the buggy code (run-011), the fix loop sent it to
    the Developer before the tests were approved, and the next run of the same tests passed on the fixed code. The
    gate looked only at that latest run and said "not reproduced"; the only way on was a checkbox claiming that no
    test can show the bug. An earlier failing run of the reproducing tests on older code of this request counts."""
    from finagent.orchestrator.module_generation import ModuleGenerator
    from finagent.orchestrator.test_fixes import request_fix
    from finagent.orchestrator.test_run import resubmit_stale_tests, run_tests, runner_python
    if not runner_python().is_file():
        return
    orchestrator, workspace, client = setup
    plan = {"origin": "bug", "summary": "Totals are wrong", "affected": ["REQ-002", "src/expense_service.py"],
            "tasks": [{"agent": "tester", "instruction": "Reproduce the wrong total", "refs": ["REQ-002"]},
                      {"agent": "developer", "instruction": "Fix total()", "refs": ["src/expense_service.py"]}]}
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, "Fix the totals bug", plan).id)
    failing = REPRO_TEST.replace('assert ExpenseService().total() == Decimal("0")',
                                 'assert str(ExpenseService().total()) == "0.00"')
    client.add(final({"files": [{"path": "tests/test_total_bug.py", "content": failing}], "covers": ["REQ-002"]}))
    m.continue_request(workspace, orchestrator, record.id)
    reproduced = run_tests(workspace)
    assert reproduced.status == "failed"                                      # the bug is shown on code v1
    request_fix(workspace, reproduced.id, reproduced.failures[0].nodeid, "src/expense_service.py")
    path = "src/expense_service.py"
    fixed = SOURCES[path].replace('Decimal("0"))', 'Decimal("0.00"))')
    client.add(module_result(path, fixed))
    generator = ModuleGenerator(workspace, orchestrator.runner, orchestrator.activity_log)
    generator.regenerate_module(path)
    generator.accept_module(path)
    from finagent.orchestrator.code_assembly import submit_code_proposal
    submit_code_proposal(workspace)
    orchestrator.approve("code")
    if workspace.load_manifest().state_of("tests") == ArtifactState.STALE:
        run_tests(workspace)
        resubmit_stale_tests(workspace)
    assert run_tests(workspace).status == "passed"                            # the same test on the fixed code
    assert m.reproduction_problem(workspace) is None


def test_the_diagnosis_of_a_reproducing_test_is_told_that_it_should_fail(setup):
    """S3 Treasury run (2026-12-07), bug "no FX rates in the running app": the reproducing tests failed on the buggy
    code as they should, but the Tester diagnosed them against the approved requirements alone, called them wrong
    ("rewrite_test") and they were sent back. The diagnosis of a failing reproducing test is given the bug report and
    told that this test is expected to fail until the Developer fixes the bug."""
    from finagent.orchestrator.test_run import diagnose_failure, run_tests, runner_python
    if not runner_python().is_file():
        return
    orchestrator, workspace, client = setup
    plan = {"origin": "bug", "summary": "Totals are wrong", "affected": ["REQ-002", "src/expense_service.py"],
            "tasks": [{"agent": "tester", "instruction": "Reproduce the wrong total", "refs": ["REQ-002"]},
                      {"agent": "developer", "instruction": "Fix total()", "refs": ["src/expense_service.py"]}]}
    request = "The total shows 0 instead of 0.00"
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, request, plan).id)
    failing = REPRO_TEST.replace('assert ExpenseService().total() == Decimal("0")',
                                 'assert str(ExpenseService().total()) == "0.00"')
    client.add(final({"files": [{"path": "tests/test_total_bug.py", "content": failing}], "covers": ["REQ-002"]}))
    m.continue_request(workspace, orchestrator, record.id)
    run = run_tests(workspace)
    assert run.status == "failed"
    client.add(final({"route": "developer", "diagnosis": "total() drops the cents.", "refs": ["REQ-002"]}))
    diagnose_failure(workspace, orchestrator.runner, run.id, run.failures[0].nodeid, orchestrator.activity_log)
    context = client.context_of(-1)
    assert request in context
    assert "expected to fail" in context


def test_a_design_origin_change_reaches_a_new_baseline(setup):
    orchestrator, workspace, client = setup
    model = json.loads(json.dumps(DESIGN))
    model["classes"][1]["methods"].append({"name": "count", "returns": "int", "traces": ["REQ-002"], "description": "Returns the number of expenses."})
    plan = {"origin": "design", "summary": "Add ExpenseService.count", "affected": ["CLS-ExpenseService"],
            "tasks": [{"agent": "designer", "instruction": "Add count()", "refs": ["CLS-ExpenseService"]},
                      {"agent": "developer", "instruction": "Implement count()", "refs": ["src/expense_service.py"]},
                      {"agent": "tester", "instruction": "Run the tests", "refs": []}]}
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, "Add a count", plan).id)
    client.add(final(design_result(model)))
    m.continue_request(workspace, orchestrator, record.id)
    orchestrator.approve("design")
    assert "src/expense_service.py" in m.continue_request(workspace, orchestrator, record.id)
    source = SOURCES["src/expense_service.py"] + "\n    def count(self) -> int:\n        return len(self.items)\n"
    client.add(module_result("src/expense_service.py", source))
    m.continue_request(workspace, orchestrator, record.id)
    from finagent.orchestrator.module_generation import ModuleGenerator
    ModuleGenerator(workspace, orchestrator.runner, orchestrator.activity_log).accept_module("src/expense_service.py")
    assert "submitted" in m.continue_request(workspace, orchestrator, record.id)
    orchestrator.approve("code")
    from finagent.orchestrator.test_run import resubmit_stale_tests, run_tests, runner_python
    if not runner_python().is_file():
        return
    assert run_tests(workspace).status == "passed"
    resubmit_stale_tests(workspace)
    orchestrator.approve("tests")
    assert m.close(workspace, record.id).status == "closed"
    assert workspace.load_manifest().baseline == 4 and t.drift_scan(workspace).clean


def test_any_earlier_baseline_can_be_restored_as_a_new_baseline(setup):
    orchestrator, workspace, client = setup
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client).id)
    client.add(final(NEW_REQUIREMENTS))
    m.continue_request(workspace, orchestrator, record.id)
    orchestrator.approve("requirements")
    with pytest.raises(m.MaintenanceError, match="being implemented"):
        m.restore_baseline(workspace, orchestrator, 1, confirmed=True)
    m.cancel(workspace, record.id, "postponed")
    with pytest.raises(m.MaintenanceError, match="earlier baseline"):
        m.restore_baseline(workspace, orchestrator, 2, confirmed=True)
    assert m.baseline_differences(workspace, 1) == ["requirements", "design", "code", "tests"]
    assert m.restore_baseline(workspace, orchestrator, 1, confirmed=True, reason="undo the budget") == 3
    assert "REQ-004" not in workspace.requirements_path.read_text()
    assert BaselineStore(workspace).history()[-1].message.startswith("restore baseline-1 undo the budget")
    assert "baseline_restored" in [e.action for e in ActivityLog(workspace.events_path).read()]


def test_importing_the_design_exception_class_is_no_drift(tmp_path, monkeypatch):
    """December 2026 browser journey: 21 of 45 drift notes were "imports src/validation_error.py, but the design has
    no relation": classes raise the design's exception without a relation naming it (module_plan.is_exception_class).
    Other undeclared imports are still reported."""
    design = json.loads(json.dumps(DESIGN))
    design["classes"].append({"id": "CLS-ExpenseError", "name": "ExpenseError", "layer": "domain",
                              "traces": ["REQ-001"]})
    sources = dict(SOURCES)
    sources["src/expense_error.py"] = "class ExpenseError(Exception):\n    pass\n"
    sources["src/expense_service.py"] = SOURCES["src/expense_service.py"].replace(
        "from src.expense import Expense\n", "from src.expense import Expense\nfrom src.expense_error import ExpenseError\n")
    sources["src/expense_app.py"] = SOURCES["src/expense_app.py"].replace(
        "from src.expense import Expense\n", "from src.category_catalog import CategoryCatalog\nfrom src.expense import Expense\n")
    monkeypatch.setattr(sys.modules[__name__], "DESIGN", design)
    monkeypatch.setattr(sys.modules[__name__], "SOURCES", sources)
    workspace = build_workspace(tmp_path / "ws")
    notes = [f.detail for f in t.drift_scan(workspace).findings if f.kind == "undeclared_dependency"]
    assert not any("expense_error" in note for note in notes)
    assert any("src/expense_app.py imports src/category_catalog.py" in note for note in notes)


def test_a_proposal_left_by_a_cancelled_request_is_named(setup):
    """December 2026 browser run: after cancelling a bug request that was not a bug, the header said "Review and
    approve tests v6" (the cancelled request's reproducing tests) and nothing said where they came from."""
    orchestrator, workspace, client = setup
    plan = {"origin": "bug", "summary": "Totals are wrong", "affected": ["REQ-002", "src/expense_service.py"],
            "tasks": [{"agent": "tester", "instruction": "Reproduce the wrong total", "refs": ["REQ-002"]},
                      {"agent": "developer", "instruction": "Fix total()", "refs": ["src/expense_service.py"]}]}
    record = m.approve_proposal(workspace, analysed(orchestrator, workspace, client, "Fix the totals bug", plan).id)
    client.add(final({"files": [{"path": "tests/test_total_bug.py", "content": REPRO_TEST}], "covers": ["REQ-002"]}))
    m.continue_request(workspace, orchestrator, record.id)
    manifest = workspace.load_manifest()
    version = manifest.artifacts["tests"].version
    assert manifest.state_of("tests") == ArtifactState.IN_REVIEW
    assert m.left_open(workspace, "tests") is None                        # the request is still running
    m.cancel(workspace, record.id, "Not a bug after all")
    assert m.left_open(workspace, "tests") == (
        f"tests v{version} was proposed for change request {record.id}, which is cancelled")
    assert m.left_open(workspace, "code") is None                         # nothing of the request waits in P4
    m.restore(workspace, orchestrator, record.id, confirmed=True)       # nothing approved yet: same baseline
    assert workspace.load_manifest().state_of("tests") == ArtifactState.APPROVED
    assert not (workspace.root / "tests/test_total_bug.py").exists()     # the proposal is discarded
    assert m.left_open(workspace, "tests") is None
    # the start is back (as new version numbers): nothing is left to restore (the browser offered it again and a
    # second click made one more identical baseline)
    assert m.restorable(workspace, m.get(workspace, record.id)) == []
    with pytest.raises(m.MaintenanceError, match="nothing differs from the start"):
        m.restore(workspace, orchestrator, record.id, confirmed=True)
    manifest = workspace.load_manifest()                                  # a later proposal from the phase page
    manifest.start_draft("design")
    manifest.submit_for_review("design")
    workspace.save_manifest(manifest)
    assert m.left_open(workspace, "design") is None                       # is not the cancelled request's
