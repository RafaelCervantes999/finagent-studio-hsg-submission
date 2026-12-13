"""UML diagrams rendered in the interface (finagent/orchestrator/uml_render.py; professor: diagrams "visible to the
developer, ideally rendered in the interface"). Diagrams are computed from design/model.json, rendered locally with
PlantUML inside the sandbox, and never able to read files or URLs."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.design import DesignModel
from finagent.artifacts.manifest import Manifest
from finagent.artifacts.workspace import Workspace
from finagent.orchestrator import uml_render as u

DESIGN = {
    "project": 'Global "AR" Manager',
    "actors": [{"id": "ACT-Clerk", "name": "AR clerk"}, {"id": "ACT-Bank", "name": "Bank", "kind": "system"}],
    "use_cases": [{"id": "UC-01", "name": "Record payment", "actors": ["ACT-Clerk", "ACT-Bank"],
                   "traces": ["REQ-001"]}],
    "classes": [
        {"id": "CLS-Invoice", "name": "Invoice", "attributes": [{"name": "amount", "type": "Decimal"}],
         "methods": [{"name": "apply_payment", "params": [{"name": "payment", "type": "Payment"}],
                      "returns": "Decimal"}]},
        {"id": "CLS-Payment", "name": "Payment", "attributes": [{"name": "amount", "type": "Decimal"}]},
        {"id": "CLS-Status", "name": "Status", "kind": "enum", "values": ["OPEN", "PAID"]},
        {"id": "CLS-InvoiceService", "name": "InvoiceService", "layer": "service"},
    ],
    "relations": [{"from": "CLS-Invoice", "to": "CLS-Payment", "kind": "composition", "source_multiplicity": "1",
                   "target_multiplicity": "*", "label": "settled by"},
                  {"from": "CLS-InvoiceService", "to": "CLS-Invoice", "kind": "dependency"}],
    "components": [{"id": "CMP-UI", "name": "Streamlit UI", "depends_on": ["CMP-Core"]},
                   {"id": "CMP-Core", "name": "AR core"}],
    "deployment": [{"id": "NODE-Laptop", "name": "Laptop", "runs": ["CMP-UI", "CMP-Core"]}],
}
needs_plantuml = pytest.mark.skipif(u.plantuml_path() is None, reason="PlantUML is not installed")


def model():
    return DesignModel.model_validate(DESIGN)


def test_the_diagrams_are_computed_from_the_model():
    diagrams = u.model_diagrams(model())
    assert list(diagrams) == ["Use cases", "Classes", "Architecture and deployment"]
    uc, classes, arch = diagrams.values()
    assert 'actor "AR clerk" as ACT_Clerk' in uc and "<<system>>" in uc and "ACT_Bank --> UC_01" in uc
    assert 'rectangle "Global \'AR\' Manager"' in uc                           # a quote cannot end the label
    assert "apply_payment(payment) : Decimal" in classes and "amount : Decimal" in classes
    assert 'Invoice "1" *-- "*" Payment : settled by' in classes and "InvoiceService ..> Invoice" in classes
    assert "enum Status {" in classes and "    PAID" in classes
    assert classes.index('package "service"') < classes.index('package "domain"')
    assert 'node "Laptop" as NODE_Laptop {' in arch and "CMP_UI ..> CMP_Core" in arch
    assert all(d.startswith("@startuml") and d.endswith("@enduml") for d in diagrams.values())


def test_an_empty_model_has_no_diagrams():
    assert u.model_diagrams(DesignModel(project="P")) == {}


def test_preprocessor_lines_that_read_files_or_urls_are_removed():
    source = "@startuml\n!include /etc/passwd\n  !includeurl https://example.com/x\n!import lib\nA -> B : ok\n@enduml"
    cleaned = u.safe_source(source)
    assert "/etc/passwd" not in cleaned and "example.com" not in cleaned and "!import" not in cleaned
    assert "A -> B : ok" in cleaned


@needs_plantuml
def test_diagrams_render_to_svg_locally_and_cannot_read_files():
    svg, problem = u.render_svg(u.model_diagrams(model())["Classes"])
    assert problem is None and svg.startswith("<svg") and "InvoiceService" in svg
    svg, _ = u.render_svg("@startuml\n!include /etc/passwd\nA -> B : hello\n@enduml\n")
    assert "root:" not in (svg or "") and "hello" in (svg or "")


@needs_plantuml
def test_a_broken_diagram_gives_a_message_not_an_exception():
    svg, problem = u.render_svg("@startuml\nclass {{{ \n@enduml\n")
    assert problem is not None


def test_without_plantuml_the_source_is_shown_with_a_reason(monkeypatch):
    monkeypatch.setattr(u, "plantuml_path", lambda: None)
    u._render.cache_clear()
    svg, problem = u.render_svg("@startuml\nA -> B : unique-text-without-renderer\n@enduml\n")
    assert svg is None and "PlantUML is not installed" in problem
    u._render.cache_clear()


@needs_plantuml
def test_the_design_phase_shows_the_rendered_diagrams(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    workspace = Workspace.create(tmp_path / "workspaces" / "ar", "AR")
    workspace.save_design(model())
    behavior = workspace.root / "design" / "behavior"
    behavior.mkdir(parents=True, exist_ok=True)
    manifest = Manifest()
    for name in ("requirements", "design"):
        manifest.start_draft(name)
        manifest.submit_for_review(name)
        manifest.approve(name)
    workspace.save_manifest(manifest)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=90).run()
    app.radio(key="phase").set_value("P2").run()
    assert not app.exception
    selector = app.selectbox(key="uml_ar")
    assert selector.options == ["Use cases", "Classes", "Architecture and deployment"]
    assert any("data:image/svg+xml;base64," in m.value for m in app.markdown)
    selector.set_value("Classes").run()
    assert not app.exception and any("data:image/svg+xml;base64," in m.value for m in app.markdown)


def test_a_large_class_diagram_is_laid_out_one_column_per_layer():
    """Audit, December 2026: the 31-class AR Manager rendered 8352 px wide; left to right it is about 4000 x 4400."""
    many = dict(DESIGN, classes=DESIGN["classes"] + [{"id": f"CLS-Extra{i}", "name": f"Extra{i}"} for i in range(13)])
    assert "left to right direction" in u.class_diagram(DesignModel.model_validate(many))
    assert "left to right direction" not in u.class_diagram(model())
