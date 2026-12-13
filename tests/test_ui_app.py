"""Runs the real app.py with Streamlit's AppTest against temporary workspaces and a fake model."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import Manifest
from finagent.artifacts.requirements import RequirementsDocument
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.ui import session

APP = Path(__file__).resolve().parents[1] / "app.py"
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def requirements_result():
    return {"project": "Personal Expense Tracker", "requirements": [{
        "id": "REQ-001", "title": "Record an expense", "statement": "The system shall record an expense in CHF.",
        "acceptance": [{"given": "no expenses", "when": "15.49 CHF is added", "then": "one expense is listed"}]}]}


def final(result):
    return {"action": "final", "result": result, "summary": "done"}


class ScriptedClient:
    def __init__(self):
        self.replies = []
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def add(self, *replies):
        self.replies += [r if isinstance(r, str) else json.dumps(r) for r in replies]

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        choice = SimpleNamespace(message=SimpleNamespace(content=self.replies.pop(0)), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="m", usage=None)


@pytest.fixture
def root(tmp_path, monkeypatch):
    workspaces = tmp_path / "workspaces"
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(workspaces))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return workspaces


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("FINAGENT_LLM_MODE", "live")
    fake = ScriptedClient()
    session.set_client_factory(lambda: fake)
    yield fake
    session.set_client_factory(None)


def start_app():
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    return app


def texts(elements):
    return [element.value for element in elements]


# ---------- Step 1 behaviour ----------

def test_empty_installation_invites_to_create_a_workspace(root):
    app = start_app()
    assert app.title[0].value == "FinAgent Studio"
    assert any("Create a workspace" in text for text in texts(app.info))


def test_creating_a_workspace_through_the_sidebar(root):
    app = start_app()
    app.text_input(key="new_project").input("Personal Expense Tracker")
    app.text_input(key="new_slug").input("s1_expense_tracker")
    app.button(key="create_workspace").click().run()
    assert not app.exception
    assert (root / "s1_expense_tracker" / "workspace.json").exists()
    assert any(title.value == "Personal Expense Tracker" for title in app.title)
    assert any("Run the requirements phase" in text for text in texts(app.info))
    assert any("Created workspace s1_expense_tracker" in text for text in texts(app.success))


def test_an_invalid_folder_name_shows_an_error(root):
    app = start_app()
    app.text_input(key="new_project").input("X")
    app.text_input(key="new_slug").input("Bad Name!")
    app.button(key="create_workspace").click().run()
    assert any("folder name" in text for text in texts(app.error))
    assert not root.exists() or list(root.iterdir()) == []


def test_approved_requirements_and_activity_are_shown(root):
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    workspace.save_requirements(RequirementsDocument.model_validate(requirements_result()))
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    manifest.approve("requirements")
    workspace.save_manifest(manifest)
    ActivityLog(workspace.events_path).record(event="decision", agent="orchestrator", action="approve",
                                              artifact="requirements", version=1, baseline=1)

    app = start_app()
    assert any('<span class="fa-req-id">REQ-001</span><span class="fa-req-title">Record an expense</span>' in text
               for text in texts(app.markdown))
    assert any("Run the design phase" in text for text in texts(app.info))
    assert any("[Approved]" in option for option in app.radio(key="phase").options)
    assert len(app.dataframe) == 1  # the activity table


# ---------- Step 2: interactive controls ----------

@needs_git
def test_run_review_and_approve_through_the_interface(root, client):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    client.add(final(requirements_result()))
    app = start_app()
    app.text_area(key="instruction_requirements").input("Expense tracker in CHF")
    app.button(key="run_phase").click().run()
    assert not app.exception
    assert any("proposed requirements v1" in text for text in texts(app.success))
    assert any("[In review]" in option for option in app.radio(key="phase").options)
    assert any("REQ-001" in text for text in texts(app.code))  # the staged diff

    app.button(key="approve").click().run()
    assert any("Approved requirements v1 as baseline-1" in text for text in texts(app.success))
    assert any("[Approved]" in option for option in app.radio(key="phase").options)


@needs_git
def test_questions_and_answers_through_the_interface(root, client):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    client.add({"action": "ask_user", "questions": ["Which currency?"]}, final(requirements_result()))
    app = start_app()
    app.text_area(key="instruction_requirements").input("Expense tracker")
    app.button(key="run_phase").click().run()
    assert any("Which currency?" in text for text in texts(app.markdown))  # shown in the questions panel

    app.text_area(key="answers_requirements").input("CHF only")
    app.button(key="send_answers").click().run()
    assert not app.exception
    assert any("proposed requirements v1" in text for text in texts(app.success))


@needs_git
def test_reject_through_the_interface(root, client):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    client.add(final(requirements_result()))
    app = start_app()
    app.text_area(key="instruction_requirements").input("Expense tracker")
    app.button(key="run_phase").click().run()
    app.text_area(key="comment_requirements").input("Add CSV export")
    app.button(key="reject").click().run()
    assert any("Rejected the requirements proposal" in text for text in texts(app.info))
    assert any("[Draft]" in option for option in app.radio(key="phase").options)


# ---------- P1-A: the requirements idea input ----------

@pytest.fixture
def text_area_calls(monkeypatch):
    """Records the keyword arguments of every st.text_area call (AppTest does not expose height)."""
    import streamlit

    calls = {}
    original = streamlit.text_area

    def spy(label, *args, **kwargs):
        calls[kwargs.get("key")] = {"label": label, **kwargs}
        return original(label, *args, **kwargs)

    monkeypatch.setattr(streamlit, "text_area", spy)
    return calls


def test_p1_asks_for_the_project_idea_with_guidance(root, text_area_calls):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    idea = app.text_area(key="instruction_requirements")              # same key as before
    assert idea.label == "Describe your project idea"
    for topic in ("intended users", "key features", "constraints", "financial requirements"):
        assert topic in idea.help, topic
    assert idea.placeholder.startswith("Describe your idea")
    assert text_area_calls["instruction_requirements"]["height"] == 160   # was 90


def test_first_run_note_shows_until_requirements_exist(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    assert any("Required for the first run" in text for text in texts(app.caption))


def test_no_required_note_once_requirements_are_approved(root):
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    workspace.save_requirements(RequirementsDocument.model_validate(requirements_result()))
    app = start_app()
    captions = texts(app.caption)
    assert not any("Required for the first run" in text for text in captions)
    assert any("intended users" in text for text in captions)         # the guidance stays


def test_empty_first_run_is_still_refused_by_the_backend(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    app.button(key="run_phase").click().run()
    assert not app.exception
    assert any("Describe your idea first" in text for text in texts(app.warning))  # unchanged validation


def test_other_phases_keep_the_generic_instruction_field(root, text_area_calls):
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    manifest = Manifest()
    for artifact in ("requirements", "design", "code"):               # unblock P5 Testing
        manifest.start_draft(artifact)
        manifest.submit_for_review(artifact)
        manifest.approve(artifact)
    workspace.save_manifest(manifest)
    app = start_app()
    app.radio(key="phase").set_value("P5").run()
    assert not app.exception
    field = app.text_area(key="instruction_tests")
    assert field.label == "Instructions for the agent" and not field.help
    # P5: one compact row (label with its (i) tip, the field, Run phase); the field keeps its key and label
    assert text_area_calls["instruction_tests"]["height"] == 68
    assert text_area_calls["instruction_tests"]["label_visibility"] == "collapsed"
    assert any('class="fa-inline-label">Instructions for the agent' in m.value for m in app.markdown)
    assert not app.button(key="run_phase").disabled
    assert not any("Required for the first run" in text for text in texts(app.caption))


# ---------- P1-B: transparent Re-run ----------

def with_previous_instruction(root, message, artifact="requirements"):
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    ActivityLog(workspace.events_path).record(event="chat", agent="developer", artifact=artifact,
                                              message=message, action="instruction")  # as session._chat does
    return workspace


def reuse_notes(app):
    return [m.value for m in app.markdown if 'role="status"' in m.value and "previous instruction" in m.value]


def test_no_reuse_note_before_any_instruction(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    assert reuse_notes(app) == []
    assert any("Required for the first run" in text for text in texts(app.caption))  # P1-A note unchanged


def test_empty_field_explains_that_the_previous_instruction_is_reused(root):
    with_previous_instruction(root, "Expense tracker in CHF with monthly budgets")
    app = start_app()
    [note] = reuse_notes(app)
    assert "Leave the field empty to reuse your previous instruction" in note
    assert "<q>Expense tracker in CHF with monthly budgets</q>" in note
    assert not any("Required for the first run" in text for text in texts(app.caption))


def test_typed_text_is_announced_as_replacing_the_previous_instruction(root):
    with_previous_instruction(root, "Expense tracker in CHF")
    app = start_app()
    app.text_area(key="instruction_requirements").input("Add yearly reports").run()
    [note] = reuse_notes(app)
    assert "Your new text will be used for this run instead of the previous instruction." in note
    assert "Expense tracker in CHF" not in note                        # no preview once replaced
    app.text_area(key="instruction_requirements").input("   ").run()  # blank again: reuse
    assert "Leave the field empty" in reuse_notes(app)[0]


def test_preview_is_short_and_on_one_line(root):
    long_text = "Budget planner\n\nfor families " + "with shared expenses " * 20
    with_previous_instruction(root, long_text)
    app = start_app()
    quoted = reuse_notes(app)[0].split("<q>", 1)[1].split("</q>", 1)[0]
    assert len(quoted) <= 80 and quoted.endswith("…")
    assert quoted.startswith("Budget planner for families") and "\n" not in quoted


def test_preview_is_escaped_and_never_rendered_as_markup(root):
    with_previous_instruction(root, '<script>alert(1)</script> **bold** $x$ <img src=x onerror=1>')
    app = start_app()
    note = reuse_notes(app)[0]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in note and "&lt;img" in note
    assert "<script" not in note and "<img" not in note


def test_other_phases_get_no_reuse_note(root):
    workspace = with_previous_instruction(root, "Keep the service layer thin", artifact="design")
    ActivityLog(workspace.events_path).record(event="chat", agent="developer", artifact="requirements",
                                              message="Expense tracker", action="instruction")
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    manifest.approve("requirements")
    workspace.save_manifest(manifest)
    app = start_app()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception and reuse_notes(app) == []


# ---------- P1-C: contextual action feedback ----------

def blocks(node):
    for child in getattr(node, "children", {}).values():
        yield child
        yield from blocks(child)


def feedback_block(app, place):
    """The keyed container that holds a P1 message at `place` (p1_actions or p1_answers), or None."""
    return next((b for b in blocks(app.main) if getattr(getattr(b, "proto", None), "id", "").endswith(f"-feedback_{place}")),
                None)


def everywhere(app, level, fragment):
    """How many `level` alerts (success, info, warning, error) on the whole page contain `fragment`."""
    return sum(fragment in element.value for element in getattr(app, level))


def test_empty_first_run_warning_appears_once_under_the_p1_card_and_stays(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    app.button(key="run_phase").click().run()
    place = feedback_block(app, "p1_actions")
    assert place is not None and any("Describe your idea first" in w.value for w in place.warning)  # same text, same level
    assert everywhere(app, "warning", "Describe your idea first") == 1                           # not also at the top
    app.text_area(key="instruction_requirements").input("Expense tracker").run()               # an unrelated rerun
    assert everywhere(app, "warning", "Describe your idea first") == 1                           # still there, still once


@needs_git
def test_run_and_approve_feedback_sit_with_the_p1_controls(root, client):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    client.add(final(requirements_result()))
    app = start_app()
    app.text_area(key="instruction_requirements").input("Expense tracker in CHF")
    app.button(key="run_phase").click().run()
    assert any("proposed requirements v1" in s.value for s in feedback_block(app, "p1_actions").success)
    assert everywhere(app, "success", "proposed requirements v1") == 1

    app.button(key="approve").click().run()
    assert any("Approved requirements v1 as baseline-1" in s.value for s in feedback_block(app, "p1_actions").success)
    assert everywhere(app, "success", "Approved requirements v1") == 1
    assert everywhere(app, "success", "proposed requirements v1") == 0      # replaced by the newer action


@needs_git
def test_reject_feedback_keeps_its_info_level_next_to_the_controls(root, client):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    client.add(final(requirements_result()))
    app = start_app()
    app.text_area(key="instruction_requirements").input("Expense tracker")
    app.button(key="run_phase").click().run()
    app.text_area(key="comment_requirements").input("Add CSV export")
    app.button(key="reject").click().run()
    assert any("Rejected the requirements proposal" in i.value for i in feedback_block(app, "p1_actions").info)
    assert everywhere(app, "info", "Rejected the requirements proposal") == 1


@needs_git
def test_send_answers_feedback_sits_with_the_questions(root, client):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    client.add({"action": "ask_user", "questions": ["Which currency?"]}, final(requirements_result()))
    app = start_app()
    app.text_area(key="instruction_requirements").input("Expense tracker")
    app.button(key="run_phase").click().run()
    assert any("has 1 question(s)" in w.value for w in feedback_block(app, "p1_actions").warning)

    app.button(key="send_answers").click().run()                          # empty: the validation warning
    assert any("Write your answers first." in w.value for w in feedback_block(app, "p1_answers").warning)
    assert everywhere(app, "warning", "Write your answers first.") == 1
    assert feedback_block(app, "p1_actions") is None                      # the older message was replaced

    app.text_area(key="answers_requirements").input("CHF only")
    app.button(key="send_answers").click().run()
    assert not app.exception
    assert any("proposed requirements v1" in s.value for s in feedback_block(app, "p1_answers").success)
    assert everywhere(app, "success", "proposed requirements v1") == 1


def test_leaving_p1_or_switching_workspace_retires_p1_feedback(root):
    Workspace.create(root / "a_alpha", "Alpha Expenses")
    Workspace.create(root / "b_beta", "Beta Invoices")
    app = start_app()
    app.button(key="run_phase").click().run()
    assert everywhere(app, "warning", "Describe your idea first") == 1
    app.radio(key="phase").set_value("P2").run()
    assert everywhere(app, "warning", "Describe your idea first") == 0     # not shown on P2
    app.radio(key="phase").set_value("P1").run()
    assert everywhere(app, "warning", "Describe your idea first") == 0     # and not stale when coming back

    app.button(key="run_phase").click().run()
    app.selectbox(key="workspace").set_value("b_beta").run()
    assert everywhere(app, "warning", "Describe your idea first") == 0     # never carried into workspace B


def test_other_messages_still_appear_once_at_the_top(root):
    from finagent.ui.scope import chat_input_key

    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    app.chat_input(key=chat_input_key("s1_expense_tracker")).set_value("   ").run()  # chat: untagged path
    assert not app.exception
    assert everywhere(app, "warning", "Type a message first.") == 1
    assert feedback_block(app, "p1_actions") is None and feedback_block(app, "p1_answers") is None


# ---------- P1-D: the P1 review decision card ----------

def requirement(req_id, title, statement):
    statement = f"The system shall {statement[0].lower()}{statement[1:]}"   # the model requires 'shall'
    return {"id": req_id, "title": title, "statement": statement,
            "acceptance": [{"given": "a start", "when": "something happens", "then": "a result shows"}]}


def p1_in_review(root, approved=None, proposed=None):
    """A workspace whose P1 proposal waits for review; with `approved`, v1 is approved and v2 proposed."""
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    manifest = Manifest()
    if approved is not None:
        workspace.save_requirements(RequirementsDocument.model_validate({"project": "Tracker", "requirements": approved}))
        manifest.start_draft("requirements")
        manifest.submit_for_review("requirements")
        manifest.approve("requirements")
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    workspace.save_manifest(manifest)
    document = RequirementsDocument.model_validate({"project": "Tracker", "requirements": proposed})
    workspace.stage("requirements.json", document.model_dump_json())
    return workspace


def review_card_text(app):
    return " ".join(m.value for m in app.markdown if "fa-summary" in m.value or "Review decision" in m.value)


def test_review_card_counts_added_modified_and_removed_requirements(root):
    approved = [requirement("REQ-001", "Record", "Record an expense."),
                requirement("REQ-002", "Budget", "Set a monthly budget."),
                requirement("REQ-003", "Export", "Export to PDF.")]
    proposed = [requirement("REQ-001", "Record", "Record an expense."),                 # unchanged
                requirement("REQ-002", "Budget", "Set a monthly budget per category."),  # modified
                requirement("REQ-004", "Share", "Share expenses between two adults.")]   # added; REQ-003 removed
    p1_in_review(root, approved, proposed)
    app = start_app()
    summary = review_card_text(app)
    assert "Proposed changes:" in summary
    for chip in ("1 added", "1 modified", "1 removed"):
        assert f">{chip}</span>" in summary, chip
    assert "1 unchanged" in summary and 'role="group"' in summary
    assert any("Read the full proposal in the **Artifact** tab" in c.value for c in app.caption)


def test_initial_proposal_summary_shows_zero_counts_too(root):
    p1_in_review(root, proposed=[requirement("REQ-001", "Record", "Record an expense."),
                                 requirement("REQ-002", "Budget", "Set a budget.")])
    app = start_app()
    summary = review_card_text(app)
    assert "Initial proposal:" in summary
    assert ">2 added</span>" in summary and ">0 modified</span>" in summary and ">0 removed</span>" in summary


def test_review_feedback_is_a_multiline_field_with_guidance(root, text_area_calls):
    p1_in_review(root, proposed=[requirement("REQ-001", "Record", "Record an expense.")])
    app = start_app()
    field = app.text_area(key="comment_requirements")                     # same key, now multiline
    assert field.label == "Feedback for the Requirements Analyst"
    assert "Optional when you approve" in field.help and "Recommended when you reject" in field.help
    assert text_area_calls["comment_requirements"]["height"] == 110
    assert any("Optional when you approve" in c.value for c in app.caption)
    assert {"approve", "reject"} <= {b.key for b in app.button}           # same buttons, same keys


@needs_git
def test_multiline_feedback_reaches_the_next_run_unchanged(root):
    from finagent.ui.state import last_reject_comment

    workspace = p1_in_review(root, proposed=[requirement("REQ-001", "Record", "Record an expense.")])
    app = start_app()
    app.text_area(key="comment_requirements").input("Add CSV export.\nKeep amounts in CHF.")
    app.button(key="reject").click().run()
    assert not app.exception
    assert last_reject_comment(workspace, "requirements") == "Add CSV export.\nKeep amounts in CHF."
    assert any("the agent will receive your comment" in i.value for i in feedback_block(app, "p1_actions").info)
    assert not any("No feedback was sent" in c.value for c in app.caption)   # no hint when feedback was given


@needs_git
def test_reject_without_feedback_still_rejects_and_shows_a_hint(root):
    from finagent.ui.state import last_reject_comment

    workspace = p1_in_review(root, proposed=[requirement("REQ-001", "Record", "Record an expense.")])
    app = start_app()
    app.button(key="reject").click().run()
    assert not app.exception
    place = feedback_block(app, "p1_actions")
    assert any(i.value == "Rejected the requirements proposal. Run the phase again." for i in place.info)  # unchanged
    assert any("No feedback was sent with this rejection" in c.value for c in place.caption)              # the hint
    assert everywhere(app, "info", "Rejected the requirements proposal") == 1
    assert workspace.load_manifest().state_of("requirements").value == "DRAFT"   # the reject still happened
    assert last_reject_comment(workspace, "requirements") is None
    app.radio(key="phase").set_value("P2").run()
    app.radio(key="phase").set_value("P1").run()
    assert not any("No feedback was sent" in c.value for c in app.caption)      # retired with its message


@needs_git
def test_approval_is_unchanged_even_with_feedback_typed(root):
    from finagent.ui.state import last_reject_comment

    workspace = p1_in_review(root, proposed=[requirement("REQ-001", "Record", "Record an expense.")])
    app = start_app()
    app.text_area(key="comment_requirements").input("Looks good")
    app.button(key="approve").click().run()
    assert not app.exception
    assert any(s.value == "Approved requirements v1 as baseline-1. Handed over to the Designer."
               for s in feedback_block(app, "p1_actions").success)
    assert workspace.load_manifest().state_of("requirements").value == "APPROVED"
    assert last_reject_comment(workspace, "requirements") is None
    assert not any("No feedback was sent" in c.value for c in app.caption)


def test_p2_review_card_is_unchanged(root):
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    manifest = Manifest()
    for artifact, approve in (("requirements", True), ("design", False)):
        manifest.start_draft(artifact)
        manifest.submit_for_review(artifact)
        if approve:
            manifest.approve(artifact)
    workspace.save_manifest(manifest)
    app = start_app()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    assert app.text_input(key="comment_design").label == "Review comment (sent to the agent if you reject)"
    assert "Proposed changes:" not in review_card_text(app) and "Initial proposal:" not in review_card_text(app)


def test_run_is_disabled_until_inputs_are_approved(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    assert app.button(key="run_phase").disabled
    assert any("Waiting for approval of: requirements" in text for text in texts(app.caption))


# ---------- P1-G: the next step after P1 approval ----------

def p1_approved(root, slug="s1_expense_tracker", title="Personal Expense Tracker"):
    workspace = Workspace.create(root / slug, title)
    workspace.save_requirements(RequirementsDocument.model_validate(requirements_result()))
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    manifest.approve("requirements")
    workspace.save_manifest(manifest)
    return workspace


def continue_button(app):
    return next((b for b in app.button if b.key == "continue_to_p2"), None)


def snapshot(workspace):
    return {path: path.read_bytes() for path in sorted(workspace.root.rglob("*")) if path.is_file()}


def test_continue_appears_when_p1_is_approved_and_selected(root):
    p1_approved(root)
    app = start_app()
    button = continue_button(app)
    assert button is not None and button.label == "Continue to P2 Design"
    assert button.proto.type == "primary"                               # brand-green primary action
    card = " ".join(m.value for m in app.markdown if "Next step: P2 Design" in m.value)
    assert "Requirements v1 are approved. The next step is the design phase" in card
    assert any("Opening P2 does not start the Designer" in c.value for c in app.caption)


def test_continue_is_hidden_unless_p1_is_approved(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")      # MISSING
    assert continue_button(start_app()) is None


def test_continue_is_hidden_while_p1_is_in_review_or_draft(root):
    workspace = p1_in_review(root, proposed=[requirement("REQ-001", "Record", "Record an expense.")])
    assert continue_button(start_app()) is None                                     # IN_REVIEW
    manifest = workspace.load_manifest()
    manifest.reject("requirements")
    workspace.save_manifest(manifest)
    assert continue_button(start_app()) is None                                     # DRAFT


def test_continue_is_hidden_once_p2_is_approved_too(root):
    """The header then says "All phases approved...": a second, different next step contradicted it."""
    workspace = p1_approved(root)
    manifest = workspace.load_manifest()
    for step in (manifest.start_draft, manifest.submit_for_review, manifest.approve):
        step("design")
    workspace.save_manifest(manifest)
    assert continue_button(start_app()) is None


def test_continue_is_not_shown_on_other_phases(root):
    p1_approved(root)
    app = start_app()
    app.radio(key="phase").set_value("P2").run()
    assert continue_button(app) is None


def test_continue_opens_p2_without_running_anything(root):
    workspace = p1_approved(root)
    before = snapshot(workspace)
    app = start_app()
    continue_button(app).click().run()
    assert not app.exception
    assert app.radio(key="phase").value == "P2"                                    # the sidebar selection moved
    assert any('<div class="fa-card-title">P2-P3 Design &amp; Refinement</div>' in m.value for m in app.markdown)
    assert continue_button(app) is None
    assert snapshot(workspace) == before                       # no agent run, artifact, baseline or event written
    manifest = workspace.load_manifest()
    assert manifest.state_of("requirements").value == "APPROVED"
    assert manifest.state_of("design") is None and "design" not in manifest.artifacts   # P2 still not started
    assert not app.success and not app.error                                       # no action message either
    app.radio(key="phase").set_value("P1").run()                                    # sidebar still works both ways
    assert continue_button(app) is not None


@needs_git
def test_continue_follows_a_real_approval(root, client):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    client.add(final(requirements_result()))
    app = start_app()
    app.text_area(key="instruction_requirements").input("Expense tracker in CHF")
    app.button(key="run_phase").click().run()
    assert continue_button(app) is None                                             # not while in review
    app.button(key="approve").click().run()
    assert any("Approved requirements v1" in s.value for s in feedback_block(app, "p1_actions").success)
    continue_button(app).click().run()
    assert app.radio(key="phase").value == "P2" and len(client.calls) == 1          # only the P1 run called the model


def test_continue_button_label_is_white_on_brand_green():
    # Regression: as a plain primary button, the global `.stApp p` text colour turned its label dark navy
    # on the dark green (found in Chrome). The keyed ACTION_BUTTONS rule restores a readable white label.
    from finagent.ui.theme import ACTION_BUTTONS, stylesheet

    assert ACTION_BUTTONS["continue_to_p2"] == ("#004225", "#005C38", "#FFFFFF")
    css = stylesheet()
    assert ".st-key-continue_to_p2 button p { color: #FFFFFF" in css
    assert ".st-key-continue_to_p2 button { background: #004225" in css


@needs_git
def test_a_new_p1_action_hides_the_previous_result_while_it_runs(root, client, monkeypatch):
    """Browser run, December 2026: after "Write your answers first." the user typed the answers and clicked Send
    answers; during the whole AI call the page still said "Write your answers first." under "Sending your
    answers...". The page is frozen here at the moment the action runs (st.stop) to see what the user sees then."""
    import streamlit as st
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    client.add({"action": "ask_user", "questions": ["Which currency?"]})
    app = start_app()
    app.text_area(key="instruction_requirements").input("Expense tracker")
    app.button(key="run_phase").click().run()
    app.button(key="send_answers").click().run()                           # empty: the validation warning
    assert everywhere(app, "warning", "Write your answers first.") == 1

    def frozen(*args, **kwargs):
        st.stop()
    monkeypatch.setattr(session, "answer_action", frozen)
    app.text_area(key="answers_requirements").input("CHF only")
    app.button(key="send_answers").click().run()
    assert not app.exception
    assert everywhere(app, "warning", "Write your answers first.") == 0      # gone as soon as the new action starts


