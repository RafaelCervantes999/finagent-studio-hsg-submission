"""P6 Launch Populated Demo: the approved app, unchanged, with generated and validated sample data in a temporary
sandbox, next to the blank launch. Real workspace, git baselines, sandbox and runner interpreter; the Developer is a
scripted model (no network)."""
import json
import time
from pathlib import Path

import pytest

from finagent.agents.runner import AgentRunner
from finagent.artifacts.baseline import BaselineStore
from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import ArtifactState, Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace, file_sha256
from finagent.llm.config import LLMConfig
from finagent.llm.gateway import LLMGateway
from finagent.orchestrator import demo_data as demo
from finagent.orchestrator import deployment as d
from finagent.orchestrator.activity import ActivityLog
from finagent.orchestrator.publishing import release_trace
from finagent.orchestrator.test_run import run_tests, runner_python
from finagent.tools.registry import ToolRegistry
from tests.test_module_generation import ScriptedClient
from tests.test_p6_deployment import approve, orchestrator

needs_runner = pytest.mark.skipif(not runner_python().is_file(), reason="the runner environment is not installed")

EXPENSE = '''from decimal import Decimal


class Expense:
    """An expense in CHF (REQ-001)."""

    def __init__(self, amount: Decimal, category: str) -> None:
        if amount <= Decimal("0"):
            raise ValueError("The amount must be greater than zero.")
        self.amount = amount
        self.category = category
'''
BOOK = '''import json
from decimal import Decimal
from pathlib import Path

from src.expense import Expense

DATA_FILE = "data/expenses.json"


class ExpenseBook:
    """Keeps the expenses in a JSON file (REQ-001)."""

    def __init__(self, path: str = DATA_FILE) -> None:
        self.path = Path(path)

    def list_expenses(self) -> list[Expense]:
        if not self.path.exists():
            return []
        return [Expense(Decimal(r["amount"]), r["category"]) for r in json.loads(self.path.read_text())]

    def add_expense(self, amount: Decimal, category: str) -> Expense:
        expense = Expense(amount, category)
        rows = [{"amount": str(e.amount), "category": e.category} for e in self.list_expenses()]
        rows.append({"amount": str(expense.amount), "category": expense.category})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(rows))
        return expense
'''
APP = '''import streamlit as st

from src.expense_book import ExpenseBook


class ExpenseApp:
    """The pages (REQ-001)."""

    def run(self) -> None:
        st.set_page_config(page_title="Expense Tracker", layout="wide")
        expenses = ExpenseBook().list_expenses()
        page = st.sidebar.radio("Navigation", ["Overview", "Expenses"])
        if page == "Overview":
            st.title("Expense Tracker")
            st.metric("Expenses", len(expenses))
        elif expenses:
            st.header("Expenses")
            st.dataframe([{"Amount (CHF)": str(e.amount), "Category": e.category} for e in expenses])
        else:
            st.info("No expenses yet.")


def main() -> None:
    ExpenseApp().run()


if __name__ == "__main__":
    main()
'''
TESTS = '''from decimal import Decimal

import pytest

from src.expense_book import ExpenseBook


@pytest.mark.req("REQ-001")
def test_an_expense_is_kept(tmp_path):
    book = ExpenseBook(str(tmp_path / "e.json"))
    book.add_expense(Decimal("12.50"), "Food")
    assert [e.amount for e in book.list_expenses()] == [Decimal("12.50")]
'''
DESIGN = {"project": "P", "classes": [
    {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
     "attributes": [{"name": "amount", "type": "Decimal"}, {"name": "category", "type": "str"}]},
    {"id": "CLS-ExpenseBook", "name": "ExpenseBook", "layer": "repository", "traces": ["REQ-001"],
     "methods": [{"name": "list_expenses", "returns": "list[Expense]"},
                 {"name": "add_expense", "params": [{"name": "amount", "type": "Decimal"},
                                                    {"name": "category", "type": "str"}], "returns": "Expense"}]},
    {"id": "CLS-ExpenseApp", "name": "ExpenseApp", "layer": "ui", "traces": ["REQ-001"],
     "methods": [{"name": "run", "returns": "None"}]}],
    "components": [{"id": "CMP-StreamlitUI", "name": "Streamlit UI"}, {"id": "CMP-Domain", "name": "Domain"}],
    "deployment": [{"id": "NODE-Laptop", "name": "Laptop", "runs": ["CMP-StreamlitUI", "CMP-Domain"]}]}

