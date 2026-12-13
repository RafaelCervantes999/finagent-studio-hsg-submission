'''Application shell for the Global Accounts Receivable Manager.

Implements REQ-020 (dashboard), REQ-021 (local persistence) and REQ-027
(single-user operation) by wiring the object graph, injecting the branded
theme and providing the one sidebar as-of date shared by every page.
'''

from __future__ import annotations

from datetime import date

import streamlit as st

from src.aging_service import AgingService
from src.client_repository import ClientRepository
from src.client_service import ClientService
from src.client_view import ClientView
from src.dashboard_service import DashboardService
from src.exchange_rate_repository import ExchangeRateRepository
from src.fx_rate_service import FxRateService
from src.invoice_repository import InvoiceRepository
from src.invoice_service import InvoiceService
from src.invoice_view import InvoiceView
from src.json_store import JsonStore
from src.payment_service import PaymentService
from src.payment_view import PaymentView
from src.rate_view import RateView
from src.report_view import ReportView
from src.validation_error import ValidationError


DATA_FILE_PATH: str = 'data/global_ar_data.json'

_LOGO_SVG: str = (
    '<svg width="36" height="36" viewBox="0 0 36 36" '
    'xmlns="http://www.w3.org/2000/svg" role="img" '
    'aria-label="Global AR Manager logo">'
    '<rect x="0" y="0" width="36" height="36" rx="9" fill="#0B1F3A"/>'
    '<rect x="8" y="19" width="4" height="9" rx="1.5" fill="#0D9488"/>'
    '<rect x="16" y="13" width="4" height="15" rx="1.5" fill="#14B8A6"/>'
    '<rect x="24" y="8" width="4" height="20" rx="1.5" fill="#5EEAD4"/>'
    '</svg>'
)

_BRAND_HEADER_HTML: str = (
    '<div class="gar-brand">'
    + _LOGO_SVG
    + '<div class="gar-brand-text">'
    '<span class="gar-brand-name">Global AR Manager</span>'
    '<span class="gar-brand-sub">Single-user local receivables management</span>'
    '</div>'
    '</div>'
)

_THEME_CSS: str = (
    '<style>'
    '.stApp { background-color: #F4F6F9; }'
    '.block-container { padding-top: 2.0rem; padding-bottom: 2.5rem; }'
    'section[data-testid="stSidebar"] { background-color: #0B1F3A; }'
    'section[data-testid="stSidebar"] > div { background-color: #0B1F3A; }'
    'section[data-testid="stSidebar"] p,'
    'section[data-testid="stSidebar"] label,'
    'section[data-testid="stSidebar"] span { color: #E6EDF5; }'
    'section[data-testid="stSidebar"] [data-testid="stDateInputField"] span { color: #0B1F3A; }'
    'section[data-testid="stSidebar"] label[data-testid="stRadioOption"][data-selected="true"] > div > div:first-child { background-color: #0D9488 !important; border-color: #0D9488 !important; }'
    'section[data-testid="stSidebar"] input { color: #0B1F3A; }'
    'section[data-testid="stSidebar"] .gar-brand-name { color: #FFFFFF; }'
    'section[data-testid="stSidebar"] .gar-brand-sub { color: #9FB3C8; }'
    '.gar-brand { display: flex; align-items: center; gap: 10px; '
    'padding: 4px 0 14px 0; border-bottom: 1px solid rgba(255,255,255,0.14); '
    'margin-bottom: 16px; }'
    '.gar-brand-text { display: flex; flex-direction: column; line-height: 1.2; }'
    '.gar-brand-name { color: #FFFFFF; font-size: 1.05rem; font-weight: 700; '
    'letter-spacing: 0.2px; }'
    '.gar-brand-sub { color: #9FB3C8; font-size: 0.72rem; }'
    '.gar-card { background: #FFFFFF; border-radius: 12px; '
    'box-shadow: 0 1px 3px rgba(11,31,58,0.08), 0 8px 20px rgba(11,31,58,0.06); '
    'padding: 16px 18px; margin-bottom: 14px; }'
    '.gar-kpi-label { color: #5B6B7F; font-size: 0.76rem; '
    'text-transform: uppercase; letter-spacing: 0.6px; margin: 0; }'
    '.gar-kpi-value { color: #0B1F3A; font-size: 1.5rem; font-weight: 700; '
    'margin: 6px 0 0 0; }'
    '.gar-kpi-delta { color: #0D9488; font-size: 0.8rem; margin: 4px 0 0 0; }'
    '.gar-section-title { color: #0B1F3A; font-size: 1.0rem; font-weight: 700; '
    'margin: 4px 0 10px 0; }'
    '.gar-badge { display: inline-block; padding: 2px 9px; '
    'border-radius: 999px; font-size: 0.74rem; font-weight: 600; }'
    'div[data-testid="stMetric"] { background: #FFFFFF; border-radius: 12px; '
    'box-shadow: 0 1px 3px rgba(11,31,58,0.08), 0 8px 20px rgba(11,31,58,0.06); '
    'padding: 14px 16px; }'
    'div[data-testid="stMetricLabel"] p { color: #5B6B7F; font-size: 0.78rem; '
    'text-transform: uppercase; letter-spacing: 0.6px; }'
    'div[data-testid="stMetricValue"] { color: #0B1F3A; }'
    'h1, h2, h3 { color: #0B1F3A; }'
    'div[data-testid="stExpander"] { background: #FFFFFF; border-radius: 12px; '
    'box-shadow: 0 1px 3px rgba(11,31,58,0.08); }'
    '.stTabs [data-baseweb="tab-list"] { gap: 6px; }'
    '.stTabs [data-baseweb="tab"] { border-radius: 8px 8px 0 0; }'
    '</style>'
)


