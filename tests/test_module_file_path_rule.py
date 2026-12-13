"""P4 tells the Developer how to handle a file path the user types (found in a real run, ben_p1_p3_test).

The generated CLI asked "Target CSV path [expenses-2026-12.csv]:"; given a folder (~/Desktop/) the atomic writer
created its temporary file next to that folder, os.replace failed, and the CLI printed the raw OSError with the
internal temporary path ("[Errno 21] Is a directory: '.../.tmp-...'"), leaving the temporary file behind. Nothing
told the Developer to check such a path before writing or to keep internal paths out of messages.
This only checks that every module is given the rule: whether a model follows it is checked by the P5 tests and
the developer's review."""
from finagent.orchestrator.module_generation import module_spec
from finagent.orchestrator.module_plan import build_module_plan
from tests.test_module_entry_point import cli_design


def system_prompt(class_id="CLS-Expense"):
    return module_spec(build_module_plan(cli_design()).task_for(class_id)).system_prompt


def test_a_path_the_user_types_is_checked_before_anything_is_written():
    prompt = system_prompt()
    assert "file name" in prompt and "directory" in prompt
    assert "before anything is written" in prompt
    assert "Please enter a file name, not a directory." in prompt


def test_error_messages_never_show_internal_paths():
    prompt = system_prompt("CLS-CliApp")
    assert "temporary file" in prompt and "raw exception text" in prompt


def test_the_rule_is_generic_not_tied_to_one_workspace():
    prompt = system_prompt()
    assert "/Users/" not in prompt and "Desktop" not in prompt and "expenses-" not in prompt
