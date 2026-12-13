"""Stage B (after Trial #2): checks that keep weak generated code from reaching the reviewer unnoticed.

Each test reproduces a defect Trial #2 shipped or had to send back by hand: a wrong constructor call to the
project's exception class (a TypeError on the first invalid input), requirement IDs in error messages, guessed
attribute names, UI handlers no widget calls, no entry point, and a Developer that never saw the classes it
received from its dependencies. Real workspace, runner and gateway; scripted model; nothing generated is run."""

from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.code_assembly import _application_findings
from finagent.orchestrator.code_contracts import constructors, contract_problems, review_notes
from finagent.orchestrator.context import ContextBuilder, public_api
from finagent.orchestrator.module_generation import (
    MODULE_MAX_STEPS,
    missing_actions,
    module_context,
    module_result_schema,
    ui_actions,
)
from finagent.orchestrator.module_plan import build_module_plan
from tests.test_module_generation import (
    ScriptedClient,
    approve,
    approve_module,
    file,
    final,
    generator,
    module_events,
    user_message,
)

VALIDATION_ERROR = '''class ValidationError(ValueError):
    """Invalid user input (REQ-003)."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message
'''

MONEY = '''from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Money:
    """An amount in one currency (REQ-001)."""

    amount: Decimal
    currency: str = "CHF"

    def add(self, other: "Money") -> "Money":
        """Sum of two amounts in the same currency."""
        return Money(self.amount + other.amount, self.currency)

    def _check(self) -> None:
        pass
'''

# Trial #2, invoice_line.py r1: ValidationError(message) although the class needs (field, message)
LINE_WRONG = '''from decimal import Decimal

from src.money import Money
from src.validation_error import ValidationError


class InvoiceLine:
    """One line of an invoice (REQ-002)."""

    def __init__(self, quantity: Decimal, price: Money) -> None:
        if quantity <= 0:
            raise ValidationError("quantity must be positive")
        self.total = Money(price.amount * quantity, price.currency, "rounded")
'''

LINE_RIGHT = '''from decimal import Decimal

from src.money import Money
from src.validation_error import ValidationError


class InvoiceLine:
    """One line of an invoice (REQ-002)."""

    def __init__(self, quantity: Decimal, price: Money) -> None:
        if quantity <= 0:
            raise ValidationError("quantity", "must be positive")
        self.total = Money(price.amount * quantity, currency=price.currency)
'''


# ---------- the contract check: calls must match the real constructors ----------

def test_calls_that_cannot_match_the_real_constructor_are_found_before_review():
    known = constructors({"src/validation_error.py": VALIDATION_ERROR, "src/money.py": MONEY})
    problems = contract_problems(LINE_WRONG, known)
    assert problems == [
        "line 12: ValidationError(...) is called without message; its constructor is "
        "ValidationError(field: str, message: str)",
        "line 13: Money(...) is called with 3 positional argument(s), but its constructor is "
        "Money(amount: Decimal, currency: str = 'CHF')",
    ]
    assert contract_problems(LINE_RIGHT, known) == []


def test_only_certain_mismatches_are_reported():
    open_ended = {"src/errors.py": "class AppError(Exception):\n    pass\n",
                  "src/flexible.py": "class Flexible:\n    def __init__(self, *args, **kwargs):\n        pass\n",
                  "src/model.py": "from enum import Enum\n\n\nclass Kind(Enum):\n    A = 'A'\n"}
    caller = ("from src.errors import AppError\nfrom src.flexible import Flexible\nfrom src.model import Kind\n\n"
              "AppError('a', 'b', 'c')\nFlexible(1, 2, x=3)\nKind('A')\n")
    assert contract_problems(caller, constructors(open_ended)) == []
    # a local class with the same name is not the project's class
    local = "class ValidationError(Exception):\n    pass\n\n\nValidationError('only a message')\n"
    assert contract_problems(local, constructors({"src/validation_error.py": VALIDATION_ERROR})) == []


# ---------- review notes: likely defects, shown before the reviewer reads the module ----------

