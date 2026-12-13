"""The Blueprint's deterministic P4 code checks (finagent/orchestrator/code_checks.py): conformance_check and
safety_scan block, sequence_check and fin_lint report. In the Developer's run (the module is corrected in the same
run) and at the final P4 submission (check_assembly)."""
import pytest

from finagent.orchestrator import code_checks as c
from finagent.orchestrator import module_generation
from finagent.orchestrator.code_assembly import AssemblyError, check_assembly, submit_code_proposal
from tests.test_code_assembly import (CATEGORY, EXPENSE, SERVICE, ScriptedClient, final, generate_and_accept,
                                      generator, make_workspace)


# ---------- safety_scan ----------

@pytest.mark.parametrize("source, finding", [
    ("import subprocess\n", "imports subprocess"),
    ("from subprocess import run\n", "imports from subprocess"),
    ("import os\nos.system('ls')\n", "calls os.system()"),
    ("from os import system\n", "imports os.system"),
    ("x = eval('1 + 1')\n", "calls eval()"),
    ("import shutil\nshutil.rmtree('data')\n", "calls shutil.rmtree()"),
    ("import pickle\n", "imports pickle"),
    ("import http.server\n", "imports http.server"),
])
def test_dangerous_calls_and_imports_are_found(source, finding):
    assert any(finding in f for f in c.safety_findings(source)), c.safety_findings(source)


def test_ordinary_persistence_code_is_safe():
    source = ("import json\nimport os\nimport tempfile\nfrom pathlib import Path\n\n"
              "def save(path: Path, rows: list) -> None:\n"
              "    fd, tmp = tempfile.mkstemp(dir=path.parent)\n    os.close(fd)\n"
              "    Path(tmp).write_text(json.dumps(rows))\n    os.replace(tmp, path)\n"
              "    if os.path.exists(path):\n        os.remove(tmp) if os.path.exists(tmp) else None\n")
    assert c.safety_findings(source) == []


# ---------- fin_lint ----------

FLAWED = '''from datetime import date
from decimal import Decimal


class InvoiceService:
    def total_due(self, amount: float, fee: float) -> float:
        return round(amount + fee, 2)

    def is_overdue(self, due: date) -> bool:
        return due < date.today()

    def convert(self, balance) -> float:
        return float(balance) * 1.1
'''


def test_floats_on_money_hidden_clocks_and_round_are_flagged_outside_the_interface():
    notes = c.fin_lint(FLAWED, "service")
    assert any("float" in n and "Decimal" in n for n in notes)
    assert any("hidden current-time calls" in n and "(lines 10)" in n for n in notes)
    assert any("round() on amounts" in n and "Decimal.quantize" in n for n in notes)
    assert c.fin_lint(FLAWED, "ui") == []                         # the interface may convert for charts


def test_decimal_money_with_an_explicit_as_of_date_is_clean():
    source = '''from datetime import date
from decimal import ROUND_HALF_UP, Decimal


class AgingService:
    def outstanding(self, amount: Decimal, as_of: date = date.today()) -> Decimal:
        return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def share(self, part: Decimal, whole: Decimal) -> float:
        rate: float = float(part / whole)
        return rate
'''
    assert c.fin_lint(source, "service") == []


# ---------- conformance_check and sequence_check ----------

def test_conformance_reports_a_missing_class_or_design_method():
    assert c.conformance_findings_for("ExpenseService", ["add"], "src/s.py", SERVICE) is None
    missing = c.conformance_findings_for("ExpenseService", ["add", "remove"], "src/s.py", SERVICE)
    assert missing == "src/s.py: ExpenseService lacks the design methods remove"
    assert "does not define the design class Budget" in c.conformance_findings_for("Budget", [], "src/s.py", SERVICE)


@pytest.mark.parametrize("participants", [
    'participant "ExpenseService" as CLS_ExpenseService\nparticipant "Expense" as CLS_Expense\n',
    'participant "CLS_ExpenseService" as CLS_ExpenseService\nparticipant "CLS_Expense" as CLS_Expense\n',
])
def test_sequence_messages_are_checked_in_the_callers_class_in_both_notations(participants):
    diagram = ("@startuml\nactor User as ACT_User\n" + participants +
               "ACT_User -> CLS_ExpenseService : add(expense)\n"
               "CLS_ExpenseService -> CLS_Expense : validate()\n"
               "CLS_ExpenseService -> CLS_ExpenseService : append(expense)\n"
               "CLS_Expense --> CLS_ExpenseService : ok\n@enduml\n")
    assert c.sequence_messages(diagram) == [("ExpenseService", "Expense", "validate"),
                                             ("ExpenseService", "ExpenseService", "append")]
    findings = c.sequence_findings({"seq_uc01.puml": diagram}, {"src/expense_service.py": ("ExpenseService", SERVICE)})
    assert findings == ["seq_uc01.puml: ExpenseService -> Expense.validate() is not called in src/expense_service.py"]


# ---------- in the Developer's run ----------

@pytest.fixture
def workspace(tmp_path):
    return make_workspace(tmp_path)


def test_a_module_without_its_design_method_is_corrected_in_the_same_run(workspace):
    generate_and_accept(workspace, {"src/category.py": CATEGORY, "src/expense.py": EXPENSE})
    without_add = SERVICE.replace("def add(", "def record(")
    client = ScriptedClient([final("src/expense_service.py", without_add), final("src/expense_service.py", SERVICE)])
    generator(workspace, client).generate_next()
    assert len(client.calls) == 2
    assert "ExpenseService lacks the design methods add" in client.calls[1]["messages"][-1]["content"]