GOOD_SEED = '''import sys
from datetime import date
from decimal import Decimal

from src.expense_book import ExpenseBook

AS_OF = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()
book = ExpenseBook()
if book.list_expenses():
    sys.exit("The app already has data; demo data is only added to an empty app.")
for amount, category in [("12.50", "Food"), ("80.00", "Travel"), ("45.20", "Office")]:
    book.add_expense(Decimal(amount), category)
print(f"Created {len(book.list_expenses())} expenses as of {AS_OF.isoformat()}")
'''
FAILING_SEED = GOOD_SEED.replace('("45.20", "Office")', '("-5.00", "Office")')      # the app refuses it


def reply(script, summary="Three expenses in three categories."):
    return {"action": "final", "summary": "demo", "result": {"script": script, "summary": summary,
                                                             "covers": ["REQ-001"]}}


def make_app_workspace(root: Path) -> Workspace:
    workspace = Workspace.create(root / "ws", "Personal Expense Tracker")
    workspace.save_requirements(RequirementsDocument.model_validate({"project": "P", "requirements": [
        {"id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
         "acceptance": [{"given": "no expenses", "when": "12.50 CHF is added", "then": "it is listed"}]}]}))
    workspace.save_design(DesignModel.model_validate(DESIGN))
    files = {"src/expense.py": EXPENSE, "src/expense_book.py": BOOK, "src/expense_app.py": APP,
             "tests/test_expense.py": TESTS}
    manifest = Manifest()
    for name in ("requirements", "design", "code", "tests"):
        approve(manifest, name)
    for path, content in files.items():
        (workspace.root / path).parent.mkdir(parents=True, exist_ok=True)
        (workspace.root / path).write_text(content, encoding="utf-8")
        manifest.record_file(path, file_sha256(workspace.root / path))
    workspace.save_manifest(manifest)
    assert run_tests(workspace).status == "passed"
    return workspace


def approved_workspace(root: Path) -> Workspace:
    workspace = make_app_workspace(root)
    BaselineStore(workspace).commit_baseline("initial")
    d.prepare_deployment(workspace)
    assert d.smoke_test(workspace).status == "passed"
    orchestrator(workspace, baselines=True).approve("deployment")
    return workspace


def runner(workspace, client):
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real"), client=client,
                         cache_dir=workspace.cache_dir)
    return AgentRunner(gateway, ToolRegistry(), ActivityLog(workspace.events_path))


def actions(workspace):
    return [e.action for e in ActivityLog(workspace.events_path).read() if e.artifact == "deployment"]


def approved_state(workspace):
    """What approval protects: the manifest, every approved file and the git history."""
    manifest = workspace.load_manifest()
    files = {p: file_sha256(workspace.root / p) for p in manifest.files}
    return manifest.model_dump_json(), files, BaselineStore(workspace).tracked_files(), d.releases(workspace)


# ---------- the seed contract (static) ----------

SOURCES = {"src/expense.py": EXPENSE, "src/expense_book.py": BOOK, "src/expense_app.py": APP}


def test_a_seed_that_matches_the_app_has_no_problems():
    assert demo.seed_problems(GOOD_SEED, SOURCES) == []


@pytest.mark.parametrize("change, problem", [
    ("from src.expense_book import ExpenseBook", "from src.expense_book import ExpenseLedger"),
    ("from decimal import Decimal", "import os\nfrom decimal import Decimal"),
    ("book.add_expense(Decimal(amount), category)", "book.record_expense(Decimal(amount), category)"),
    ("book = ExpenseBook()", "book = ExpenseBook('a', 'b')"),
    ("book = ExpenseBook()", "book = ExpenseBook()\nopen('data/expenses.json', 'w')"),
    ("book = ExpenseBook()", "book = ExpenseBook()\nprint(book.__dict__)"),
])
def test_seeds_that_do_not_match_the_app_or_leave_its_services_are_refused(change, problem):
    problems = demo.seed_problems(GOOD_SEED.replace(change, problem), SOURCES)
    assert problems, problem
    text = " ".join(problems)
    assert any(word in text for word in ("ExpenseLedger", "os", "record_expense", "constructor", "open", "__dict__")), text


