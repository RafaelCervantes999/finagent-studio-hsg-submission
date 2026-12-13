"""FinAgent Studio design system (WP4 Step 2b, brand B2-A, sidebar B2-B1, typography B2-B2a).

One place for colour tokens, the type scale, spacing, status colours and
component styles. .streamlit/config.toml sets Streamlit's own theme with the
same tokens; inject_theme() adds a small, scoped stylesheet for what the theme
cannot express. Selectors only use stable hooks: element keys (st-key-<key>),
data-testid attributes, ARIA roles, plain HTML elements and our own fa-* classes.
Brand: British Racing Green (finagent/ui/brand.py), used selectively for
navigation accents, identifiers and branded elements; action and status colours
keep their own meaning.
"""
from __future__ import annotations

import html
from string import Template

from finagent.ui.brand import BRAND_GREEN, BRAND_GREEN_HOVER, BRAND_SURFACE, logo_svg

TOKENS: dict[str, str] = {
    "brand": BRAND_GREEN,
    "brand_hover": BRAND_GREEN_HOVER,
    "brand_surface": BRAND_SURFACE,
    "navy": "#18283D",          # headings (deep charcoal-navy)
    "blue": "#315B81",          # semantic: in review / modified
    "background": "#F8FAFC",
    "surface": "#FFFFFF",
    "border": "#E2E8F0",
    "nav_hover": "#F1F5F9",     # hover background of sidebar navigation rows
    "text": "#1E293B",
    "muted": "#64748B",
    "teal": "#0F766E",
    "run": "#F4B942",
    "run_hover": "#E5A82E",
    "approve": "#21845B",
    "approve_hover": "#1B6F4C",
    "reject": "#C73E4D",
    "reject_hover": "#A93341",
    "disabled_bg": "#EEF2F6",
    "disabled_text": "#94A3B8",
}

# Type scale (desktop, 100 % zoom). Widgets (inputs, buttons, tabs) use "control".
TYPE_SCALE: dict[str, str] = {
    "title": "30px",     # project title
    "section": "21px",   # section headings, review titles
    "card": "18px",      # card headings
    "body": "16px",      # body text, chat, questions
    "control": "16px",   # inputs, textareas, dropdowns, buttons, tabs
    "label": "15px",     # field labels, notices
    "small": "14px",     # secondary text, captions
    "meta": "13px",      # small metadata, chips
}
SPACING = (8, 16, 24, 32)
# Template names for the spacing scale, so stylesheet margins come from SPACING, not literals.
SPACE: dict[str, str] = {name: f"{value}px" for name, value in zip(("space_xs", "space_sm", "space_md", "space_lg"),
                                                                    SPACING)}

# Bordered containers in app.py carry these keys, so they share one card style.
CARD_KEYS: tuple[str, ...] = ("exec_card", "review_card", "questions_card", "chat_questions_card", "phase_info_card",
                              "p1_next_step", "test_run_card", "test_revision_card",
                              "p5_test_request_card", "chat_test_request_card", "requirement_correction_card",
                              "p1_requirement_change_card", "p2_requirement_change_card", "p4_requirement_change_card",
                              "p5_requirement_change_card", "deployment_card", "blank_card", "demo_card", "export_card",
                              "cloud_card", "cloud_request_card", "maintenance_card", "maintenance_banner",
                              "drift_card", "versions_card", "maint_create_card", "maint_requests_panel",
                              "test_coverage_card", "tests_artifact_card", "cloud_damaged_card",
                              "code_artifact_card")
CARD_PADDING = "20px 24px"
# Top bar (app.top_bar): minimum widths of the title block and the controls block. While both fit,
# they share one row; otherwise the controls wrap below the title. min(100%, ...) never overflows.
# controls_basis fits the selector's minimum (14rem) and the New workspace button side by side.
TOP_BAR: dict[str, str] = {"title_min": "28rem", "controls_basis": "28rem", "selector_min": "14rem"}
# Key of the container around the main area's "Next:" banner (an st.info), for its brand styling.
NEXT_ACTION_KEY = "next_action"
CARD_RADIUS = "12px"

# Sidebar workflow navigation: rows share the height left after the brand, separators,
# heading and footer (reserved), never smaller than the two-line row needs.
SIDEBAR_NAV: dict[str, int | str] = {
    "phases": 7,
    "reserved_px": 426,         # measured in Chrome: header, brand, gaps and the usage panel (fits 768px: the panel
                                # is compact up to 860px; December 2026 UI review, was 372 with the plain footer)
    "row_min_px": 56,
    "row_max_px": 76,
    "label_size": "16px",
    "gap_px": 4,
    "version_col": "36px",      # reserved slot: a version appearing never moves the badge
    "icon_col": "18px",         # the phase icon before each name (phase_icon_css)
    "icon_size": "18px",
}
# The phase radio has key="phase", so Streamlit renders it inside a container with this class.
PHASE_NAV_SCOPE = '[data-testid="stSidebar"] .st-key-phase'
PHASE_ROW = PHASE_NAV_SCOPE + ' [role="radiogroup"] label'

# Status colours: (background, text, border). Labels stay readable; colour is never the only signal.
# MISSING (dashed border) and FAILED (solid border, bold) differ by more than hue.
STATUS_STYLES: dict[str, tuple[str, str, str]] = {
    "APPROVED": ("#DCFCE7", "#166534", "transparent"),
    "MISSING": ("#FEE2E2", "#991B1B", "#FCA5A5"),
    "IN_REVIEW": ("#DBEAFE", "#1E40AF", "transparent"),
    "DRAFT": ("#FEF3C7", "#92400E", "transparent"),
    "STALE": ("#F3E8FF", "#6B21A8", "transparent"),
    "FAILED": ("#FECACA", "#7F1D1D", "#F87171"),
    "OPEN": ("#DBEAFE", "#1E40AF", "transparent"),      # P7 with open change requests
    "NEUTRAL": ("#F1F5F9", "#64748B", "#E2E8F0"),       # P7 with none, and unknown states
    "NOT_STARTED": ("#F1F5F9", "#475569", "#94A3B8"),   # sidebar only: MISSING shown as "Not started"
}
STATUS_BORDER_STYLE = {"MISSING": "dashed", "FAILED": "solid", "NOT_STARTED": "dashed"}
# A phase that has not started is shown as neutral, not as an error: in the sidebar (status_css)
# and in the P1-P6 phase-card headers (app.phase_card_status). Review screens keep STATUS_STYLES.
SIDEBAR_STATUS_STYLE = {"MISSING": "NOT_STARTED", "UPDATE_PENDING": "DRAFT"}  # a pending design update: amber
STATUS_WEIGHT = {"FAILED": 700}

# Meaning-coded buttons, by Streamlit key: Yellow = execute, green = approve, red = reject.
# Send answers is a branded primary action (deep brand green, distinct from the brighter Approve green).
ACTION_BUTTONS: dict[str, tuple[str, str, str]] = {
    "run_phase": (TOKENS["run"], TOKENS["run_hover"], TOKENS["navy"]),
    "send_answers": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "design_element_change": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    # P1 -> P2 navigation: branded like Send answers; the white label must win over the global `.stApp p` colour
    "continue_to_p2": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "approve": (TOKENS["approve"], TOKENS["approve_hover"], "#FFFFFF"),
    "run_tests": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "reject": (TOKENS["reject"], TOKENS["reject_hover"], "#FFFFFF"),
    "maint_create_analyse": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),   # P7: the primary action
    "maint_restore_baseline": (TOKENS["reject"], TOKENS["reject_hover"], "#FFFFFF"),  # P7 rollback: consequential
    # P7 Maintenance workflow (maintenance_flow.py): Approve green, Reject red, as in the phase pages
    "mw_approve": (TOKENS["approve"], TOKENS["approve_hover"], "#FFFFFF"),
    "mw_approve_proposal": (TOKENS["approve"], TOKENS["approve_hover"], "#FFFFFF"),
    "mw_accept_module": (TOKENS["approve"], TOKENS["approve_hover"], "#FFFFFF"),
    "mw_reject": (TOKENS["reject"], TOKENS["reject_hover"], "#FFFFFF"),
    "mw_reject_proposal": (TOKENS["reject"], TOKENS["reject_hover"], "#FFFFFF"),
    # Workflow primary actions: branded with a white label (the global `.stApp p` colour would otherwise win)
    "mw_go_deploy": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "mw_auto_retry": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "mw_auto_to_manual": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "mw_auto_clarify": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "mw_auto_run": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "mw_start": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "mw_keep": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "mw_primary": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "mw_analyse": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "mw_clarify": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
    "mw_close": (TOKENS["brand"], TOKENS["brand_hover"], "#FFFFFF"),
}

PILL_GEOMETRY = ("display: inline-block; font-size: 11px; letter-spacing: 0.03em; padding: 1px 8px; "
                 "border-radius: 999px; line-height: 1.6; white-space: nowrap;")

_BASE_CSS = Template("""
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

.stApp p, .stApp li, .stApp label, .stApp input, .stApp textarea, .stApp td, .stApp th,
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp button p, .stApp .fa-text {
  font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
}
[data-testid="stMainBlockContainer"] { max-width: 1180px; padding-top: 2rem; padding-bottom: 4rem; }

/* Type scale */
.stApp h1 { font-size: $title; font-weight: 650; color: $navy; letter-spacing: -0.015em; line-height: 1.2; overflow-wrap: anywhere; }
.stApp h2 { font-size: $section; font-weight: 600; color: $navy; line-height: 1.3; }
.stApp h3 { font-size: $card; font-weight: 600; color: $navy; line-height: 1.35; }
.stApp h4, .stApp h5, .stApp h6 { font-size: $body; font-weight: 600; color: $text; }
.stApp p, .stApp li { font-size: $body; line-height: 1.55; color: $text; }
/* Streamlit draws captions at opacity 0.6, which takes $muted from 4.8:1 to about 2.3:1 on white (WCAG AA needs
   4.5:1). The muted colour already makes captions secondary, so they stay fully opaque. */
[data-testid="stCaptionContainer"] { opacity: 1; }
[data-testid="stCaptionContainer"] p { font-size: $small; color: $muted; }

/* Sidebar frame */
[data-testid="stSidebar"] { border-right: 1px solid $border; }

/* Buttons: shared geometry */
.stApp button { border-radius: 8px; min-height: 42px; font-weight: 500; }
.stApp button:focus-visible { box-shadow: 0 0 0 3px rgba(0, 66, 37, 0.35); outline: none; }

/* Alerts and containers */
[data-testid="stAlert"] { border-radius: 10px; }
[data-testid="stAlertContainer"] { border-left: 3px solid rgba(0, 0, 0, 0.12); }
[data-testid="stAlertContentWarning"] { font-weight: 500; }
[data-testid="stAlert"] p { font-size: $label; }

/* Brand, header and cards (own classes) */
.fa-brand { display: flex; align-items: center; gap: 12px; margin: $space_xs 0; }
.fa-brand svg { flex: 0 0 auto; display: block; }
.fa-name { font-size: 17px; font-weight: 700; color: $brand; line-height: 1.2; letter-spacing: -0.01em; }
.fa-tag { font-size: $meta; color: $muted; line-height: 1.3; }
.fa-meta { display: flex; flex-wrap: wrap; align-items: center; gap: $space_xs; font-size: $meta; color: $muted; margin: 0 0 $space_xs; }
/* Top-bar metadata chips: reuse .fa-chip (review styles), slightly lighter; they wrap on narrow screens */
.fa-meta .fa-chip { padding: 2px 10px; font-weight: 500; max-width: 100%; overflow-wrap: anywhere; }
.fa-chip-key { color: $muted; margin-right: 4px; }
.fa-meta .fa-chip-brand { background: $brand_surface; color: $brand; border-color: transparent; font-weight: 600; }
.fa-footer { font-size: $meta; color: $muted; line-height: 1.35; border-top: 1px solid $border; padding-top: $space_xs; }
/* Sidebar usage panel: a quiet card; icon + label left, figures right-aligned in tabular digits so amounts line
   up; hairlines between rows. Zeros (data-zero) are drawn lighter, so an idle day looks calm, not broken. */
.fa-usage-card { border: 1px solid $border; border-radius: 12px; background: $background; padding: 10px 12px 6px; }
.fa-usage-head { display: flex; align-items: center; justify-content: space-between; gap: $space_xs; margin-bottom: 2px; }
.fa-usage-title { display: inline-flex; align-items: center; gap: 6px; font-size: 11.5px; font-weight: 700;
  letter-spacing: 0.08em; text-transform: uppercase; color: $navy; }
.fa-usage-title svg { width: 13px; height: 13px; color: $brand; flex: 0 0 auto; }
.fa-usage-scope { font-size: 11.5px; color: $muted; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.fa-usage { display: grid; grid-template-columns: minmax(0, 1fr) auto; column-gap: 0; row-gap: 0; margin: 0; }
.fa-usage dt:first-of-type, .fa-usage dt:first-of-type + dd { border-top: 0; }
.fa-usage dt { margin: 0; padding: 5px 0; border-top: 1px solid #EDF1F5; display: flex; align-items: center; gap: 8px; min-width: 0; font-size: 13px; font-weight: 500; color: #475569; cursor: help; }
.fa-usage-icon { flex: 0 0 auto; width: 20px; height: 20px; border-radius: 6px; display: inline-flex; align-items: center;
  justify-content: center; background: $surface; border: 1px solid $border; color: $brand; }
.fa-usage-icon svg { width: 11px; height: 11px; display: block; }
.fa-usage dd { margin: 0; padding: 5px 0 5px $space_xs; border-top: 1px solid #EDF1F5; display: flex; align-items: center;
  justify-content: flex-end; text-align: right; font-size: 13px; font-weight: 650; color: $navy; white-space: nowrap; font-variant-numeric: tabular-nums; }
.fa-usage dt[data-zero] .fa-usage-icon { color: $muted; }
.fa-usage dt[data-zero] + dd { color: #94A3B8; font-weight: 500; }
/* Short windows (e.g. a 1366 x 768 laptop): tighter rows, so the panel still fits under the seven phases */
@media (max-height: 860px) {
  .fa-usage-card { padding: 6px 10px 2px; }
  .fa-usage-head { margin-bottom: 0; }
  .fa-usage dt { padding: 1px 0; line-height: 1.25; }
  .fa-usage dd { padding: 1px 0 1px $space_xs; line-height: 1.25; }
  .fa-usage-icon { width: 16px; height: 16px; border-radius: 5px; }
  .fa-usage-icon svg { width: 10px; height: 10px; }
  [data-testid="stSidebarUserContent"] hr { margin: 10px 0 !important; }
}
.fa-card-title { font-size: $card; font-weight: 600; color: $navy; line-height: 1.3; overflow-wrap: anywhere; }
.fa-card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.fa-card-lead { display: flex; align-items: center; gap: 12px; min-width: 0; flex: 1 1 16rem; }
.fa-card-icon { flex: 0 0 auto; width: 34px; height: 34px; border-radius: 9px; display: inline-flex; align-items: center;
  justify-content: center; background: $brand_surface; color: $brand; }
.fa-card-icon svg { width: 18px; height: 18px; display: block; }
.fa-card-status { display: flex; align-items: center; gap: 8px; flex: 0 0 auto; }
.fa-card-version { font-size: $meta; font-weight: 600; color: $muted; font-variant-numeric: tabular-nums; }
.fa-card-sub { font-size: $small; color: $muted; margin: $space_xs 0 $space_sm; display: flex; align-items: center; gap: $space_xs; flex-wrap: wrap; }
.fa-card-head + .fa-card-sub { margin-left: 46px; }
.fa-card-head + .fa-card-sub-flush { margin-left: 0; }
/* Stacked header (P1 cards): larger icon centred on the title and subtitle; a hairline closes the header */
.fa-card-head-stacked { padding-bottom: 14px; margin-bottom: 14px; border-bottom: 1px solid #EDF1F5; align-items: center; }
.fa-card-head-stacked .fa-card-icon { width: 42px; height: 42px; border-radius: 11px; }
.fa-card-head-stacked .fa-card-icon svg { width: 20px; height: 20px; }
.fa-card-text { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.fa-card-text .fa-card-title { font-size: 19px; letter-spacing: -0.01em; }
.fa-card-text .fa-card-sub { margin: 0; font-size: 13.5px; }
.fa-card-head-stacked .fa-card-status { align-self: center; }
.fa-tone-blank .fa-card-icon { background: #F1F5F9; color: #334155; }
.fa-tone-demo .fa-card-icon { background: #F3E8FF; color: #6B21A8; }
.fa-tone-review .fa-card-icon { background: #DBEAFE; color: #1E40AF; }
.fa-tone-next .fa-card-icon { background: $brand; color: #FFFFFF; }
.fa-pill { $pill }
""")

