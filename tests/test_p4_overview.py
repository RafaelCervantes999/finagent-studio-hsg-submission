"""P4 module overview and Approved code card markup (pure HTML builders; no Streamlit, no network)."""
import re

from finagent.artifacts.code_compare import CodeReview, FileReview
from finagent.orchestrator.module_plan import ModuleTask
from finagent.ui.code_views import code_header, overview_html, trace_summary, traceability_html
from finagent.ui.modules import VISIBLE_MODULES, ModuleProgress, module_progress_html, review_row_html
from finagent.ui.theme import PYTHON_LOGO, language_icon


def task(position, name, requirements=("REQ-001",)):
    return ModuleTask(position=position, class_id=f"CLS-{name}", class_name=name, path=f"src/{name.lower()}.py",
                      layer="domain", requirements=list(requirements))


def progress(statuses, current=None):
    tasks = [task(i + 1, f"Mod{i + 1}") for i in range(len(statuses))]
    status = {t.path: s for t, s in zip(tasks, statuses)}
    return ModuleProgress(tasks=tasks, status=status, purposes={tasks[0].path: "Holds the first thing."},
                          current=tasks[current] if current is not None else None)


def stats(html):
    return re.findall(r'<div class="fa-stat-value">([^<]*)</div><div class="fa-stat-label">([^<]*)</div>', html)


def test_counts_come_from_the_real_statuses():
    html = module_progress_html(progress(["approved", "accepted", "in_review", "pending", "pending"], current=2))
    assert stats(html) == [("2 / 5", "Modules ready"), ("1", "Awaiting review"), ("0", "Need changes"),
                           ("2", "Still to generate")]
    assert "2 of 5 ready" in html


def test_first_four_rows_then_show_all_and_expand_all():
    html = module_progress_html(progress(["approved"] * 6), scope="ws_a")
    rows = re.findall(r'<div class="fa-mod( fa-mod-extra)?">', html)
    assert len(rows) == 6 and sum(1 for r in rows if r) == 6 - VISIBLE_MODULES
    assert 'id="fa-mods-more-ws_a"' in html and "Show all 6 modules" in html and "Show fewer modules" in html
    assert 'id="fa-mods-all-ws_a"' in html and "Expand all" in html and "Collapse all" in html
    assert 'id="fa-mod-ws_a-0"' in html                                   # ids are unique per workspace


def test_no_show_all_when_everything_fits():
    html = module_progress_html(progress(["approved"] * VISIBLE_MODULES), scope="s")
    assert "fa-mods-more" not in html and "Show all" not in html


def test_current_module_stays_visible_beyond_the_first_four():
    html = module_progress_html(progress(["accepted"] * 5 + ["in_review"], current=5), scope="s")
    row = re.search(r'<div class="fa-mod( fa-mod-extra)?"><input[^>]*id="fa-mod-s-5"', html)
    assert row and row.group(1) is None


def test_row_details_show_file_language_design_version_and_source_pointer():
    html = module_progress_html(progress(["approved", "next"], current=1), design_version=3, built_on=2)
    assert PYTHON_LOGO in html and "Python</span>" in html
    assert "Design: v2" in html and "Design: v3" in html                  # approved: built on; next: current design
    assert "Artifact tab › Approved files" in html
    assert "Holds the first thing." in html and "CLS-Mod1" in html


def test_running_and_needs_changes_states():
    running = module_progress_html(progress(["approved", "next"], current=1), running=True)
    assert "fa-ms-running" in running and "Generating" in running and "fa-ms-next" not in running
    sent_back = module_progress_html(progress(["accepted", "needs_changes"], current=1),
                                     notes={"src/mod2.py": "Use Decimal."})
    assert "fa-ms-needs_changes" in sent_back and "<dt>Feedback</dt><dd>Use Decimal.</dd>" in sent_back
    assert "This module needs changes · module 2 of 2" in review_row_html(
        progress(["accepted", "needs_changes"], current=1), "src/mod2.py")


def test_untrusted_purpose_is_escaped():
    p = progress(["next"], current=0)
    p.purposes["src/mod1.py"] = "<script>x</script>"
    assert "<script>" not in module_progress_html(p) and "&lt;script&gt;" in module_progress_html(p)


def test_language_icon_is_the_python_logo_only_for_python():
    assert language_icon("Python") == PYTHON_LOGO
    assert "fa-lang-logo" not in language_icon("TOML")


def approved_review():
    files = [FileReview(path="src/money.py", kind="unchanged", language="Python", in_proposal=False,
                        description="", design_class="CLS-Money", design_traces=["REQ-002", "REQ-009"],
                        classes=["Money"]),
             FileReview(path="src/app.py", kind="unchanged", language="Python", in_proposal=False,
                        description="", design_class="CLS-App", design_traces=["REQ-002"])]
    return CodeReview(status="no_proposal", approved_version=2, design_version=2, built_on_design=2, files=files)


def test_approved_code_card_header_and_badges():
    review = approved_review()
    head = code_header(review)
    assert "Approved code" in head and "Built on design v2, the currently approved design." in head
    assert "Approved v2" in head
    badges = overview_html(review)
    assert "2 approved files" in badges and PYTHON_LOGO + "2 Python" in badges and "Built on design v2" in badges


def test_traceability_rows_and_coverage_come_from_the_links():
    review = approved_review()
    assert trace_summary(review) == "2/2 modules linked · 2 requirements"
    html = traceability_html(review)
    assert '<span class="fa-mod-path">src/money.py</span> → <span class="fa-nw">CLS-Money</span>' in html
    assert "2 requirements" in html and "1 requirement" in html and "class Money" in html
    assert trace_summary(CodeReview(status="no_proposal")) == "no approved design"