@needs_runner
def test_the_developer_sees_the_requirements_design_and_the_apps_real_code(tmp_path):
    workspace = make_app_workspace(tmp_path)
    context = demo.seed_context(workspace, SOURCES)
    assert "REQ-001" in context and "class ExpenseBook (repository)" in context
    assert "## Source of src/expense_app.py" in context and "## Source of src/expense_book.py" in context
    assert "def add_expense" in context and "must be greater than zero" in context      # validation rules
    prompt = demo.seed_spec(SOURCES).system_prompt
    for rule in ("EMPTY copy", "never call run()", "through the service methods", "AS_OF", ".example",
                 "every status, state, category and currency"):
        assert rule in prompt, rule


# ---------- generation with a dry run ----------

@needs_runner
def test_a_generated_seed_is_dry_run_validated_and_stored_outside_the_baselines(tmp_path):
    workspace = approved_workspace(tmp_path)
    before = approved_state(workspace)
    client = ScriptedClient([reply(GOOD_SEED)])
    seed = demo.generate_seed(workspace, runner(workspace, client))
    assert seed.attempts == 1 and len(client.calls) == 1 and seed.covers == ["REQ-001"]
    assert all(c.ok for c in seed.checks), seed.checks
    assert [c.name for c in seed.checks] == ["the blank app renders", "the demo script runs through the app's services",
                                             "demo data was stored", "every page renders with the demo data",
                                             "the pages show the demo data"]
    assert "Created 3 expenses" in seed.output
    assert demo.seed_script(workspace) == GOOD_SEED and demo.seed_problem(workspace) is None
    assert approved_state(workspace) == before                       # nothing approved changed
    assert not (workspace.root / "data").exists() and not (d.runtime_dir(workspace) / "app").exists()
    assert "runtime/" in (workspace.root / ".gitignore").read_text()   # never part of a baseline
    assert actions(workspace)[-1] == "demo_data_generated"


@needs_runner
def test_a_seed_the_app_refuses_goes_back_to_the_developer_with_the_reason(tmp_path):
    workspace = approved_workspace(tmp_path)
    client = ScriptedClient([reply(FAILING_SEED), reply(GOOD_SEED)])
    seed = demo.generate_seed(workspace, runner(workspace, client))
    assert seed.attempts == 2 and len(client.calls) == 2
    second = client.calls[1]["messages"][-1]["content"]
    assert "Why it was refused in the dry run" in second and "greater than zero" in second


@needs_runner
def test_a_seed_that_breaks_the_contract_is_corrected_in_the_same_run(tmp_path):
    workspace = approved_workspace(tmp_path)
    client = ScriptedClient([reply(GOOD_SEED.replace("add_expense", "add_item")), reply(GOOD_SEED)])
    seed = demo.generate_seed(workspace, runner(workspace, client))
    assert seed.attempts == 1 and len(client.calls) == 2              # sent back inside the run
    assert "add_item" in client.calls[1]["messages"][-1]["content"]


@needs_runner
def test_when_no_valid_seed_comes_back_the_error_is_clear_and_nothing_changes(tmp_path):
    workspace = approved_workspace(tmp_path)
    before = approved_state(workspace)
    client = ScriptedClient([reply(FAILING_SEED)] * demo.MAX_SEED_ATTEMPTS)
    with pytest.raises(demo.DemoDataError, match=r"(?s)could not be generated after 3 attempts.*ValueError: The amount must be greater than zero\..*saved data are "
                                                 "unaffected"):
        demo.generate_seed(workspace, runner(workspace, client))
    assert demo.load_seed(workspace) is None and approved_state(workspace) == before
    assert actions(workspace)[-1] == "demo_data_failed"
    rejected = (demo.seed_dir(workspace) / demo.REJECTED_FILE).read_text()       # kept to diagnose, never run
    assert rejected.startswith("# Rejected:") and '("-5.00", "Office")' in rejected
    assert demo.seed_problem(workspace) == "no demo data has been generated yet"