_MAIN_CSS = Template("""
/* Native widgets follow the type scale (HTML elements, ARIA roles and data-testid hooks only) */
.stApp input, .stApp textarea { font-size: $control; line-height: 1.5; }
[data-testid="stSelectbox"] [data-baseweb="select"] > div { font-size: $control; }
[data-testid="stWidgetLabel"] p { font-size: $label; font-weight: 500; color: $text; }
.stApp button p { font-size: $control; }
[role="tab"] p { font-size: $control; font-weight: 500; }
[role="tablist"] { gap: $space_xs; margin-top: $space_xs; }
[data-testid="stExpander"] summary p { font-size: $label; font-weight: 500; }

/* Tabs: a segmented navigation strip (light track, the selected tab raised in white with brand text) instead of
   bare text links; Streamlit's underline and highlight bar are hidden because the raised tab carries the state */
[data-testid="stTabs"] [role="tablist"] { display: inline-flex; width: fit-content !important; max-width: 100%; gap: 4px; padding: 4px;
  margin: $space_sm 0 $space_sm; background: #EEF2F6; border: 1px solid $border; border-radius: 12px; overflow-x: auto; }
[data-testid="stTabs"] [role="tab"] { padding: 7px 16px; border-radius: 9px; height: auto; min-height: 38px;
  transition: background-color 120ms ease, box-shadow 120ms ease; }
[data-testid="stTabs"] [role="tab"] p { color: #475569; }
[data-testid="stTabs"] [role="tab"]:hover { background: rgba(255, 255, 255, 0.7); }
[data-testid="stTabs"] [role="tab"][aria-selected="true"] { background: $surface;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08), 0 0 0 1px rgba(15, 23, 42, 0.04); }
[data-testid="stTabs"] [role="tab"][aria-selected="true"] p { color: $brand; font-weight: 600; }
[data-testid="stTabs"] [role="tab"] [data-testid="stIconMaterial"] { font-size: 18px; color: inherit; }
[data-testid="stTabs"] [role="tab"][aria-selected="true"] [data-testid="stIconMaterial"] { color: $brand; }
[data-testid="stTabs"] .react-aria-SelectionIndicator, [data-testid="stTabs"] [data-baseweb="tab-highlight"],
[data-testid="stTabs"] [data-baseweb="tab-border"] { display: none; }
[data-testid="stTabs"] [role="tablist"]::after { display: none; }

/* Expanders: quiet sub-cards */
[data-testid="stExpander"] details { border-radius: 10px; border-color: $border; background: $surface; }
[data-testid="stExpander"] summary:hover { background: $nav_hover; border-radius: 10px; }

/* Secondary buttons: white, hairline border, brand on hover; disabled ones look disabled */
[data-testid="stBaseButton-secondary"] { background: $surface; border: 1px solid #CBD5E1; }
[data-testid="stBaseButton-secondary"]:hover:not(:disabled) { border-color: $brand; color: $brand; background: $brand_surface; }
[data-testid="stBaseButton-secondary"]:hover:not(:disabled) p { color: $brand; }
.stApp button:disabled { background: $disabled_bg; border-color: $border; cursor: not-allowed; }
.stApp button:disabled p, .stApp button:disabled span { color: $disabled_text; }

/* Spacing: consistent dividers in the main area (SPACING scale) */
[data-testid="stMainBlockContainer"] hr { margin: $space_xs 0 $space_md; }

/* Top bar: the title block grows and keeps at least $title_min; the controls keep $controls_basis.
   When the row cannot hold both, the controls wrap below the title instead of squeezing it.
   The rules target the row's real flex items: Streamlit wraps each nested container in a
   stLayoutWrapper, so the wrapper is the item; the plain child selector covers markup without one.
   Never put flex sizes on the keyed blocks themselves: inside the wrapper they sit in a column,
   where flex-basis sets height. !important only on these layout properties. */
$top_bar > $title_item, $top_bar > [data-testid="stLayoutWrapper"]:has(> $title_item) {
  flex: 1 1 $title_min !important; min-width: min(100%, $title_min) !important; }
$top_bar > $controls_item, $top_bar > [data-testid="stLayoutWrapper"]:has(> $controls_item) {
  flex: 0 1 $controls_basis !important; min-width: min(100%, $controls_basis) !important; }
/* The selector keeps a readable width; when it cannot sit beside the button, the button wraps below it */
$controls_item > .st-key-workspace { min-width: min(100%, $selector_min) !important; }

/* One card style for every bordered container in the main area */
$cards { padding: $card_padding !important; border-radius: $card_radius !important; background: $surface; }

/* Next-step banner: the st.info inside the keyed container, in subtle brand colours instead of info blue.
   Text stays navy on the light brand surface (about 13:1); the icon and left accent carry the brand green. */
$next [data-testid="stAlertContainer"] {
  background: $brand_surface !important; color: $navy !important;
  border-left: 3px solid $brand !important; border-radius: 0 10px 10px 0 !important;
}
$next [data-testid="stAlertContainer"] p { color: $navy !important; font-weight: 500; overflow-wrap: anywhere; }
$next [data-testid="stAlertDynamicIcon"], $next [data-testid="stAlertContainer"] svg { color: $brand !important; }
""")

_SIDEBAR_NAV_CSS = Template("""
/* Sidebar: less dead space at the top, consistent separators */
[data-testid="stSidebarUserContent"] { padding-top: 0.25rem; padding-bottom: $space_xs; }
[data-testid="stSidebar"] hr { margin: $space_sm 0; }

/* Workflow navigation, scoped to the keyed phase radio (st-key-phase).
   Descendant matching works whether or not Streamlit wraps each option.
   !important only on layout-critical properties, so Streamlit's component styles cannot override them. */
$scope,
$scope [data-testid="stRadio"],
$scope [role="radiogroup"],
$scope [role="radiogroup"] > * { width: 100% !important; max-width: 100% !important; }
$scope [role="radiogroup"] { display: flex !important; flex-direction: column !important; gap: ${gap}px !important; }
$row {
  display: flex !important; align-items: center !important; width: 100% !important; box-sizing: border-box !important;
  min-height: clamp(${row_min}px, calc((100vh - ${reserved}px) / $phases), ${row_max}px) !important;
  padding: 6px 12px !important; margin: 0 !important; border-radius: 10px; cursor: pointer;
  transition: background-color 120ms ease, box-shadow 120ms ease;
}
$row:hover { background: $nav_hover; }
$row [data-testid="stMarkdownContainer"] { flex: 1 !important; min-width: 0; }

/* Uniform two-line label: line 1 the fixed name; line 2 the status (right-aligned) and a reserved version slot.
   The label is built from three elements (strong, span, em) in finagent/ui/navigation.py. */
$row p {
  display: grid !important; width: 100%;
  grid-template-columns: $icon_col auto $version_col minmax(0, 1fr);
  grid-template-areas: "icon name name name" ". status version .";
  column-gap: 8px; row-gap: 4px; align-items: center;
  margin: 0 !important; font-size: $label_size !important; font-weight: 500; line-height: 1.3 !important; color: $text;
}
$row p strong { grid-area: name; font-weight: inherit; overflow-wrap: anywhere; }
$row p span { grid-area: status; justify-self: start; }
/* Phase icon (phase_icon_css sets each row's shape): a mask filled with the label colour, navy when inactive */
$row p::before { content: ""; grid-area: icon; align-self: center; width: $icon_size; height: $icon_size;
  background-color: $navy; -webkit-mask: var(--fa-phase-icon) center / contain no-repeat;
  mask: var(--fa-phase-icon) center / contain no-repeat; }
$row p em { grid-area: version; justify-self: start; font-style: normal; font-size: 12px; font-weight: 600; color: $muted; }

/* Active phase: brand surface, green indicator bar, brand-coloured label */
$row:has(input:checked) { background: $brand_surface; box-shadow: inset 3px 0 0 $brand; }
$row:has(input:checked) p { color: $brand; font-weight: 600; }
$row:has(input:checked) p::before { background-color: $brand; }

/* Keyboard focus stays visible */
$row:has(input:focus-visible) { outline: 2px solid $brand; outline-offset: 1px; }
""")

_REVIEW_CSS = Template("""
/* Review header, versions and summary */
.fa-review-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin: 8px 0 12px; }
.fa-review-title { font-size: $section; font-weight: 600; color: $navy; }
.fa-review-versions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.fa-version { font-size: $meta; font-weight: 600; padding: 3px 10px; border-radius: 6px; white-space: nowrap; }
.fa-version-approved { background: #DCFCE7; color: #166534; }
.fa-version-proposed { background: #DBEAFE; color: #1E40AF; }
.fa-arrow { color: $muted; font-size: $small; }
.fa-muted { color: $muted; font-size: $small; }
.fa-summary { display: flex; flex-wrap: wrap; gap: 8px; margin: 4px 0 8px; }
.fa-chip { font-size: $meta; font-weight: 600; padding: 4px 12px; border-radius: 999px; border: 1px solid $border;
  background: $surface; color: $text; }
.fa-chip-added { background: #DCFCE7; color: #166534; border-color: #BBF7D0; }
.fa-chip-modified { background: #DBEAFE; color: #1E40AF; border-color: #BFDBFE; }
.fa-chip-removed { background: #FEE2E2; color: #991B1B; border-color: #FECACA; }
.fa-chip-unchanged { background: #F1F5F9; color: #475569; }  /* $muted on this grey is 4.3:1; this is 6.9:1 */
.fa-summary-note { font-size: $small; color: $muted; margin: 2px 0; }
.fa-section-title { font-size: 17px; font-weight: 600; color: $navy; margin: 24px 0 10px; display: flex; align-items: center; gap: 8px; }
.fa-section-title::before { content: ""; width: 3px; height: 16px; border-radius: 2px; background: $brand; flex: 0 0 auto; }

/* Row lists: status lists as aligned rows (chip or id first), not bullets */
ul.fa-rows { list-style: none; margin: 4px 0 10px; padding: 0; border: 1px solid $border; border-radius: 10px;
  overflow: hidden; background: $surface; }
ul.fa-rows > li { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 0; padding: 8px 14px;
  border-top: 1px solid #F1F5F9; font-size: 15px; line-height: 1.5; color: $text; }
ul.fa-rows > li:first-child { border-top: none; }
ul.fa-rows > li:hover { background: #FAFBFC; }
ul.fa-rows .fa-chip { font-size: 11.5px; letter-spacing: 0.03em; padding: 2px 8px; flex: 0 0 auto; }
ul.fa-rows .fa-req-id { flex: 0 0 auto; }
ul.fa-rows .fa-muted { flex: 0 1 auto; min-width: 0; }
ul.fa-rows > li.fa-muted { color: $muted; font-size: $small; }
/* Grid rows (P4 modules): status, path and description in fixed columns, so descriptions line up */
ul.fa-rows-grid > li { display: grid; grid-template-columns: 128px minmax(12rem, 16rem) minmax(0, 1fr); align-items: start; }
ul.fa-rows-grid > li > .fa-chip, ul.fa-rows-grid > li > .fa-req-id { justify-self: start; margin-top: 1px; }
@media (max-width: 900px) { ul.fa-rows-grid > li { grid-template-columns: 1fr; } }

/* Callouts inside cards: warnings and blockers stand apart from the plain notes around them */
.fa-callout { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding: 9px 14px; border-radius: 10px;
  font-size: $small; line-height: 1.5; margin: 6px 0 10px; border: 1px solid; }
.fa-callout-warn { background: #FFFBEB; border-color: #FDE68A; color: #92400E; }
.fa-callout-bad { background: #FEF2F2; border-color: #FECACA; color: #991B1B; }
.fa-callout-info { background: #EFF6FF; border-color: #BFDBFE; color: #1E40AF; }

/* Summary tiles: a few key figures, readable at a glance */
.fa-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(112px, 1fr)); gap: 12px; margin: 8px 0 14px; }
.fa-tile { background: $surface; border: 1px solid $border; border-radius: 10px; padding: 12px 14px; min-width: 0; }
.fa-tile-value { font-size: 24px; font-weight: 650; color: $navy; line-height: 1.2; font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere; }
.fa-tile-label { font-size: 12px; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase; color: $muted; margin-top: 2px; }
.fa-tile-good { border-top: 3px solid #22C55E; } .fa-tile-good .fa-tile-value { color: #166534; }
.fa-tile-bad { border-top: 3px solid #EF4444; } .fa-tile-bad .fa-tile-value { color: #991B1B; }
.fa-tile-info { border-top: 3px solid #60A5FA; }
.fa-tile-quiet .fa-tile-value { color: $muted; }

/* Lifecycle stepper (P7 request): done, current, ahead or stopped */
.fa-steps { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 6px 0 12px; padding: 0; list-style: none; }
.stApp .fa-step { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; font-weight: 600; color: #475569;
  padding: 4px 11px 4px 8px; border-radius: 999px; background: #F1F5F9; white-space: nowrap; }
.fa-step::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: #CBD5E1; }
.fa-step-done { background: #DCFCE7; color: #166534; } .fa-step-done::before { background: #22C55E; }
.fa-step-current { background: $brand; color: #FFFFFF; } .fa-step-current::before { background: #FFFFFF; }
.fa-step-stopped { background: #FEE2E2; color: #991B1B; } .fa-step-stopped::before { background: #EF4444; }
.fa-step-sep { color: #CBD5E1; font-size: 12px; }
.stApp ol.fa-steps, .stApp ul.fa-rows { padding-left: 0 !important; margin-left: 0 !important; }

/* Launch modes (P6): one tile per mode, each with its own colour; the mode cards carry the same colour */
.st-key-deployment_card { border-top: 3px solid $brand !important; }
.st-key-blank_card { border-top: 3px solid #64748B !important; }
.st-key-demo_card { border-top: 3px solid #7C3AED !important; }
.fa-modes { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin: 4px 0 14px; }
.fa-mode { border: 1px solid $border; border-radius: 10px; padding: 12px 14px; background: $surface;
  border-top: 3px solid $brand; }
.fa-mode-blank { border-top-color: #64748B; } .fa-mode-demo { border-top-color: #7C3AED; }
.fa-mode-name { font-size: 15px; font-weight: 650; color: $navy; display: flex; align-items: center; gap: 8px; }
.fa-mode-text { font-size: $small; color: $muted; line-height: 1.45; margin-top: 4px; }
.fa-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; background: #CBD5E1; flex: 0 0 auto; }
.fa-dot-on { background: #22C55E; box-shadow: 0 0 0 3px #DCFCE7; } .fa-dot-warn { background: #F59E0B; }

/* Running strip (P6): where a launched copy runs, as labelled facts */
.fa-run { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; padding: 10px 14px; margin: 4px 0 12px;
  border-radius: 10px; background: #F8FAFC; border: 1px solid $border; font-size: $small; color: $text; }
.fa-run b { font-weight: 650; color: $navy; }
.fa-run a { font-weight: 600; }
.fa-run-fact { color: $muted; } .fa-run-fact b { color: $text; font-weight: 600; }

/* Traceability grid (P2/P3): requirement -> use cases, classes, members and diagrams */
.fa-trace { border: 1px solid $border; border-radius: 10px; overflow: hidden; background: $surface; margin: 4px 0 10px; }
.fa-trace-row { display: grid; grid-template-columns: 92px minmax(0, 1fr); gap: 10px; padding: 8px 14px;
  border-top: 1px solid #F1F5F9; align-items: start; }
.fa-trace-row:first-child { border-top: none; }
.fa-trace-row > .fa-req-id { justify-self: start; }
.fa-trace-els { display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: center; font-size: $small; }
.fa-el { font-size: 12px; font-weight: 600; padding: 1px 7px; border-radius: 5px; background: #F1F5F9; color: #334155;
  white-space: nowrap; }
.fa-el-uc { background: #ECFDF5; color: #065F46; } .fa-el-cls { background: #EFF6FF; color: #1E40AF; }
.fa-el-seq { background: #F5F3FF; color: #5B21B6; }
/* Design differences per group (P2/P3): labels in one column, their chips aligned beside them */
.fa-groups { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 14px; align-items: center;
  margin: 6px 0 10px; }
.fa-group-label { font-size: $meta; font-weight: 600; color: $text; }
.fa-group-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.fa-group-chips .fa-chip { font-size: 12px; padding: 2px 10px; }
details.fa-fold { margin: 2px 0 10px; }
details.fa-fold > summary { cursor: pointer; font-size: $small; font-weight: 600; color: $brand; padding: 4px 0; }
details.fa-fold[open] > summary { margin-bottom: 6px; }
.fa-count { font-size: $meta; font-weight: 500; color: $muted; background: #F1F5F9; border-radius: 999px; padding: 1px 8px; }

/* Requirement cards */
.fa-req { background: $surface; border: 1px solid $border; border-left: 4px solid #CBD5E1; border-radius: 10px;
  padding: 14px 18px; margin: 0 0 12px; }
.fa-req-added { border-left-color: $approve; }
.fa-req-modified { border-left-color: $blue; }
.fa-req-removed { border-left-color: $reject; background: #FFFBFB; }
details.fa-req > summary { cursor: pointer; list-style: none; }
details.fa-req > summary::-webkit-details-marker { display: none; }
details.fa-req[open] > summary { margin-bottom: 8px; }
.fa-req-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.fa-req-id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: $meta; font-weight: 600;
  color: $brand; background: $brand_surface; padding: 2px 7px; border-radius: 4px; }
.fa-req-title { font-size: 17px; font-weight: 600; color: $navy; }
.fa-req-pills { display: flex; gap: 6px; margin-left: auto; }
.fa-priority, .fa-change { font-size: 11.5px; font-weight: 600; letter-spacing: 0.04em; padding: 2px 8px; border-radius: 999px; }
.fa-priority-must { background: #EEF2FF; color: #3730A3; }
.fa-priority-should { background: #F1F5F9; color: #334155; }
.fa-priority-could { background: #F8FAFC; color: $muted; border: 1px solid $border; }
.fa-change-added { background: #DCFCE7; color: #166534; }
.fa-change-modified { background: #DBEAFE; color: #1E40AF; }
.fa-change-removed { background: #FEE2E2; color: #991B1B; }
.fa-change-unchanged { background: #F1F5F9; color: $muted; }
.fa-req-statement { font-size: $body; line-height: 1.55; color: $text; margin: 10px 0 4px; }
.fa-label { font-size: 12px; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase; color: $muted; margin: 12px 0 4px; }
.fa-list { margin: 0 0 0 20px; padding: 0; }
.fa-list li { font-size: 15px; line-height: 1.55; margin: 3px 0; color: $text; }
.fa-req-count { margin: 4px 0 6px; }
/* P1 requirement cards only (.fa-requirement): long titles, IDs and pills wrap instead of overflowing on
   small screens; the pills drop below the title when the row is too narrow. P2 design cards are unchanged. */
.fa-requirement .fa-req-title { flex: 1 1 12rem; min-width: 0; overflow-wrap: anywhere; }
.fa-requirement .fa-req-id { max-width: 100%; overflow-wrap: anywhere; }
.fa-requirement .fa-req-pills { flex-wrap: wrap; }
.fa-priority-summary { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }

/* Before / after */
.fa-diff { margin: 12px 0 0; }
.fa-diff-label { font-size: $meta; font-weight: 600; color: $text; margin-bottom: 4px; }
.fa-diff-cols { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.fa-before, .fa-after { font-size: 15px; line-height: 1.55; padding: 10px 12px; border-radius: 6px; color: $text; }
.fa-before { background: #FEF2F2; border-left: 3px solid #FCA5A5; }
.fa-after { background: #F0FDF4; border-left: 3px solid #86EFAC; }
.fa-col-label { font-size: 12px; font-weight: 600; color: $muted; margin-bottom: 2px; text-transform: uppercase; letter-spacing: 0.04em; }
.fa-diff-list { list-style: none; margin: 0; padding: 0; }
.fa-diff-list li { font-size: 15px; padding: 5px 10px; border-radius: 4px; margin: 2px 0; }
.fa-diff-list li.fa-added { background: #F0FDF4; color: #166534; }
.fa-diff-list li.fa-removed { background: #FEF2F2; color: #991B1B; text-decoration: line-through;
  text-decoration-color: rgba(153, 27, 27, 0.4); }
details.fa-req-inner { margin-top: 12px; }
details.fa-req-inner summary { font-size: $small; color: $brand; cursor: pointer; }
@media (max-width: 900px) { .fa-diff-cols { grid-template-columns: 1fr; } }
""")

