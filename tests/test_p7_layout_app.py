"""P7 Maintenance layout (December 2026 redesign): a compact header with the real open count, the "Create a
maintenance request" card, the drift and versions dashboard side by side, and the requests panel in the Artifact
tab. Only the layout changed: the same widget keys drive the same actions (tests/test_p7_maintenance_app.py)."""
from streamlit.testing.v1 import AppTest

from finagent.artifacts.baseline import BaselineStore
from finagent.orchestrator import maintenance as m
from finagent.ui import maintenance_views as mv
from tests.test_p7_maintenance import SOURCES, build_workspace
from tests.test_p7_maintenance_app import click, open_phase, root, text  # noqa: F401  (root is a fixture)


def blocks(node):
    for child in getattr(node, "children", {}).values():
        yield child
        yield from blocks(child)


def keyed(app, suffix):
    return next(b for b in blocks(app.main) if getattr(getattr(b, "proto", None), "id", "").endswith(f"-{suffix}"))


def expander_labels(app):
    return [e.label for e in app.expander]


def test_header_counts_open_requests_and_the_panel_shows_the_empty_state(root):
    workspace = build_workspace(root / "ws")
    app = open_phase()
    header = " ".join(m.value for m in keyed(app, "exec_card").markdown)
    assert "Plan, review, and track change requests to the approved application." in header
    assert "0 open" in header
    assert "No maintenance requests yet." in text(app) and "Create a change above or use the Chat tab." in text(app)
    create = keyed(app, "maint_create_card")
    assert "Create a maintenance request" in " ".join(m.value for m in create.markdown)
    assert [b.label for b in create.button] == ["AI Automatic", "Manual (Step by step) (selected)",
                                                "Create & analyse", "Save draft"]    # the two mode cards first
    assert {s.label for s in create.selectbox} == {"Category", "Priority"}
    app.text_area(key="comment_maint_request").set_value("Add a monthly spending budget").run()
    app = click(app, "maint_create")
    (record,) = m.requests(workspace)
    assert record.status == "draft"
    header = " ".join(m.value for m in keyed(app, "exec_card").markdown)
    assert "1 open" in header and "0 open" not in header


def test_the_request_and_its_actions_are_in_the_artifact_tab(root):
    workspace = build_workspace(root / "ws")
    m.create_request(workspace, "Add a monthly spending budget", category="new_feature", priority="high")
    app = open_phase()
    panel = keyed(app, "maint_requests_panel")
    assert "Maintenance requests" in " ".join(x.value for x in panel.markdown)
    assert "maint_analyse" in {b.key for b in panel.button}                 # the selected request's actions
    assert "maint_analyse" not in {b.key for b in keyed(app, "exec_card").button}
    (record,) = m.requests(workspace)
    listing = mv.requests_list_html(m.requests(workspace, include_changes=True))
    assert record.id in listing and "New feature" in listing and "high" in listing and "DRAFT" in listing


def test_drift_card_has_metrics_folded_notes_and_the_resolution_form(root):
    workspace = build_workspace(root / "ws")
    (workspace.root / "src/category_catalog.py").write_text(
        SOURCES["src/category_catalog.py"] + "\n    def extra(self) -> int:\n        return 1\n")
    app = open_phase()
    drift = " ".join(x.value for x in keyed(app, "drift_card").markdown)
    for label in ("Errors", "Warnings", "Notes", "Checked modules"):
        assert label in drift
    labels = expander_labels(app)
    assert any(label.startswith("Review notes (") for label in labels)
    assert "Resolve design/code differences" in labels
    assert all(not e.proto.expanded for e in app.expander
               if e.label.startswith("Review notes") or e.label == "Resolve design/code differences")
    assert {b.key for b in keyed(app, "drift_card").button} >= {"maint_drift_a", "maint_drift_b", "maint_drift_c"}


def test_the_resolution_form_explains_a_b_and_c_and_waits_for_a_choice(root):
    build_workspace(root / "ws")                                 # two minor notes: resolvable, nothing chosen yet
    app = open_phase()
    assert "Code follows the design" in text(app) and "Documented exception" in text(app)
    assert all(app.button(key=key).disabled for key in ("maint_drift_a", "maint_drift_b", "maint_drift_c"))


def test_without_differences_the_resolution_form_shows_an_empty_state(root, monkeypatch):
    workspace = build_workspace(root / "ws")
    from finagent.orchestrator import trace_graph as t
    report = t.drift_scan(workspace).model_copy(update={"findings": [], "accepted": []})
    monkeypatch.setattr(t, "drift_scan", lambda *args, **kwargs: report)
    app = open_phase()
    assert "Resolve design/code differences" in expander_labels(app) and "Review notes (0)" in expander_labels(app)
    assert "No differences to resolve" in text(app) and "Documented exception" in text(app)
    assert "maint_drift_a" not in {b.key for b in app.button}


def test_versions_card_summarises_each_area_and_folds_the_details(root):
    workspace = build_workspace(root / "ws")
    (workspace.root / "src/category_catalog.py").write_text(SOURCES["src/category_catalog.py"].replace("Food",
                                                                                                         "Meals"))
    manifest = workspace.load_manifest()
    manifest.start_draft("code")
    manifest.submit_for_review("code")
    manifest.approve("code")
    workspace.save_manifest(manifest)
    BaselineStore(workspace).commit_baseline("approve code v2")
    app = open_phase()
    versions = " ".join(x.value for x in keyed(app, "versions_card").markdown)
    assert "Versions &amp; releases" in versions or "Versions & releases" in versions
    for area in ("Requirements", "Design", "Code", "Tests", "Deployment", "Versions"):
        assert area in versions
    assert "1 modified" in versions and "Unchanged" in versions
    labels = expander_labels(app)
    for label in ("File diff", "All baselines", "Rollback / restore earlier baseline"):
        assert label in labels