@needs_git
def test_running_again_with_the_same_idea_keeps_the_answers(root, client):
    """Browser run, December 2026: the idea stayed in its box; after answering the questions and rejecting the
    proposal, Run phase sent the same idea again as a new instruction, every answer was dropped and the Analyst
    asked the same questions again."""
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    client.add({"action": "ask_user", "questions": ["Which currency?"]},
               {"action": "ask_user", "questions": ["Monthly budgets?"]}, final(requirements_result()))
    app = start_app()
    app.text_area(key="instruction_requirements").input("Expense tracker for a couple")
    app.button(key="run_phase").click().run()
    app.text_area(key="answers_requirements").input("CHF only")
    app.button(key="send_answers").click().run()
    assert app.text_area(key="answers_requirements").value == ""         # sent: the box is empty for the next round
    app.text_area(key="answers_requirements").input("Yes, per category")
    app.button(key="send_answers").click().run()
    app.text_area(key="comment_requirements").input("Name the currency in every statement")
    app.button(key="reject").click().run()

    client.add(final(requirements_result()))
    app.text_area(key="instruction_requirements").input("Expense tracker for a couple")   # the same idea again
    app.button(key="run_phase").click().run()
    assert not app.exception
    sent = json.dumps(client.calls[-1]["messages"])
    assert "CHF only" in sent and "Yes, per category" in sent and "Name the currency in every statement" in sent