_P1_CSS = Template("""
/* P1 Requirements page (keys and classes used only there) */
/* Project idea and review feedback: white fields with a hairline border and a brand focus ring, instead of a grey slab */
.st-key-instruction_requirements [data-testid="stTextAreaRootElement"],
.st-key-comment_requirements [data-testid="stTextAreaRootElement"] { background: $surface; border: 1px solid #CBD5E1;
  border-radius: 10px; box-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.04); transition: border-color 120ms ease, box-shadow 120ms ease; }
.st-key-instruction_requirements [data-testid="stTextAreaRootElement"]:focus-within,
.st-key-comment_requirements [data-testid="stTextAreaRootElement"]:focus-within { border-color: $brand;
  box-shadow: 0 0 0 3px rgba(0, 66, 37, 0.12); }
.st-key-instruction_requirements textarea, .st-key-comment_requirements textarea { background: transparent; padding: 12px 14px; }
.st-key-instruction_requirements textarea::placeholder, .st-key-comment_requirements textarea::placeholder { color: #94A3B8; }
/* Which instruction the next run uses: a quiet strip with an icon */
.fa-reuse { display: flex; align-items: flex-start; gap: $space_xs; background: $background; border: 1px solid $border;
  border-radius: 8px; padding: 8px 12px; margin: 2px 0 $space_xs; font-size: 13.5px; line-height: 1.45; }
.fa-reuse svg { flex: 0 0 auto; width: 15px; height: 15px; margin-top: 2px; color: $muted; }
.fa-reuse q { color: $text; }
/* Run row: separated from the form by a hairline, so the action closes the card */
.st-key-p1_run_row { border-top: 1px solid #EDF1F5; padding-top: 14px; margin-top: 2px; }

/* Approved requirements: heading with a hint, then one list whose header strip carries the version and counts */
.fa-req-intro { display: flex; align-items: baseline; justify-content: space-between; gap: 4px 16px; flex-wrap: wrap; margin: 4px 0 12px; }
.fa-req-intro .fa-review-title { margin: 0; }
.fa-req-hint { font-size: $small; color: $muted; }
.fa-req-strip { display: flex; align-items: center; flex-wrap: wrap; gap: 10px 14px; padding: 10px 16px;
  background: $background; border: 1px solid $border; border-radius: 12px 12px 0 0; }
.fa-req-strip .fa-version { display: inline-flex; align-items: center; gap: 5px; padding: 4px 10px; border-radius: 999px; }
.fa-req-strip .fa-version svg { width: 13px; height: 13px; }
.fa-strip-sep { width: 1px; align-self: stretch; min-height: 18px; background: $border; }
.fa-req-strip .fa-priority-summary { gap: 8px; }
.fa-req-strip .fa-req-total { font-size: $small; font-weight: 600; color: $navy; margin-right: 6px; }
.fa-req-strip .fa-priority { display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px; font-size: 12px; letter-spacing: 0.02em; }
.fa-req-strip .fa-priority::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: currentColor; opacity: 0.75; }
.fa-req-strip .fa-priority.fa-zero { opacity: 0.6; }
.fa-req-list { border: 1px solid $border; border-top: 0; border-radius: 0 0 12px 12px; background: $surface; overflow: hidden; margin: 0 0 $space_xs; }
.fa-req-list { position: relative; }
.fa-req-list > .fa-req, .fa-req-rest > .fa-req { border: 0; border-top: 1px solid #EDF1F5; border-radius: 0; margin: 0;
  padding: 12px 16px; transition: background-color 120ms ease; }
.fa-req-list > .fa-req:first-child { border-top: 0; }
.fa-req-list details.fa-req:hover { background: $background; }
.fa-req-list details.fa-req[open] { background: #FBFCFD; }
/* "Show N more requirements": a visually hidden checkbox (still focusable) and its full-width label as the list's
   footer row; checked, the rest of the list shows and the label reads "Show fewer requirements" */
.fa-req-more-toggle { position: absolute; width: 1px; height: 1px; margin: 0; opacity: 0; pointer-events: none; }
.fa-req-rest { display: none; }
.fa-req-more-toggle:checked ~ .fa-req-rest { display: block; }
.fa-req-more { display: flex; align-items: center; justify-content: center; gap: 8px; width: 100%; box-sizing: border-box;
  margin: 0; padding: 11px 16px; border-top: 1px solid $border; background: #FBFCFD; cursor: pointer; user-select: none;
  font-size: $small; font-weight: 600; color: $brand; transition: background-color 120ms ease; }
.fa-req-more:hover { background: $brand_surface; }
.fa-req-more > span { display: inline-flex; align-items: center; gap: 8px; }
.fa-req-more > span::after { content: ""; width: 6px; height: 6px; border-right: 2px solid currentColor;
  border-bottom: 2px solid currentColor; transform: translateY(-2px) rotate(45deg); }
.fa-req-more .fa-more-hide::after { transform: translateY(2px) rotate(-135deg); }
.fa-more-hide { display: none !important; }
.fa-req-more-toggle:checked ~ .fa-req-more .fa-more-show { display: none !important; }
.fa-req-more-toggle:checked ~ .fa-req-more .fa-more-hide { display: inline-flex !important; }
.fa-req-more-toggle:focus-visible ~ .fa-req-more { outline: 2px solid $brand; outline-offset: -3px; }
.fa-req-list .fa-req-head { gap: 12px; }
.fa-req-list .fa-req-id { flex: 0 0 auto; min-width: 78px; box-sizing: border-box; text-align: center; }
.fa-req-list .fa-req-title { font-size: $body; }
.fa-req-list .fa-priority { min-width: 60px; box-sizing: border-box; text-align: center; }
.fa-req-list details.fa-req > summary .fa-req-head::after { content: ""; flex: 0 0 auto; width: 7px; height: 7px; margin: 0 4px 0 2px;
  border-right: 2px solid #94A3B8; border-bottom: 2px solid #94A3B8; transform: rotate(-45deg); transition: transform 150ms ease; }
.fa-req-list details.fa-req[open] > summary .fa-req-head::after { transform: rotate(45deg); }
.fa-req-list details.fa-req > summary:focus-visible { outline: 2px solid $brand; outline-offset: 4px; border-radius: 6px; }
.fa-req-list details.fa-req > :not(summary) { margin-left: 90px; }
.fa-req-list .fa-req-statement { margin-top: 2px; }
.fa-req-list details.fa-req > ol, .fa-req-list details.fa-req > ul { margin-left: 110px; }
@media (max-width: 640px) { .fa-req-list details.fa-req > :not(summary) { margin-left: 0; }
  .fa-req-list details.fa-req > ol, .fa-req-list details.fa-req > ul { margin-left: 20px; } }

/* Empty state of the Artifact tab */
.fa-empty { display: flex; align-items: center; gap: 14px; padding: 18px 20px; margin: 4px 0; border: 1px dashed #CBD5E1;
  border-radius: 12px; background: $surface; }
.fa-empty-icon { flex: 0 0 auto; width: 40px; height: 40px; border-radius: 10px; display: inline-flex; align-items: center;
  justify-content: center; background: $brand_surface; color: $brand; }
.fa-empty-icon svg { width: 20px; height: 20px; }
.fa-empty-title { font-size: $body; font-weight: 600; color: $navy; }
.fa-empty-text { font-size: $small; color: $muted; margin-top: 2px; }

/* Open questions: a card with numbered rows, then the "edit yourself" panel as its follow-up */
.fa-qcard { margin: $space_md 0 10px; border: 1px solid $border; border-radius: 12px; background: $surface; padding: 14px 16px 4px; }
.fa-qcard-head { display: flex; align-items: center; gap: 10px; }
.fa-qcard-icon { flex: 0 0 auto; width: 30px; height: 30px; border-radius: 8px; display: inline-flex; align-items: center;
  justify-content: center; background: #FEF3C7; color: #92400E; }
.fa-qcard-icon svg { width: 16px; height: 16px; }
.fa-qcard-title { font-size: 17px; font-weight: 600; color: $navy; }
.fa-qcard-hint { font-size: $small; color: $muted; margin: 4px 0 6px 40px; }
.stApp ol.fa-qlist { list-style: none; margin: 0 !important; padding: 0 !important; }
.stApp ol.fa-qlist li { display: flex; align-items: flex-start; gap: 12px; margin: 0; padding: 10px 0 10px 3px;
  border-top: 1px solid #EDF1F5; font-size: 15px; line-height: 1.55; color: $text; }
.fa-qnum { flex: 0 0 auto; width: 24px; height: 24px; border-radius: 50%; display: inline-flex; align-items: center;
  justify-content: center; background: #F1F5F9; color: #475569; font-size: 12px; font-weight: 700; font-variant-numeric: tabular-nums; }
.st-key-p1_edit_panel [data-testid="stExpander"] details { border: 1px dashed #CBD5E1; background: #FBFCFD; }
.st-key-p1_edit_panel [data-testid="stExpander"] details[open] { border-style: solid; background: $surface; }
.st-key-p1_edit_panel [data-testid="stExpander"] summary p,
.st-key-p1_edit_panel [data-testid="stExpander"] summary [data-testid="stIconMaterial"] { color: $brand; font-weight: 600; }
""")