@needs_runner
def test_when_the_model_gives_no_answer_at_all_the_generation_stops_after_one_attempt(tmp_path):
    """Audit, December 2026: an unreachable model (here a replay miss) was retried as two more full runs."""
    workspace = approved_workspace(tmp_path)
    before = approved_state(workspace)
    gateway = LLMGateway(config=LLMConfig(api_key="test-key-123-not-real", mode="replay"), client=ScriptedClient([]),
                         cache_dir=workspace.cache_dir)
    with pytest.raises(demo.DemoDataError, match=r"(?s)after 1 attempt\. Last problem: .*No recorded answer"):
        demo.generate_seed(workspace, AgentRunner(gateway, ToolRegistry(), ActivityLog(workspace.events_path)))
    runs = [e for e in ActivityLog(workspace.events_path).read() if e.event == "agent_run"]
    assert len(runs) == 1 and approved_state(workspace) == before and demo.load_seed(workspace) is None


@needs_runner
def test_only_an_approved_deployment_gets_a_demo(tmp_path):
    workspace = make_app_workspace(tmp_path)
    with pytest.raises(demo.DemoDataError, match="only an approved deployment"):
        demo.launch_demo(workspace)


# ---------- saved data, blank and demo side by side ----------

USER_RECORD = '[{"amount": "999.00", "category": "My own rent"}]'


@needs_runner
def test_saved_data_blank_and_demo_run_the_same_release_with_separate_data(tmp_path):
    workspace = approved_workspace(tmp_path)
    before = approved_state(workspace)
    saved_data = d.runtime_dir(workspace) / "app" / "data" / "expenses.json"
    saved_data.parent.mkdir(parents=True)
    saved_data.write_text(USER_RECORD)                                      # the user's own record, entered earlier
    client = ScriptedClient([reply(GOOD_SEED)])
    status = demo.launch_demo(workspace, generate=lambda: demo.generate_seed(workspace, runner(workspace, client)))
    saved = blank = None
    try:
        running = status.deployment
        assert status.running and status.healthy and running.mode == "demo" and running.seed.startswith("seed-")
        assert running.url.startswith("http://127.0.0.1:") and "Created 3 expenses" in running.note
        folder = Path(running.folder)
        assert folder.name.startswith(demo.DEMO_PREFIX) and workspace.root not in folder.parents
        assert len(json.loads((folder / "project" / "data" / "expenses.json").read_text())) == 3
        assert "DEMO" in (folder / "demo_launcher.py").read_text()
        for path in ("src/expense_app.py", "src/expense_book.py", d.LAUNCHER):     # the same approved code
            assert (folder / "project" / path).read_text() == (workspace.root / path).read_text()
        with pytest.raises(demo.DemoDataError, match="already running"):
            demo.launch_demo(workspace)

        saved = d.launch_local(workspace)                                   # resumes the user's data
        assert saved.healthy and saved.deployment.mode == "saved" and saved_data.read_text() == USER_RECORD

        blank = demo.launch_blank(workspace)                                # a genuinely empty dataset
        copy = Path(blank.deployment.folder)
        assert blank.healthy and blank.deployment.mode == "blank" and copy.name.startswith(demo.BLANK_PREFIX)
        assert not (copy / "project" / "data").exists() and "BLANK" in (copy / "blank_launcher.py").read_text()
        assert len({running.port, saved.deployment.port, blank.deployment.port}) == 3
        for path in ("src/expense_app.py", d.LAUNCHER):
            assert (copy / "project" / path).read_text() == (workspace.root / path).read_text()
        assert demo.blank_status(workspace).running and not demo.blank_status(workspace).stale
        with pytest.raises(demo.DemoDataError, match="already running"):
            demo.launch_blank(workspace)

        restarted = demo.restart_demo(workspace)
        assert restarted.healthy and Path(restarted.deployment.folder) != folder and not folder.exists()
        data = Path(restarted.deployment.folder) / "project" / "data" / "expenses.json"
        assert len(json.loads(data.read_text())) == 3                       # fresh data, not 6
        assert len(client.calls) == 1                                       # the stored seed is reused
    finally:
        assert demo.stop_demo(workspace)
        if blank is not None:
            assert demo.stop_blank(workspace)
        if saved is not None:
            assert d.stop_local(workspace)
    time.sleep(0.5)
    assert not demo.demo_status(workspace).running and not demo.stop_demo(workspace)
    assert not demo.blank_status(workspace).running and not copy.exists()
    assert saved_data.read_text() == USER_RECORD                            # never deleted, overwritten or seeded
    assert approved_state(workspace) == before
    history = [e.action for e in d.deployment_history(workspace)][::-1]
    assert history[-9:] == ["demo_data_generated", "deployment_demo_launched", "deployment_launched",
                             "deployment_blank_launched", "deployment_demo_stopped", "deployment_demo_launched",
                             "deployment_demo_stopped", "deployment_blank_stopped", "deployment_stopped"]
    events = {e.action: e for e in d.deployment_history(workspace)}
    assert events["deployment_demo_launched"].observation.startswith("DEMO:")
    assert events["deployment_demo_launched"].refs[0].startswith("seed-")
    assert events["deployment_launched"].observation.startswith("SAVED DATA:")
    assert events["deployment_blank_launched"].observation.startswith("BLANK:")
    assert "empty dataset" in events["deployment_blank_launched"].observation
    (trace,) = release_trace(workspace)
    assert {"demo_launched", "blank_launched", "launched"} <= {line.split()[-1] for line in trace.local}


