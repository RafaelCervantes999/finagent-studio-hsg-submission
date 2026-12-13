"""Tests for the P2 design review HTML builders. Pure functions; no Streamlit, no network."""
import copy
import re

from finagent.artifacts.design import DesignModel
from finagent.artifacts.design_compare import DesignReview, compare_designs
from finagent.ui.design_views import (
    LEGACY_RATIONALE,
    change_card,
    change_summary_html,
    class_card,
    design_header,
    downstream_warning,
    implications_html,
    metric_cards_html,
    overview_html,
    rationale_block,
    rationale_card,
    rationale_points,
    trace_summary,
    traceability_html,
)


def model_data():
    return {
        "project": "Personal Expense Tracker",
        "actors": [{"id": "ACT-User", "name": "User"}],
        "use_cases": [{"id": "UC-01", "name": "Record expense", "actors": ["ACT-User"], "traces": ["REQ-001"]}],
        "classes": [
            {"id": "CLS-Expense", "name": "Expense", "attributes": [{"name": "amount", "type": "Decimal"}],
             "methods": [{"name": "is_refund", "returns": "bool"}], "traces": ["REQ-001"],
             "rationale": "An expense is the core record."},
            {"id": "CLS-ExpenseService", "name": "ExpenseService", "layer": "service",
             "methods": [{"name": "add", "params": [{"name": "amount", "type": "Decimal"}], "returns": "Expense",
                          "traces": ["REQ-001"]}]},
            {"id": "CLS-BudgetStatus", "name": "BudgetStatus", "kind": "enum", "values": ["OK", "EXCEEDED"],
             "traces": ["REQ-002"]},
        ],
        "relations": [{"from": "CLS-ExpenseService", "to": "CLS-Expense", "kind": "dependency", "label": "creates"}],
        "components": [{"id": "CMP-StreamlitUI", "name": "Streamlit UI", "depends_on": ["CMP-SQLiteDB"]},
                       {"id": "CMP-SQLiteDB", "name": "SQLite database"}],
        "deployment": [{"id": "NODE-Laptop", "name": "Laptop", "runs": ["CMP-StreamlitUI", "CMP-SQLiteDB"]}],
        "behavior": [{"id": "SEQ-UC-01", "kind": "sequence", "use_case": "UC-01",
                      "file": "design/behavior/seq_uc01.puml", "traces": ["REQ-001"]}],
    }


def model(data=None, version=1):
    return DesignModel.model_validate({**(data or model_data()), "version": version})


def find(comparison, key):
    return next(c for c in comparison.changes if c.key == key)


def test_header_distinguishes_first_proposal_revision_and_approved_design():
    first = compare_designs(None, model(), None, 1)
    html = design_header(DesignReview(status="ok", comparison=first, proposed=model()))
    assert "Design review" in html and "Proposed v1 · in review" in html
    assert "First design proposal, no approved design yet" in html and "Approved v" not in html

    revision = compare_designs(model(), model(version=2), 1, 2)
    html = design_header(DesignReview(status="ok", comparison=revision, proposed=model(version=2), approved=model()))
    assert "Approved v1" in html and "Proposed v2 · in review" in html and "Personal Expense Tracker" in html

    approved_only = design_header(DesignReview(status="no_proposal", approved=model(), approved_version=1))
    assert "Approved design" in approved_only and "Approved v1" in approved_only and "in review" not in approved_only
    assert design_header(DesignReview(status="no_proposal")) == ""


def test_rationale_is_shown_as_escaped_paragraphs_or_an_honest_legacy_note():
    html = rationale_block("A service layer keeps the UI thin.\n\nMoney uses <Decimal>.")
    assert html.count('class="fa-req-statement"') == 2
    assert "&lt;Decimal&gt;" in html and "<Decimal>" not in html
    legacy = rationale_block(None)
    assert LEGACY_RATIONALE in legacy and "fa-req-statement" not in legacy


def test_overview_only_states_facts_from_the_model():
    html = overview_html(model())
    assert "Architecture at a glance" in html
    for value, label in [("3", "Classes"), ("1", "Relation"), ("1", "Use case"), ("1", "Actor"), ("2", "Components"),
                         ("1", "Deployment node"), ("1", "Behaviour diagram")]:
        assert f'<span class="fa-metric-value">{value}</span></div><div class="fa-metric-label">{label}</div>' in html
    assert html.count('class="fa-metric-icon"><svg') == 7                     # every card has its icon
    assert "fa-metric-delta" not in html                                       # no comparison, no deltas
    assert "Layers: 1 service · 2 domain" in html
    assert "Streamlit UI depends on SQLite database" in html
    assert "Laptop runs Streamlit UI and SQLite database" in html