def test_requirement_ids_in_user_text_are_noted_but_docstrings_may_name_them():
    source = ('def check(amount):\n    """Refuse negative amounts (REQ-004)."""\n'
              '    if amount < 0:\n        raise ValueError("REQ-004: the amount must not be negative")\n')
    assert review_notes(source) == ["text shown to users names requirement IDs (lines 4); keep REQ-### in "
                                    "docstrings only"]
    assert review_notes(source.replace("REQ-004: ", "")) == []


def test_guessing_attribute_names_is_noted_but_a_few_getattr_calls_are_not():
    probing = "\n".join(f"v{i} = getattr(obj, 'name{i}', None)" for i in range(4))
    assert any("probes attributes with getattr/hasattr" in n for n in review_notes(probing))
    assert review_notes("\n".join(probing.splitlines()[:3])) == []
    streamlit = "\n".join(f"getattr(st, 'x{i}', None)" for i in range(6))
    assert review_notes(streamlit) == []


UI_HANDLERS_ONLY = '''import streamlit as st


class PaymentView:
    def __init__(self, service):
        self.service = service

    def render(self):
        st.header("Payments")
        st.write("Record payments here.")

    def submit_payment(self, amount):
        self.service.record(amount)
'''

UI_COMPLETE = '''import streamlit as st


class PaymentView:
    def __init__(self, service):
        self.service = service

    def render(self):
        st.header("Payments")
        with st.form("pay"):
            amount = st.text_input("Amount")
            if st.form_submit_button("Record payment"):
                self.submit_payment(amount)
        st.dataframe([], hide_index=True, width="stretch")

    def download_csv(self):
        st.download_button("Download CSV", data="a,b")

    def submit_payment(self, amount):
        self.service.record(amount)
'''


def test_ui_actions_no_widget_calls_are_noted():
    assert review_notes(UI_HANDLERS_ONLY, "ui") == [
        "PaymentView: no widget on its pages calls submit_payment; every user action needs a form or button"]
    no_page = UI_HANDLERS_ONLY.replace("    def render(self):\n        st.header(\"Payments\")\n"
                                       "        st.write(\"Record payments here.\")\n\n", "")
    assert review_notes(no_page, "ui") == [
        "PaymentView has actions (submit_payment) but no page method that shows them to the user"]
    # download_csv draws its own widget (another module may call it): not an unused action
    assert review_notes(UI_COMPLETE, "ui") == []
    assert review_notes(UI_HANDLERS_ONLY, "service") == []      # the UI checks apply to UI modules only


def test_the_deprecated_streamlit_width_argument_is_noted():
    source = UI_COMPLETE.replace('width="stretch"', "use_container_width=True")
    assert review_notes(source, "ui") == [
        "use_container_width is deprecated in the installed Streamlit; use width='stretch'"]


# ---------- the public API shown for dependencies the Developer does not see in full ----------

def test_the_public_api_lists_the_interface_without_bodies_or_private_helpers():
    api = public_api(MONEY + "\n\ndef parse(text: str) -> Money:\n    return Money(text)\n"
                     + VALIDATION_ERROR)
    assert "@dataclass(frozen=True)" in api and "class Money:" in api
    assert "amount: Decimal" in api and "currency: str = 'CHF'" in api
    assert "def add(self, other: 'Money') -> 'Money'" in api and "Sum of two amounts" in api
    assert "def parse(text: str) -> Money" in api
    assert "class ValidationError(ValueError):" in api and "def __init__(self, field: str, message: str)" in api
    assert "self.field" in api and "self.message" in api
    assert "_check" not in api and "return Money(" not in api and "super().__init__" not in api
    assert public_api("def broken(:\n") == ""


# ---------- the plan and the context of one module ----------

AC = {"given": "a draft invoice", "when": "a line is added", "then": "it is totalled"}
REQUIREMENTS = RequirementsDocument.model_validate({"project": "Global Receivables", "requirements": [
    {"id": "REQ-001", "title": "Money", "statement": "The system shall keep amounts with their currency.", "acceptance": [AC]},
    {"id": "REQ-002", "title": "Invoice lines", "statement": "The system shall total invoice lines.", "acceptance": [AC]},
    {"id": "REQ-003", "title": "Validation", "statement": "The system shall refuse invalid input.", "acceptance": [AC]},
]})

