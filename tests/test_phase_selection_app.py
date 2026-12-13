"""The selected phase survives a change of its own sidebar badge (bug found in a real run, ben_p1_p3_test).

Streamlit 1.67 sends a radio's value as the option's formatted label. The sidebar label includes the status badge
("**P5 Testing** :blue-background[In review] *v1*"), so after a Reject or a failed run the browser still sends the
label it showed before. That label is no longer an option: Streamlit fell back to the first option, P1, in the same
run as the click, and the shared "run_phase" key made a click on P5's Run phase start the Requirements Analyst.

AppTest re-sends the current label, so `stale_browser` makes the radio send the label the user last saw, as the
browser does. Real app.py, workspace and orchestrator; scripted model, no network."""
import json

import pytest
from streamlit.proto.WidgetStates_pb2 import WidgetState
from streamlit.testing.v1 import element_tree

from finagent.artifacts.workspace import Workspace
from finagent.ui.navigation import phase_code
from tests.test_p5_test_run import make_workspace, propose_tests
from tests.test_p5_test_run_app import click, open_p5, root, use_model  # noqa: F401 (fixture)


def agents_run(workspace):
    return [json.loads(line)["agent"] for line in workspace.events_path.read_text().splitlines()
            if '"agent_run"' in line]


@pytest.fixture
def stale_browser(monkeypatch):
    """Radio id -> the label the browser keeps sending (the one it showed before the badge changed)."""
    held: dict[str, str] = {}
    original = element_tree.Radio._widget_state.fget

    def widget_state(self):
        if self.id in held:
            return WidgetState(id=self.id, string_value=held[self.id])
        return original(self)

    monkeypatch.setattr(element_tree.Radio, "_widget_state", property(widget_state))
    return held


def hold_label(app, held):
    radio = app.radio(key="phase")
    held[radio.id] = radio.options[radio.index]
    return held[radio.id]


def test_run_phase_after_a_reject_stays_in_p5_and_runs_the_tester(root, stale_browser):
    workspace = propose_tests(make_workspace(root))
    use_model(["not json"] * 10)
    app = open_p5()
    assert "In review" in hold_label(app, stale_browser)
    app.text_input(key="comment_tests").set_value("5 tests failed").run()
    click(app, "reject")                                        # P5's badge: In review -> Draft
    before = agents_run(workspace)

    click(app, "run_phase")
    assert app.radio(key="phase").value == "P5"
    assert agents_run(workspace)[len(before):] == ["tester"]   # never the Requirements Analyst


def test_running_again_after_a_failed_run_stays_in_p5(root, stale_browser):
    workspace = make_workspace(root)
    use_model(["not json"] * 10)
    app = open_p5()
    hold_label(app, stale_browser)
    click(app, "run_phase")                                     # fails: P5's badge becomes Failed
    assert workspace.load_manifest().state_of("tests") == "FAILED"
    assert app.radio(key="phase").value == "P5"

    click(app, "run_phase")                                     # "Run it again to retry"
    assert app.radio(key="phase").value == "P5"
    assert "requirements_analyst" not in agents_run(workspace)


def test_choosing_a_phase_in_the_sidebar_still_works(root):
    Workspace.create(root / "nav", "Navigation")
    use_model()
    app = open_p5()
    app.radio(key="phase").set_value("P2").run()
    assert app.radio(key="phase").value == "P2"
    app.radio(key="phase").set_value("P1").run()
    assert app.radio(key="phase").value == "P1"


@pytest.mark.parametrize(("value", "code"), [
    ("P5", "P5"),
    ("**P5 Testing** :blue-background[In review] *v1*", "P5"),
    ("**P7 Maintenance** :gray-background[2 open]", "P7"),
    ("**Testing** :blue-background[In review]", "P5"),                   # the six-entry sidebar's labels
    ("**Design & Refinement** :green-background[Approved]", "P2"),
    ("**Maintenance** :gray-background[2 open]", "P7"),
    ("**P9 Unknown**", None),
    ("Testing", None),
    (None, None),
])
def test_phase_code_reads_the_code_from_a_value_or_a_label(value, code):
    assert phase_code(value, ["P1", "P2", "P4", "P5", "P6", "P7"]) == code


def test_p3_and_its_old_label_select_the_unified_design_entry():
    codes = ["P1", "P2", "P4", "P5", "P6", "P7"]
    assert phase_code("P3", codes) == "P2"
    assert phase_code("**P3 Design Refinement** :green-background[Approved] *v2*", codes) == "P2"
