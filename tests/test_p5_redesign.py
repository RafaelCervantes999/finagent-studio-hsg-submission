"""P5 Testing redesign markup (pure HTML builders; no Streamlit, no network): the run line, the five result cards,
the requirement coverage list (first rows, Show more, Expand all, real test cases with their failure line), and the
Approved tests artifact card."""
import re

from finagent.orchestrator.test_run import RequirementResult, TestCaseResult, TestRun
from finagent.ui import testing_views as tv
from finagent.ui.testing_views import VISIBLE_REQUIREMENTS, coverage_html, run_line_html, run_stats_html, run_summary_html

FAILURE = """tmp_path = PosixPath('/tmp/x')

>       assert total == "12.51 CHF"
E       AssertionError: assert '12.50 CHF' == '12.51 CHF'
E         - 12.51 CHF
"""


def run(failed_requirement=None, count=8):
    requirements = [RequirementResult(id=f"REQ-{i:03d}", title=f"Requirement {i}", status="passed", passed=1)
                    for i in range(1, count + 1)]
    cases = [TestCaseResult(nodeid=f"tests/test_a.py::test_{i}", outcome="passed", requirements=[f"REQ-{i:03d}"],
                            duration=0.01) for i in range(1, count + 1)]
    if failed_requirement:
        index = int(failed_requirement[-3:]) - 1
        requirements[index] = RequirementResult(id=failed_requirement, title="Broken", status="failed", failed=1)
        cases[index] = TestCaseResult(nodeid=f"tests/test_a.py::test_{index + 1}", outcome="failed",
                                      requirements=[failed_requirement], message=FAILURE)
    return TestRun(id="run-003", started_at="2026-12-08T00:00:00+00:00", source="approved", tests_version=1,
                   code_version=2, files=["tests/test_a.py"], status="failed" if failed_requirement else "passed",
                   duration=0.6, cases=cases, requirements=requirements)


def stats(html):
    return re.findall(r'<div class="fa-stat-value">([^<]*)</div><div class="fa-stat-label">([^<]*)</div>', html)


def test_run_line_and_five_cards_come_from_the_run():
    current = run()
    line = run_line_html(current)
    assert "run-003: approved tests v1 against approved code v2: 8 passed, 0 failed · 0.6 s" in line
    assert "fa-dot-good" in line and ">current<" in line
    assert stats(run_stats_html(current)) == [("8", "Passed"), ("0", "Failed or errors"), ("8", "Test cases"),
                                              ("8 / 8", "Requirements tested"), ("0.6 s", "Duration")]
    old = run_summary_html(current, outdated="the code changed")
    assert "OUTDATED" in old and ">outdated<" in old and "fa-stat-quiet" in old and "fa-dot-warn" in old


def test_coverage_shows_the_first_rows_then_show_more_and_expand_all():
    html = coverage_html(run(count=VISIBLE_REQUIREMENTS + 3), scope="ws_a")
    rows = re.findall(r'<div class="fa-mod( fa-mod-extra)?">', html)
    assert len(rows) == VISIBLE_REQUIREMENTS + 3 and sum(1 for r in rows if r) == 3
    assert "Show 3 more requirements" in html and "Show fewer requirements" in html
    assert 'id="fa-cov-all-ws_a"' in html and "Expand all results" in html and "Collapse all results" in html
    assert "9 passed · 0 failed · 0 without a test" in html


def test_a_failed_requirement_stays_visible_and_shows_its_failing_test():
    html = coverage_html(run(failed_requirement="REQ-008", count=8), scope="s",
                         descriptions={"tests/test_a.py::test_8": "Stores the exact amount"})
    row = re.search(r'<div class="fa-mod( fa-mod-extra)?"><input[^>]*><label[^>]*>'
                    r'<span class="fa-mstatus fa-ms-failed">FAILED', html)
    assert row and row.group(1) is None                       # beyond the first six, but never hidden
    assert "fa-cov-pill-bad" in html and "0 passed, 1 failed" in html
    assert "Stores the exact amount" in html
    assert "AssertionError: assert &#x27;12.50 CHF&#x27; == &#x27;12.51 CHF&#x27;" in html   # pytest's E line
    assert "tmp_path" not in html


def test_outdated_coverage_pill_is_not_green():
    html = coverage_html(run(), outdated="the code changed", scope="s")
    assert "fa-cov-pill fa-cov-pill-old" in html and "· outdated" in html


def test_test_functions_reads_names_and_docstrings_in_file_order():
    source = ('def test_b():\n    """Second line one.\n\n    More."""\n\n'
              'class TestX:\n    def test_y(self):\n        pass\n    def helper(self):\n        pass\n\n'
              'def helper():\n    pass\n')
    assert tv.test_functions(source) == [("test_b", "Second line one."), ("TestX::test_y", "")]
    assert tv.test_functions("def broken(:\n") == []


def test_approved_tests_card_header_badges_and_list():
    head = tv.tests_artifact_head_html({"tests/test_a.py": 8, "tests/conftest.py": 0}, version=1, code_version=2)
    assert "Approved tests" in head and "Approved v1" in head and "approved code v2" in head
    assert "2 approved files" in head and "8 test cases" in head
    assert tv.tests_artifact_head_html({}, version=None, code_version=None) == ""
    listing = tv.test_list_html([("test_add", "Adds <one> expense"), ("test_other", "")])
    assert "<code>test_add</code>" in listing and "Adds &lt;one&gt; expense" in listing
    assert "No test functions" in tv.test_list_html([])
