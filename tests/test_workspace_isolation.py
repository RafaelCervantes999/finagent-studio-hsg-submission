"""Workspace isolation: switching A -> B -> A in the real app, and the scope guard itself."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.ui.scope import ACTIVE_KEY, chat_input_key, enter_workspace

APP = Path(__file__).resolve().parents[1] / "app.py"


# ---------- the scope guard ----------

def test_first_entry_scopes_the_session():
    state = {}
    assert enter_workspace(state, "a_alpha") is True
    assert state == {ACTIVE_KEY: "a_alpha", "phase": "P1"}


def test_staying_in_the_same_workspace_keeps_everything():
    state = {ACTIVE_KEY: "a_alpha", "phase": "P4", "instruction_requirements": "idea", "message": ("info", "x")}
    assert enter_workspace(state, "a_alpha") is False
    assert state["phase"] == "P4" and state["instruction_requirements"] == "idea" and "message" in state


def test_switching_clears_project_inputs_and_resets_the_phase():
    state = {ACTIVE_KEY: "a_alpha", "phase": "P4", "workspace": "b_beta", "new_project": "draft name",
             "instruction_requirements": "Alpha idea", "answers_requirements": "CHF only",
             "comment_design": "Add a class", "message": ("success", "Approved in A")}
    assert enter_workspace(state, "b_beta") is True
    # Cleared by assignment, not deletion: Streamlit only pushes assigned values back to the browser
    assert {k: v for k, v in state.items() if k.startswith(("instruction_", "answers_", "comment_"))} == {
        "instruction_requirements": "", "answers_requirements": "", "comment_design": ""}
    assert "message" not in state and state["phase"] == "P1" and state[ACTIVE_KEY] == "b_beta"
    assert state["workspace"] == "b_beta" and state["new_project"] == "draft name"  # unrelated keys untouched


def test_switching_back_is_just_as_clean():
    state = {}
    enter_workspace(state, "a_alpha")
    enter_workspace(state, "b_beta")
    state["instruction_requirements"] = "Beta idea"
    enter_workspace(state, "a_alpha")
    assert state["instruction_requirements"] == "" and state[ACTIVE_KEY] == "a_alpha"


def test_non_text_project_values_are_still_removed():
    state = {ACTIVE_KEY: "a_alpha", "comment_flags": ["x"]}   # defensive: only text inputs get ""
    enter_workspace(state, "b_beta")
    assert "comment_flags" not in state


# ---------- switching in the real app ----------

def document(title, statement):
    return RequirementsDocument.model_validate({"project": title, "requirements": [{
        "id": "REQ-001", "title": title, "statement": statement,
        "acceptance": [{"given": "a start", "when": "something happens", "then": "a result shows"}]}]})


def approved_manifest():
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    manifest.approve("requirements")
    return manifest


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


@pytest.fixture
def two_workspaces(root):
    """A: approved requirements, activity and chat. B: approved requirements, nothing else."""
    alpha = Workspace.create(root / "a_alpha", "Alpha Expenses")
    alpha.save_requirements(document("Alpha expense", "The system shall record an alpha expense."))
    alpha.save_manifest(approved_manifest())
    log = ActivityLog(alpha.events_path)
    log.record(event="decision", agent="orchestrator", action="approve", artifact="requirements", version=1, baseline=1)
    log.record(event="chat", agent="developer", artifact="requirements", message="Alpha-only chat message")

    beta = Workspace.create(root / "b_beta", "Beta Invoices")
    beta.save_requirements(document("Beta invoice", "The system shall issue a beta invoice."))
    beta.save_manifest(approved_manifest())
    return alpha, beta


def start_app():
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    return app


def page(app):
    return " ".join(block.value for block in app.markdown)


def switch(app, slug):
    app.selectbox(key="workspace").set_value(slug).run()
    assert not app.exception
    return app


def test_switching_shows_only_the_selected_workspace_data(two_workspaces):
    app = start_app()
    assert any(title.value == "Alpha Expenses" for title in app.title)
    assert '<span class="fa-req-title">Alpha expense</span>' in page(app) and "Alpha-only chat message" in page(app)
    assert len(app.dataframe) == 1  # A's activity table

    switch(app, "b_beta")
    assert any(title.value == "Beta Invoices" for title in app.title)
    assert '<span class="fa-req-title">Beta invoice</span>' in page(app)
    assert "Alpha expense" not in page(app) and "Alpha-only chat message" not in page(app)
    assert len(app.dataframe) == 0  # B has no activity

    switch(app, "a_alpha")
    assert '<span class="fa-req-title">Alpha expense</span>' in page(app) and "Beta invoice" not in page(app)
    assert len(app.dataframe) == 1


def test_pending_states_follow_the_selected_workspace(root):
    alpha = Workspace.create(root / "a_alpha", "Alpha Expenses")  # A: the agent is waiting for answers
    manifest = Manifest()
    manifest.start_draft("requirements")
    alpha.save_manifest(manifest)
    ActivityLog(alpha.events_path).record(event="decision", agent="orchestrator", action="needs_input",
                                          artifact="requirements", version=1, questions=["Alpha question?"])

    beta = Workspace.create(root / "b_beta", "Beta Invoices")  # B: a proposal waits for review
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    beta.save_manifest(manifest)
    beta.stage("requirements.json", document("Beta invoice", "The system shall issue a beta invoice.").model_dump_json())

    app = start_app()
    buttons = {b.key for b in app.button}
    assert "Alpha question?" in page(app) and "send_answers" in buttons and "approve" not in buttons

    switch(app, "b_beta")
    buttons = {b.key for b in app.button}
    assert "Alpha question?" not in page(app) and "send_answers" not in buttons
    assert "approve" in buttons and "Proposed v1 · in review" in page(app)


def test_inputs_and_phase_do_not_follow_into_another_workspace(two_workspaces):
    app = start_app()
    app.text_area(key="instruction_requirements").input("Alpha idea").run()
    app.radio(key="phase").set_value("P2").run()
    assert app.radio(key="phase").value == "P2"

    switch(app, "b_beta")
    assert app.radio(key="phase").value == "P1"
    assert not app.text_area(key="instruction_requirements").value


def tells_browser_to_clear(widget):
    """True when the message for this widget makes the browser replace its text with ''.
    Regression: deleting the key left set_value False, so the browser kept and resent the old text."""
    return widget.proto.set_value and widget.proto.value == "" and widget.value == ""


def test_switching_tells_the_browser_to_clear_the_instruction(two_workspaces):
    app = start_app()
    app.text_area(key="instruction_requirements").input("Alpha idea, never sent").run()
    switch(app, "b_beta")
    assert tells_browser_to_clear(app.text_area(key="instruction_requirements"))
    switch(app, "a_alpha")                                             # and back: nothing restored
    field = app.text_area(key="instruction_requirements")
    assert tells_browser_to_clear(field) and "Alpha idea" not in field.value


def test_unsent_text_from_a_is_never_submitted_in_b(two_workspaces):
    app = start_app()
    app.text_area(key="instruction_requirements").input("Alpha idea, never sent").run()
    switch(app, "b_beta")
    app.button(key="run_phase").click().run()                          # replay mode: no LLM call is made
    beta_log = (two_workspaces[1].events_path).read_text(encoding="utf-8")
    assert "Alpha idea" not in beta_log


def test_switching_clears_answers_and_review_comments_in_the_browser(root):
    for slug, title in (("a_alpha", "Alpha Expenses"), ("b_beta", "Beta Invoices")):
        workspace = Workspace.create(root / slug, title)                # both: a proposal in review
        manifest = Manifest()
        manifest.start_draft("requirements")
        manifest.submit_for_review("requirements")
        workspace.save_manifest(manifest)
        workspace.stage("requirements.json", document(title, "The system shall work.").model_dump_json())
    app = start_app()
    app.text_area(key="comment_requirements").input("Alpha-only review comment").run()
    switch(app, "b_beta")
    assert tells_browser_to_clear(app.text_area(key="comment_requirements"))


def test_switching_clears_unsent_answers_in_the_browser(root):
    for slug, title in (("a_alpha", "Alpha Expenses"), ("b_beta", "Beta Invoices")):
        workspace = Workspace.create(root / slug, title)                # both: the agent asks a question
        manifest = Manifest()
        manifest.start_draft("requirements")
        workspace.save_manifest(manifest)
        ActivityLog(workspace.events_path).record(event="decision", agent="orchestrator", action="needs_input",
                                                  artifact="requirements", version=1, questions=[f"{title}?"])
    app = start_app()
    app.text_area(key="answers_requirements").input("Alpha-only answer").run()
    switch(app, "b_beta")
    assert tells_browser_to_clear(app.text_area(key="answers_requirements"))


# ---------- the Chat tab's message box ----------

def chat_lines(workspace):
    path = workspace.events_path
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_each_workspace_has_its_own_chat_input(two_workspaces):
    app = start_app()
    assert [c.key for c in app.chat_input] == [chat_input_key("a_alpha")]
    switch(app, "b_beta")
    assert [c.key for c in app.chat_input] == [chat_input_key("b_beta")]   # a fresh box, never A's
    switch(app, "a_alpha")
    assert [c.key for c in app.chat_input] == [chat_input_key("a_alpha")]


def test_a_message_sent_in_b_is_recorded_in_b_only(two_workspaces):
    alpha, beta = two_workspaces
    app = start_app()
    switch(app, "b_beta")
    app.chat_input(key=chat_input_key("b_beta")).set_value("BETA-MESSAGE").run()
    assert not app.exception
    assert "BETA-MESSAGE" in chat_lines(beta) and "BETA-MESSAGE" not in chat_lines(alpha)


def test_a_draft_from_a_arriving_with_the_switch_is_never_handled_in_b(two_workspaces):
    # The race: Enter pressed in A's chat box while the switch to B is in flight sends both in
    # one request. With one shared key, B's run would have handled A's text as B's message.
    alpha, beta = two_workspaces
    app = start_app()
    app.chat_input(key=chat_input_key("a_alpha")).set_value("ALPHA-LATE-DRAFT")
    app.selectbox(key="workspace").set_value("b_beta").run()
    assert not app.exception and any(title.value == "Beta Invoices" for title in app.title)
    assert "ALPHA-LATE-DRAFT" not in chat_lines(beta)


def test_chat_still_answers_pending_questions_in_the_selected_workspace(root):
    for slug, title in (("a_alpha", "Alpha Expenses"), ("b_beta", "Beta Invoices")):
        workspace = Workspace.create(root / slug, title)
        manifest = Manifest()
        manifest.start_draft("requirements")
        workspace.save_manifest(manifest)
        ActivityLog(workspace.events_path).record(event="decision", agent="orchestrator", action="needs_input",
                                                  artifact="requirements", version=1, questions=[f"{title}?"])
    app = start_app()
    switch(app, "b_beta")
    app.chat_input(key=chat_input_key("b_beta")).set_value("CHF only").run()   # replay: no LLM call
    assert not app.exception
    beta_log = chat_lines(Workspace.open(root / "b_beta"))
    assert '"action":"answer"' in beta_log.replace(" ", "") and "CHF only" in beta_log  # routed as an answer
    assert "CHF only" not in chat_lines(Workspace.open(root / "a_alpha"))


def test_switching_never_changes_workspace_files(two_workspaces):
    alpha, beta = two_workspaces
    tracked = [alpha.root / "requirements.json", alpha.root / "manifest.json",
               beta.root / "requirements.json", beta.root / "manifest.json"]
    before = {path: path.read_bytes() for path in tracked}
    app = start_app()
    switch(app, "b_beta")
    switch(app, "a_alpha")
    assert {path: path.read_bytes() for path in tracked} == before
    

def test_workspaces_with_the_same_project_name_stay_selected_across_reruns(root):
    """Streamlit maps a selectbox choice back through its label: identical project names once made every rerun
    (a phase click, a button) silently switch to the last workspace with that name."""
    for slug in ("a_first", "b_second", "c_third"):
        Workspace.create(root / slug, "Same Project")
    Workspace.create(root / "d_unique", "Unique Project")
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    selector = app.selectbox(key="workspace")
    assert selector.options == ["Same Project (a_first)", "Same Project (b_second)", "Same Project (c_third)",
                                "Unique Project"]
    assert selector.value == "a_first"
    app.radio(key="phase").set_value("P2").run()
    assert app.selectbox(key="workspace").value == "a_first" and app.session_state[ACTIVE_KEY] == "a_first"
    app.selectbox(key="workspace").set_value("b_second").run()
    app.radio(key="phase").set_value("P4").run()
    assert app.selectbox(key="workspace").value == "b_second"


# ---------- choices whose label changed (December 2026 browser journey) ----------

def test_a_choice_sent_back_with_its_old_label_is_kept():
    """Streamlit 1.67 sends a radio or selectbox choice back as its label. After an action changed the label (P7
    "0 open" -> "1 open"), the next click sent the old label, the phase fell back to P1 and the click was lost."""
    from finagent.ui.scope import recover_choice
    state = {"phase": "**P7 Maintenance** <span>0 open</span>"}
    recover_choice(state, "phase", ["P1", "P7"], lambda code: {"P1": "**P1 Requirements**", "P7": "**P7 Maintenance**"}[code])
    assert state["phase"] == "P7"
    state = {"request": "b77 · Impact review · Net 60"}
    recover_choice(state, "request", ["a11", "b77"], lambda i: f"{i} · ")
    assert state["request"] == "b77"
    state = {"phase": "something else"}                                  # nothing matches: left to the caller
    recover_choice(state, "phase", ["P1", "P7"], lambda code: f"**{code} ")
    assert state["phase"] == "something else"