_DESIGN_CSS = Template("""
/* P2/P3 design view (finagent/ui/design_views.py): one visual system for both phases */
.st-key-instruction_design [data-testid="stTextAreaRootElement"],
.st-key-comment_design [data-testid="stTextInputRootElement"],
.st-key-design_element_review [data-testid="stTextAreaRootElement"] { background: $surface; border: 1px solid #CBD5E1;
  border-radius: 10px; box-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.04); }
.st-key-instruction_design [data-testid="stTextAreaRootElement"]:focus-within,
.st-key-comment_design [data-testid="stTextInputRootElement"]:focus-within,
.st-key-design_element_review [data-testid="stTextAreaRootElement"]:focus-within { border-color: $brand;
  box-shadow: 0 0 0 3px rgba(0, 66, 37, 0.12); }
.st-key-instruction_design textarea, .st-key-comment_design input,
.st-key-design_element_review textarea { background: transparent; }
.st-key-design_view .fa-chip-modified, .st-key-design_view .fa-change-modified { background: #FEF3C7; color: #92400E;
  border-color: #FDE68A; }
.st-key-design_view .fa-req-modified { border-left-color: #D97706; }
.st-key-design_view .fa-review-title { display: inline-flex; align-items: center; gap: 10px; }
.fa-title-icon { display: inline-flex; width: 30px; height: 30px; border-radius: 8px; align-items: center;
  justify-content: center; background: $brand_surface; color: $brand; flex: 0 0 auto; }
.fa-title-icon svg { width: 17px; height: 17px; }
.fa-title-icon-review { background: #DBEAFE; color: #1E40AF; }
.fa-design-sub { font-size: $small; color: $muted; margin: -6px 0 14px; }
.fa-block-title { display: flex; align-items: center; gap: 10px; margin: 22px 0 10px; font-size: 17px; font-weight: 600;
  color: $navy; }
.fa-block-title svg { width: 18px; height: 18px; color: $brand; flex: 0 0 auto; }
.fa-block-title .fa-block-hint { font-size: $small; font-weight: 400; color: $muted; margin-left: 4px; }

/* Architecture at a glance: seven metric cards, then the layers and dependencies */
.fa-metrics-wrap { container-type: inline-size; }
.fa-metrics { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 10px; margin: 0 0 10px; }
@container (max-width: 860px) { .fa-metrics { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
@container (max-width: 520px) { .fa-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.fa-metric { background: $surface; border: 1px solid $border; border-radius: 12px; padding: 12px 12px 11px; min-width: 0;
  display: flex; flex-direction: column; gap: 4px; }
.fa-metric-top { display: flex; align-items: center; gap: 8px; }
.fa-metric-icon { flex: 0 0 auto; width: 28px; height: 28px; border-radius: 8px; display: inline-flex; align-items: center;
  justify-content: center; background: $brand_surface; color: $brand; }
.fa-metric-icon svg { width: 15px; height: 15px; }
.fa-metric-value { font-size: 22px; font-weight: 650; color: $navy; line-height: 1.1; font-variant-numeric: tabular-nums; }
.fa-metric-label { font-size: 13px; font-weight: 500; color: #475569; line-height: 1.3; overflow-wrap: anywhere; }
.fa-metric-delta { font-size: 12px; font-weight: 600; color: $muted; font-variant-numeric: tabular-nums; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; }
.fa-delta-up { color: #166534; } .fa-delta-down { color: #991B1B; }
.fa-metric-changed { border-color: #CBD5E1; box-shadow: inset 0 3px 0 #22C55E; }
.fa-metric-shrunk { border-color: #CBD5E1; box-shadow: inset 0 3px 0 #EF4444; }
.fa-arch-facts { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 6px; padding: 0; list-style: none; }
.stApp ul.fa-arch-facts { padding-left: 0 !important; margin-left: 0 !important; }
.fa-arch-facts li { display: inline-flex; align-items: center; gap: 7px; margin: 0; padding: 5px 12px; border-radius: 999px;
  background: $surface; border: 1px solid $border; font-size: 13.5px; color: $text; line-height: 1.4; max-width: 100%; }
.fa-arch-facts li svg { width: 14px; height: 14px; color: $muted; flex: 0 0 auto; }

/* Design rationale: a white card with short points; the full text on demand */
.fa-rationale { background: $surface; border: 1px solid $border; border-radius: 12px; padding: 16px 20px 12px; margin: 16px 0 8px; }
.fa-rationale-head { display: flex; align-items: center; gap: 12px; }
.fa-rationale-icon { flex: 0 0 auto; width: 34px; height: 34px; border-radius: 9px; display: inline-flex; align-items: center;
  justify-content: center; background: #FEF3C7; color: #92400E; }
.fa-rationale-icon svg { width: 18px; height: 18px; }
.fa-rationale-title { font-size: 17px; font-weight: 600; color: $navy; }
.fa-rationale-sub { font-size: $small; color: $muted; }
.stApp ul.fa-points { list-style: none; margin: 10px 0 4px 46px !important; padding: 0 !important; }
.fa-points li { position: relative; padding: 3px 0 3px 18px; margin: 0; font-size: 15px; line-height: 1.55; color: $text; }
.fa-points li::before { content: ""; position: absolute; left: 2px; top: 12px; width: 6px; height: 6px; border-radius: 50%;
  background: $brand; opacity: 0.7; }
.fa-points b { color: $navy; font-weight: 650; }
details.fa-more { margin: 6px 0 2px 46px; }
details.fa-more > summary { cursor: pointer; list-style: none; display: inline-flex; align-items: center; gap: 6px;
  font-size: $small; font-weight: 600; color: $brand; padding: 3px 0; }
details.fa-more > summary::-webkit-details-marker { display: none; }
details.fa-more > summary::after { content: ""; width: 6px; height: 6px; border-right: 2px solid currentColor;
  border-bottom: 2px solid currentColor; transform: translateY(-2px) rotate(45deg); transition: transform 150ms ease; }
details.fa-more[open] > summary::after { transform: translateY(1px) rotate(-135deg); }
details.fa-more.fa-more-flush { margin: 4px 0 2px; }
details.fa-more > summary:focus-visible { outline: 2px solid $brand; outline-offset: 3px; border-radius: 4px; }
details.fa-more > .fa-req { margin: 8px 0 4px; background: $background; border-left-color: $border; }
details.fa-more pre { background: $background; border: 1px solid $border; border-radius: 8px; padding: 10px 12px;
  font-size: 12.5px; line-height: 1.45; max-height: 420px; overflow: auto; white-space: pre; margin: 8px 0 4px; }
.fa-empty-note { font-size: $small; color: $muted; margin: 10px 0 4px 46px; }

/* Approved design -> proposed design: what changes, what it affects, what approve and reject do */
.fa-compare { background: $surface; border: 1px solid $border; border-radius: 12px; margin: 4px 0 10px; overflow: hidden;
  container-type: inline-size; }
.fa-compare-head { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 14px; padding: 12px 18px;
  background: $background; border-bottom: 1px solid $border; }
.fa-compare-side { display: inline-flex; align-items: center; gap: 8px; font-size: 15px; font-weight: 600; color: $navy; }
.fa-compare-arrow { display: inline-flex; color: $muted; } .fa-compare-arrow svg { width: 18px; height: 18px; }
.fa-compare-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-left: auto; }
.fa-compare-chips .fa-chip { font-size: 12px; padding: 2px 10px; }
.fa-compare-body { display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 0.9fr) minmax(0, 1.2fr); }
.fa-nw { white-space: nowrap; }
@container (max-width: 820px) { .fa-compare-body { grid-template-columns: minmax(0, 1fr); } }
.fa-compare-col { padding: 14px 18px; min-width: 0; border-left: 1px solid #EDF1F5; }
.fa-compare-col:first-child { border-left: none; }
@container (max-width: 820px) { .fa-compare-col { border-left: none; border-top: 1px solid #EDF1F5; }
  .fa-compare-col:first-child { border-top: none; } }
.fa-compare-col .fa-label { margin-top: 0; display: flex; align-items: center; gap: 6px; }
.fa-compare-col .fa-label svg { width: 14px; height: 14px; }
.stApp ul.fa-chg { list-style: none; margin: 0 0 8px !important; padding: 0 !important; }
.fa-chg li { display: grid; grid-template-columns: 20px minmax(0, 1fr); gap: 2px 8px; align-items: start; margin: 0;
  padding: 4px 0; font-size: 14.5px; line-height: 1.45; color: $text; }
.fa-chg-sign { width: 18px; height: 18px; border-radius: 5px; display: inline-flex; align-items: center; justify-content: center;
  font-size: 13px; font-weight: 700; margin-top: 1px; }
.fa-chg-added .fa-chg-sign { background: #DCFCE7; color: #166534; }
.fa-chg-removed .fa-chg-sign { background: #FEE2E2; color: #991B1B; }
.fa-chg-modified .fa-chg-sign { background: #FEF3C7; color: #92400E; }
.fa-chg-name { font-weight: 600; color: $navy; overflow-wrap: anywhere; }
.fa-chg-group { font-size: 12px; color: $muted; font-weight: 500; margin-left: 4px; }
.fa-chg-detail { grid-column: 2; font-size: 13px; color: $muted; overflow-wrap: anywhere; }
.fa-chg-detail .fa-added { color: #166534; } .fa-chg-detail .fa-removed { color: #991B1B; }
.fa-affect { display: grid; grid-template-columns: minmax(0, 1fr); gap: 2px; margin: 0 0 6px;
  font-size: 13.5px; line-height: 1.45; }
.fa-affect dd + dt { margin-top: 8px; }
.fa-affect dt { font-weight: 600; color: #475569; margin: 0; } .fa-affect dd { margin: 0; color: $text; overflow-wrap: anywhere; }
.fa-outcome { border-radius: 10px; padding: 9px 12px; margin: 0 0 8px; font-size: 13.5px; line-height: 1.45; }
.fa-outcome-title { display: flex; align-items: center; gap: 6px; font-weight: 650; margin-bottom: 2px; }
.fa-outcome-title svg { width: 14px; height: 14px; }
.fa-outcome-approve { background: #F0FDF4; border: 1px solid #BBF7D0; color: #14532D; }
.fa-outcome-reject { background: #FEF2F2; border: 1px solid #FECACA; color: #7F1D1D; }
.stApp ul.fa-outcome-list { margin: 2px 0 0 16px !important; padding: 0 !important; }
.fa-outcome-list li { margin: 1px 0; font-size: 13.5px; line-height: 1.45; }

/* Explore the design: six accordions of one height, a count pill on the right of each title */
.st-key-design_explore { gap: 8px; }
.st-key-design_explore [data-testid="stExpander"] details { border-radius: 12px; }
.st-key-design_explore [data-testid="stExpander"] summary { min-height: 54px; padding-top: 0; padding-bottom: 0;
  display: flex; align-items: center; }
.st-key-design_explore [data-testid="stExpander"] summary p { font-size: 15px; font-weight: 600; color: $navy; }
.st-key-design_explore [data-testid="stExpander"] summary [data-testid="stExpanderIcon"] { color: $brand; }
.st-key-design_explore [data-testid="stExpander"] summary code { font-family: inherit; font-size: 12px; font-weight: 600;
  color: #475569; background: #F1F5F9; border: 1px solid $border; border-radius: 999px; padding: 2px 9px; margin-left: 6px;
  white-space: nowrap; }
.st-key-design_explore [data-testid="stExpander"] summary em { font-style: normal; font-weight: 400; color: $muted;
  font-size: $small; margin-left: 6px; }
.fa-table { border: 1px solid $border; border-radius: 10px; background: $surface; overflow: hidden; margin: 4px 0 10px;
  container-type: inline-size; }
.fa-trow { display: grid; gap: 4px 14px; padding: 9px 14px; border-top: 1px solid #F1F5F9; align-items: start;
  font-size: 14px; line-height: 1.45; color: $text; }
.fa-trow:first-child { border-top: none; }
.fa-trow:hover:not(.fa-thead) { background: #FAFBFC; }
.fa-thead { background: $background; font-size: 11.5px; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase;
  color: $muted; padding-top: 7px; padding-bottom: 7px; }
.fa-trow > * { min-width: 0; overflow-wrap: anywhere; }
.fa-trow .fa-req-id { justify-self: start; }
.fa-cell-main { font-weight: 600; color: $navy; }
.fa-cell-sub { display: block; font-size: 12.5px; color: $muted; font-weight: 400; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; }
.fa-cell-muted { color: $muted; }
.fa-idtext { font-size: 13.5px; color: #334155; font-variant-numeric: tabular-nums; }
.fa-trace-grid .fa-trow { grid-template-columns: minmax(10rem, 1.3fr) minmax(0, 0.8fr) minmax(0, 1.5fr) 84px minmax(0, 0.9fr); }
.fa-uc-grid .fa-trow { grid-template-columns: 70px minmax(0, 1.4fr) minmax(0, 1fr) minmax(0, 1fr); }
.fa-rel-grid .fa-trow { grid-template-columns: minmax(0, 1.5fr) 112px minmax(0, 1fr); }
.fa-cmp-grid .fa-trow { grid-template-columns: minmax(0, 1fr) minmax(0, 1.6fr) minmax(0, 1fr); }
.fa-beh-grid .fa-trow { grid-template-columns: 28px minmax(9rem, 0.9fr) minmax(0, 1.4fr) minmax(0, 1.1fr); }
@container (max-width: 640px) { .fa-table .fa-trow { grid-template-columns: minmax(0, 1fr) !important; }
  .fa-table .fa-thead { display: none; } }
.fa-kind { display: inline-block; font-size: 11.5px; font-weight: 600; letter-spacing: 0.03em; padding: 1px 8px;
  border-radius: 999px; background: #F1F5F9; color: #475569; white-space: nowrap; justify-self: start; }
.fa-index { width: 22px; height: 22px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center;
  background: #F1F5F9; color: #475569; font-size: 12px; font-weight: 700; }
.fa-subhead { display: flex; align-items: center; gap: 8px; margin: 14px 0 6px; font-size: 12px; font-weight: 600;
  letter-spacing: 0.05em; text-transform: uppercase; color: $muted; }
.fa-subhead:first-child { margin-top: 2px; }
.fa-subhead .fa-count { text-transform: none; letter-spacing: 0; }
/* class rows: name and ID in one column, a one-line responsibility, then the type badges */
.fa-cls-list { border: 1px solid $border; border-radius: 10px; background: $surface; overflow: hidden; margin: 0 0 6px; }
.fa-cls-list > .fa-req { border: 0; border-top: 1px solid #F1F5F9; border-radius: 0; margin: 0; padding: 9px 14px; }
.fa-cls-list > .fa-req:first-child { border-top: 0; }
.fa-cls-list > .fa-req-added { box-shadow: inset 3px 0 0 #22C55E; } .fa-cls-list > .fa-req-modified { box-shadow: inset 3px 0 0 #D97706; }
.fa-cls-list details.fa-req:hover { background: #FAFBFC; }
.fa-cls-head { display: grid; grid-template-columns: minmax(9rem, 14rem) minmax(0, 1fr) auto 12px; gap: 4px 14px;
  align-items: center; }
.fa-cls-name { display: flex; flex-direction: column; min-width: 0; }
.fa-cls-name .fa-req-title { font-size: 15px; overflow-wrap: anywhere; }
.fa-cls-id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; color: $muted; }
.fa-cls-desc { font-size: 14px; color: #475569; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.fa-cls-head .fa-req-pills { margin-left: 0; justify-content: flex-end; flex-wrap: wrap; }
.fa-cls-head::after { content: ""; width: 7px; height: 7px; border-right: 2px solid #94A3B8; border-bottom: 2px solid #94A3B8;
  transform: rotate(-45deg); transition: transform 150ms ease; justify-self: end; }
details.fa-req[open] > summary .fa-cls-head::after { transform: rotate(45deg); }
.fa-cls-list details.fa-req > :not(summary) { margin-left: 0; }
.fa-cls-list .fa-req-statement { margin-top: 4px; font-size: 15px; }
.fa-cls-list .fa-list li { font-size: 14px; line-height: 1.5; margin: 2px 0; }
.fa-cls-members { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr); gap: 0 24px; }
@container (max-width: 640px) { .fa-cls-head { grid-template-columns: minmax(0, 1fr) 12px; }
  .fa-cls-desc, .fa-cls-head .fa-req-pills { grid-column: 1; } .fa-cls-members { grid-template-columns: 1fr; } }
.fa-cls-wrap { container-type: inline-size; }

/* Review or change a design element: ONE green action card (an accordion, closed at first) with a Change design
   button on its header; inside, three steps side by side. The whole header toggles it; nothing reruns. */
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details {
  border-radius: 14px; background: #F0FAF4; border: 1.5px solid #8CCBA5; box-shadow: 0 1px 2px rgba(16, 80, 48, 0.06); }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details > summary {
  min-height: 86px; padding: 14px 20px; display: flex; align-items: center; gap: 14px; }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details > summary:hover { background: #E6F6EC; }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details > summary p {
  font-size: 19px; font-weight: 700; color: $brand; line-height: 1.35; }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details > summary em {
  font-style: normal; font-weight: 400; color: #334155; font-size: 14.5px; display: block; margin-top: 3px; }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details > summary > span > span:first-child { display: none; }   /* Streamlit's icon / chevron slot */
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details > summary > span { position: relative; padding-left: 64px; min-height: 48px; display: flex;
  align-items: center; }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details > summary > span::before {
  content: ""; position: absolute; left: 0; top: 50%; width: 48px; height: 48px; margin-top: -24px;
  border-radius: 12px; background: #D6EFDF $pencil no-repeat center / 24px 24px; }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details:has(> [data-testid="stExpanderDetails"]:not([inert])) > summary {
  border-bottom: 1px solid #BFE3CC; }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details > [data-testid="stExpanderDetails"] { background: $surface;
  border-radius: 0 0 13px 13px; }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details > summary::after {
  content: "Change design  ›"; flex: 0 0 auto; margin-left: auto; white-space: nowrap; padding: 11px 20px;
  border-radius: 10px; background: $brand; color: #FFFFFF; font-size: 15.5px; font-weight: 650; line-height: 1.2;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.12); }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details > summary:hover::after { background: $brand_hover; }
.st-key-design_element_review > [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details:has(> [data-testid="stExpanderDetails"]:not([inert])) > summary::after {
  content: "Close  ˄"; background: $surface; color: $brand; box-shadow: inset 0 0 0 1.5px $brand; }
.fa-design-stage { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 10px; margin: 6px 0 10px;
  font-size: 13.5px; color: #475569; line-height: 1.45; }
.fa-stage-chip { flex: 0 0 auto; font-size: 11.5px; font-weight: 700; letter-spacing: 0.03em; padding: 2px 10px;
  border-radius: 999px; background: $brand_surface; color: $brand; border: 1px solid #BBD9C7; }
.fa-estep { display: flex; align-items: flex-start; gap: 10px; margin: 6px 0 10px; }
.fa-estep-num { flex: 0 0 28px; height: 28px; border-radius: 50%; display: inline-flex; align-items: center;
  justify-content: center; background: $brand; color: #FFFFFF; border: 1px solid $brand; font-size: 13px;
  font-weight: 700; }
.fa-estep-title { font-size: 15px; font-weight: 650; color: $navy; line-height: 1.3; padding-top: 3px; }
.fa-estep-text { font-size: 12.5px; color: $muted; line-height: 1.4; margin-top: 2px; }
.fa-estep-arrow { text-align: center; color: #94A3B8; font-size: 20px; padding-top: 78px; }
@media (max-width: 900px) {          /* narrow windows: the three steps stack, the arrows go */
  .st-key-design_element_review [data-testid="stHorizontalBlock"]:has(.fa-estep-arrow) { flex-wrap: wrap; }
  .st-key-design_element_review [data-testid="stColumn"]:has(.fa-estep) { flex: 1 1 100% !important;
    min-width: 100% !important; }
  .st-key-design_element_review [data-testid="stColumn"]:has(.fa-estep-arrow) { display: none; } }
.fa-esum { border: 1px solid $border; border-radius: 10px; background: $background; padding: 10px 12px; margin: 0 0 4px; }
.fa-esum-name { font-size: 15px; font-weight: 650; color: $navy; overflow-wrap: anywhere; }
.fa-esum-text { margin-top: 6px; font-size: 13px; line-height: 1.45; color: $text; display: -webkit-box;
  -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.stApp .fa-esum-text ul { margin: 0 0 0 16px !important; padding: 0 !important; }

/* A chevron on the right of the explore rows, turned down while open. Streamlit keeps
   the open attribute of details once opened and marks a closed body inert; no transition: its transitionend reaches the expander */
.st-key-design_explore [data-testid="stExpander"] > details > summary::after {
  content: ""; flex: 0 0 auto; width: 7px; height: 7px; margin-left: auto; margin-right: 4px;
  border-right: 2px solid #64748B; border-bottom: 2px solid #64748B; transform: rotate(-45deg); }
.st-key-design_explore [data-testid="stExpander"] > details:has(> [data-testid="stExpanderDetails"]:not([inert])) > summary::after {
  transform: rotate(45deg); }
/* Explore the design: three rows of two accordions; a row with an open section gives it the full width */
[class*="st-key-design_explore_row"] { display: grid !important; grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 12px; }
[class*="st-key-design_explore_row"]:has(> [data-testid="stLayoutWrapper"] > [data-testid="stExpander"] > details
  > [data-testid="stExpanderDetails"]:not([inert])) {
  grid-template-columns: minmax(0, 1fr); }
@media (max-width: 760px) { [class*="st-key-design_explore_row"] { grid-template-columns: minmax(0, 1fr); } }
.fa-el-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
.fa-el-name { font-size: $card; font-weight: 650; color: $navy; overflow-wrap: anywhere; }
.fa-el-type { font-size: 12px; font-weight: 600; padding: 2px 10px; border-radius: 999px; background: $brand_surface; color: $brand; }
.fa-el-id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: $muted; }
.fa-el-source { font-size: 12.5px; color: $muted; margin-left: auto; }
dl.fa-el-facts { display: grid; grid-template-columns: minmax(8rem, 11rem) minmax(0, 1fr); gap: 0; margin: 10px 0 0;
  border-top: 1px solid #EDF1F5; }
.fa-el-facts dt, .fa-el-facts dd { margin: 0; padding: 8px 0; border-bottom: 1px solid #EDF1F5; font-size: 14.5px; line-height: 1.5; }
.fa-el-facts dt:last-of-type, .fa-el-facts dd:last-of-type { border-bottom: none; }
.fa-el-facts dt { font-weight: 600; color: #475569; padding-right: 12px; }
.fa-el-facts dd { color: $text; min-width: 0; overflow-wrap: anywhere; }
.stApp .fa-el-facts ul { margin: 0 0 0 16px !important; padding: 0 !important; }
.fa-el-facts li { margin: 1px 0; font-size: 14px; line-height: 1.5; }
.fa-el-facts .fa-cell-muted { font-style: italic; }
.fa-el-wrap { container-type: inline-size; }
@container (max-width: 520px) { dl.fa-el-facts { grid-template-columns: 1fr; } .fa-el-facts dt { border-bottom: none; padding-bottom: 0; } }
.fa-disabled-reason { display: inline-flex; align-items: center; gap: 6px; font-size: $small; color: $muted; }
.fa-disabled-reason svg { width: 14px; height: 14px; }
""")