def test_metric_deltas_compare_the_two_models_and_never_invent_a_change():
    data = copy.deepcopy(model_data())
    data["classes"].append({"id": "CLS-Category", "name": "Category"})
    data["relations"] = []
    html = metric_cards_html(model(data, version=2), before=model())
    assert '<div class="fa-metric-delta fa-delta-up">3 → 4 (+1)</div>' in html
    assert '<div class="fa-metric-delta fa-delta-down">1 → 0 (-1)</div>' in html
    assert '<div class="fa-metric-delta">1 → 1 (same count)</div>' in html     # use cases: no difference
    assert html.count("fa-metric-delta") == 7


def test_rationale_card_gives_short_points_with_the_full_text_on_demand():
    text = ("Removed FxRateProvider because REQ-017 excludes FX. Dependencies are now explicit attributes: "
            "ExpenseService holds repository. (1) CLS-AppShell is the <single> entry point.")
    html = rationale_card(text, model())
    assert html.count("<li>") == 3
    assert "<li><b>Removed</b> FxRateProvider because REQ-017 excludes FX.</li>" in html
    assert "<li><b>Dependencies are now explicit attributes:</b> ExpenseService holds repository.</li>" in html
    assert "&lt;single&gt;" in html and "<single>" not in html
    assert "Read full rationale" in html and 'class="fa-req-statement"' in html      # the original, collapsed
    assert rationale_points("ExpenseService keeps the UI thin.", ["ExpenseService"]) == [
        "<b>ExpenseService</b> keeps the UI thin."]
    legacy = rationale_card(None)
    assert LEGACY_RATIONALE in legacy and "Read full rationale" not in legacy


def test_change_summary_lists_totals_and_only_groups_with_elements():
    data = copy.deepcopy(model_data())
    data["classes"].append({"id": "CLS-Category", "name": "Category"})
    html = change_summary_html(compare_designs(model(), model(data, version=2)))
    assert "1 added" in html and "Classes:" in html and "Relations:" in html
    unchanged = change_summary_html(compare_designs(model(), model(version=2)))
    assert "No differences from the approved design." in unchanged


def test_modified_and_removed_cards_explain_the_change_without_deleting_anything_yet():
    data = copy.deepcopy(model_data())
    data["classes"][0]["attributes"].append({"name": "spent_on", "type": "date"})
    data["classes"][1]["methods"] = []                                  # add() removed
    del data["classes"][2]                                              # BudgetStatus removed
    comparison = compare_designs(model(), model(data, version=2), 1, 2)

    modified = change_card(find(comparison, "CLS-Expense"), 1)
    assert 'class="fa-req fa-req-modified"' in modified and "MODIFIED" in modified
    assert '<li class="fa-added">attribute added: spent_on: date</li>' in modified
    method_removed = change_card(find(comparison, "CLS-ExpenseService"), 1)
    assert '<li class="fa-removed">method removed: add(amount: Decimal) -&gt; Expense</li>' in method_removed

    removed = change_card(find(comparison, "CLS-BudgetStatus"), 1)
    assert "REMOVED" in removed and "values: OK, EXCEEDED" in removed
    assert "Still part of approved v1 until you approve this proposal" in removed


def test_class_card_shows_responsibility_members_requirements_and_module():
    expense = model().get_class("Expense")
    html = class_card(expense, kind="added", collapsible=False)
    assert "An expense is the core record." in html and "amount: Decimal" in html
    assert "is_refund() -&gt; bool" in html and "Implements: REQ-001 · Module: src/expense.py" in html
    assert "ADDED" in html and 'class="fa-req fa-req-added"' in html
    service = class_card(model().get_class("ExpenseService"))
    assert service.startswith("<details") and "No responsibility statement given." in service
    assert "(REQ-001)" in service
    enum = class_card(model().get_class("BudgetStatus"))
    assert "enum" in enum and "OK, EXCEEDED" in enum


def test_traceability_marks_gaps_and_unknown_references():
    comparison = compare_designs(None, model(), requirement_ids=["REQ-001", "REQ-003"])
    html = traceability_html(comparison)
    assert "1 of 2 requirements traced" in html and "1 without a design element" in html
    row = next(r for r in html.split('<div class="fa-trow">') if '<span class="fa-req-id">REQ-003</span>' in r)
    assert '<span class="fa-chip fa-chip-removed">no design element</span>' in row
    traced = traceability_html(comparison, {"REQ-001": "Record an expense"})
    row = next(r for r in traced.split('<div class="fa-trow">') if '<span class="fa-req-id">REQ-001</span>' in r)
    assert "Record an expense" in row and "UC-01" in row and '<span><span class="fa-nw">Expense</span></span>' in row   # class-level trace
    assert '<span title="ExpenseService.add">1</span>' in row and "SEQ-UC-01" in row   # methods counted, named
    assert trace_summary(comparison) == "1/2 requirements traced"
    assert "1 unknown reference(s)" in html and "REQ-002, which is not in the approved requirements" in html
    no_requirements = traceability_html(compare_designs(None, model()))
    assert "traceability cannot be checked" in no_requirements


