"""P2/P3: the Designer's validate_design also checks the PlantUML syntax of its behaviour diagrams.

Until now a sequence or activity diagram with a PlantUML syntax error passed validate_design (it only looked for
@startuml/@enduml) and was first noticed by the developer, as a "Syntax Error?" image on the design page. The check
uses the same local, sandboxed PlantUML that draws the diagrams (no web service, no model call). Without PlantUML
the syntax is reported as not checked; that is never a problem that blocks the design.
"""
from __future__ import annotations

import pytest

from finagent.orchestrator import uml_render
from finagent.orchestrator.design_checks import DesignDraftArgs, validate_design
from finagent.orchestrator.uml_render import plantuml_path, syntax_problem
from tests.test_agent_check_tools import DIAGRAM, MODEL, workspace_with_requirements

PATH = "design/behavior/seq_uc01.puml"
BROKEN = DIAGRAM.replace("@enduml", "this is not plantuml {{{\n@enduml")
needs_plantuml = pytest.mark.skipif(plantuml_path() is None, reason="PlantUML is not installed")


def syntax_problems(result):
    return [p for p in result["problems"] if "syntax" in p]


def check(tmp_path, content):
    return validate_design(workspace_with_requirements(tmp_path), DesignDraftArgs.model_validate(
        {"model": MODEL, "behavior_files": [{"path": PATH, "content": content}]}))


def test_a_diagram_with_a_syntax_error_is_a_problem_naming_the_file_and_line(tmp_path, monkeypatch):
    monkeypatch.setattr(uml_render, "plantuml_path", lambda: "/usr/local/bin/plantuml")
    monkeypatch.setattr(uml_render, "render_svg", lambda source: (
        "<svg>[From string (line 8) ] this is not plantuml {{{ Syntax Error?</svg>",
        "PlantUML reported a syntax error in this diagram (shown in the image)"))
    result = check(tmp_path, BROKEN)
    assert result["ok"] is False
    assert any(p.startswith(f"{PATH}: PlantUML syntax error") and "line 8" in p for p in result["problems"])
    assert result["syntax"] == "checked with PlantUML"


def test_without_plantuml_the_syntax_is_reported_as_not_checked_and_blocks_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(uml_render, "plantuml_path", lambda: None)
    result = check(tmp_path, BROKEN)
    assert syntax_problems(result) == []
    assert result["syntax"].startswith("not checked")
    assert result["warnings"] == ["requirement REQ-003 has no design element"]


def test_a_render_problem_that_is_not_a_syntax_error_blocks_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(uml_render, "render_svg", lambda source: (None, "rendering took longer than 40 seconds"))
    assert syntax_problem(DIAGRAM) is None
    assert syntax_problems(check(tmp_path, DIAGRAM)) == []


@needs_plantuml
def test_the_real_plantuml_finds_the_broken_line_and_passes_a_correct_diagram(tmp_path):
    problem = syntax_problem(BROKEN)
    assert problem is not None and "line 8" in problem and "this is not plantuml" in problem
    assert syntax_problem(DIAGRAM) is None
    assert syntax_problems(check(tmp_path, DIAGRAM)) == []