def test_a_rejected_design_keeps_saying_what_the_next_run_sends(root):
    """December 2026 browser journey: after Reject in P2 and a visit to P1, the page said "No design yet. Once
    the requirements are approved, run the design phase" (they were approved) and nothing showed that the
    review comment goes with the next run."""
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    manifest = Manifest()
    for artifact, approve in (("requirements", True), ("design", False)):
        manifest.start_draft(artifact)
        manifest.submit_for_review(artifact)
        if approve:
            manifest.approve(artifact)
    workspace.save_manifest(manifest)
    app = start_app()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    assert not any("review comment goes to" in text for text in texts(app.markdown))  # in review: nothing pending
    app.text_input(key="comment_design").input("Use one <RecurringBillService> class.")
    app.button(key="reject").click().run()
    app.radio(key="phase").set_value("P1").run()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    notes = [text for text in texts(app.markdown) if "review comment goes to" in text]
    assert notes == ['<div class="fa-summary-note" role="status">Your review comment goes to the Designer with the '
                     'next run: <q>Use one &lt;RecurringBillService&gt; class.</q></div>']
    captions = texts(app.caption)
    assert "No approved design yet: design v1 was rejected. Run the phase again for a revised proposal." in captions
    # the header no longer asks to answer questions that do not exist
    assert "Next: Continue design: run the phase again; the Designer receives your review comment" in texts(app.info)
    assert not any(text.startswith("No design yet") for text in captions)


def test_a_design_that_was_never_proposed_keeps_the_first_run_text(root):
    workspace = Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    manifest = Manifest()
    manifest.start_draft("requirements")
    manifest.submit_for_review("requirements")
    manifest.approve("requirements")
    workspace.save_manifest(manifest)
    app = start_app()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    assert any(text.startswith("No design yet") for text in texts(app.caption))
    assert not any("review comment goes to" in text for text in texts(app.markdown))