def test_implications_and_downstream_warning_reflect_only_real_data():
    data = copy.deepcopy(model_data())
    data["classes"].append({"id": "CLS-Category", "name": "Category"})
    comparison = compare_designs(model(), model(data, version=2))
    html = implications_html(comparison.implications)
    assert "What happens after approval" in html and "src/category.py will be generated" in html
    assert implications_html([]) == ""
    assert downstream_warning([]) == ""
    warning = downstream_warning(["code", "tests"])
    assert "will mark the approved code and tests as STALE" in warning and "Nothing changes now" in warning
    

def test_compare_card_shows_what_changes_what_it_affects_and_both_decisions():
    from finagent.ui.design_views import compare_card_html
    data = copy.deepcopy(model_data())
    data["classes"].append({"id": "CLS-Category", "name": "Category", "traces": ["REQ-002"]})
    data["classes"][0]["attributes"].append({"name": "note", "type": "str"})
    data["relations"] = []
    comparison = compare_designs(model(), model(data, version=2), 1, 2)
    review = DesignReview(status="ok", comparison=comparison, proposed=model(data, version=2), approved=model(),
                          approved_version=1, proposed_version=2, downstream_stale=["code"])
    html = compare_card_html(review, "P3")
    assert "Current approved design" in html and "Proposed refined design" in html
    assert "1 added" in html and "1 modified" in html and "1 removed" in html
    assert '<li class="fa-chg-added"><span class="fa-chg-sign">+</span>' in html
    assert "attribute added: note: str" in html                                      # the real difference
    assert '<span class="fa-nw">REQ-001</span>' in html and '<span class="fa-nw">REQ-002</span>' in html
    assert "Class diagram" in html                                                   # drawn from changed classes
    assert "If you approve" in html and "Proposed v2 becomes the approved design." in html
    assert "If you reject" in html and "Approved v1 stays the design" in html
    assert "STALE" in html
    assert "Proposed design<" in compare_card_html(review, "P2")

    first = compare_designs(None, model(), None, 1, requirement_ids=["REQ-001", "REQ-002"])
    html = compare_card_html(DesignReview(status="ok", comparison=first, proposed=model()), "P2")
    assert "Every element is new in this first proposal" in html and "Current approved design" not in html
    assert "2 of 2 traced" in html and "no design is approved yet" in html


def test_element_labels_are_friendly_and_cover_every_selectable_element():
    from finagent.orchestrator.design_explain import element_options
    from finagent.ui.design_views import element_label, element_labels
    design = model()
    labels = {key: element_label(entry) for key, entry in element_labels(design).items()}
    assert set(labels) == set(element_options(design))
    assert labels["CLS-ExpenseService"] == "ExpenseService — Service"
    assert labels["CLS-Expense"] == "Expense — Domain class" and labels["CLS-BudgetStatus"] == "BudgetStatus — Enumeration"
    assert labels["ACT-User"] == "User — Actor" and labels["UC-01"] == "Record expense — Use case · UC-01"
    assert labels["SEQ-UC-01"] == "Record expense — Sequence diagram · SEQ-UC-01"
    assert labels["CMP-SQLiteDB"] == "SQLite database — Component · CMP-SQLiteDB"


def test_element_card_puts_the_saved_explanation_under_readable_labels():
    from finagent.ui.design_views import element_card_html, element_summary_html, explanation_rows, step_head_html
    text = "\n\n".join([
        "From the approved design (v2):", "**ExpenseService (CLS-ExpenseService, class, service layer)**",
        "Responsibility: Keeps <the> rules.", "Requirements served: " + "; ".join(f"REQ-00{i} T{i}" for i in range(1, 10)) + ".",
        "Relations (dependencies): none.", "Behaviour diagrams of the same requirements: SEQ-UC-01 (sequence).",
        "Code module: src/expense_service.py.",
        "No alternative was recorded for this choice."])
    source, rows = explanation_rows(text)
    assert source == "From the approved design (v2)"
    assert [label for label, _ in rows] == ["Purpose", "Related requirements", "Relationships", "Related diagrams",
                                            "Code module", "Design rationale"]
    html = element_card_html(("ExpenseService", "Service", "CLS-ExpenseService"), text)
    assert "Keeps &lt;the&gt; rules." in html and "<li>REQ-006 T6</li>" in html
    assert "Show 3 more" in html                                                    # long lists fold
    assert "**" not in html
    steps = "".join(step_head_html(i) for i in (1, 2, 3))
    assert [n for n in re.findall(r'<span class="fa-estep-num">(\d)</span>', steps)] == ["1", "2", "3"]
    assert "Request a change" in steps and "Choose a class, component, actor, use case" in steps
    summary = element_summary_html(("ExpenseService", "Service", "CLS-ExpenseService"), text)
    assert "ExpenseService" in summary and "CLS-ExpenseService" in summary and "Keeps &lt;the&gt; rules." in summary
    assert "Related requirements" not in summary                                    # the full card is on demand