_TESTS_CSS = Template("""
/* P5 Testing (finagent/ui/testing_views.py, app.test_run_card): run line, five cards, requirement coverage */
.fa-stats-5 { grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }
@container (max-width: 820px) { .fa-stats-5 { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@container (max-width: 520px) { .fa-stats-5 { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.fa-stats-5 .fa-stat { padding: 12px 14px; gap: 10px; }
.fa-stat-bad { border-color: #FECACA; background: #FFFBFB; } .fa-stat-bad .fa-stat-icon { background: #FEE2E2; color: #B91C1C; }
.fa-stat-bad .fa-stat-value { color: #991B1B; }
.fa-stat-info { border-color: #BFDBFE; background: #F8FBFF; } .fa-stat-info .fa-stat-icon { background: #DBEAFE; color: #1D4ED8; }
.fa-stat-quiet { opacity: 0.6; }
.fa-run-line { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; font-size: 13.5px; color: #475569;
  margin: 2px 0 12px; }
.fa-dot-good { background: #16A34A; } .fa-dot-bad { background: #DC2626; } .fa-run-line .fa-dot-warn { background: #D97706; }
.fa-dot-muted { background: #94A3B8; }
.fa-run-tag { font-size: 11px; font-weight: 700; letter-spacing: 0.05em; text-transform: uppercase; padding: 1px 8px;
  border-radius: 999px; background: #DCFCE7; color: #166534; }
.fa-run-tag-old { background: #FEF3C7; color: #92400E; }
.fa-cov { margin-top: 2px; }
.fa-cov .fa-mod-row { grid-template-columns: 14px 92px 86px minmax(0, 1fr) auto; padding: 8px 16px; }
.fa-cov .fa-req-id { justify-self: start; }
.fa-cov-count { font-size: 13px; color: $muted; white-space: nowrap; }
.fa-cov-pill { font-size: 12px; font-weight: 600; padding: 2px 10px; border-radius: 999px; background: #DCFCE7; color: #166534; }
.fa-cov-pill-bad { background: #FEE2E2; color: #991B1B; }
.fa-cov-pill-old { background: #FEF3C7; color: #92400E; }
.fa-ms-passed { background: #DCFCE7; color: #166534; }
.fa-ms-failed { background: #FEE2E2; color: #991B1B; }
.fa-ms-untested { background: #F1F5F9; color: #475569; }
.fa-cov-more { display: flex; align-items: center; justify-content: center; gap: 6px; width: max-content; margin: 10px auto 0;
  padding: 5px 14px; border: 1px solid $border; border-radius: 999px; background: $surface; font-size: 13.5px;
  font-weight: 600; color: $brand; cursor: pointer; user-select: none; }
.fa-cov-more:hover { border-color: $brand; background: $brand_surface; }
.fa-cov-more::before { content: ""; width: 6px; height: 6px; border-right: 2px solid currentColor;
  border-bottom: 2px solid currentColor; transform: translateY(-2px) rotate(45deg); }
.fa-mods-more:checked ~ .fa-cov-more .fa-on { display: none !important; }
.fa-mods-more:checked ~ .fa-cov-more .fa-off { display: inline !important; }
.fa-mods-more:checked ~ .fa-cov-more::before { transform: translateY(2px) rotate(-135deg); }
.fa-mods-more:focus-visible ~ .fa-cov-more { outline: 2px solid $brand; outline-offset: 2px; }
.fa-cov .fa-mod-detail { padding: 6px 16px 12px 44px; }
.fa-cov-tests { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 600; color: #475569;
  margin: 2px 0 6px; }
.fa-cov-tests svg { width: 14px; height: 14px; }
.stApp ul.fa-cases { list-style: none; margin: 0 !important; padding: 0 !important; }
.stApp li.fa-case { display: flex; align-items: baseline; gap: 8px; margin: 3px 0; font-size: 13.5px; line-height: 1.45; }
.fa-case > .fa-dot { transform: translateY(-1px); }
.fa-case code { font-size: 12.5px; background: none; padding: 0; color: $navy; }
.fa-case-desc { color: #475569; }
.fa-case-file { display: block; font-size: 12px; color: $muted; }
.fa-case-fail { margin-top: 3px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: #991B1B;
  background: #FEF2F2; border: 1px solid #FECACA; border-radius: 6px; padding: 4px 8px; overflow-wrap: anywhere; }
@container (max-width: 700px) { .fa-cov .fa-mod-row { grid-template-columns: 14px minmax(0, 1fr); }
  .fa-cov .fa-mod-row > * { grid-column: 2; } }
/* Test execution card: the run button beside the header; Requirement coverage and the results accordions */
.fa-inline-label { display: flex; align-items: center; gap: 6px; font-size: 14px; font-weight: 600; color: $navy;
  line-height: 1.3; }
.fa-info { flex: 0 0 auto; display: inline-flex; align-items: center; justify-content: center; width: 16px; height: 16px;
  border: 1.5px solid $muted; border-radius: 50%; font-size: 10.5px; font-weight: 700; font-style: italic;
  font-family: Georgia, serif; color: $muted; cursor: help; }
.st-key-exec_card textarea[aria-label="Instructions for the agent"] { min-height: 0; }
.st-key-test_run_card .fa-card-head { margin-bottom: 0; }
.st-key-test_run_action { align-items: flex-end; }
.st-key-test_run_action [data-testid="stCaptionContainer"] { max-width: 430px; text-align: right; }
.st-key-tests_artifact_card [data-testid="stExpander"] details { border-radius: 10px; }
.st-key-tests_artifact_card [data-testid="stExpander"] summary p { font-family: ui-monospace, SFMono-Regular, Menlo,
  monospace; font-size: 13.5px; font-weight: 600; color: $navy; }
.st-key-tests_artifact_card [data-testid="stExpander"] summary code { font-family: Inter, system-ui, sans-serif;
  font-size: 12.5px; font-weight: 600; color: #475569; background: #F1F5F9; border: 1px solid $border;
  border-radius: 999px; padding: 2px 10px; margin-left: 6px; }
.st-key-tests_artifact_card [data-testid="stExpander"] summary [data-testid="stExpanderIcon"] { color: $brand; }
.st-key-tests_artifact_card details [data-testid="stVerticalBlock"] { gap: 0.45rem; }
.st-key-tests_artifact_card .fa-art-icon { background: #DCFCE7; color: #15803D; }
.fa-test-list .fa-case { margin: 4px 0; }
.stApp ul.fa-test-list { margin-bottom: 8px !important; }
.st-key-tests_artifact_card [data-testid="stExpander"] [data-testid="stExpander"] summary p { font-family: inherit;
  font-size: 13.5px; color: #475569; }
.st-key-test_more [data-testid="stExpander"] details { border-radius: 12px; background: $surface; }
.st-key-test_more [data-testid="stExpander"] summary p { font-weight: 600; color: $navy; }
""")

_DEPLOY_CSS = Template("""
/* P6 Deployment (app.deployment_controls, finagent/ui/deployment_views.py): overview blocks, three environment
   cards, cloud steps, portable package and the closing accordions */
.fa-ov-wrap { container-type: inline-size; margin: 6px 0 10px; }
.fa-ov-row { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
@container (max-width: 760px) { .fa-ov-row { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.fa-ov { display: flex; align-items: flex-start; gap: 10px; padding: 12px 14px; border: 1px solid $border;
  border-radius: 12px; background: $surface; min-width: 0; }
.fa-ov-icon { flex: 0 0 auto; width: 34px; height: 34px; border-radius: 9px; display: inline-flex; align-items: center;
  justify-content: center; background: #F1F5F9; color: #475569; }
.fa-ov-icon svg { width: 18px; height: 18px; }
.fa-ov-good .fa-ov-icon { background: #DCFCE7; color: #15803D; }
.fa-ov-warn .fa-ov-icon { background: #FEF3C7; color: #B45309; }
.fa-ov-plain .fa-ov-icon { background: $brand_surface; color: $brand; }
.fa-ov-body { min-width: 0; }
.fa-ov-label { font-size: 11px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; color: $muted; }
.fa-ov-value { font-size: 15px; font-weight: 650; color: $navy; margin-top: 1px; overflow-wrap: anywhere; }
.fa-ov-good .fa-ov-value { color: #166534; }
.fa-ov-warn .fa-ov-value { color: #92400E; }
.fa-ov-muted .fa-ov-value { color: $muted; }
.fa-ov-detail { font-size: 12.5px; color: $muted; margin-top: 1px; overflow-wrap: anywhere; }
.fa-sec-head { display: flex; align-items: flex-start; gap: 12px; margin: 10px 0 2px; }
.fa-sec-icon { flex: 0 0 auto; width: 34px; height: 34px; border-radius: 9px; display: inline-flex; align-items: center;
  justify-content: center; background: $brand_surface; color: $brand; }
.fa-sec-icon svg { width: 18px; height: 18px; }
.fa-sec-title { font-size: $card; font-weight: 650; color: $navy; }
.fa-sec-sub { font-size: $small; color: $muted; margin-top: 1px; }
.st-key-deployment_card, .st-key-blank_card, .st-key-demo_card { border-top: 4px solid $brand !important;
  padding: 16px 18px !important; height: 100%; }
.st-key-blank_card { border-top-color: #64748B !important; }
.st-key-demo_card { border-top-color: #7C3AED !important; }
[data-testid="stLayoutWrapper"]:has(> .st-key-deployment_card), [data-testid="stLayoutWrapper"]:has(> .st-key-blank_card),
[data-testid="stLayoutWrapper"]:has(> .st-key-demo_card), [data-testid="stLayoutWrapper"]:has(> .st-key-cloud_card),
[data-testid="stLayoutWrapper"]:has(> .st-key-export_card) { flex: 1 1 auto; display: flex; flex-direction: column; }
.st-key-deployment_card, .st-key-blank_card, .st-key-demo_card, .st-key-cloud_card, .st-key-export_card { flex: 1 1 auto; }
.st-key-deployment_card button p, .st-key-blank_card button p, .st-key-demo_card button p,
.st-key-deployment_card a p, .st-key-blank_card a p, .st-key-demo_card a p { font-size: 14px; }
.st-key-deployment_card button, .st-key-blank_card button, .st-key-demo_card button { min-height: 38px; padding: 4px 10px; }
.fa-env-status { font-size: 13px; color: #475569; line-height: 1.45; }
.st-key-cloud_step_card p, .st-key-cloud_step_card li { font-size: 14px; }
.st-key-export_package button span, .st-key-cloud_next button span { color: #FFFFFF; }
.st-key-deployment_card [data-testid="stVerticalBlock"], .st-key-blank_card [data-testid="stVerticalBlock"],
.st-key-demo_card [data-testid="stVerticalBlock"] { gap: 0.55rem; }
.fa-env-head { display: flex; align-items: center; gap: 10px; }
.fa-env-icon { flex: 0 0 auto; width: 34px; height: 34px; border-radius: 9px; display: inline-flex; align-items: center;
  justify-content: center; background: $brand_surface; color: $brand; }
.fa-env-icon svg { width: 18px; height: 18px; }
.fa-env-icon-blank { background: #F1F5F9; color: #475569; }
.fa-env-icon-demo { background: #F3E8FF; color: #6D28D9; }
.fa-env-title { flex: 1 1 auto; font-size: 15.5px; font-weight: 650; color: $navy; min-width: 0; }
.fa-env-badge { flex: 0 0 auto; font-size: 10.5px; font-weight: 700; letter-spacing: 0.05em; padding: 2px 8px;
  border-radius: 999px; background: #F1F5F9; color: #475569; }
.fa-env-on { background: #DCFCE7; color: #166534; }
.fa-env-warn { background: #FEF3C7; color: #92400E; }
.fa-env-text { font-size: 13px; color: $muted; margin: 4px 0 0; line-height: 1.45; }
.stApp dl.fa-env-facts { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 3px 10px; margin: 0;
  padding: 8px 10px; border-radius: 8px; background: $background; border: 1px solid $border; font-size: 12.5px; }
.fa-env-facts dt { color: $muted; font-weight: 600; }
.fa-env-facts dd { margin: 0; color: $text; overflow-wrap: anywhere; }
.st-key-launch_app button, .st-key-open_saved a { background: $brand; border-color: $brand; color: #FFFFFF; }
.st-key-launch_blank button, .st-key-open_blank a { background: #475569; border-color: #475569; color: #FFFFFF; }
.st-key-launch_demo button, .st-key-open_demo a { background: #6D28D9; border-color: #6D28D9; color: #FFFFFF; }
.st-key-launch_app button p, .st-key-launch_blank button p, .st-key-launch_demo button p, .st-key-open_saved a p,
.st-key-open_blank a p, .st-key-open_demo a p, .st-key-open_saved a span, .st-key-open_blank a span,
.st-key-open_demo a span { color: #FFFFFF; font-weight: 600; }
.st-key-launch_app button:hover, .st-key-open_saved a:hover { background: $brand_hover; border-color: $brand_hover; }
.st-key-launch_blank button:hover, .st-key-open_blank a:hover { background: #334155; border-color: #334155; }
.st-key-launch_demo button:hover, .st-key-open_demo a:hover { background: #5B21B6; border-color: #5B21B6; }
.st-key-launch_app button:disabled, .st-key-launch_blank button:disabled, .st-key-launch_demo button:disabled {
  background: $disabled_bg; border-color: $border; }
.st-key-launch_app button:disabled p, .st-key-launch_blank button:disabled p, .st-key-launch_demo button:disabled p {
  color: $disabled_text; }
.st-key-deployment_card [data-testid="stExpander"] summary p, .st-key-blank_card [data-testid="stExpander"] summary p,
.st-key-demo_card [data-testid="stExpander"] summary p { font-size: 13.5px; }
/* Cloud publishing: four steps, the shown one in a structured card */
.stApp ol.fa-csteps { list-style: none; display: flex; gap: 6px; margin: 2px 0 4px !important; padding: 0 !important; }
.stApp li.fa-cstep { flex: 1 1 0; display: flex; flex-direction: column; align-items: center; gap: 4px; min-width: 0;
  margin: 0 !important; padding: 7px 4px; border-radius: 10px; border: 1px solid $border; background: $surface;
  font-size: 12.5px; line-height: 1.25; text-align: center; color: $muted; }
.fa-cstep-n { flex: 0 0 auto; width: 22px; height: 22px; border-radius: 50%; display: inline-flex; align-items: center;
  justify-content: center; font-size: 12px; font-weight: 700; background: #F1F5F9; color: #475569; }
.fa-cstep-n svg { width: 13px; height: 13px; }
.fa-cstep-name { font-weight: 600; overflow-wrap: anywhere; }
.fa-cstep-done .fa-cstep-n { background: #DCFCE7; color: #15803D; }
.stApp li.fa-cstep-done { color: #166534; }
.stApp li.fa-cstep-now { border-color: $brand; background: $brand_surface; color: $navy; }
.fa-cstep-now .fa-cstep-n { background: $brand; color: #FFFFFF; }
.st-key-cloud_step_card { background: $background; border-radius: 12px; padding: 14px 16px !important; }
.fa-cstep-title { font-size: 14.5px; font-weight: 650; color: $navy; }
.stApp dl.fa-cfacts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 16px; margin: 0;
  font-size: 13.5px; }
.fa-cfacts dt { color: $muted; font-weight: 600; }
.fa-cfacts dd { margin: 0; color: $text; overflow-wrap: anywhere; }
.st-key-cloud_next button { background: $brand; border-color: $brand; }
.st-key-cloud_next button p { color: #FFFFFF; font-weight: 600; }
.st-key-cloud_next button:hover { background: $brand_hover; border-color: $brand_hover; }
.st-key-export_package button { background: $brand; border-color: $brand; }
.st-key-export_package button p { color: #FFFFFF; font-weight: 600; }
.st-key-export_package button:hover { background: $brand_hover; border-color: $brand_hover; }
.st-key-export_package button:disabled { background: $disabled_bg; border-color: $border; }
.st-key-export_package button:disabled p { color: $disabled_text; }
.fa-file-chips { display: flex; flex-wrap: wrap; gap: 8px; }
.fa-file-chip { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 999px;
  border: 1px solid $border; background: $background; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12.5px; color: $text; }
.fa-file-chip svg { width: 13px; height: 13px; color: $muted; }
.st-key-p6_more [data-testid="stExpander"] details { border-radius: 12px; background: $surface; }
.st-key-p6_more [data-testid="stExpander"] summary p { font-weight: 600; color: $navy; }
""")


