"""P4 tells the Developer which module starts the application (bug found in a real run, ben_p1_p3_test).

P6 (deployment.find_entry) packages an app only when exactly one module runs when executed
(`if __name__ == "__main__":`). The module rules never asked for one: all 21 modules of a CLI app were approved
without it and Prepare package failed with "no module starts the app when it runs".
The entry is the user-interface class no other class depends on (CliApp uses CliPrompter, nothing uses CliApp)."""
from finagent.artifacts.design import DesignModel
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.deployment import find_entry
from finagent.orchestrator.module_generation import module_context, module_spec
from finagent.orchestrator.module_plan import build_module_plan, entry_class


def cli_design(extra_ui=False):
    classes = [
        {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"],
         "attributes": [{"name": "amount", "type": "Decimal"}]},
        {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service", "traces": ["REQ-001"],
         "methods": [{"name": "add", "params": [{"name": "expense", "type": "Expense"}], "returns": "None"}]},
        {"id": "CLS-CliPrompter", "name": "CliPrompter", "layer": "ui", "traces": ["REQ-015"],
         "methods": [{"name": "ask", "params": [{"name": "question", "type": "str"}], "returns": "str"}]},
        {"id": "CLS-CliApp", "name": "CliApp", "layer": "ui", "traces": ["REQ-015"],
         "attributes": [{"name": "prompter", "type": "CliPrompter"}, {"name": "service", "type": "ExpenseService"}],
         "methods": [{"name": "run", "returns": "None"}]},
    ]
    if extra_ui:
        classes.append({"id": "CLS-ReportViewer", "name": "ReportViewer", "layer": "ui", "traces": ["REQ-011"],
                        "methods": [{"name": "show", "returns": "None"}]})
    return DesignModel.model_validate({"project": "Personal Expense Tracker", "classes": classes})


def test_the_entry_is_the_ui_class_no_other_class_depends_on():
    assert entry_class(cli_design()) == "CLS-CliApp"


def test_no_entry_is_guessed_without_a_single_candidate():
    assert entry_class(cli_design(extra_ui=True)) is None          # CliApp and ReportViewer: ambiguous
    no_ui = DesignModel.model_validate({"project": "P", "classes": [
        {"id": "CLS-Expense", "name": "Expense", "traces": ["REQ-001"]}]})
    assert entry_class(no_ui) is None


def test_only_the_entry_module_is_asked_to_start_the_app(tmp_path):
    workspace = Workspace.create(tmp_path / "ws", "Personal Expense Tracker")
    model = cli_design()
    plan = build_module_plan(model)
    entry = module_context(workspace, model, None, plan, plan.task_for("CLS-CliApp"))
    assert "## Entry point of the application" in entry
    assert 'if __name__ == "__main__":' in entry and "main()" in entry
    for other in ("CLS-CliPrompter", "CLS-ExpenseService", "CLS-Expense"):
        assert "Entry point of the application" not in module_context(workspace, model, None, plan,
                                                                     plan.task_for(other))


def test_every_module_is_told_that_only_the_entry_module_runs_when_executed():
    plan = build_module_plan(cli_design())
    prompt = module_spec(plan.task_for("CLS-Expense")).system_prompt
    assert '__name__ == "__main__"' in prompt and "entry point" in prompt


def test_modules_written_as_asked_are_packaged_by_p6():
    """The shape the rule asks for is the one deployment.find_entry accepts."""
    sources = {"src/cli_app.py": 'class CliApp:\n    def run(self):\n        pass\n\n\ndef main():\n    CliApp().run()\n'
                                 '\n\nif __name__ == "__main__":\n    main()\n',
               "src/cli_prompter.py": "class CliPrompter:\n    pass\n"}
    assert find_entry(sources) == ("src/cli_app.py", "script", None)