DESIGN = DesignModel.model_validate({"project": "Global Receivables", "classes": [
    {"id": "CLS-InvoiceView", "name": "InvoiceView", "layer": "ui", "traces": ["REQ-002"],
     "methods": [{"name": "render", "params": [{"name": "service", "type": "InvoiceService"}], "returns": "None"}]},
    {"id": "CLS-InvoiceService", "name": "InvoiceService", "layer": "service", "traces": ["REQ-002"],
     "methods": [{"name": "add_line", "params": [{"name": "quantity", "type": "Decimal"}],
                  "returns": "InvoiceLine"}]},
    {"id": "CLS-InvoiceLine", "name": "InvoiceLine", "traces": ["REQ-002"],
     "attributes": [{"name": "total", "type": "Money"}]},
    {"id": "CLS-Money", "name": "Money", "traces": ["REQ-001"], "attributes": [{"name": "amount", "type": "Decimal"}]},
    {"id": "CLS-ValidationError", "name": "ValidationError", "traces": ["REQ-003"],
     "attributes": [{"name": "field", "type": "str"}, {"name": "message", "type": "str"}]},
]})


def make_workspace(root):
    workspace = Workspace.create(root / "ar", "Global Receivables")
    workspace.save_requirements(REQUIREMENTS)
    workspace.save_design(DESIGN)
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    workspace.save_manifest(manifest)
    return workspace


def test_exception_classes_are_planned_before_the_domain_classes_that_raise_them():
    order = [t.class_name for t in build_module_plan(DESIGN).tasks]
    # nothing in the design links InvoiceLine to ValidationError, yet it raises it: it must exist first
    assert order == ["ValidationError", "Money", "InvoiceLine", "InvoiceService", "InvoiceView"]


def test_a_module_sees_the_product_the_exceptions_and_the_classes_its_dependencies_return(tmp_path):
    workspace = make_workspace(tmp_path)
    approve_module(workspace, "src/validation_error.py", VALIDATION_ERROR)
    approve_module(workspace, "src/money.py", MONEY)
    approve_module(workspace, "src/invoice_line.py", LINE_RIGHT)
    plan = build_module_plan(DESIGN)
    view = plan.task_for("CLS-InvoiceView")
    context = module_context(workspace, DESIGN, REQUIREMENTS, plan, view)
    assert "## Product\nGlobal Receivables (the name the application shows to its users)" in context
    assert "## Exception classes of the design" in context
    assert "def __init__(self, field: str, message: str)" in context
    reached = context.split("## Classes reached through your dependencies")[1]
    # the view depends on the service only, but receives InvoiceLine and Money objects through it
    assert "class InvoiceLine:" in reached and "class Money:" in reached
    assert "price.amount * quantity" not in reached                          # API only, never bodies


# ---------- module generation: contract problems block, review notes get one correction round ----------

def test_a_wrong_constructor_call_is_sent_back_in_the_same_run(tmp_path):
    workspace = make_workspace(tmp_path)
    approve_module(workspace, "src/validation_error.py", VALIDATION_ERROR)
    approve_module(workspace, "src/money.py", MONEY)
    client = ScriptedClient([final([file("src/invoice_line.py", LINE_WRONG)]),
                             final([file("src/invoice_line.py", LINE_RIGHT)])])
    outcome = generator(workspace, client).generate_next()
    assert outcome.status == "staged" and outcome.staged == "src/invoice_line.py" and outcome.notes == []
    assert "ValidationError(...) is called without message" in user_message(client, 1)
    assert "its constructor is ValidationError(field: str, message: str)" in user_message(client, 1)