def test_unsafe_code_is_refused_in_the_same_run(workspace):
    generate_and_accept(workspace, {"src/category.py": CATEGORY, "src/expense.py": EXPENSE})
    unsafe = "import subprocess\n" + SERVICE
    client = ScriptedClient([final("src/expense_service.py", unsafe), final("src/expense_service.py", SERVICE)])
    generator(workspace, client).generate_next()
    assert len(client.calls) == 2 and "imports subprocess" in client.calls[1]["messages"][-1]["content"]


def test_a_package_the_deployment_refuses_is_corrected_in_the_same_run(workspace):
    """S3 Treasury run (2026-12-07): a P7 fix imported pandas; code and tests were approved, and only P6 refused it
    ("the code imports pandas, which is not an allowed package"), after the whole request had run. The Developer's
    own run refuses a package outside streamlit, requests and the standard library, as P6 would."""
    generate_and_accept(workspace, {"src/category.py": CATEGORY, "src/expense.py": EXPENSE})
    with_pandas = "import pandas as pd\n" + SERVICE
    client = ScriptedClient([final("src/expense_service.py", with_pandas), final("src/expense_service.py", SERVICE)])
    generator(workspace, client).generate_next()
    assert len(client.calls) == 2 and "pandas" in client.calls[1]["messages"][-1]["content"]


# ---------- at the final P4 submission ----------

def test_modules_accepted_before_the_checks_existed_are_checked_at_submission(workspace, monkeypatch):
    monkeypatch.setattr(module_generation, "safety_findings", lambda source: [])
    monkeypatch.setattr(module_generation, "conformance_findings_for", lambda *args: None)
    unsafe_and_incomplete = "import subprocess\n" + SERVICE.replace("def add(", "def record(")
    generate_and_accept(workspace, {"src/category.py": CATEGORY, "src/expense.py": EXPENSE,
                                    "src/expense_service.py": unsafe_and_incomplete})
    check = check_assembly(workspace)
    assert not check.ready
    assert any("ExpenseService lacks the design methods add" in p and "send the module back" in p
               for p in check.problems)
    assert any("src/expense_service.py: unsafe code, line 1: imports subprocess" in p for p in check.problems)
    with pytest.raises(AssemblyError, match="lacks the design methods add"):
        submit_code_proposal(workspace)


def test_sequence_and_finance_findings_are_reported_without_blocking(workspace):
    behavior = workspace.root / "design" / "behavior"
    behavior.mkdir(parents=True, exist_ok=True)
    (behavior / "seq_uc01.puml").write_text(
        '@startuml\nparticipant "ExpenseService" as CLS_ExpenseService\nparticipant "Expense" as CLS_Expense\n'
        "CLS_ExpenseService -> CLS_Expense : validate()\n@enduml\n")
    service = SERVICE.replace("        self.expenses.append(expense)\n",
                              "        self.expenses.append(expense)\n\n"
                              "    def total_amount(self) -> float:\n"
                              "        return float(sum(e.amount for e in self.expenses))\n")
    generate_and_accept(workspace, {"src/category.py": CATEGORY, "src/expense.py": EXPENSE})
    client = ScriptedClient([final("src/expense_service.py", service)] * 2)
    generator(workspace, client).generate_next()                       # the fin_lint note goes back once
    generator(workspace).accept_module("src/expense_service.py")
    check = check_assembly(workspace)
    assert check.ready, check.problems
    assert any("seq_uc01.puml: ExpenseService -> Expense.validate() is not called" in w for w in check.warnings)
    assert any("amounts typed or converted as float" in w for w in check.warnings)


PAGE = '''import streamlit as st


class ExpensePage:
    def render(self):
        st.header("Expenses")
        if st.button("Add"):
            st.session_state["message"] = "Added"
            st.rerun()
'''


def test_a_page_that_redraws_itself_with_st_rerun_follows_its_self_render_message():
    """The Designer draws the redraw after an action as Page -> Page : render(); the module rules make the page call
    st.rerun(), which runs render() again. Found in the December 2026 browser journey: 7 false warnings."""
    diagram = ('@startuml\nactor User as ACT_User\nparticipant "ExpensePage" as CLS_ExpensePage\n'
               "ACT_User -> CLS_ExpensePage : add()\nCLS_ExpensePage -> CLS_ExpensePage : render()\n@enduml\n")
    assert c.sequence_findings({"seq.puml": diagram}, {"src/expense_page.py": ("ExpensePage", PAGE)}) == []
    without_rerun = PAGE.replace("            st.rerun()\n", "")
    assert c.sequence_findings({"seq.puml": diagram}, {"src/expense_page.py": ("ExpensePage", without_rerun)}) == [
        "seq.puml: ExpensePage -> ExpensePage.render() is not called in src/expense_page.py"]
    other = diagram.replace("CLS_ExpensePage -> CLS_ExpensePage : render()", "CLS_ExpensePage -> CLS_ExpensePage : refresh()")
    assert c.sequence_findings({"seq.puml": other}, {"src/expense_page.py": ("ExpensePage", PAGE)}) == [
        "seq.puml: ExpensePage -> ExpensePage.refresh() is not called in src/expense_page.py"]
