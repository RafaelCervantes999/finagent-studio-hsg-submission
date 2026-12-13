"""Tests for the compact questions panel: HTML builders and the real app."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator.activity import ActivityLog
from finagent.ui.questions_view import answer_placeholder, earlier_answers_html, questions_panel_html
from finagent.ui.theme import STATUS_STYLES, stylesheet

APP = Path(__file__).resolve().parents[1] / "app.py"
QUESTIONS = ["Which currencies must be supported?", "Should refunds reduce category spending <now>?"]


# ---------- HTML builders ----------

def test_panel_numbers_the_questions_and_names_the_agent():
    panel = questions_panel_html(QUESTIONS, "Requirements Analyst")
    assert "The Requirements Analyst needs your input" in panel
    assert "Waiting for your input" in panel
    assert '<span class="fa-q-num">1</span><span class="fa-q-text">Which currencies must be supported?</span>' in panel
    assert '<span class="fa-q-num">2</span>' in panel
    assert "&lt;now&gt;" in panel and "<now>" not in panel
    assert 'aria-label="Questions from the Requirements Analyst"' in panel


def test_count_and_round_are_shown_only_when_useful():
    first = questions_panel_html(["Only one?"], "Designer")
    assert "1 question<" in first and "round" not in first
    later = questions_panel_html(QUESTIONS, "Requirements Analyst", round_number=2)
    assert "2 questions · round 2" in later


def test_chat_variant_tells_the_user_to_reply_in_the_chat():
    assert "Answer below and press Send answers" in questions_panel_html(QUESTIONS, "Requirements Analyst")
    chat = questions_panel_html(QUESTIONS, "Requirements Analyst", where="chat")
    assert "Reply in the chat box below" in chat


def test_answer_placeholder_matches_the_number_of_questions():
    assert answer_placeholder(3) == "1. …\n2. …\n3. …"
    assert answer_placeholder(0) == "1. …"


def test_earlier_answers_are_listed_by_round_and_escaped():
    html = earlier_answers_html(["CHF only", "Yes <refunds>\nper month"])
    assert '<span class="fa-q-round">Round 1</span>CHF only' in html
    assert "Round 2" in html and "&lt;refunds&gt;<br>per month" in html


def test_waiting_pill_reuses_the_draft_status_colours():
    css = stylesheet()
    background, text, _ = STATUS_STYLES["DRAFT"]
    status_rule = css.split(".fa-q-status {")[1].split("}")[0]
    assert background in status_rule and text in status_rule
    assert ".fa-q-list li" in css and "@media (max-width: 900px) { .fa-q-meta" in css


# ---------- the real app ----------

@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def waiting_workspace(root, rounds=1):
    """A draft whose agent asked questions, after `rounds - 1` earlier answer rounds."""
    workspace = Workspace.create(root / "s1", "Personal Expense Tracker")
    manifest = Manifest()
    manifest.start_draft("requirements")
    workspace.save_manifest(manifest)
    log = ActivityLog(workspace.events_path)
    log.record(event="chat", agent="developer", artifact="requirements", message="Expense tracker", action="instruction")
    for number in range(1, rounds):
        log.record(event="decision", agent="orchestrator", action="needs_input", artifact="requirements",
                   version=1, questions=[f"Earlier question {number}?"])
        log.record(event="chat", agent="developer", artifact="requirements", message=f"Answer {number}",
                   action="answer")
    log.record(event="decision", agent="orchestrator", action="needs_input", artifact="requirements",
               version=1, questions=QUESTIONS)
    return workspace


def start_app():
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    return app


def page(app):
    return " ".join(block.value for block in app.markdown)


def test_questions_appear_in_the_compact_panel_not_a_warning(root):
    waiting_workspace(root)
    app = start_app()
    assert "The Requirements Analyst needs your input" in page(app)
    assert "Which currencies must be supported?" in page(app)
    assert not any("Which currencies" in box.value for box in app.warning)
    assert app.text_area(key="answers_requirements").label == "Your answers"
    assert "send_answers" in {button.key for button in app.button}


def test_a_later_round_shows_the_round_and_earlier_answers(root):
    waiting_workspace(root, rounds=2)
    app = start_app()
    assert "2 questions · round 2" in page(app)
    assert "Your earlier answers (1)" in [expander.label for expander in app.expander]
    assert "Answer 1" in page(app)


def test_the_chat_tab_shows_the_same_questions_read_only(root):
    waiting_workspace(root)
    app = start_app()
    assert "Reply in the chat box below" in page(app)
    assert page(app).count('<span class="fa-q-num">1</span>') == 2  # Artifact panel and Chat panel


# ---------- P1-E: the pending-questions note in the P1 card ----------

from finagent.ui.questions_view import pending_questions_note  # noqa: E402


def test_note_uses_singular_and_plural_wording():
    one = pending_questions_note(1, "Requirements Analyst", "Run phase")
    assert "has 1 question" not in one and "question is waiting for your answers" not in one  # grammar guards
    assert "1 question from the Requirements Analyst is waiting for your answer." in one
    assert "Answer it in the questions panel" in one
    two = pending_questions_note(2, "Requirements Analyst", "Run phase")
    assert "2 questions from the Requirements Analyst are waiting for your answers." in two and "Answer them in the questions panel" in two


def test_note_contrasts_send_answers_with_running_again_and_is_escaped():
    note = pending_questions_note(3, "<Analyst>", "<Run>")
    assert "<b>Send answers</b> continues the current analysis" in note
    assert "&lt;Run&gt;</b> starts the analysis again from your project idea" in note
    assert "&lt;Analyst&gt;" in note and "<Analyst>" not in note
    assert 'role="note"' in note and "Waiting for your input" in note and "<b>Artifact</b> tab" in note


def blocks(node):
    for child in getattr(node, "children", {}).values():
        yield child
        yield from blocks(child)


def exec_card_text(app):
    card = next(b for b in blocks(app.main) if getattr(getattr(b, "proto", None), "id", "").endswith("-exec_card"))
    return " ".join(m.value for m in card.markdown)


def waiting_with(root, questions, artifact="requirements"):
    workspace = Workspace.create(root / "s1", "Personal Expense Tracker")
    manifest = Manifest()
    if artifact == "design":
        manifest.start_draft("requirements")
        manifest.submit_for_review("requirements")
        manifest.approve("requirements")
    manifest.start_draft(artifact)
    workspace.save_manifest(manifest)
    log = ActivityLog(workspace.events_path)
    log.record(event="chat", agent="developer", artifact=artifact, message="Expense tracker", action="instruction")
    log.record(event="decision", agent="orchestrator", action="needs_input", artifact=artifact,
               version=1, questions=questions)
    return workspace


def test_p1_card_counts_one_pending_question(root):
    waiting_with(root, ["Which currency?"])
    app = start_app()
    card = exec_card_text(app)
    assert "1 question from the Requirements Analyst is waiting for your answer." in card
    assert "Answer it in the questions panel" in card
    assert "<b>Run phase</b> starts the analysis again" in card              # names the button actually shown
    assert app.button(key="run_phase").label == "Run phase"


def test_p1_card_counts_several_pending_questions(root):
    waiting_with(root, ["Which currency?", "Monthly or weekly budgets?", "How many users?"])
    app = start_app()
    assert "3 questions from the Requirements Analyst are waiting for your answers." in exec_card_text(app)


def test_no_note_without_pending_questions(root):
    Workspace.create(root / "s1", "Personal Expense Tracker")
    app = start_app()
    assert "Waiting for your input" not in exec_card_text(app)


def test_p2_card_is_unchanged_when_the_designer_asks(root):
    waiting_with(root, ["Which persistence layer?"], artifact="design")
    app = start_app()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    assert "Which persistence layer?" in page(app)                            # the P2 panel is still there
    assert "Waiting for your input" not in exec_card_text(app)                # but no note in the P2 card


def test_answer_submission_is_unchanged_with_the_note(root):
    workspace = waiting_with(root, ["Which currency?", "Monthly budgets?"])
    app = start_app()
    assert "2 questions from the Requirements Analyst are waiting" in exec_card_text(app)
    app.text_area(key="answers_requirements").input("1. CHF\n2. Yes")       # same key as before
    app.button(key="send_answers").click().run()                              # replay: no LLM call is made
    assert not app.exception
    events = [line for line in workspace.events_path.read_text(encoding="utf-8").splitlines() if '"answer"' in line]
    assert any("1. CHF\\n2. Yes" in line for line in events)                  # recorded as the answer, verbatim