def test_review_notes_get_one_correction_round_then_go_to_the_reviewer(tmp_path):
    workspace = make_workspace(tmp_path)
    approve_module(workspace, "src/validation_error.py", VALIDATION_ERROR)
    approve_module(workspace, "src/money.py", MONEY)
    noted = LINE_RIGHT.replace('"must be positive"', '"must be positive (REQ-002)"')
    client = ScriptedClient([final([file("src/invoice_line.py", noted)]),
                             final([file("src/invoice_line.py", noted)])])
    outcome = generator(workspace, client).generate_next()
    assert "needs these fixes before review: text shown to users names requirement IDs" in user_message(client, 1)
    # the notes are a heuristic: they never stop a run; what remains is shown to the reviewer and logged
    assert outcome.status == "staged" and len(client.calls) == 2
    assert outcome.notes == ["text shown to users names requirement IDs (lines 12); keep REQ-### in docstrings only"]
    assert "review notes: text shown to users" in module_events(workspace, "module_staged")[-1].observation


def test_contract_problems_always_block_while_notes_block_only_once():
    known = constructors({"src/validation_error.py": VALIDATION_ERROR, "src/money.py": MONEY})
    schema = module_result_schema("src/invoice_line.py", known, "domain", note_rounds=1)
    wrong = {"files": [file("src/invoice_line.py", LINE_WRONG)]}
    for _ in range(MODULE_MAX_STEPS):
        try:
            schema.model_validate(wrong)
            raise AssertionError("a wrong constructor call was accepted")
        except ValueError as exc:
            assert "do not match their real constructors" in str(exc)
    noted = {"files": [file("src/invoice_line.py", LINE_RIGHT.replace("positive", "positive REQ-002"))]}
    try:
        schema.model_validate(noted)
        raise AssertionError("the first round with notes was accepted")
    except ValueError as exc:
        assert "needs these fixes before review" in str(exc)
    assert schema.model_validate(noted).files[0].path == "src/invoice_line.py"


# ---------- the whole application: problems no single module review can see ----------

def test_an_application_nothing_starts_is_a_blocking_problem():
    view = "import streamlit as st\n\n\nclass AppShell:\n    def run(self):\n        st.title('AR')\n"
    problems = _application_findings({"src/app_shell.py": view}, ["src/app_shell.py"])
    assert len(problems) == 1 and problems[0].startswith("the application cannot be started:")
    started = view + "\n\nif __name__ == '__main__':\n    AppShell().run()\n"
    assert _application_findings({"src/app_shell.py": started}, ["src/app_shell.py"]) == []


def test_a_module_regenerated_after_its_callers_is_caught_at_assembly():
    changed = VALIDATION_ERROR.replace("field: str, message: str", "code: str, field: str, message: str")
    sources = {"src/validation_error.py": changed, "src/money.py": MONEY, "src/invoice_line.py": LINE_RIGHT}
    problems = _application_findings(sources, ["src/invoice_line.py"])
    assert problems == ["src/invoice_line.py line 12: ValidationError(...) is called without message; its "
                        "constructor is ValidationError(code: str, field: str, message: str)"]


# ---------- the Tester starts the real page once ----------

def test_the_tester_is_asked_for_one_smoke_test_of_the_streamlit_entry(tmp_path):
    workspace = make_workspace(tmp_path)
    manifest = workspace.load_manifest()
    approve(manifest, "code")
    workspace.save_manifest(manifest)
    view = ("import streamlit as st\n\n\nclass InvoiceView:\n    def render(self):\n        st.title('AR')\n\n\n"
            "if __name__ == '__main__':\n    InvoiceView().render()\n")
    (workspace.root / "src" / "invoice_view.py").write_text(view)
    section = ContextBuilder(workspace).for_tester().section("Application entry (Streamlit)")
    assert section.startswith("src/invoice_view.py starts the application.")
    assert "AppTest.from_file" in section and "not app.exception" in section
    (workspace.root / "src" / "invoice_view.py").write_text(view.split("\n\nif __name__")[0] + "\n")
    assert ContextBuilder(workspace).for_tester().section("Application entry (Streamlit)") is None


# ---------- user actions the requirements need but no widget offers ----------