_MAINT_CSS = Template("""
/* P7 execution modes: two selectable cards; the whole card is the (transparent) button laid over it */
.fa-mode-label { font-size: 14px; font-weight: 600; color: $navy; margin: 6px 0 -4px; }
.fa-mode-help { color: $muted; font-weight: 500; cursor: help; margin-left: 2px; }
[class*="st-key-mw_mode_"] { position: relative; }
.fa-mode { display: flex; align-items: flex-start; gap: 12px; padding: 14px 16px; border: 1px solid $border;
  border-radius: 12px; background: $surface; min-height: 112px; transition: border-color .15s, background .15s; }
[class*="st-key-mw_mode_"]:hover .fa-mode { border-color: #94A3B8; }
.fa-mode-on, [class*="st-key-mw_mode_"]:hover .fa-mode-on { border: 2px solid $brand; background: $brand_surface;
  padding: 13px 15px; }
.fa-mode-dot { flex: 0 0 auto; width: 18px; height: 18px; border-radius: 50%; border: 2px solid #94A3B8;
  margin-top: 3px; background: $surface; }
.fa-mode-on .fa-mode-dot { border: 5px solid $brand; }
.fa-mode-icon { flex: 0 0 auto; width: 34px; height: 34px; border-radius: 9px; display: inline-flex;
  align-items: center; justify-content: center; color: $muted; background: $background; }
.fa-mode-on .fa-mode-icon { color: $brand; background: $surface; }
.fa-mode-icon svg { width: 20px; height: 20px; }
.fa-mode-text { min-width: 0; flex: 1 1 auto; }
.fa-mode-title { font-size: 15px; font-weight: 650; color: $navy; display: flex; flex-wrap: wrap; align-items: center;
  gap: 6px; }
.fa-mode-rec { font-size: 11px; font-weight: 600; color: $brand; background: $surface; border: 1px solid $brand;
  border-radius: 999px; padding: 0 8px; line-height: 1.6; }
.fa-mode-sub { font-size: 13px; color: #475569; margin: 2px 0 8px; line-height: 1.4; }
.fa-mode-badges { display: flex; flex-wrap: wrap; gap: 6px; }
.fa-mode-badge { display: inline-flex; align-items: center; gap: 4px; font-size: 11.5px; color: #334155;
  background: $background; border: 1px solid $border; border-radius: 999px; padding: 1px 8px; }
.fa-mode-on .fa-mode-badge { background: $surface; border-color: #A7D3BC; color: $brand; }
.fa-mode-badge svg { width: 11px; height: 11px; }
.fa-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
.st-key-mw_pick_automatic, .st-key-mw_pick_manual { position: absolute !important; inset: 0; z-index: 3; margin: 0; }
.st-key-mw_pick_automatic button, .st-key-mw_pick_manual button { width: 100%; height: 100%; min-height: 100%;
  background: transparent !important; border: 2px solid transparent !important; border-radius: 12px; }
.st-key-mw_pick_automatic button p, .st-key-mw_pick_manual button p { opacity: 0; }
.st-key-mw_pick_automatic button:focus-visible, .st-key-mw_pick_manual button:focus-visible {
  border-color: $brand !important; box-shadow: 0 0 0 3px rgba(0, 66, 37, 0.25); }
/* AI Automatic card */
.st-key-mw_auto_card { border-left: 4px solid $brand !important; }
.fa-auto-head { display: flex; align-items: center; gap: 12px; margin-bottom: 8px; }
.fa-auto-icon { flex: 0 0 auto; width: 40px; height: 40px; border-radius: 11px; display: inline-flex;
  align-items: center; justify-content: center; background: $brand_surface; color: $brand; }
.fa-auto-icon svg { width: 22px; height: 22px; }
.fa-auto-running .fa-auto-icon svg { animation: fa-spin 1.4s linear infinite; }
.fa-auto-failed .fa-auto-icon { background: #FEF2F2; color: #B91C1C; }
.fa-auto-attention .fa-auto-icon { background: #FFFBEB; color: #B45309; }
@keyframes fa-spin { to { transform: rotate(360deg); } }
.fa-auto-bar { height: 8px; border-radius: 999px; background: #E2E8F0; overflow: hidden; }
.fa-auto-bar span { display: block; height: 100%; background: $brand; border-radius: 999px; transition: width .4s; }
.fa-auto-share { font-size: 12px; color: $muted; margin: 4px 0 6px; }
.stApp ol.fa-auto-steps { list-style: none; margin: 0 !important; padding: 0 !important; }
.stApp li.fa-auto-step { display: flex; gap: 10px; padding: 7px 0; border-top: 1px solid $border; margin: 0; }
.stApp li.fa-auto-step:first-child { border-top: none; }
.fa-auto-mark { flex: 0 0 auto; width: 24px; height: 24px; border-radius: 50%; display: inline-flex;
  align-items: center; justify-content: center; background: #F1F5F9; color: #94A3B8; }
.fa-auto-mark svg { width: 14px; height: 14px; }
.fa-auto-step-completed .fa-auto-mark { background: #DCFCE7; color: #15803D; }
.fa-auto-step-running .fa-auto-mark { background: $brand_surface; color: $brand; }
.fa-auto-step-running .fa-auto-mark svg { animation: fa-spin 1.4s linear infinite; }
.fa-auto-step-failed .fa-auto-mark { background: #FEE2E2; color: #B91C1C; }
.fa-auto-step-attention .fa-auto-mark { background: #FEF3C7; color: #B45309; }
.fa-auto-body { min-width: 0; flex: 1 1 auto; }
.fa-auto-line { display: flex; align-items: baseline; gap: 8px; }
.fa-auto-num { font-size: 12px; color: $muted; width: 12px; }
.fa-auto-label { font-size: 14px; font-weight: 600; color: $navy; flex: 1 1 auto; }
.fa-auto-step-waiting .fa-auto-label { color: #64748B; font-weight: 500; }
.fa-auto-state { font-size: 12px; font-weight: 600; color: $muted; }
.fa-auto-step-completed .fa-auto-state { color: #15803D; }
.fa-auto-step-running .fa-auto-state { color: $brand; }
.fa-auto-step-failed .fa-auto-state { color: #B91C1C; }
.fa-auto-step-attention .fa-auto-state { color: #B45309; }
.fa-auto-msg { font-size: 12.5px; color: #475569; margin: 2px 0 0 20px; overflow-wrap: anywhere; }
.fa-auto-summary code { font-size: 12.5px; }
/* Maintenance workflow — Manual */
.st-key-mw_manual_card { border-left: 4px solid $brand !important; }
.stApp table.fa-wf { width: 100%; border-collapse: collapse; margin: 4px 0 10px; font-size: 13.5px; }
.fa-wf th { text-align: left; font-size: 11px; font-weight: 700; letter-spacing: 0.05em; text-transform: uppercase;
  color: $muted; padding: 6px 10px; border-bottom: 1px solid $border; }
.fa-wf td { padding: 8px 10px; border-bottom: 1px solid $border; color: $text; vertical-align: middle; }
.fa-wf tr:last-child td { border-bottom: none; }
.fa-wf td:first-child { font-weight: 600; color: $navy; white-space: nowrap; }
.fa-wf-mark { display: inline-flex; width: 22px; height: 22px; border-radius: 50%; align-items: center;
  justify-content: center; margin-right: 8px; vertical-align: middle; background: #F1F5F9; color: #94A3B8; }
.fa-wf-mark svg { width: 13px; height: 13px; }
.fa-wf-status { font-size: 12px; font-weight: 600; padding: 2px 9px; border-radius: 999px; background: #F1F5F9;
  color: #475569; white-space: nowrap; }
.fa-wf-action { color: #475569; }
.fa-wf-done .fa-wf-mark { background: #DCFCE7; color: #15803D; }
.fa-wf-done .fa-wf-status { background: #DCFCE7; color: #166534; }
.fa-wf-current td { background: $brand_surface; }
.fa-wf-current td:first-child { box-shadow: inset 4px 0 0 $brand; }
.fa-wf-current .fa-wf-mark { background: $brand; color: #FFFFFF; }
.fa-wf-current .fa-wf-status { background: $brand; color: #FFFFFF; }
.fa-wf-current .fa-wf-action { color: $navy; font-weight: 600; }
.fa-wf-busy .fa-wf-mark svg { animation: fa-spin 1.4s linear infinite; }
.fa-wf-not_required td, .fa-wf-not_required td:first-child { color: #94A3B8; }
.fa-wf-not_required .fa-wf-status { background: transparent; border: 1px dashed #CBD5E1; color: #64748B; }
.fa-wf-failed td { background: #FEF2F2; }
.fa-wf-failed .fa-wf-mark { background: #FEE2E2; color: #B91C1C; }
.fa-wf-failed .fa-wf-status { background: #FEE2E2; color: #991B1B; }
.st-key-mw_current { background: $brand_surface; border: 1px solid #A7D3BC; border-radius: 12px; padding: 12px 14px; }
.fa-wf-now { display: flex; flex-direction: column; gap: 1px; margin-bottom: 4px; }
.fa-wf-now-kicker { font-size: 11px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase;
  color: $brand; }
.fa-wf-now-title { font-size: 16px; font-weight: 650; color: $navy; }
@media (max-width: 900px) { .fa-wf td:first-child { white-space: normal; } }
/* P7 Maintenance (app.maintenance_controls, finagent/ui/maintenance_views.py): compact header, the create card,
   drift and versions side by side, the requests panel */
.st-key-exec_card:has(.fa-maint-head) { background: $brand_surface; padding: 14px 20px !important; }
.fa-maint-head { display: flex; align-items: center; gap: 14px; }
.fa-maint-icon { flex: 0 0 auto; width: 42px; height: 42px; border-radius: 11px; display: inline-flex;
  align-items: center; justify-content: center; background: $brand; color: #FFFFFF; }
.fa-maint-icon svg { width: 22px; height: 22px; }
.fa-maint-text { flex: 1 1 auto; min-width: 0; }
.fa-maint-title { font-size: $section; font-weight: 650; color: $navy; line-height: 1.25; }
.fa-maint-sub { font-size: $small; color: #475569; margin-top: 1px; }
.fa-maint-count { flex: 0 0 auto; font-size: 13px; font-weight: 600; padding: 3px 12px; border-radius: 999px;
  background: $surface; border: 1px solid #BBF7D0; color: #166534; white-space: nowrap; }
.st-key-maint_create_card { background: #F6FBF8; border-color: #CDEBD9 !important; }
.st-key-maint_create_card .fa-sec-head { margin-top: 0; }
.st-key-maint_create_card .fa-sec-icon { background: #DCFCE7; color: #15803D; }
.st-key-maint_create_actions { margin-top: 8px; }   /* clear of the mode cards when their badges wrap (1366 px) */
.st-key-maint_create_card [data-testid="stCaptionContainer"] p { font-size: 13px; }
.fa-maint-sec { margin-top: 0; }
.fa-maint-sec-text { flex: 1 1 auto; min-width: 0; }
.fa-maint-meta { flex: 0 0 auto; font-size: 12.5px; font-weight: 600; color: $muted; padding: 2px 10px;
  border-radius: 999px; background: #F1F5F9; white-space: nowrap; }
[data-testid="stLayoutWrapper"]:has(> .st-key-drift_card), [data-testid="stLayoutWrapper"]:has(> .st-key-versions_card) {
  flex: 1 1 auto; display: flex; flex-direction: column; }
.st-key-drift_card, .st-key-versions_card { flex: 1 1 auto; }
.fa-maint-stats { gap: 8px; }
.fa-maint-stats .fa-stat { padding: 10px 12px; gap: 8px; }
.fa-maint-stats .fa-stat-icon { width: 30px; height: 30px; border-radius: 8px; }
.fa-maint-stats .fa-stat-icon svg { width: 16px; height: 16px; }
.fa-maint-stats .fa-stat-value { font-size: 19px; }
.fa-maint-stats .fa-stat-label { font-size: 10.5px; letter-spacing: 0.04em; white-space: nowrap; }
@container (max-width: 470px) { .fa-maint-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.fa-maint-line { font-size: 13px; color: #475569; margin: 6px 0 2px; }
.stApp ul.fa-maint-opts { list-style: none; margin: 2px 0 6px !important; padding: 0 !important; }
.stApp ul.fa-maint-opts li { display: flex; align-items: baseline; gap: 8px; font-size: 13px; line-height: 1.45;
  margin: 4px 0; color: #475569; }
.fa-maint-opt { flex: 0 0 auto; width: 20px; height: 20px; border-radius: 6px; display: inline-flex; align-items: center;
  justify-content: center; font-size: 11.5px; font-weight: 700; background: $brand_surface; color: $brand;
  transform: translateY(4px); }
.fa-maint-sums { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin: 4px 0 2px; }
.fa-maint-sum { min-width: 0; padding: 8px 10px; border: 1px solid #FDE68A; border-radius: 10px; background: #FFFBEB; }
.fa-maint-sum-same { border-color: $border; background: $background; }
.fa-maint-sum-label { font-size: 10.5px; font-weight: 700; letter-spacing: 0.05em; text-transform: uppercase;
  color: $muted; }
.fa-maint-sum-value { font-size: 13.5px; font-weight: 600; color: #92400E; overflow-wrap: anywhere; }
.fa-maint-sum-same .fa-maint-sum-value { color: #475569; font-weight: 500; }
.st-key-maint_rollback [data-testid="stExpander"] details { border-color: #FECACA; }
.st-key-maint_rollback [data-testid="stExpander"] summary p,
.st-key-maint_rollback [data-testid="stExpander"] summary [data-testid="stExpanderIcon"] { color: #B91C1C; }
.fa-maint-warn { font-size: 13px; line-height: 1.45; color: #991B1B; background: #FEF2F2; border: 1px solid #FECACA;
  border-radius: 8px; padding: 8px 10px; }
.stApp ul.fa-maint-reqs { list-style: none; margin: 4px 0 8px !important; padding: 0 !important;
  border: 1px solid $border; border-radius: 10px; overflow: hidden; }
.stApp li.fa-maint-req { display: grid; grid-template-columns: 112px minmax(0, 1fr) 150px 70px 150px 92px;
  align-items: center; gap: 10px; margin: 0 !important; padding: 7px 12px; font-size: 13.5px;
  border-top: 1px solid $border; }
.stApp li.fa-maint-req:first-child { border-top: none; }
.fa-maint-req-title { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: $text; }
.fa-maint-req .fa-pill, .fa-maint-req > span:nth-child(5) { justify-self: start; }
@media (max-width: 1100px) { .stApp li.fa-maint-req { grid-template-columns: 112px minmax(0, 1fr) 150px 92px; }
  .stApp li.fa-maint-req > span:nth-child(3), .stApp li.fa-maint-req > span:nth-child(4) { display: none; } }
.fa-maint-empty { display: flex; flex-direction: column; align-items: center; text-align: center; gap: 4px;
  padding: 22px 12px 18px; }
.fa-maint-empty-icon { width: 46px; height: 46px; border-radius: 50%; display: inline-flex; align-items: center;
  justify-content: center; background: $brand_surface; color: $brand; margin-bottom: 6px; }
.fa-maint-empty-icon svg { width: 22px; height: 22px; }
.fa-maint-empty-title { font-size: 15px; font-weight: 600; color: $navy; }
.fa-maint-empty-sub { font-size: 13px; color: $muted; }
""")