@needs_runner
def test_a_changed_script_or_release_is_never_run_without_a_new_generation(tmp_path):
    workspace = approved_workspace(tmp_path)
    demo.generate_seed(workspace, runner(workspace, ScriptedClient([reply(GOOD_SEED)])))
    script = demo.seed_dir(workspace) / demo.SEED_FILE
    script.write_text(GOOD_SEED + "\nprint('edited')\n")
    assert demo.seed_problem(workspace) == "the stored demo script was changed after it was validated"
    with pytest.raises(demo.DemoDataError, match="changed after it was validated"):
        demo.launch_demo(workspace)                                         # no generator: nothing runs
    assert not demo.demo_status(workspace).running
    script.write_text(GOOD_SEED)
    assert demo.seed_problem(workspace) is None
    record = demo.load_seed(workspace).model_copy(update={"fingerprint": "an earlier release"})
    (demo.seed_dir(workspace) / demo.SEED_RECORD).write_text(record.model_dump_json())
    assert demo.seed_problem(workspace) == "the approved release changed since the demo data was generated"


@needs_runner
def test_a_stale_demo_is_cleared_with_its_data(tmp_path):
    workspace = approved_workspace(tmp_path)
    demo.generate_seed(workspace, runner(workspace, ScriptedClient([reply(GOOD_SEED)])))
    status = demo.launch_demo(workspace)
    d._stop_group(status.deployment.pid)                                    # the process dies on its own
    time.sleep(0.5)
    assert demo.demo_status(workspace).stale
    assert demo.stop_demo(workspace) is False
    assert not Path(status.deployment.folder).exists() and actions(workspace)[-1] == "deployment_demo_stale_cleared"


def page(name, rows=0, elements=6, figures=(), empty_tables=0, messages=()):
    return {"page": name, "rows": rows, "metrics": len(figures), "elements": elements, "figures": list(figures),
            "empty_tables": empty_tables, "messages": list(messages)}


def test_records_listed_in_columns_or_a_changed_key_figure_count_as_shown_data():
    blank = [page("main", figures=["0.00 CHF"], messages=["No expenses match the current filter."])]
    listed = [page("main", elements=96, figures=["1,234.50 CHF"])]
    assert demo._shows_data(blank, listed).ok
    assert demo._shows_data(blank, [dict(blank[0], figures=["99.00 CHF"])]).ok
    unchanged = demo._shows_data(blank, [dict(blank[0])])
    assert not unchanged.ok and "NOT populated, still showing their empty state: main" in unchanged.detail


def test_every_record_page_must_be_populated_but_forms_and_exports_are_only_reported():
    blank = [page("Overview", figures=["0.00 CHF"]), page("Clients", empty_tables=1),
             page("Invoices", messages=["No invoices yet. Create one below."]), page("Settings", elements=9),
             page("Export CSV", elements=3)]
    full = [page("Overview", figures=["61,247.37 CHF"]), page("Clients", rows=11),
            page("Invoices", rows=33), page("Settings", elements=9), page("Export CSV", elements=3)]
    check = demo._shows_data(blank, full)
    assert check.ok, check.detail
    assert "3 of 5 page(s) populated (Overview, Clients, Invoices)" in check.detail
    assert "no records expected (forms or exports): Settings, Export CSV" in check.detail
    only_dashboard = [full[0], page("Clients", empty_tables=1), dict(blank[2]), full[3], full[4]]
    check = demo._shows_data(blank, only_dashboard)
    assert not check.ok                                    # a populated dashboard alone is not enough
    assert "NOT populated, still showing their empty state: Clients, Invoices" in check.detail
    assert not demo._shows_data(blank[3:], full[3:]).ok    # nothing populated at all