ACTION_DESIGN = DesignModel.model_validate({"project": "Global Receivables", "classes": [
    {"id": "CLS-InvoiceView", "name": "InvoiceView", "layer": "ui", "traces": ["REQ-002"],
     "methods": [{"name": "render", "params": [{"name": "service", "type": "InvoiceService"}], "returns": "None"}]},
    {"id": "CLS-InvoiceService", "name": "InvoiceService", "layer": "service", "traces": ["REQ-002"], "methods": [
        {"name": "add_line", "params": [{"name": "quantity", "type": "Decimal"}], "returns": "None"},
        {"name": "remove_line", "params": [{"name": "line_id", "type": "str"}], "returns": "None"},
        {"name": "delete_draft", "params": [{"name": "invoice_id", "type": "str"}], "returns": "None",
         "traces": ["REQ-002"]},
        {"name": "write_off", "params": [{"name": "invoice_id", "type": "str"}], "returns": "None",
         "traces": ["REQ-009"]},                                      # another screen's requirement
        {"name": "list_invoices", "returns": "list[str]"},            # a query, not an action
        {"name": "build_summary", "returns": "str"},
    ]},
]})


def test_ui_actions_are_the_data_changing_service_methods_of_the_views_requirements():
    task = build_module_plan(ACTION_DESIGN).task_for("CLS-InvoiceView")
    assert ui_actions(ACTION_DESIGN, task) == [("InvoiceService", "add_line", ["REQ-002"]),
                                               ("InvoiceService", "remove_line", ["REQ-002"]),
                                               ("InvoiceService", "delete_draft", ["REQ-002"])]
    service = build_module_plan(ACTION_DESIGN).task_for("CLS-InvoiceService")
    assert ui_actions(ACTION_DESIGN, service) == []                    # only UI modules offer actions


def test_a_view_without_a_widget_for_a_required_action_gets_a_note():
    actions = ui_actions(ACTION_DESIGN, build_module_plan(ACTION_DESIGN).task_for("CLS-InvoiceView"))
    # Trial #2 (and the after run): draft deletion and line removal were missing from the invoice page
    view = ("import streamlit as st\n\n\nclass InvoiceView:\n    def render(self, service):\n"
            "        if st.button('Add line'):\n            service.add_line(1)\n")
    assert missing_actions(view, actions) == [
        "the user cannot do these on screen: InvoiceService.remove_line (REQ-002), InvoiceService.delete_draft "
        "(REQ-002); add a form or button that calls each (the requirements need them)"]
    complete = view + ("        if st.button('Remove line'):\n            service.remove_line('x')\n"
                       "        if st.button('Delete draft'):\n            service.delete_draft('y')\n")
    assert missing_actions(complete, actions) == []


def test_missing_actions_get_the_same_single_correction_round(tmp_path):
    workspace = Workspace.create(tmp_path / "ui", "Global Receivables")
    workspace.save_requirements(REQUIREMENTS)
    workspace.save_design(ACTION_DESIGN)
    manifest = Manifest()
    approve(manifest, "requirements")
    approve(manifest, "design")
    workspace.save_manifest(manifest)
    approve_module(workspace, "src/invoice_service.py", "class InvoiceService:\n    pass\n")
    partial = ("import streamlit as st\n\nfrom src.invoice_service import InvoiceService\n\n\nclass InvoiceView:\n"
               "    def render(self, service: InvoiceService) -> None:\n        st.header('Invoices')\n"
               "        if st.button('Add line'):\n            service.add_line(1)\n")
    complete = partial + ("        if st.button('Remove line'):\n            service.remove_line('x')\n"
                          "        if st.button('Delete draft'):\n            service.delete_draft('y')\n")
    client = ScriptedClient([final([file("src/invoice_view.py", partial)]),
                             final([file("src/invoice_view.py", complete)])])
    outcome = generator(workspace, client).generate_next()
    assert "the user cannot do these on screen: InvoiceService.remove_line" in user_message(client, 1)
    assert outcome.status == "staged" and outcome.notes == []
