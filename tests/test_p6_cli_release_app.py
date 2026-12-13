"""P6 for a command-line (CLI) release (found in a real run, ben_p1_p3_test).

The approved app was a CLI (src/cli_app.py, an interactive `finagent>` prompt). Packaging and the smoke test were
already correct for it, but the P6 page treated every release as a Streamlit web app: Launch app started the CLI
without a keyboard (it quit at once) and reported it unhealthy, the page offered Check health and
http://127.0.0.1:8501, claimed a "Streamlit start file" and told the user to host deploy/streamlit_app.py, which a
CLI release does not contain. A Streamlit release keeps the web workflow (tests/test_p6_deployment_app.py)."""
import re

import pytest

from finagent.orchestrator import deployment as d
from tests import test_p6_deployment as p6
from tests.test_p6_deployment_app import click, keys, open_p6, root, text  # noqa: F401 (fixture)

CLI_APP = ('from src.expense import Expense\n\n\nclass ExpenseApp:\n    """The command line (REQ-001)."""\n\n'
           '    def run(self) -> None:\n        while True:\n            try:\n'
           '                line = input("finagent> ")\n            except EOFError:\n                return\n'
           '            if line.strip() == "quit":\n                return\n            print(len([Expense(1)]))\n\n\n'
           'def main() -> None:\n    ExpenseApp().run()\n\n\nif __name__ == "__main__":\n    main()\n')
CLI_DESIGN = {**p6.DESIGN,
              "components": [{"id": "CMP-CommandLine", "name": "Command line"}, {"id": "CMP-Domain", "name": "Domain"}],
              "deployment": [{"id": "NODE-Laptop", "name": "Laptop", "runs": ["CMP-CommandLine", "CMP-Domain"]}]}
DEPLOY_PATH = re.compile(r"deploy/[\w.-]+(?:/[\w.-]+)*")


@pytest.fixture
def cli_workspace(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(p6, "DESIGN", CLI_DESIGN)
    return p6.make_workspace(root, app=CLI_APP)


def released(app):
    return click(click(click(app, "prepare_deployment"), "smoke_test"), "approve")


def everything(app) -> str:
    """What the page tells the user: its text, instructions in code blocks and expander titles. The package files
    it lists for review (a file shown in full, like deploy/run.sh) are content, not instructions."""
    instructions = [str(c.value) for c in app.code if not str(c.value).startswith("#!")]
    return text(app) + " " + " ".join(instructions) + " " + " ".join(str(e.label) for e in app.expander)


def test_a_cli_smoke_test_is_described_as_a_clean_exit_not_a_health_check(cli_workspace):
    app = click(click(open_p6(), "prepare_deployment"), "smoke_test")
    page = everything(app)
    assert "exited cleanly" in page
    assert "health check" not in page and "did not become healthy" not in page


def test_a_cli_release_offers_no_web_address_and_no_health_check(cli_workspace):
    app = released(open_p6())
    page = everything(app)
    assert "127.0.0.1" not in page and "8501" not in page and "localhost" not in page
    assert "check_health" not in keys(app) and "launch_app" not in keys(app)


def test_a_cli_release_gives_the_exact_terminal_command(cli_workspace):
    app = released(open_p6())
    assert any(str(c.value).strip() == "bash deploy/run.sh" for c in app.code)
    page = everything(app)
    assert "Terminal" in page and "cannot run an interactive" in page


def test_a_cli_release_has_no_streamlit_hosting_instructions(cli_workspace):
    app = released(open_p6())
    page = everything(app)
    assert "Streamlit start file" not in page and "Streamlit-compatible" not in page
    assert "streamlit_app.py" not in page and "Streamlit Community Cloud" not in page


def test_launching_a_cli_release_in_the_background_is_refused_with_the_terminal_command(cli_workspace):
    """Started without a keyboard, the CLI quits at once; that is not a crash, and no web address is recorded."""
    released(open_p6())
    with pytest.raises(d.DeploymentError, match="bash deploy/run.sh"):
        d.launch_local(cli_workspace)
    status = d.deployment_status(cli_workspace)
    assert not status.running and not status.stale and status.deployment is None


@pytest.mark.parametrize("kind", ["script", "streamlit"])
def test_instructions_name_only_files_in_the_release(kind, root, monkeypatch):  # noqa: F811
    if kind == "script":
        monkeypatch.setattr(p6, "DESIGN", CLI_DESIGN)
    workspace = p6.make_workspace(root, app=CLI_APP if kind == "script" else p6.APP)
    app = released(open_p6())
    content = d.release_content(workspace)
    assert content.kind == kind
    named = {m.rstrip(".") for m in DEPLOY_PATH.findall(everything(app))}
    assert named and named <= set(content.files), named - set(content.files)