class AppShell:
    '''Single entry point that builds the application and owns the as-of date.

    Implements REQ-020, REQ-021 and REQ-027.
    '''

    json_store: JsonStore
    client_repository: ClientRepository
    invoice_repository: InvoiceRepository
    exchange_rate_repository: ExchangeRateRepository
    client_service: ClientService
    invoice_service: InvoiceService
    payment_service: PaymentService
    fx_rate_service: FxRateService
    aging_service: AgingService
    dashboard_service: DashboardService
    client_view: ClientView
    invoice_view: InvoiceView
    payment_view: PaymentView
    rate_view: RateView
    report_view: ReportView
    as_of_date: date
    _page: str

    def __init__(self) -> None:
        '''Create the application shell (REQ-020, REQ-021, REQ-027).'''
        # The object graph is built in run() so that the as-of date is known
        # before the views are created.

    def run(self) -> None:
        '''Wire the application and render the selected page (REQ-020, REQ-027).

        The as-of date is chosen once in the sidebar and passed to every page
        that needs it. No login is requested (REQ-027).
        '''
        st.set_page_config(
            page_title='Global Accounts Receivable Manager',
            page_icon='💳',
            layout='wide',
        )

        st.markdown(_THEME_CSS, unsafe_allow_html=True)

        self._build_services()
        self._render_sidebar()
        self._render_page()

    def _build_services(self) -> None:
        '''Build the repositories, services and views (REQ-020, REQ-021).'''
        self.json_store = JsonStore(DATA_FILE_PATH)
        self.client_repository = ClientRepository(self.json_store)
        self.invoice_repository = InvoiceRepository(self.json_store)
        self.exchange_rate_repository = ExchangeRateRepository(self.json_store)

        self.fx_rate_service = FxRateService(
            self.exchange_rate_repository,
            self.invoice_repository,
        )
        self.client_service = ClientService(
            self.client_repository,
            self.invoice_repository,
        )
        self.invoice_service = InvoiceService(
            self.invoice_repository,
            self.client_repository,
            self.fx_rate_service,
        )
        self.payment_service = PaymentService(self.invoice_repository)
        self.aging_service = AgingService(
            self.invoice_repository,
            self.client_repository,
        )
        self.dashboard_service = DashboardService(self.invoice_repository)

    def _render_sidebar(self) -> None:
        '''Render the sidebar with the as-of date and navigation (REQ-020, REQ-027).'''
        st.sidebar.markdown(_BRAND_HEADER_HTML, unsafe_allow_html=True)

        selected_date = st.sidebar.date_input(
            'As-of date',
            key='as_of_date',
        )
        if isinstance(selected_date, date):
            self.as_of_date = selected_date
        else:
            self.as_of_date = date.today()

        self.client_view = ClientView(self.client_service)
        self.invoice_view = InvoiceView(self.invoice_service, self.as_of_date)
        self.payment_view = PaymentView(self.payment_service)
        self.rate_view = RateView(self.fx_rate_service)
        self.report_view = ReportView(
            self.aging_service,
            self.dashboard_service,
        )

        self._page = st.sidebar.radio(
            'Navigation',
            [
                'Dashboard',
                'Clients',
                'Invoices',
                'Payments',
                'Exchange Rates',
                'Overdue Invoices',
                'Aging Report',
                'Export Aging CSV',
            ],
            key='navigation',
        )

    def _render_page(self) -> None:
        '''Render the page selected in the sidebar (REQ-020, REQ-027).'''
        try:
            if self._page == 'Dashboard':
                self.report_view.render_dashboard(self.as_of_date)
            elif self._page == 'Clients':
                self.client_view.render_client_list()
            elif self._page == 'Invoices':
                search = st.sidebar.text_input(
                    'Search invoices by number or client',
                    key='invoice_search',
                )
                self.invoice_view.render_invoice_list(search)
            elif self._page == 'Payments':
                self.payment_view.render(self.as_of_date)
            elif self._page == 'Exchange Rates':
                self.rate_view.render_rate_list()
            elif self._page == 'Overdue Invoices':
                self.report_view.render_overdue(self.as_of_date)
            elif self._page == 'Aging Report':
                self.report_view.render_aging(self.as_of_date)
            elif self._page == 'Export Aging CSV':
                self.report_view.download_csv(self.as_of_date)
        except ValidationError as exc:
            st.error(exc.message)


if __name__ == '__main__':
    AppShell().run()