_CODE_CSS = Template("""
/* P4 Code (finagent/ui/modules.py, finagent/ui/code_views.py, finagent/ui/code_render.py) */
.fa-lang-logo { width: 14px; height: 14px; flex: 0 0 auto; }
.fa-stat-wrap { container-type: inline-size; margin: 2px 0 4px; }
.fa-stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
@container (max-width: 620px) { .fa-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.fa-stat { display: flex; align-items: center; gap: 12px; min-width: 0; padding: 14px 16px; background: $surface;
  border: 1px solid $border; border-radius: 12px; }
.fa-stat-icon { flex: 0 0 auto; width: 36px; height: 36px; border-radius: 10px; display: inline-flex; align-items: center;
  justify-content: center; background: #F1F5F9; color: #64748B; }
.fa-stat-icon svg { width: 18px; height: 18px; }
.fa-stat-value { font-size: 22px; font-weight: 650; color: $navy; line-height: 1.15; font-variant-numeric: tabular-nums;
  white-space: nowrap; }
.fa-stat-label { font-size: 11.5px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: $muted;
  margin-top: 2px; }
.fa-stat-good { border-color: #BBF7D0; background: #F7FDF9; } .fa-stat-good .fa-stat-icon { background: #DCFCE7; color: #15803D; }
.fa-stat-good .fa-stat-value { color: #166534; }
.fa-stat-review .fa-stat-icon { background: #DBEAFE; color: #1D4ED8; }
.fa-stat-changes .fa-stat-icon { background: #FEF3C7; color: #B45309; }
.fa-stat-todo .fa-stat-icon { background: $brand_surface; color: $brand; }
.fa-stat-zero .fa-stat-value { color: #94A3B8; }

/* Module overview: four rows by default, "Show all" and "Expand all" as visually hidden checkboxes (no rerun) */
.fa-mods-wrap { position: relative; container-type: inline-size; margin: 18px 0 6px; }
.fa-mods-tg, .fa-mod-tg { position: absolute; width: 1px; height: 1px; margin: 0; opacity: 0; pointer-events: none; }
.fa-mods-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 14px; margin-bottom: 10px; }
.fa-mods-title { display: inline-flex; align-items: center; gap: 9px; font-size: 17px; font-weight: 600; color: $navy; }
.fa-mods-title svg { width: 18px; height: 18px; color: $brand; }
.fa-mods-tools { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 8px 12px; margin-left: auto; }
.fa-mods-summary { font-size: $small; color: $muted; }
.fa-mods-btn { display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px; border: 1px solid #CBD5E1;
  border-radius: 8px; background: $surface; font-size: 13.5px; font-weight: 600; color: $brand; cursor: pointer;
  user-select: none; transition: background-color 120ms ease, border-color 120ms ease; }
.fa-mods-btn:hover { border-color: $brand; background: $brand_surface; }
.fa-mods-btn::after { content: ""; width: 6px; height: 6px; border-right: 2px solid currentColor; border-bottom: 2px solid currentColor;
  transform: translateY(-2px) rotate(45deg); }
.fa-mods-tg:focus-visible + .fa-mods-tg + .fa-mods-head .fa-mods-btn-all,
.fa-mods-all:focus-visible ~ .fa-mods-head .fa-mods-btn-all,
.fa-mods-more:focus-visible ~ .fa-mods-head .fa-mods-btn-more { outline: 2px solid $brand; outline-offset: 2px; }
.fa-off { display: none !important; }
.fa-mods-all:checked ~ .fa-mods-head .fa-mods-btn-all .fa-on,
.fa-mods-more:checked ~ .fa-mods-head .fa-mods-btn-more .fa-on { display: none !important; }
.fa-mods-all:checked ~ .fa-mods-head .fa-mods-btn-all .fa-off,
.fa-mods-more:checked ~ .fa-mods-head .fa-mods-btn-more .fa-off { display: inline !important; }
.fa-mods-all:checked ~ .fa-mods-head .fa-mods-btn-all::after,
.fa-mods-more:checked ~ .fa-mods-head .fa-mods-btn-more::after { transform: translateY(2px) rotate(-135deg); }
.fa-mods-note { font-size: $small; color: $muted; margin: -4px 0 10px; }
.fa-mods { border: 1px solid $border; border-radius: 12px; background: $surface; overflow: hidden; }
.fa-mod { position: relative; border-top: 1px solid #EDF1F5; }
.fa-mod:first-child { border-top: 0; }
.fa-mod-extra { display: none; }
.fa-mods-more:checked ~ .fa-mods .fa-mod-extra { display: block; }
.fa-mod-row { display: grid; grid-template-columns: 14px 158px minmax(11rem, 17rem) minmax(0, 1fr); gap: 4px 14px;
  align-items: center; padding: 10px 16px; margin: 0; cursor: pointer; transition: background-color 120ms ease; }
.fa-mod-row:hover { background: $background; }
.fa-mod-row::before { content: ""; width: 6px; height: 6px; border-right: 2px solid #94A3B8; border-bottom: 2px solid #94A3B8;
  transform: rotate(-45deg); transition: transform 150ms ease; justify-self: start; }
.fa-mod-tg:checked + .fa-mod-row::before, .fa-mods-all:checked ~ .fa-mods .fa-mod-row::before { transform: rotate(45deg); }
.fa-mod-tg:checked + .fa-mod-row, .fa-mods-all:checked ~ .fa-mods .fa-mod-row { background: $brand_surface; }
.fa-mod-tg:focus-visible + .fa-mod-row { outline: 2px solid $brand; outline-offset: -3px; }
.fa-mod-path { justify-self: start; max-width: 100%; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12.5px;
  font-weight: 600; color: $navy; background: #F1F5F9; border: 1px solid $border; border-radius: 6px; padding: 2px 8px;
  overflow-wrap: anywhere; }
.fa-mod-desc { font-size: 14px; color: #475569; line-height: 1.45; min-width: 0; overflow-wrap: anywhere; }
.fa-mod-detail { display: none; padding: 4px 16px 14px 44px; background: $brand_surface; }
.fa-mod-tg:checked ~ .fa-mod-detail, .fa-mods-all:checked ~ .fa-mods .fa-mod-detail { display: block; }
@container (max-width: 700px) { .fa-mod-row { grid-template-columns: 14px minmax(0, 1fr); }
  .fa-mod-row > :not(.fa-mstatus) { grid-column: 2; } .fa-mod-row > .fa-mstatus { grid-column: 2; }
  .fa-mod-detail { padding-left: 16px; } }
.fa-mstatus { display: inline-flex; align-items: center; gap: 5px; justify-self: start; white-space: nowrap; font-size: 11.5px;
  font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; padding: 3px 9px; border-radius: 999px;
  background: #F1F5F9; color: #475569; }
.fa-mstatus svg { width: 12px; height: 12px; }
.fa-ms-approved, .fa-ms-accepted { background: #DCFCE7; color: #166534; }
.fa-ms-in_review { background: #DBEAFE; color: #1E40AF; }
.fa-ms-needs_changes { background: #FEF3C7; color: #92400E; }
.fa-ms-next { background: $brand_surface; color: $brand; }
.fa-ms-running { background: #FEF9C3; color: #854D0E; }
.fa-ms-obsolete, .fa-ms-retiring { background: #FEE2E2; color: #991B1B; }
.fa-meta-strip { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 4px 0 10px; }
.fa-meta { display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px; border-radius: 8px; background: $surface;
  border: 1px solid $border; font-size: 13px; color: $text; max-width: 100%; overflow-wrap: anywhere; }
.fa-meta svg { width: 14px; height: 14px; color: $muted; flex: 0 0 auto; }
.fa-meta code { font-size: 12.5px; background: none; padding: 0; color: $navy; }
dl.fa-mod-facts { display: grid; grid-template-columns: minmax(7rem, 9rem) minmax(0, 1fr); gap: 5px 14px; margin: 0;
  font-size: 14px; line-height: 1.5; }
.fa-mod-facts dt { font-weight: 600; color: #475569; margin: 0; } .fa-mod-facts dd { margin: 0; color: $text; min-width: 0; }

/* The module under review or needing changes: its controls, styled as that module's expanded row */
.st-key-p4_module_review { background: $brand_surface; border: 1px solid #BBD9C7; border-radius: 12px; padding: 14px 16px; }
.fa-review-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
.fa-review-row .fa-mod-desc { flex: 1 1 16rem; }
.fa-review-row-title { font-size: 15px; font-weight: 650; color: $navy; width: 100%; }

/* Approved code artifact card */
.fa-art-head { display: flex; align-items: center; flex-wrap: wrap; gap: 10px 16px; margin: 0 0 12px; }
.fa-art-lead { display: flex; align-items: center; gap: 12px; min-width: 0; flex: 1 1 18rem; }
.fa-art-icon { flex: 0 0 auto; width: 40px; height: 40px; border-radius: 10px; display: inline-flex; align-items: center;
  justify-content: center; background: $brand_surface; color: $brand; }
.fa-art-icon svg { width: 20px; height: 20px; }
.fa-art-title { font-size: $card; font-weight: 650; color: $navy; }
.fa-art-sub { font-size: $small; color: $muted; margin-top: 1px; }
.fa-art-head .fa-version { display: inline-flex; align-items: center; gap: 5px; }
.fa-art-head .fa-version svg { width: 13px; height: 13px; }
.fa-badges { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 14px; }
.fa-badge { display: inline-flex; align-items: center; gap: 7px; padding: 5px 12px; border-radius: 999px; background: $background;
  border: 1px solid $border; font-size: 13.5px; font-weight: 600; color: $text; }
.fa-badge svg { width: 15px; height: 15px; color: $muted; }
.st-key-code_artifact_card [data-testid="stExpander"] details { border-radius: 12px; }
.st-key-code_artifact_card [data-testid="stExpander"] summary p { font-weight: 600; color: $navy; }
.st-key-code_artifact_card [data-testid="stExpander"] summary [data-testid="stIconMaterial"] { color: $brand; }
.st-key-code_artifact_card [data-testid="stExpander"] summary code { font-family: inherit; font-size: 12.5px; font-weight: 600;
  color: #475569; background: #F1F5F9; border: 1px solid $border; border-radius: 999px; padding: 2px 10px; margin-left: 6px; }
.st-key-code_artifact_card [data-testid="stExpander"] [data-testid="stExpander"] summary p { font-family: ui-monospace,
  SFMono-Regular, Menlo, monospace; font-size: 13.5px; font-weight: 600; }
.st-key-code_artifact_card details [data-testid="stVerticalBlock"] { gap: 0.45rem; }
.st-key-code_artifact_card [data-testid="stExpander"] [data-testid="stExpander"] summary { padding-top: 7px;
  padding-bottom: 7px; }
.fa-ctrace-grid .fa-trow { grid-template-columns: minmax(11rem, 17rem) minmax(0, 1fr) auto; }
details.fa-ctrace { border-top: 1px solid #F1F5F9; }
details.fa-ctrace:first-of-type { border-top: 0; }
details.fa-ctrace > summary { list-style: none; cursor: pointer; }
details.fa-ctrace > summary::-webkit-details-marker { display: none; }
details.fa-ctrace > summary .fa-trow { border-top: 0; }
details.fa-ctrace > summary .fa-trow::after { content: ""; width: 6px; height: 6px; border-right: 2px solid #94A3B8;
  border-bottom: 2px solid #94A3B8; transform: rotate(-45deg); transition: transform 150ms ease; align-self: center; }
details.fa-ctrace[open] > summary .fa-trow::after { transform: rotate(45deg); }
details.fa-ctrace[open] > summary .fa-trow { background: $brand_surface; }
.fa-ctrace-grid details.fa-ctrace > summary .fa-trow { grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr) auto 10px; }
.fa-ctrace-grid details.fa-ctrace > summary .fa-cell-muted { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fa-ctrace-body { padding: 4px 16px 12px; background: $brand_surface; }
.fa-ctrace-body .fa-summary { margin: 2px 0 6px; } .fa-ctrace-body .fa-label { margin-top: 6px; }
@container (max-width: 640px) { .fa-ctrace-grid details.fa-ctrace > summary .fa-trow { grid-template-columns: minmax(0, 1fr) 10px; } }
""")

_QUESTIONS_CSS = Template("""
/* Questions panel: calm card, numbered questions, amber "waiting" pill (DRAFT colours) */
.fa-questions { margin: 0 0 4px; }
.fa-q-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 6px; }
.fa-q-status { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 600;
  letter-spacing: 0.03em; padding: 3px 9px; border-radius: 999px; background: #FEF3C7; color: #92400E; }
.fa-q-status::before { content: ""; width: 6px; height: 6px; border-radius: 50%; background: #D97706; }
.fa-q-title { font-size: $card; font-weight: 600; color: $navy; }
.fa-q-meta { font-size: $small; color: $muted; margin-left: auto; }
.fa-q-hint { font-size: $small; color: $muted; margin: 0 0 12px; }
.fa-q-list { list-style: none; margin: 0; padding: 0; }
.fa-q-list li { display: flex; gap: 12px; align-items: flex-start; padding: 10px 0; border-top: 1px solid #F1F5F9;
  font-size: $body; line-height: 1.55; color: $text; }
.fa-q-list li:first-child { border-top: none; }
.fa-q-num { flex: 0 0 24px; height: 24px; border-radius: 50%; background: $brand_surface; color: $brand; font-size: $meta;
  font-weight: 600; display: flex; align-items: center; justify-content: center; margin-top: 1px; }
.fa-q-text { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.fa-q-earlier { list-style: none; margin: 0; padding: 0; }
.fa-q-earlier li { font-size: 15px; line-height: 1.55; padding: 8px 0; border-top: 1px solid #F1F5F9; color: $text; }
.fa-q-earlier li:first-child { border-top: none; }
.fa-q-round { display: inline-block; font-size: 12px; font-weight: 600; color: $muted; margin-right: 8px;
  text-transform: uppercase; letter-spacing: 0.04em; }
@media (max-width: 900px) { .fa-q-meta { margin-left: 0; width: 100%; } }
""")

_BUTTON_CSS = Template("""
.st-key-$key button { background: $bg; color: $fg; border: 1px solid $bg; }
.st-key-$key button p { color: $fg; font-weight: 600; }
.st-key-$key button:hover { background: $hover; border-color: $hover; color: $fg; }
.st-key-$key button:disabled { background: $disabled_bg; border-color: $border; color: $disabled_text; }
.st-key-$key button:disabled p { color: $disabled_text; }
""")


def card_selector() -> str:
    """The selector list for every keyed card container."""
    return ", ".join(f".st-key-{key}" for key in CARD_KEYS)


def sidebar_row_height() -> str:
    """The responsive row height of a workflow phase in the sidebar."""
    nav = SIDEBAR_NAV
    return (f"clamp({nav['row_min_px']}px, calc((100vh - {nav['reserved_px']}px) / {nav['phases']}), "
            f"{nav['row_max_px']}px)")


def row_height_at(viewport_px: int) -> float:
    """The row height the browser computes for a given viewport height (same formula as the CSS)."""
    nav = SIDEBAR_NAV
    share = (viewport_px - int(nav["reserved_px"])) / int(nav["phases"])
    return max(float(nav["row_min_px"]), min(share, float(nav["row_max_px"])))


def stylesheet() -> str:
    """The complete scoped stylesheet.

    Every template receives one merged mapping, so a component-specific value
    (such as a button's own hover colour) can never clash with a shared token name.
    """
    nav = SIDEBAR_NAV
    css = _BASE_CSS.substitute({**TOKENS, **TYPE_SCALE, **SPACE, "pill": PILL_GEOMETRY})
    css += _MAIN_CSS.substitute({**TOKENS, **TYPE_SCALE, **SPACE, "cards": card_selector(),
                                 "next": f".st-key-{NEXT_ACTION_KEY}", **TOP_BAR,
                                 "top_bar": ".st-key-top_bar", "title_item": ".st-key-top_bar_title",
                                 "controls_item": ".st-key-top_bar_controls",
                                 "card_padding": CARD_PADDING, "card_radius": CARD_RADIUS})
    css += _SIDEBAR_NAV_CSS.substitute({
        **TOKENS,
        **SPACE,
        "scope": PHASE_NAV_SCOPE,
        "row": PHASE_ROW,
        "gap": nav["gap_px"],
        "row_min": nav["row_min_px"],
        "row_max": nav["row_max_px"],
        "reserved": nav["reserved_px"],
        "phases": nav["phases"],
        "label_size": nav["label_size"],
        "version_col": nav["version_col"],
        "icon_col": nav["icon_col"],
        "icon_size": nav["icon_size"],
    })
    css += phase_icon_css()
    css += _REVIEW_CSS.substitute({**TOKENS, **TYPE_SCALE})
    css += _P1_CSS.substitute({**TOKENS, **TYPE_SCALE, **SPACE})
    css += _DESIGN_CSS.substitute({**TOKENS, **TYPE_SCALE, **SPACE, "pencil": _svg_data_uri(
        '<path d="M12 20h9"/><path d="M16.4 3.6a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>', TOKENS["brand"])})
    css += _CODE_CSS.substitute({**TOKENS, **TYPE_SCALE, **SPACE})
    css += _TESTS_CSS.substitute({**TOKENS, **TYPE_SCALE, **SPACE})
    css += _DEPLOY_CSS.substitute({**TOKENS, **TYPE_SCALE, **SPACE})
    css += _MAINT_CSS.substitute({**TOKENS, **TYPE_SCALE, **SPACE})
    css += _QUESTIONS_CSS.substitute({**TOKENS, **TYPE_SCALE})
    for key, (bg, hover, fg) in ACTION_BUTTONS.items():
        css += _BUTTON_CSS.substitute({**TOKENS, "key": key, "bg": bg, "hover": hover, "fg": fg})
    return css


def inject_theme() -> None:
    """Apply the stylesheet; call once, right after st.set_page_config."""
    import streamlit as st

    st.markdown(f"<style>{stylesheet()}</style>", unsafe_allow_html=True)


# ---------- status colours ----------

def status_key(state: str) -> str:
    """Map a displayed state to its style: manifest states, P7 'N open', or neutral."""
    if state in STATUS_STYLES:
        return state
    if state.endswith(" open"):
        return "NEUTRAL" if state.startswith("0 ") else "OPEN"
    return "NEUTRAL"


def _status_declarations(state: str, important: bool = False) -> str:
    bg, fg, border = STATUS_STYLES[status_key(state)]
    style = STATUS_BORDER_STYLE.get(status_key(state), "solid")
    weight = STATUS_WEIGHT.get(status_key(state), 600)
    bang = " !important" if important else ""
    return (f"background: {bg}{bang}; color: {fg}{bang}; border: 1px {style} {border}{bang}; "
            f"font-weight: {weight}{bang};")


def pill(state: str, label: str | None = None) -> str:
    """Status pill with a readable label, e.g. IN REVIEW, in the exact status colours.
    An explicit label (e.g. 'Not started') replaces the default wording derived from the state."""
    text = html.escape(label if label is not None else state.replace("_", " "))
    return f'<span class="fa-pill" style="{_status_declarations(state)}">{text}</span>'


def status_css(states: list[str]) -> str:
    """Colours the badge inside each sidebar phase option, in order (P1 first).

    Streamlit radio labels accept Markdown only, so each label carries a Markdown
    badge; these rules recolour it with the exact palette. Each rule has two
    selectors: options as direct children of the group (label:nth-of-type) and
    options wrapped by Streamlit (:nth-child), so it works with either markup.
    If neither matches, the labels fall back to the Markdown colours and stay readable.
    """
    rules = []
    base = '[data-testid="stSidebar"] [role="radiogroup"]'
    for index, state in enumerate(states, start=1):
        selector = f"{base} > label:nth-of-type({index}) p span, {base} > :nth-child({index}) p span"
        style = SIDEBAR_STATUS_STYLE.get(state, state)
        rules.append(f"{selector} {{ {_status_declarations(style, important=True)} "
                     f"{PILL_GEOMETRY.replace(';', ' !important;')} }}")
    return "\n".join(rules)


# ---------- small HTML components ----------

