"""Streamlit entry point of the Treasury Cash Position and 90-Day Forecast Dashboard (REQ-014, REQ-016, REQ-005)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import cast

import streamlit as st

from src.account_page import AccountPage
from src.account_repository import AccountRepository
from src.account_service import AccountService
from src.ar_import_page import ArImportPage
from src.ar_import_service import ArImportService
from src.ar_item_repository import ArItemRepository
from src.cash_position_page import CashPositionPage
from src.cash_position_service import CashPositionService
from src.database import Database
from src.forecast_page import ForecastPage
from src.forecast_service import ForecastService
from src.fx_rate import FxRate
from src.fx_service import FxService
from src.import_report import ImportReport
from src.mock_fx_rate_provider import MockFxRateProvider
from src.scheduled_flow_page import ScheduledFlowPage
from src.scheduled_flow_repository import ScheduledFlowRepository
from src.scheduled_flow_service import ScheduledFlowService
from src.validation_error import ValidationError
from src.value_parser import ValueParser

PRODUCT_NAME: str = "Treasury Cash Position and 90-Day Forecast Dashboard"
DATABASE_PATH: str = "treasury.db"

#: Date carried by the built-in fixtures; the mock provider re-stamps every served rate
#: with the as_of_date the user selected, so this value never reaches a conversion (REQ-005).
FIXTURE_BASE_DATE: date = date(2026, 1, 1)

#: Name of the source recorded on every fixture rate the running app serves (REQ-005).
FIXTURE_SOURCE: str = "mock"

NAVIGATION_OPTIONS: list[str] = [
    "Overview",
    "Accounts",
    "Scheduled flows",
    "AR import",
    "Forecast",
]

_BRAND_NAME: str = "Corporate Treasury"
_BRAND_TAGLINE: str = "Cash position & 90-day forecast"
_REPORTING_CURRENCY: str = "CHF"

_NAV_ICONS: dict[str, str] = {
    "Overview": ":material/space_dashboard:",
    "Accounts": ":material/account_balance:",
    "Scheduled flows": ":material/event_repeat:",
    "AR import": ":material/upload_file:",
    "Forecast": ":material/insights:",
}

_LOGO_SVG: str = (
    '<svg width="40" height="40" viewBox="0 0 40 40" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
    '<defs><linearGradient id="ctLogo" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0" stop-color="#10B981"/><stop offset="1" stop-color="#0E7490"/></linearGradient></defs>'
    '<rect width="40" height="40" rx="11" fill="url(#ctLogo)"/>'
    '<path d="M20 7.5 32 13.6H8Z" fill="#FFFFFF"/>'
    '<rect x="10.4" y="15.6" width="3.4" height="10.6" rx="1.2" fill="#FFFFFF"/>'
    '<rect x="18.3" y="15.6" width="3.4" height="10.6" rx="1.2" fill="#FFFFFF"/>'
    '<rect x="26.2" y="15.6" width="3.4" height="10.6" rx="1.2" fill="#FFFFFF"/>'
    '<rect x="7.5" y="28" width="25" height="3.6" rx="1.4" fill="#FFFFFF"/>'
    '<circle cx="31.5" cy="8.5" r="3.2" fill="#0B1F3A" stroke="#FFFFFF" stroke-width="1.4"/>'
    '</svg>'
)

#: One stylesheet for the whole product: navy, emerald and teal on a light slate canvas.
_THEME_CSS: str = """<style>
:root { --ct-navy:#0B1F3A; --ct-navy-2:#123056; --ct-teal:#0D9488; --ct-teal-d:#0F766E; --ct-emerald:#10B981;
        --ct-ink:#0B1F3A; --ct-muted:#5B6B7F; --ct-line:#E3E8F0; --ct-canvas:#F3F6FA; }
.stApp { background: var(--ct-canvas); }
header[data-testid="stHeader"] { background: transparent; }
[data-testid="stAppDeployButton"] { display: none; }
.block-container { padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1360px; }
h1, h2, h3 { color: var(--ct-ink); letter-spacing: -0.2px; }

/* sidebar: navy rail with the brand, the reporting date, navigation and reference rates */
section[data-testid="stSidebar"] { background: linear-gradient(180deg, #0B1F3A 0%, #0F2A4C 100%); }
section[data-testid="stSidebar"] > div { background: transparent; }
section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p,
section[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p { color: #DCE6F2; }
section[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p { font-size: 0.72rem; font-weight: 700;
    letter-spacing: 0.8px; text-transform: uppercase; color: #8FA6C1; }
section[data-testid="stSidebar"] [data-testid="stTooltipIcon"] svg { color: #8FA6C1; }
section[data-testid="stSidebar"] [data-testid="stDateInputField"] { background: #FFFFFF; border-radius: 10px; }
section[data-testid="stSidebar"] [data-testid="stDateInputField"] span { color: #0B1F3A; }
section[data-testid="stSidebar"] .stElementContainer:has([data-testid="stRadio"]),
section[data-testid="stSidebar"] [data-testid="stRadio"],
section[data-testid="stSidebar"] [data-testid="stRadio"] div:has(> label[data-testid="stRadioOption"]),
section[data-testid="stSidebar"] [data-testid="stRadio"] div:has(> div > label[data-testid="stRadioOption"]) {
    width: 100% !important; align-items: stretch !important; }
section[data-testid="stSidebar"] div[role="radiogroup"] { gap: 2px; display: flex; flex-direction: column; width: 100%; }
section[data-testid="stSidebar"] label[data-testid="stRadioOption"] { width: 100% !important; box-sizing: border-box;
    padding: 9px 12px; margin: 0; border-radius: 10px; transition: background 0.15s ease; }
section[data-testid="stSidebar"] label[data-testid="stRadioOption"] > div > div:first-child { display: none; }
section[data-testid="stSidebar"] label[data-testid="stRadioOption"] p { font-size: 0.95rem; font-weight: 500; color: #C9D6E6; }
section[data-testid="stSidebar"] label[data-testid="stRadioOption"]:hover { background: rgba(255,255,255,0.06); }
section[data-testid="stSidebar"] label[data-testid="stRadioOption"][data-selected="true"] {
    background: rgba(16,185,129,0.16); box-shadow: inset 3px 0 0 #10B981; }
section[data-testid="stSidebar"] label[data-testid="stRadioOption"][data-selected="true"] p { color: #FFFFFF; font-weight: 700; }
.ct-brand { display: flex; align-items: center; gap: 12px; padding: 0 0 18px 0; margin-bottom: 18px;
    border-bottom: 1px solid rgba(255,255,255,0.12); }
.ct-brand-name { color: #FFFFFF; font-size: 1.12rem; font-weight: 800; letter-spacing: 0.1px; line-height: 1.15; }
.ct-brand-sub { color: #8FA6C1; font-size: 0.76rem; margin-top: 2px; }
.ct-side-title { color: #8FA6C1; font-size: 0.72rem; font-weight: 700; letter-spacing: 0.8px;
    text-transform: uppercase; margin: 18px 0 8px 0; }
.ct-rates { background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.10); border-radius: 12px;
    padding: 10px 12px; }
.ct-rate { display: flex; justify-content: space-between; color: #E6EDF5; font-size: 0.86rem; padding: 3px 0;
    font-variant-numeric: tabular-nums; }
.ct-rate span:first-child { color: #9FB3C8; }
.ct-side-note { color: #7F95AF; font-size: 0.74rem; margin-top: 8px; line-height: 1.4; }

/* top bar and page titles */
.ct-topbar { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 14px;
    flex-wrap: wrap; }
.ct-crumb { color: var(--ct-muted); font-size: 0.78rem; font-weight: 700; letter-spacing: 0.8px; text-transform: uppercase; }
.ct-crumb b { color: var(--ct-teal); }
.ct-chips { display: flex; gap: 8px; flex-wrap: wrap; }
.ct-chip { display: inline-flex; align-items: center; gap: 6px; background: #FFFFFF; border: 1px solid var(--ct-line);
    border-radius: 999px; padding: 5px 12px; font-size: 0.8rem; color: var(--ct-ink); white-space: nowrap; }
.ct-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--ct-emerald); display: inline-block; }
.ct-title { font-size: 1.9rem; font-weight: 800; color: var(--ct-ink); margin: 0; line-height: 1.15; letter-spacing: -0.4px; }
.ct-sub { color: var(--ct-muted); font-size: 0.95rem; margin: 6px 0 20px 0; }
.ct-section { font-size: 1.08rem; font-weight: 700; color: var(--ct-ink); margin: 6px 0 2px 0; }
.ct-section-sub { font-size: 0.85rem; color: var(--ct-muted); margin: 0 0 12px 0; }

/* KPI cards */
.ct-kpi { background: #FFFFFF; border: 1px solid var(--ct-line); border-radius: 14px; padding: 16px 18px; height: 100%;
    margin-bottom: 14px;
    box-shadow: 0 1px 2px rgba(11,31,58,0.04), 0 8px 18px rgba(11,31,58,0.05); min-height: 118px; }
.ct-kpi-label { font-size: 0.74rem; text-transform: uppercase; letter-spacing: 0.7px; color: var(--ct-muted); font-weight: 700; }
.ct-kpi-value { font-size: 1.62rem; font-weight: 800; color: var(--ct-ink); margin-top: 8px; line-height: 1.1;
    font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ct-kpi-unit { font-size: 0.82rem; font-weight: 700; color: var(--ct-muted); margin-left: 5px; }
.ct-kpi-foot { font-size: 0.8rem; color: var(--ct-muted); margin-top: 8px; }
.ct-kpi-hero { background: linear-gradient(135deg, #0B1F3A 0%, #123B5E 62%, #0E7490 100%); border: none; }
.ct-kpi-hero .ct-kpi-label { color: #9FC3D9; }
.ct-kpi-hero .ct-kpi-value { color: #FFFFFF; }
.ct-kpi-hero .ct-kpi-unit { color: #9FC3D9; }
.ct-kpi-hero .ct-kpi-foot { color: #BFD6E6; }
.ct-kpi-warn { border-color: #F2C66D; background: #FFFBF0; }
.ct-kpi-crit { border-color: #F3B1B1; background: #FFF6F6; }
.ct-kpi-good .ct-kpi-value { color: #047857; }
.ct-kpi-warn .ct-kpi-value { color: #B45309; }
.ct-kpi-crit .ct-kpi-value { color: #B91C1C; }

/* badges, status pills, alerts */
.ct-badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 0.74rem; font-weight: 700;
    white-space: nowrap; }
.ct-badge-good { background: #D1FAE5; color: #065F46; }
.ct-badge-warn { background: #FEF3C7; color: #92400E; }
.ct-badge-crit { background: #FEE2E2; color: #991B1B; }
.ct-badge-info { background: #E0F2FE; color: #075985; }
.ct-badge-navy { background: #E7EEF7; color: #0B1F3A; }
.ct-alert { display: flex; gap: 14px; align-items: flex-start; border-radius: 14px; padding: 14px 18px;
    border: 1px solid; margin: 0 0 18px 0; }
.ct-alert-icon { flex: 0 0 30px; height: 30px; border-radius: 50%; display: flex; align-items: center;
    justify-content: center; font-weight: 800; color: #FFFFFF; font-size: 0.95rem; }
.ct-alert-title { font-weight: 800; font-size: 0.98rem; margin-bottom: 2px; }
.ct-alert-body { font-size: 0.88rem; line-height: 1.45; }
.ct-alert-warn { background: #FFF8EA; border-color: #F2C66D; color: #7C4A03; }
.ct-alert-warn .ct-alert-icon { background: #D97706; }
.ct-alert-crit { background: #FEF2F2; border-color: #F3B1B1; color: #7F1D1D; }
.ct-alert-crit .ct-alert-icon { background: #DC2626; }
.ct-alert-good { background: #ECFDF5; border-color: #9FDFC4; color: #065F46; }
.ct-alert-good .ct-alert-icon { background: #059669; }
.ct-alert-info { background: #F0F7FF; border-color: #BBD7F5; color: #0B3B66; }
.ct-alert-info .ct-alert-icon { background: #0E7490; }

/* currency exposure rows */
.ct-ccy { display: flex; align-items: center; gap: 14px; padding: 11px 0; border-bottom: 1px solid #EEF2F7; }
.ct-ccy:last-child { border-bottom: none; }
.ct-ccy-code { flex: 0 0 44px; height: 34px; border-radius: 9px; display: flex; align-items: center; justify-content: center;
    color: #FFFFFF; font-weight: 800; font-size: 0.8rem; letter-spacing: 0.4px; }
.ct-ccy-main { flex: 1; min-width: 0; }
.ct-ccy-top { display: flex; justify-content: space-between; gap: 8px; font-variant-numeric: tabular-nums; }
.ct-ccy-native { color: var(--ct-ink); font-weight: 700; font-size: 0.95rem; white-space: nowrap; }
.ct-ccy-chf { color: var(--ct-muted); font-size: 0.85rem; white-space: nowrap; }
.ct-ccy-meta { color: var(--ct-muted); font-size: 0.76rem; margin-top: 3px; display: flex; justify-content: space-between; }
.ct-bar { height: 6px; background: #EEF2F7; border-radius: 999px; overflow: hidden; margin-top: 6px; }
.ct-bar > span { display: block; height: 100%; border-radius: 999px; }

/* panels, forms, tables, tabs and buttons */
[class*="st-key-ct_panel"] { background: #FFFFFF; border: 1px solid var(--ct-line) !important; border-radius: 16px !important;
    box-shadow: 0 1px 2px rgba(11,31,58,0.04), 0 8px 18px rgba(11,31,58,0.05); padding: 18px 20px 14px 20px; }
[data-testid="stForm"] { background: #FFFFFF; border: 1px solid var(--ct-line); border-radius: 14px; padding: 18px 20px; }
[class*="st-key-ct_panel"] [data-testid="stForm"] { border: none; padding: 0; background: transparent; }
[data-testid="stDataFrame"] { border: 1px solid var(--ct-line); border-radius: 12px; overflow: hidden; background: #FFFFFF; }
[data-testid="stVegaLiteChart"] { background: #FFFFFF; }
button[data-testid="stBaseButton-primary"], button[data-testid="stBaseButton-primaryFormSubmit"] {
    background: #0D9488; border-color: #0D9488; color: #FFFFFF; font-weight: 700; border-radius: 10px; }
button[data-testid="stBaseButton-primary"]:hover, button[data-testid="stBaseButton-primaryFormSubmit"]:hover {
    background: #0F766E; border-color: #0F766E; color: #FFFFFF; }
button[data-testid="stBaseButton-secondary"], button[data-testid="stBaseButton-secondaryFormSubmit"] {
    border-radius: 10px; border-color: #CBD5E1; color: #0B1F3A; font-weight: 600; }
button[data-testid="stBaseButton-secondary"]:hover, button[data-testid="stBaseButton-secondaryFormSubmit"]:hover {
    border-color: #0D9488; color: #0D9488; }
[data-baseweb="input"], [data-baseweb="select"] > div, [data-testid="stDateInputField"] { border-radius: 10px; }
[data-baseweb="input"]:focus-within, [data-baseweb="select"] > div:focus-within { border-color: #0D9488 !important; }
.stTabs [data-baseweb="tab-list"] { gap: 6px; border-bottom: 1px solid var(--ct-line); }
.stTabs [data-baseweb="tab"] { padding: 8px 14px; border-radius: 10px 10px 0 0; font-weight: 600; }
.stTabs [aria-selected="true"] { color: #0D9488; }
.stTabs [data-baseweb="tab-highlight"], .stTabs .react-aria-SelectionIndicator { background-color: #0D9488 !important; }
[data-testid="stMain"] label[data-testid="stRadioOption"][data-selected="true"] > div > div:first-child {
    background-color: #0D9488 !important; border-color: #0D9488 !important; }
[data-testid="stCheckbox"] label[data-selected="true"] > div:first-of-type {
    background-color: #0D9488 !important; border-color: #0D9488 !important; }
.ct-kpi-compact .ct-kpi-value { font-size: 1.32rem; }
.st-key-ct_panel_delay [data-testid="stHorizontalBlock"] [data-testid="stHorizontalBlock"] button {
    padding-left: 4px; padding-right: 4px; min-width: 0; white-space: nowrap; }
[data-testid="stAlert"] { border-radius: 12px; }
[data-testid="stFileUploaderDropzone"] { border-radius: 12px; background: #F7FAFC; border: 1.5px dashed #B8C6D8; }
.ct-empty { text-align: center; padding: 34px 20px; background: #FFFFFF; border: 1.5px dashed #C9D5E3;
    border-radius: 16px; color: var(--ct-muted); }
.ct-empty-title { color: var(--ct-ink); font-weight: 800; font-size: 1.05rem; margin: 8px 0 4px 0; }
.ct-empty-icon { width: 46px; height: 46px; border-radius: 12px; margin: 0 auto; display: flex; align-items: center;
    justify-content: center; background: #E6F6F3; color: #0D9488; font-size: 1.4rem; font-weight: 800; }
.ct-cols { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0 10px 0; }
.ct-code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.8rem; background: #EEF3F8;
    color: #0B1F3A; padding: 3px 8px; border-radius: 7px; }
.ct-kv { display: flex; justify-content: space-between; font-size: 0.86rem; padding: 6px 0; border-bottom: 1px solid #EEF2F7;
    color: var(--ct-ink); font-variant-numeric: tabular-nums; }
.ct-kv:last-child { border-bottom: none; }
.ct-kv span:first-child { color: var(--ct-muted); }
</style>"""


def default_fixture_rates() -> list[FxRate]:
    """Returns a fresh list of the fixture rates EUR/CHF 0.9412, USD/CHF 0.8815 and MXN/CHF 0.0440 (REQ-005).

    These are the fixed rates the running application serves for every as_of_date the
    user selects, so EUR, USD and MXN amounts can be converted on any date.
    """
    return [
        FxRate(
            pair="EUR/CHF",
            rate=Decimal("0.9412"),
            effective_date=FIXTURE_BASE_DATE,
            source=FIXTURE_SOURCE,
        ),
        FxRate(
            pair="USD/CHF",
            rate=Decimal("0.8815"),
            effective_date=FIXTURE_BASE_DATE,
            source=FIXTURE_SOURCE,
        ),
        FxRate(
            pair="MXN/CHF",
            rate=Decimal("0.0440"),
            effective_date=FIXTURE_BASE_DATE,
            source=FIXTURE_SOURCE,
        ),
    ]


class App:
    """Single Streamlit entry class that wires the services once and navigates the dashboard sections (REQ-014, REQ-016)."""

    account_service: AccountService
    flow_service: ScheduledFlowService
    ar_import_service: ArImportService
    cash_position_service: CashPositionService
    forecast_service: ForecastService

    def __init__(self) -> None:
        """Create the application and wire its repositories and services without drawing anything (REQ-014, REQ-016)."""
        services = self.build_services()
        self.account_service = cast(AccountService, services["account_service"])
        self.flow_service = cast(ScheduledFlowService, services["flow_service"])
        self.ar_import_service = cast(ArImportService, services["ar_import_service"])
        self.cash_position_service = cast(
            CashPositionService, services["cash_position_service"]
        )
        self.forecast_service = cast(ForecastService, services["forecast_service"])

    def build_services(self) -> dict[str, object]:
        """Returns the wired repositories and services keyed by name, without drawing anything (REQ-016, REQ-014, REQ-005).

        The default FX provider is a MockFxRateProvider constructed with the three
        fixture FxRate entries EUR/CHF 0.9412, USD/CHF 0.8815 and MXN/CHF 0.0440
        (source 'mock') and handed to FxService, so the running app converts EUR, USD
        and MXN for every as_of_date the user selects.
        """
        database = Database(DATABASE_PATH)
        database.initialize_schema()

        account_repository = AccountRepository(database)
        flow_repository = ScheduledFlowRepository(database)
        ar_item_repository = ArItemRepository(database)
        value_parser = ValueParser()

        fixture_rates: list[FxRate] = default_fixture_rates()
        fx_service = FxService(MockFxRateProvider(fixture_rates))

        account_service = AccountService(account_repository, value_parser)
        flow_service = ScheduledFlowService(
            flow_repository, account_repository, value_parser
        )
        ar_import_service = ArImportService(ar_item_repository, value_parser)
        cash_position_service = CashPositionService(account_repository, fx_service)
        forecast_service = ForecastService(
            account_repository, ar_item_repository, flow_repository, fx_service
        )

        return {
            "database": database,
            "account_repository": account_repository,
            "flow_repository": flow_repository,
            "ar_item_repository": ar_item_repository,
            "value_parser": value_parser,
            "fx_service": fx_service,
            "account_service": account_service,
            "flow_service": flow_service,
            "ar_import_service": ar_import_service,
            "cash_position_service": cash_position_service,
            "forecast_service": forecast_service,
        }

    def select_as_of_date(self) -> date:
        """Returns the as_of_date the user selected in the dashboard (REQ-016)."""
        selected = st.sidebar.date_input(
            "As-of date",
            value=date.today(),
            key="as_of_date",
            help="Every figure on every page is computed as of this date.",
        )
        if isinstance(selected, date):
            return selected
        return date.today()

    def run(self) -> None:
        """Builds the services and navigates from the overview to the account, flow, import and forecast pages (REQ-016, REQ-014)."""
        st.set_page_config(
            page_title=PRODUCT_NAME, page_icon=":material/account_balance:", layout="wide"
        )

        services = self.build_services()
        self.account_service = cast(AccountService, services["account_service"])
        self.flow_service = cast(ScheduledFlowService, services["flow_service"])
        self.ar_import_service = cast(ArImportService, services["ar_import_service"])
        self.cash_position_service = cast(
            CashPositionService, services["cash_position_service"]
        )
        self.forecast_service = cast(ForecastService, services["forecast_service"])

        st.markdown(_THEME_CSS, unsafe_allow_html=True)
        self._render_brand()
        as_of_date = self.select_as_of_date()
        section = st.sidebar.radio(
            "Navigation",
            options=NAVIGATION_OPTIONS,
            index=0,
            format_func=lambda option: f"{_NAV_ICONS.get(option, '')} {option}".strip(),
        )
        self._render_reference_rates()
        self._render_top_bar(section, as_of_date)

        if section == "Overview":
            overview = self.cash_position_service.get_overview(as_of_date)
            CashPositionPage(self.cash_position_service).render(overview)
        elif section == "Accounts":
            accounts = self.account_service.list_accounts()
            AccountPage(self.account_service).render(accounts)
        elif section == "Scheduled flows":
            flows = self.flow_service.list_flows()
            ScheduledFlowPage(self.flow_service).render(flows)
        elif section == "AR import":
            stored_report = st.session_state.get("ar_import_report")
            report = (
                stored_report
                if isinstance(stored_report, ImportReport)
                else ImportReport(imported_count=0, rejected_rows=[])
            )
            ArImportPage(self.ar_import_service).render(report)
        else:
            try:
                result = self.forecast_service.generate_forecast(as_of_date)
            except ValidationError as error:
                st.error(error.message)
                st.info(
                    "Please correct the scheduled flows or add the missing FX rate, "
                    "then open the forecast again."
                )
            else:
                ForecastPage(self.forecast_service).render(result)

    def _render_brand(self) -> None:
        """Draws the product logo, name and tagline at the top of the sidebar (REQ-016)."""
        st.sidebar.markdown(
            f'<div class="ct-brand">{_LOGO_SVG}<div><div class="ct-brand-name">{_BRAND_NAME}</div>'
            f'<div class="ct-brand-sub">{_BRAND_TAGLINE}</div></div></div>',
            unsafe_allow_html=True,
        )

    def _render_reference_rates(self) -> None:
        """Lists the FX rates the running app converts with, so every CHF figure can be traced (REQ-005)."""
        rows = "".join(
            f'<div class="ct-rate"><span>{rate.pair}</span><span>{rate.rate:.4f}</span></div>'
            for rate in default_fixture_rates()
        )
        st.sidebar.markdown(
            '<div class="ct-side-title">FX rates to CHF</div>'
            f'<div class="ct-rates">{rows}</div>'
            f'<div class="ct-side-note">Fixed reference rates (source: {FIXTURE_SOURCE}), applied on every '
            "reporting date. Single-user local workspace; data is stored on this computer.</div>",
            unsafe_allow_html=True,
        )

    def _render_top_bar(self, section: str, as_of_date: date) -> None:
        """Draws the breadcrumb and the reporting-date and currency chips above every page (REQ-016)."""
        st.markdown(
            f'<div class="ct-topbar"><div class="ct-crumb">{_BRAND_NAME} &nbsp;/&nbsp; <b>{section}</b></div>'
            '<div class="ct-chips">'
            f'<span class="ct-chip"><span class="ct-dot"></span>As of {as_of_date.strftime("%d %b %Y")}</span>'
            f'<span class="ct-chip">Reporting currency {_REPORTING_CURRENCY}</span>'
            "</div></div>",
            unsafe_allow_html=True,
        )


def main() -> None:
    """Create the application and start the dashboard (REQ-014, REQ-016)."""
    app = App()
    app.run()


if __name__ == "__main__":
    main()
