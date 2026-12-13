"""UI standards for generated apps (after the Trial #2 showcase): what the Designer and Developer are told about
dashboards, financial formatting and charts, and the static notes that catch the visual defects the populated
AR Manager showed (bar charts in alphabetical order, amounts without thousands separators, an input drawn twice).
Generic: nothing here names an application."""

from finagent.agents.definitions import designer_spec
from finagent.orchestrator.code_contracts import review_notes
from finagent.orchestrator.module_generation import UI_MODULE_RULES, module_spec
from finagent.orchestrator.module_plan import ModuleTask


def _notes(source: str, layer: str = "ui") -> str:
    return " | ".join(review_notes(source, layer))


# ---------- charts ----------

def test_a_bar_chart_left_in_alphabetical_order_is_noted():
    source = '''import streamlit as st


class ReportView:
    def render(self, totals: dict) -> None:
        st.header("Report")
        st.bar_chart(totals)
'''
    assert "st.bar_chart without sort= (lines 7)" in _notes(source)


def test_a_bar_chart_in_a_chosen_order_is_not_noted():
    source = '''import streamlit as st


class ReportView:
    def render(self, rows: list) -> None:
        st.header("Report")
        st.bar_chart(rows, x="Bucket", y="Amount (CHF)", sort=False)
'''
    assert "bar_chart" not in _notes(source)


# ---------- financial formatting ----------

def test_amounts_without_thousands_separators_are_noted():
    source = '''import streamlit as st


class LedgerView:
    def render(self, amount, currency: str) -> None:
        st.header("Ledger")
        st.write(f"Balance: {amount:.2f} {currency}")
        st.write(format(amount, ".0f"))
'''
    assert "without thousands separators (lines 7, 8)" in _notes(source)


def test_separated_amounts_percentages_and_rates_are_not_noted():
    source = '''import streamlit as st


class LedgerView:
    def render(self, amount, share, rate) -> None:
        st.header("Ledger")
        st.write(f"Balance: {amount:,.2f} CHF, {share:.1f}% of the total, rate {rate:.6f}")
'''
    assert "thousands" not in _notes(source)


def test_formatting_notes_concern_user_interface_modules_only():
    source = 'def label(amount) -> str:\n    return f"{amount:.2f}"\n'
    assert review_notes(source, "domain") == []
    assert review_notes(source, "ui")


# ---------- entry module and navigation ----------

ENTRY = '''import streamlit as st


class App:
    def run(self) -> None:
        st.set_page_config(page_title="Ledger", layout="wide")
        with st.sidebar:
            as_of = st.date_input("As-of date")
        page = st.sidebar.radio("Navigation", ["Overview", "Entries"])
{extra}        self.entries_view.render(as_of)
'''


def test_an_entry_module_drawing_a_page_input_is_noted():
    source = ENTRY.format(extra='        search = st.text_input("Search entries")\n')
    assert "the entry module draws inputs on the page (lines 10)" in _notes(source)


def test_sidebar_inputs_of_the_entry_module_are_not_noted():
    assert "entry module" not in _notes(ENTRY.format(extra=""))


def test_a_one_page_app_whose_entry_module_is_the_page_is_not_noted():
    source = '''import streamlit as st


class App:
    def run(self) -> None:
        st.set_page_config(page_title="Tracker", layout="wide")
        self.render_form()

    def render_form(self) -> None:
        amount = st.text_input("Amount (CHF)")
'''
    assert "entry module" not in _notes(source)


# ---------- what the agents are told ----------

def _prompt(layer: str) -> str:
    task = ModuleTask(position=1, class_id="CLS-X", class_name="X", path="src/x.py", layer=layer)
    return module_spec(task).system_prompt


def test_user_interface_modules_get_the_formatting_chart_and_dashboard_standards():
    prompt = _prompt("ui")
    for standard in (
        "NumberColumn(format='%,.2f')",           # numbers stay numbers: separators, minus sign, numeric sort
        "format='%,.2f'",                         # key figures
        "{amount:,.2f} {currency}",               # amounts in sentences
        "ISO currency codes",
        "sort=False",                             # categories in a meaningful order
        "values >= 0",                            # no negative axes for balances
        "ProgressColumn",                         # long names in a table, not cut-off chart labels
        "figures the key figures above already show, or the same breakdown twice",
        "border=True",                            # KPI cards
        "st.tabs",                                # actions grouped, not a long column of forms
        "no input appears twice",
        "without any Streamlit call",             # build method reusable by tests and demo data
    ):
        assert standard in prompt, standard
    assert len(UI_MODULE_RULES) == 10


def test_other_layers_do_not_get_the_user_interface_standards():
    prompt = _prompt("service")
    assert "NumberColumn" not in prompt and "st.bar_chart" not in prompt


def test_the_designer_plans_a_summary_object_for_dashboards_and_a_drawing_free_build_method():
    prompt = designer_spec().system_prompt
    assert "a service method returns one summary object with everything the page shows" in prompt
    assert "no business calculation lives in a page" in prompt
    assert "creates the repositories and services without drawing anything" in prompt
    assert "the overview first" in prompt
