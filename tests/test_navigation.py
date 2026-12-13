"""Navigation layout: brand and workflow in the sidebar; project title, workspace selector and
New workspace in one top row of the main area."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finagent.artifacts.workspace import Workspace
from finagent.ui.theme import SIDEBAR_NAV, TOP_BAR, meta_chips, row_height_at, sidebar_footer, stylesheet

APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("FINAGENT_WORKSPACES_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setenv("FINAGENT_LLM_MODE", "replay")
    return tmp_path / "workspaces"


def start_app():
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    return app


def markdown(block):
    return " ".join(element.value for element in block.markdown)


def test_workspace_selector_lives_in_the_top_bar_not_the_sidebar(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    assert len(app.sidebar.selectbox) == 0
    selector = app.main.selectbox(key="workspace")
    assert selector.value == "s1_expense_tracker" and "Workspace" in selector.label


def test_brand_sits_at_the_top_of_the_sidebar_only(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    assert 'class="fa-brand"' in app.sidebar.markdown[0].value  # first element of the sidebar
    assert 'class="fa-brand"' not in markdown(app.main)
    assert app.sidebar.caption[0].value == "PROJECT WORKFLOW"


def test_sidebar_is_dedicated_to_the_workflow(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    phases = app.sidebar.radio(key="phase")
    names = [option.split("**")[1] for option in phases.options]
    assert names == ["Requirements", "Design & Refinement", "Code", "Testing", "Deployment", "Maintenance"]
    assert phases.value == "P1" and app.radio(key="phase").options and len(phases.options) == 6
    assert len(app.sidebar.text_input) == 0  # New workspace fields live in the top bar


def test_project_title_appears_once_in_the_top_row(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    assert [title.value for title in app.title] == ["Personal Expense Tracker"]
    assert "baseline-0" in markdown(app.main) and "s1_expense_tracker" in markdown(app.main)


def test_top_bar_metadata_is_a_list_of_chips_without_the_project_name(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    chips = next(element.value for element in app.main.markdown if 'class="fa-meta"' in element.value)
    assert 'role="list"' in chips and chips.count('role="listitem"') == 3
    assert 'class="fa-chip fa-chip-brand"' in chips and "s1_expense_tracker" in chips
    assert "baseline-0" in chips and "replay" in chips
    assert "Personal Expense Tracker" not in chips  # the title already names the project


def test_workspace_label_is_hidden_visually_but_kept_for_screen_readers(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    selector = app.main.selectbox(key="workspace")
    assert "Workspace" in selector.label  # accessible name
    assert selector.proto.label_visibility.value == selector.proto.label_visibility.COLLAPSED


def test_top_bar_controls_share_one_wrapping_row(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    controls = next(block for block in walk(app.main) if block.proto.id.endswith("-top_bar_controls"))
    flex = controls.proto.flex_container
    assert flex.direction == flex.HORIZONTAL and flex.wrap            # wraps instead of squeezing
    assert controls.selectbox(key="workspace").value == "s1_expense_tracker"
    assert controls.text_input(key="new_project") is not None        # the New workspace popover sits here too
    assert app.main.selectbox(key="workspace").label.endswith("Workspace")  # accessible name kept


def keyed(app, key):
    return next(block for block in walk(app.main) if block.proto.id.endswith(f"-{key}"))


def test_top_bar_is_one_wrapping_row_title_first_then_controls(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    top = keyed(app, "top_bar")
    flex = top.proto.flex_container
    assert flex.direction == flex.HORIZONTAL and flex.wrap          # controls can move below the title
    order = [child.proto.id.rsplit("-", 1)[-1] for child in top.children.values()]
    assert order == ["top_bar_title", "top_bar_controls"]           # stacking order: title, then controls
    title = keyed(app, "top_bar_title")
    assert [t.value for t in title.title] == ["Personal Expense Tracker"]
    assert any('class="fa-meta"' in m.value for m in title.markdown)  # chips stay with the title


def top_bar_rule(css, item):
    """The declarations of the rule that sizes one top-bar block as a flex item of the row."""
    selector = (f".st-key-top_bar > {item}, "
                f'.st-key-top_bar > [data-testid="stLayoutWrapper"]:has(> {item}) {{')
    return css.split(selector, 1)[1].split("}", 1)[0]


def test_top_bar_sizes_the_rows_real_flex_items():
    css = stylesheet()
    title = top_bar_rule(css, ".st-key-top_bar_title")
    controls = top_bar_rule(css, ".st-key-top_bar_controls")
    assert f"flex: 1 1 {TOP_BAR['title_min']}" in title                 # the title takes the spare room
    assert f"min-width: min(100%, {TOP_BAR['title_min']})" in title
    assert f"flex: 0 1 {TOP_BAR['controls_basis']}" in controls
    assert f"min-width: min(100%, {TOP_BAR['controls_basis']})" in controls
    assert all(value.endswith("rem") for value in TOP_BAR.values())     # scales with text, no fixed px


def test_top_bar_never_puts_flex_sizes_on_the_keyed_blocks_themselves():
    # Regression: Streamlit wraps each nested container in a stLayoutWrapper, inside which the keyed
    # block sits in a column. A flex-basis there sets its HEIGHT (a 448px gap), and the wrapper,
    # the row's real flex item, kept Streamlit's 128px basis, so the title was squeezed.
    lines = stylesheet().splitlines()
    for item in (".st-key-top_bar_title", ".st-key-top_bar_controls"):
        sizing = [line for line in lines if f"{item} {{" in line or f"{item}) {{" in line]
        assert sizing, item
        assert all(line.startswith(".st-key-top_bar > ") for line in sizing), sizing  # only as row items


def test_workspace_selector_keeps_a_readable_minimum_width():
    css = stylesheet()
    rule = css.split(".st-key-top_bar_controls > .st-key-workspace {", 1)[1].split("}", 1)[0]
    assert f"min-width: min(100%, {TOP_BAR['selector_min']})" in rule   # wraps the button below it instead
    selector_px, button_px, gap_px = 14 * 16, 185, 8                     # 1rem = 16px; measured button width
    assert selector_px + button_px + gap_px <= int(TOP_BAR["controls_basis"][:-3]) * 16  # side by side fits


def walk(node):
    for child in getattr(node, "children", {}).values():
        if getattr(child, "proto", None) is not None and hasattr(child.proto, "flex_container"):
            yield child
        yield from walk(child)


def test_sidebar_footer_lists_todays_usage_without_the_llm_mode(root):
    Workspace.create(root / "s1_expense_tracker", "Personal Expense Tracker")
    app = start_app()
    footer = next(m.value for m in app.sidebar.markdown if 'class="fa-footer' in m.value)
    for label, value in [("API calls", "0"), ("Live tokens", "0"), ("Billed", "$0.0000"), ("Saved by replay", "$0.0000")]:
        assert f"{label}</dt><dd>{value}</dd>" in footer, label
    assert footer.count("data-zero") == 4                                   # an idle day: every figure drawn quietly
    assert "LLM mode" not in footer and ">Today<" in footer
    assert any("LLM" in m.value and "fa-chip" in m.value for m in app.main.markdown)  # still in the top bar


def test_sidebar_footer_keeps_the_llm_mode_when_there_is_no_workspace(root):
    app = start_app()
    footer = next(m.value for m in app.sidebar.markdown if 'class="fa-footer' in m.value)
    assert "LLM mode: <b>replay</b>" in footer and "fa-usage" not in footer   # no chips in the empty state


def test_sidebar_footer_formats_values_as_before():
    footer = sidebar_footer(usage=(1234, 56789, 0.00123, 0.5))
    assert "<dd>1,234</dd>" in footer and "<dd>56,789</dd>" in footer     # thousands separators
    assert "<dd>$0.0012</dd>" in footer and "<dd>$0.5000</dd>" in footer  # USD, four decimals, unchanged
    assert 'role="group" aria-labelledby="fa-usage-title"' in footer and 'id="fa-usage-title"' in footer
    assert "&lt;x&gt;" in sidebar_footer(llm_mode="<x>")                  # escaped
    assert "data-zero" not in footer                                       # non-zero figures keep full weight
    assert footer.count("<svg") == 5                                       # the heading and each row have an icon
    assert "This workspace · UTC" in footer                                # the scope of "Today"
    assert 'title="Model calls today in this workspace, live or replayed, including errors."' in footer
    assert "data-zero" in sidebar_footer(usage=(3, 0, 0.0, 0.0)).split("Live tokens", 1)[0].rsplit("<dt", 1)[1]


def test_sidebar_footer_keeps_large_figures_on_one_line():
    footer = sidebar_footer(usage=(123456, 98765432, 1234.5, 0.0))
    assert "<dd>98,765,432</dd>" in footer and "<dd>$1234.5000</dd>" in footer
    css = stylesheet()
    assert "white-space: nowrap" in css.split(".fa-usage dd {", 1)[1].split("}", 1)[0]
    assert "min-width: 0" in css.split(".fa-usage dt {", 1)[1].split("}", 1)[0]     # labels give way, not figures


def test_sidebar_footer_styles_fit_a_768px_laptop():
    css = stylesheet()
    usage = css.split(".fa-usage {", 1)[1].split("}", 1)[0]
    assert "grid-template-columns: minmax(0, 1fr) auto" in usage           # labels left, figures right
    assert "font-variant-numeric: tabular-nums" in css.split(".fa-usage dd {", 1)[1].split("}", 1)[0]
    content = css.split('[data-testid="stSidebarUserContent"] {', 1)[1].split("}", 1)[0]
    assert "padding-bottom: 8px" in content                                 # not Streamlit's 96px
    assert row_height_at(768) >= SIDEBAR_NAV["row_min_px"]                  # rows keep their two-line minimum


def test_meta_chips_escape_their_values():
    chips = meta_chips("s1<x>", 2, "live & ready")
    assert "s1&lt;x&gt;" in chips and "live &amp; ready" in chips and "baseline-2" in chips


def test_empty_installation_offers_new_workspace_in_the_top_bar(root):
    app = start_app()
    assert len(app.main.selectbox) == 0
    assert app.main.text_input(key="new_project") is not None
    assert any("New workspace" in box.value for box in app.info)


def test_creating_a_second_workspace_from_the_top_bar_switches_to_it(root):
    Workspace.create(root / "a_alpha", "Alpha Expenses")
    app = start_app()
    app.radio(key="phase").set_value("P2").run()
    app.text_input(key="new_project").input("Beta Invoices")
    app.text_input(key="new_slug").input("b_beta")
    app.button(key="create_workspace").click().run()
    assert not app.exception
    assert app.selectbox(key="workspace").value == "b_beta"
    assert any(title.value == "Beta Invoices" for title in app.title)
    assert app.radio(key="phase").value == "P1"


def test_isolation_still_holds_when_switching_from_the_top_bar(root):
    Workspace.create(root / "a_alpha", "Alpha Expenses")
    Workspace.create(root / "b_beta", "Beta Invoices")
    app = start_app()
    app.text_area(key="instruction_requirements").input("Alpha idea").run()
    app.main.selectbox(key="workspace").set_value("b_beta").run()
    assert not app.exception
    assert [title.value for title in app.title] == ["Beta Invoices"]
    assert not app.text_area(key="instruction_requirements").value
    assert app.radio(key="phase").value == "P1"


# ---------- New workspace popover: suggested folder name and inline errors ----------

def test_suggested_folder_name_is_filled_on_request(root):
    app = start_app()
    assert app.button(key="use_suggested_slug").disabled  # nothing to suggest yet
    app.text_input(key="new_project").input("Café Budget 2026").run()
    assert app.text_input(key="new_slug").value == ""  # never filled automatically
    assert app.text_input(key="new_slug").placeholder == "cafe_budget_2026"
    app.button(key="use_suggested_slug").click().run()
    assert not app.exception
    assert app.text_input(key="new_slug").value == "cafe_budget_2026"
    assert app.button(key="use_suggested_slug").disabled  # already applied
    assert any("workspaces/cafe_budget_2026" in caption.value for caption in app.caption)


def test_a_typed_folder_name_is_not_overwritten(root):
    app = start_app()
    app.text_input(key="new_slug").input("custom_name")
    app.text_input(key="new_project").input("Beta Invoices").run()
    app.text_input(key="new_project").input("Gamma Reports").run()
    assert app.text_input(key="new_slug").value == "custom_name"


def test_suggested_name_creates_the_workspace(root):
    Workspace.create(root / "a_alpha", "Alpha Expenses")
    app = start_app()
    app.text_input(key="new_project").input("Beta Invoices").run()
    app.button(key="use_suggested_slug").click().run()
    app.button(key="create_workspace").click().run()
    assert not app.exception
    assert (root / "beta_invoices" / "workspace.json").exists()
    assert app.selectbox(key="workspace").value == "beta_invoices"


def test_creation_error_is_shown_once_and_clears_after_success(root):
    app = start_app()
    app.text_input(key="new_project").input("Beta Invoices")
    app.text_input(key="new_slug").input("Bad Name!")
    app.button(key="create_workspace").click().run()
    errors = [element.value for element in app.error]
    assert len(errors) == 1 and "folder name" in errors[0]
    assert app.text_input(key="new_project").value == "Beta Invoices"  # input kept for correction
    app.text_input(key="new_slug").input("b_beta")
    app.button(key="create_workspace").click().run()
    assert not app.exception
    assert len(app.error) == 0
    assert any("Created workspace b_beta" in element.value for element in app.success)


def test_popover_has_a_create_a_workspace_heading(root):
    app = start_app()
    assert "Create a workspace" in [header.value for header in app.subheader]


def open_new_workspace_popover(app):
    app.session_state["new_workspace_popover"] = True  # what a click on "New workspace" records
    app.run()
    assert not app.exception


def test_popover_stays_open_for_suggestion_and_errors_and_closes_after_success(root):
    app = start_app()
    open_new_workspace_popover(app)
    app.text_input(key="new_project").input("Beta Invoices").run()
    app.button(key="use_suggested_slug").click().run()
    assert app.session_state["new_workspace_popover"] is True  # suggestion keeps it open
    app.text_input(key="new_slug").input("Bad Name!")
    app.button(key="create_workspace").click().run()
    assert len(app.error) == 1
    assert app.session_state["new_workspace_popover"] is True  # error keeps it open
    app.text_input(key="new_slug").input("b_beta")
    app.button(key="create_workspace").click().run()
    assert not app.exception
    assert app.selectbox(key="workspace").value == "b_beta"
    assert app.session_state["new_workspace_popover"] is False  # success closes it
    