def test_a_red_alert_about_the_data_is_not_a_broken_page_but_a_shown_failure_is():
    """December 2026 browser run: the Populated Demo of an invoice tracker failed three generations in a row on
    "Dashboard: 2 invoice(s) are more than 30 days overdue and need action." The app shows that alert with st.error
    by design; realistic demo data has overdue invoices."""
    def shown(name, errors=(), exceptions=()):
        return {"page": name, "errors": list(errors), "exceptions": list(exceptions)}

    blank = [shown("Dashboard"), shown("Settings", errors=["Could not read settings.json"])]
    alert = [shown("Dashboard", errors=["2 invoice(s) are more than 30 days overdue and need action."]),
             shown("Settings", errors=["Could not read settings.json"])]           # already broken when blank
    assert demo.page_failures(blank, alert) == []
    failing = [shown("Dashboard", errors=["Could not load the invoices: database is locked"]), blank[1]]
    assert demo.page_failures(blank, failing) == ["Dashboard: Could not load the invoices: database is locked"]
    crashed = [shown("Dashboard", exceptions=["KeyError: 'total'"]), blank[1]]
    assert demo.page_failures(blank, crashed) == ["Dashboard: KeyError: 'total'"]


def test_the_demo_message_does_not_double_the_seed_summary_period(tmp_path):
    """December 2026 browser journey: "... spending 2654.95 CHF.. It runs the same approved code"."""
    from finagent.orchestrator.deployment import DeploymentStatus, LocalDeployment
    from finagent.artifacts.workspace import Workspace
    from finagent.ui.deployment_views import _demo_result
    workspace = Workspace.create(tmp_path / "w", "Demo")
    deployment = LocalDeployment(pid=1, port=8508, url="http://127.0.0.1:8508", started_at="now", deployment_version=1,
                                 folder="x", isolation="os-sandbox", mode="demo", note="Demo data created: 3 bills.")
    result = _demo_result(workspace, DeploymentStatus(running=True, healthy=True, deployment=deployment), {}, "is running")
    assert "is running at http://127.0.0.1:8508 with sample data. Demo data: Demo data created: 3 bills. It runs the " \
           "same approved code" in result.text
    deployment.note = "Seeded 9 categories, 39 transactions."      # "with Seeded 9 categories" read as one sentence
    seeded = _demo_result(workspace, DeploymentStatus(running=True, healthy=True, deployment=deployment), {},
                          "is running").text
    assert "with Seeded" not in seeded and "Demo data: Seeded 9 categories, 39 transactions. It runs" in seeded
    assert ".." not in result.text
    deployment.note = None
    text = _demo_result(workspace, DeploymentStatus(running=True, healthy=True, deployment=deployment), {}, "is running").text
    assert "with sample data. It runs" in text


def test_an_upload_page_is_not_required_to_show_the_demo_data():
    """S3 Treasury run (2026-12-07): the AR import page shows its per-row report only after the user uploads a CSV;
    the seed may not write files, so the page stayed on its empty state and the populated demo was refused after
    three paid attempts. A page with a file uploader is filled from the user's file: reported, never refused."""
    blank = [{"page": "Accounts", "rows": 0, "elements": 2, "figures": [], "empty_tables": 1, "messages": []},
             {"page": "AR import", "rows": 0, "elements": 2, "figures": [], "empty_tables": 0, "uploaders": 1,
              "messages": ["No AR items imported yet."]}]
    seeded = [dict(blank[0], rows=4, empty_tables=0), dict(blank[1])]
    check = demo._shows_data(blank, seeded)
    assert check.ok, check.detail
    assert "upload pages (filled from the user's file): AR import" in check.detail
    assert '"uploaders"' in demo.PAGE_WALK or "uploaders" in demo.PAGE_WALK     # the page walk counts them