# Line icons (24 x 24, stroke = currentColor), drawn inline so they need no font or network.
ICONS: dict[str, str] = {
    # P7 execution modes (Lucide zap and sliders-horizontal)
    "zap": '<path d="M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7a1 1 0 0 1 '
           '.78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z"/>',
    "sliders": '<line x1="21" x2="14" y1="4" y2="4"/><line x1="10" x2="3" y1="4" y2="4"/><line x1="21" x2="12" '
               'y1="12" y2="12"/><line x1="8" x2="3" y1="12" y2="12"/><line x1="21" x2="16" y1="20" y2="20"/>'
               '<line x1="12" x2="3" y1="20" y2="20"/><line x1="14" x2="14" y1="2" y2="6"/><line x1="8" x2="8" '
               'y1="10" y2="14"/><line x1="16" x2="16" y1="18" y2="22"/>',
    # P5 / P6 dashboards
    "clipboard": '<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 '
                 '0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="m9 14 2 2 4-4"/>',
    "timer": '<path d="M10 2h4M12 14l3-3"/><circle cx="12" cy="14" r="8"/>',
    "alert_circle": '<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>',
    "wrench": '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 '
              '2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
    "tag": '<path d="M12.6 2.6A2 2 0 0 0 11.2 2H4a2 2 0 0 0-2 2v7.2a2 2 0 0 0 .6 1.4l8.7 8.7a2.4 2.4 0 0 0 3.4 0l6.6-6.6'
           'a2.4 2.4 0 0 0 0-3.4z"/><circle cx="7.5" cy="7.5" r="1.5"/>',
    "laptop": '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M2 20h20"/>',
    "github": '<path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 0-3.5 0 0-1 0-3 '
              '1.5-2.64-.5-5.36-.5-8 0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.4 5.4 0 0 0 4 9c0 3.5 3 5.5 6 5.5-.39.49-.68 '
              '1.05-.85 1.65-.17.6-.22 1.23-.15 1.85v4"/><path d="M9 18c-4.51 2-5-2-7-2"/>',
    "external": '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    "activity": '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
    "rocket": '<path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/>'
              '<path d="m12 15-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 '
              '2z"/><path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5"/>',
    "requirements": '<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 '
                    '2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="M9 12h6M9 16h6"/>',
    "design": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/>'
              '<rect x="8.5" y="14" width="7" height="7" rx="1"/><path d="M6.5 10v2h11v-2M12 12v2"/>',
    "refine": '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
    "code": '<path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/>',
    "tests": '<path d="M9 3h6M10 3v6.5L4.5 19a1.5 1.5 0 0 0 1.3 2.2h12.4a1.5 1.5 0 0 0 1.3-2.2L14 9.5V3"/>'
             '<path d="M7 15h10"/>',
    "deployment": '<path d="M12 2c3 2 5 5.5 5 9.5L15 16H9l-2-4.5C7 7.5 9 4 12 2z"/><circle cx="12" cy="9" r="2"/>'
                  '<path d="M9 16l-2 4 3-1M15 16l2 4-3-1"/>',
    "maintenance": '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.2L3 17.8V21h3.2l6.3-6.3a4 4 0 0 0 5.2-5.4l-2.5 2.5-2.4-.6-.6'
                   '-2.4z"/>',
    "review": '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
    "saved": '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/>'
             '<path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    "blank": '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>',
    "demo": '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/>'
            '<path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
    "package": '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/>',
    "cloud": '<path d="M7 18h10a4 4 0 0 0 .5-8 6 6 0 0 0-11.5 1.5A3.3 3.3 0 0 0 7 18z"/>',
    "history": '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 2"/>',
    "list": '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    "drift": '<circle cx="6" cy="6" r="3"/><circle cx="18" cy="18" r="3"/>'
             '<path d="M6 9v6a3 3 0 0 0 3 3h6M18 15V9a3 3 0 0 0-3-3H9"/>',
    "next": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "edit": '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    "terminal": '<path d="m4 17 6-5-6-5M12 19h8"/>',
    "run": '<path d="M7 4v16l13-8z"/>',
    # sidebar usage panel and P1
    "today": '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
    "calls": '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
    "tokens": '<path d="m12 3 9 4.5-9 4.5-9-4.5z"/><path d="m3 12 9 4.5 9-4.5M3 16.5 12 21l9-4.5"/>',
    "billed": '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6M9 16h3"/>',
    "replay": '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    "question": '<circle cx="12" cy="12" r="9"/><path d="M9.3 9.2a2.8 2.8 0 0 1 5.4 1c0 1.9-2.7 2.6-2.7 2.6"/>'
                '<path d="M12 17h.01"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    # P2/P3 design view: one icon per kind of design element, the rationale and the review/compare cards
    "cube": '<path d="M21 16V8a2 2 0 0 0-1-1.7l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.7l7 4a2 2 0 0 0 '
            '2 0l7-4a2 2 0 0 0 1-1.7z"/><path d="M3.3 7 12 12l8.7-5M12 22V12"/>',
    "network": '<rect x="16" y="16" width="6" height="6" rx="1"/><rect x="2" y="16" width="6" height="6" rx="1"/>'
               '<rect x="9" y="2" width="6" height="6" rx="1"/><path d="M5 16v-3a1 1 0 0 1 1-1h12a1 1 0 0 1 1 1v3M12 '
               '12V8"/>',
    "target": '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
    "user": '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    "layers": '<path d="M12.8 2.2a2 2 0 0 0-1.6 0L2.6 6.1a1 1 0 0 0 0 1.8l8.6 3.9a2 2 0 0 0 1.6 0l8.6-3.9a1 1 0 0 0 0-'
              '1.8z"/><path d="m22 17.6-9.2 4.2a2 2 0 0 1-1.6 0L2 17.6"/><path d="m22 12.6-9.2 4.2a2 2 0 0 1-1.6 0L2 '
              '12.6"/>',
    "server": '<rect x="2" y="2" width="20" height="8" rx="2"/><rect x="2" y="14" width="20" height="8" rx="2"/>'
              '<path d="M6 6h.01M6 18h.01"/>',
    "flow": '<rect x="3" y="3" width="8" height="8" rx="2"/><path d="M7 11v4a2 2 0 0 0 2 2h4"/>'
            '<rect x="13" y="13" width="8" height="8" rx="2"/>',
    "lightbulb": '<path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 '
                 '1.5 1.5 2.5"/><path d="M9 18h6M10 22h4"/>',
    "compare": '<path d="M8 3 4 7l4 4M4 7h16M16 21l4-4-4-4M20 17H4"/>',
    "close": '<path d="M18 6 6 18M6 6l12 12"/>',
    "info": '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
    # P4 code view: module states, files and traceability
    "check_circle": '<circle cx="12" cy="12" r="10"/><path d="m8 12 3 3 5-6"/>',
    "clock": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    "alert": '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>'
             '<path d="M12 9v4M12 17h.01"/>',
    "file": '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>',
    "trace": '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="12" r="3"/>'
             '<path d="M6 9v6M8.6 7.5l6.8 3M8.6 16.5l6.8-3"/>',
    "loader": '<path d="M12 2v4M12 18v4M4.9 4.9l2.8 2.8M16.2 16.2l2.8 2.8M2 12h4M18 12h4M4.9 19.1l2.8-2.8M16.2 7.8l2.8-2.8"/>',
}
# The Python language mark (two interlocking snakes, the official blue and yellow), drawn locally: no external image.
PYTHON_LOGO = ('<svg class="fa-lang-logo" viewBox="0 0 256 255" aria-hidden="true">'
               '<path fill="#3776AB" d="M126.9 0C62 0 66.1 28.1 66.1 28.1l.1 29.2h61.9v8.7H41.6S0 61.3 0 126.8c0 65.4 '
               '36.3 63.1 36.3 63.1h21.7v-30.4s-1.2-36.3 35.7-36.3h61.5s34.6.6 34.6-33.4V33.7S194.9 0 126.9 0zM92.8 '
               '19.7c6.2 0 11.1 5 11.1 11.1s-5 11.1-11.1 11.1-11.1-5-11.1-11.1 5-11.1 11.1-11.1z"/>'
               '<path fill="#FFD43B" d="M128.8 254.1c64.9 0 60.8-28.1 60.8-28.1l-.1-29.2h-61.9V188h86.5s41.6 4.7 41.6-'
               '60.8-36.3-63.1-36.3-63.1h-21.7v30.4s1.2 36.3-35.7 36.3h-61.5s-34.6-.6-34.6 33.4v56.2s-5.2 33.7 62.9 '
               '33.7zm34.1-19.7c-6.2 0-11.1-5-11.1-11.1s5-11.1 11.1-11.1 11.1 5 11.1 11.1-5 11.1-11.1 11.1z"/></svg>')


def language_icon(language: str) -> str:
    """The mark of a programming language: the Python logo for Python, a neutral file icon for any other."""
    return PYTHON_LOGO if language == "Python" else icon("file")
# Sidebar workflow icons, one per entry in order (24 x 24 line drawings, same stroke as ICONS): six entries,
# P2 and P3 share Design & Refinement (navigation.NAV_CODES), so there is no P3 row.
PHASE_ICONS: tuple[tuple[str, str], ...] = (
    ("P1", '<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 '
           '1-2-2V6a2 2 0 0 1 2-2h2"/><path d="M12 11h4M12 16h4M8 11h.01M8 16h.01"/>'),           # clipboard list
    ("P2", '<path d="M12.8 2.2a2 2 0 0 0-1.6 0L2.6 6.1a1 1 0 0 0 0 1.8l8.6 3.9a2 2 0 0 0 1.6 0l8.6-3.9a1 1 0 0 0 0-'
           '1.8z"/><path d="m22 17.6-9.2 4.2a2 2 0 0 1-1.6 0L2 17.6"/><path d="m22 12.6-9.2 4.2a2 2 0 0 1-1.6 0L2 '
           '12.6"/>'),                                                                                  # layers
    ("P4", '<path d="m18 16 4-4-4-4M6 8l-4 4 4 4M14.5 4l-5 16"/>'),                                   # code brackets
    ("P5", '<path d="M10 2v7.5a2 2 0 0 1-.2.9l-5.1 10.2a1 1 0 0 0 .9 1.4h12.8a1 1 0 0 0 .9-1.4l-5.1-10.2a2 2 0 0 '
           '1-.2-.9V2"/><path d="M8.5 2h7M7 16h10"/>'),                                               # flask
    ("P6", '<path d="M11 21.7a2 2 0 0 0 2 0l7-4a2 2 0 0 0 1-1.7V8a2 2 0 0 0-1-1.7l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 '
           '8v8a2 2 0 0 0 1 1.7z"/><path d="M12 22V12M3.3 7l7.7 4.7a2 2 0 0 0 2 0L20.7 7M7.5 4.3l9 5.1"/>'),  # package
    ("P7", '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.8-3.8a6 6 0 0 1-7.9 7.9l-6.9 6.9a2.1 2.1 0 0 '
           '1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9z"/>'),                                                   # wrench
)


def _svg_data_uri(body: str, stroke: str = "black") -> str:
    """A url() for CSS masks (the icon drawn with a black stroke: a mask uses only its shape), or with another
    stroke colour for a background image."""
    from urllib.parse import quote

    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{stroke}" stroke-width="2" '
           f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    return f'url("data:image/svg+xml,{quote(svg)}")'


def phase_icon_css() -> str:
    """Gives each sidebar phase row its icon, by position (P1 first), through the --fa-phase-icon variable that the
    row's p::before masks with. Two selectors per row, as in status_css: options as direct children of the group
    (label:nth-of-type) and options wrapped by Streamlit (:nth-child)."""
    base = f'{PHASE_NAV_SCOPE} [role="radiogroup"]'
    return "\n".join(f"{base} > label:nth-of-type({index}) p, {base} > :nth-child({index}) p "
                     f"{{ --fa-phase-icon: {_svg_data_uri(body)}; }}"
                     for index, (_code, body) in enumerate(PHASE_ICONS, start=1))


# Which icon (and tone) a card gets from its title, so every card of a kind looks the same without each caller
# choosing. First match wins; a title that matches nothing gets no icon.
CARD_ICONS: tuple[tuple[str, str, str], ...] = (
    ("P1 ", "requirements", ""), ("P2-P3 ", "layers", ""), ("P2 ", "design", ""), ("P3 ", "refine", ""), ("P4 ", "code", ""),
    ("P5 ", "tests", ""), ("P6 ", "deployment", ""), ("P7 ", "maintenance", ""),
    ("Review decision", "review", "review"), ("Next step", "next", "next"),
    ("Application with saved data", "saved", ""), ("Local deployment", "terminal", ""),
    ("Blank application", "blank", "blank"), ("Populated demo", "demo", "demo"),
    ("Portable package", "package", ""), ("Cloud publishing", "cloud", ""), ("Smoke test", "tests", ""),
    ("Test execution", "run", ""), ("Test run requested", "run", ""), ("Test revision", "edit", "review"),
    ("Requirement correction", "edit", "review"), ("Requirement change", "edit", "review"),
    ("Maintenance request", "maintenance", ""), ("Design / code drift", "drift", ""),
    ("Versions and releases", "history", ""), ("Request from chat", "edit", "review"),
    ("Review or change a design element", "edit", ""),
)


def icon(name: str) -> str:
    """An inline line icon (see ICONS), or "" for an unknown name."""
    body = ICONS.get(name)
    if body is None:
        return ""
    return ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            f'stroke-linejoin="round" aria-hidden="true">{body}</svg>')


def card_header(title: str, subtitle: str = "", state: str | None = None, detail: str = "",
                label: str | None = None, stacked: bool = False) -> str:
    """One header for every card: icon and title on the left, the status pill and version (detail) on the right,
    the subtitle below. The status used to sit inside the subtitle line, so it moved with the subtitle's length and
    wrapped onto its own line on some cards (December 2026 UI review).

    stacked=True (the P1 cards) puts title and subtitle in one text block beside a larger icon, so the icon centres
    on both lines, and closes the header with a hairline that separates it from the card's form."""
    name, tone = next(((n, t) for prefix, n, t in CARD_ICONS if title.startswith(prefix)), ("", ""))
    badge = f'<span class="fa-card-icon">{icon(name)}</span>' if name else ""
    status = (pill(state, label) if state else "") + (
        f'<span class="fa-card-version">{html.escape(detail)}</span>' if detail else "")
    right = f'<div class="fa-card-status">{status}</div>' if status else ""
    classes = "fa-card-head" + (f" fa-tone-{tone}" if tone else "") + (" fa-card-head-stacked" if stacked else "")
    sub = f'<div class="fa-card-sub">{html.escape(subtitle)}</div>' if subtitle else ""
    if stacked:
        return (f'<div class="{classes}"><div class="fa-card-lead">{badge}<div class="fa-card-text">'
                f'<div class="fa-card-title">{html.escape(title)}</div>{sub}</div></div>{right}</div>')
    head = (f'<div class="{classes}"><div class="fa-card-lead">{badge}'
            f'<div class="fa-card-title">{html.escape(title)}</div></div>{right}</div>')
    if sub and not badge:
        sub = sub.replace('class="fa-card-sub"', 'class="fa-card-sub fa-card-sub-flush"', 1)
    return head + sub


def tiles_html(tiles: list[tuple[str, str, str]]) -> str:
    """Summary tiles: (value, label, tone) with tone "", "good", "bad", "info" or "quiet"."""
    items = "".join(f'<div class="fa-tile{f" fa-tile-{tone}" if tone else ""}">'
                    f'<div class="fa-tile-value">{html.escape(value)}</div>'
                    f'<div class="fa-tile-label">{html.escape(label)}</div></div>' for value, label, tone in tiles)
    return f'<div class="fa-tiles">{items}</div>'


def steps_html(steps: list[str], current: int | None, stopped: str | None = None) -> str:
    """A lifecycle stepper: steps before `current` are done, `current` is highlighted, later ones are ahead. With
    `stopped` (e.g. "Cancelled"), the request left the path at `current`: that step is shown as stopped."""
    parts = []
    for index, step in enumerate(steps):
        if current is not None and index < current:
            cls = "fa-step fa-step-done"
        elif current is not None and index == current:
            cls = "fa-step fa-step-stopped" if stopped else "fa-step fa-step-current"
        else:
            cls = "fa-step"
        text = stopped if stopped and index == current else step
        parts.append(f'<li class="{cls}">{html.escape(text)}</li>')
    return f'<ol class="fa-steps" aria-label="Lifecycle">{"".join(parts)}</ol>'


def meta_chips(slug: str, baseline: int, llm_mode: str) -> str:
    """Compact top-bar metadata: workspace folder (brand-tinted), baseline and LLM mode, as a labelled list."""
    chips = [
        ("fa-chip fa-chip-brand", "Workspace", slug),
        ("fa-chip", "", f"baseline-{baseline}"),
        ("fa-chip", "LLM", llm_mode),
    ]
    items = "".join(
        f'<span class="{cls}" role="listitem">'
        + (f'<span class="fa-chip-key">{key}</span>' if key else "")
        + f"{html.escape(value)}</span>"
        for cls, key, value in chips
    )
    return f'<div class="fa-meta" role="list" aria-label="Workspace details">{items}</div>'


# The sidebar usage panel: (label, icon, what the figure counts). The figures are state.usage_today(): this
# workspace's model calls on the current UTC day (finagent/llm/events.summarize).
USAGE_ROWS: tuple[tuple[str, str, str], ...] = (
    ("API calls", "calls", "Model calls today in this workspace, live or replayed, including errors."),
    ("Live tokens", "tokens", "Tokens of today's live model calls (replayed calls are not counted)."),
    ("Billed", "billed", "Provider cost of today's live model calls, in USD."),
    ("Saved by replay", "replay", "Recorded cost of today's calls answered from saved recordings instead of the "
                                  "provider, in USD."),
)
USAGE_SCOPE = "This workspace · UTC"


def sidebar_footer(usage: tuple[int, int, float, float] | None = None, llm_mode: str | None = None) -> str:
    """Sidebar usage panel: a "Today" heading with its scope, then one row per figure (icon, label, value), values
    formatted as before (calls and tokens with thousands separators, amounts in USD to 4 decimals). A zero is drawn
    in a quieter colour (data-zero on its label), so an idle day reads as "nothing yet", not as a broken figure.
    With no workspace there is no usage; the LLM mode is shown instead, since the top-bar chips are not there."""
    if usage is None:
        mode = html.escape(llm_mode or "")
        return f'<div class="fa-footer">LLM mode: <b>{mode}</b></div>'
    calls, live_tokens, billed_usd, saved_usd = usage
    values = [(f"{calls:,}", calls == 0), (f"{live_tokens:,}", live_tokens == 0),
              (f"${billed_usd:.4f}", billed_usd == 0), (f"${saved_usd:.4f}", saved_usd == 0)]
    items = "".join(
        f'<dt title="{html.escape(meaning)}"{" data-zero" if zero else ""}>'
        f'<span class="fa-usage-icon">{icon(name)}</span>{label}</dt><dd>{value}</dd>'
        for (label, name, meaning), (value, zero) in zip(USAGE_ROWS, values))
    return (f'<div class="fa-footer fa-usage-card" role="group" aria-labelledby="fa-usage-title">'
            f'<div class="fa-usage-head"><div class="fa-usage-title" id="fa-usage-title">{icon("today")}Today</div>'
            f'<div class="fa-usage-scope">{USAGE_SCOPE}</div></div>'
            f'<dl class="fa-usage">{items}</dl></div>')


def brand_block() -> str:
    """Logo and product name for the top of the sidebar."""
    return (f'<div class="fa-brand">{logo_svg(36)}<div>'
            '<div class="fa-name">FinAgent Studio</div>'
            '<div class="fa-tag">Multi-agent engineering for finance</div></div></div>')
