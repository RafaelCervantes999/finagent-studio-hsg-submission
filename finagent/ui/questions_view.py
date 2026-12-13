"""Compact questions panel (WP4 Step 2b-4).

Pure HTML builders for the agent's clarifying questions, the answer placeholder
and the earlier answers. The data (questions, answers, rounds) still comes from
events.jsonl via finagent/ui/state.py; styling comes from finagent/ui/theme.py.
"""
from __future__ import annotations

import html


def _e(value: object) -> str:
    return html.escape(str(value))


def questions_panel_html(questions: list[str], agent_label: str, round_number: int = 1,
                         where: str = "artifact") -> str:
    """Numbered questions with a 'waiting for your input' status; 'chat' variant is read-only."""
    count = len(questions)
    meta = f"{count} question{'s' if count != 1 else ''}"
    if round_number > 1:
        meta += f" · round {round_number}"
    hint = ("Answer below and press Send answers. Earlier answers are kept."
            if where == "artifact" else
            "Reply in the chat box below; your message counts as the answer.")
    items = "".join(f'<li><span class="fa-q-num">{number}</span><span class="fa-q-text">{_e(question)}</span></li>'
                    for number, question in enumerate(questions, start=1))
    return (f'<div class="fa-questions" role="region" aria-label="Questions from the {_e(agent_label)}">'
            f'<div class="fa-q-head"><span class="fa-q-status">Waiting for your input</span>'
            f'<span class="fa-q-title">The {_e(agent_label)} needs your input</span>'
            f'<span class="fa-q-meta">{meta}</span></div>'
            f'<div class="fa-q-hint">{hint}</div>'
            f'<ol class="fa-q-list">{items}</ol></div>')


def pending_questions_note(count: int, agent_label: str, run_label: str) -> str:
    """P1 phase-card note while the agent waits for answers: how many questions, where to answer them,
    and how Send answers (continue) differs from running the phase again (restart)."""
    if count == 1:
        waiting, them = f"1 question from the {_e(agent_label)} is waiting for your answer.", "it"
    else:
        waiting, them = f"{count} questions from the {_e(agent_label)} are waiting for your answers.", "them"
    return (f'<div class="fa-q-head" role="note" aria-label="Questions waiting for your answers">'
            f'<span class="fa-q-status">Waiting for your input</span>'
            f'<span class="fa-summary-note">{waiting} '
            f'Answer {them} in the questions panel in the <b>Artifact</b> tab below.</span></div>'
            f'<div class="fa-summary-note"><b>Send answers</b> continues the current analysis with your answers. '
            f'<b>{_e(run_label)}</b> starts the analysis again from your project idea instead, '
            f'without answering the pending questions.</div>')


def answer_placeholder(count: int) -> str:
    """Pre-numbered placeholder so answers line up with the questions."""
    return "\n".join(f"{number}. …" for number in range(1, max(count, 1) + 1))


def earlier_answers_html(answers: list[str]) -> str:
    """Answers already given since the latest instruction, one per round."""
    items = "".join(f'<li><span class="fa-q-round">Round {number}</span>{_e(answer).replace(chr(10), "<br>")}</li>'
                    for number, answer in enumerate(answers, start=1))
    return f'<ol class="fa-q-earlier">{items}</ol>'
