"""Streamlit entry point of the Treasury Cash Position and 90-Day Forecast Dashboard (REQ-014, REQ-016)."""

from __future__ import annotations

from datetime import date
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

NAVIGATION_OPTIONS: list[str] = [
    "Overview",
    "Accounts",
    "Scheduled flows",
    "AR import",
    "Forecast",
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
        """Returns the wired repositories and services keyed by name, without drawing anything (REQ-014, REQ-016)."""
        database = Database(DATABASE_PATH)
        database.initialize_schema()

        account_repository = AccountRepository(database)
        flow_repository = ScheduledFlowRepository(database)
        ar_item_repository = ArItemRepository(database)
        value_parser = ValueParser()
        fx_service = FxService(MockFxRateProvider())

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
        """Builds the services and navigates from the overview to the account, flow, import and forecast pages (REQ-014, REQ-016)."""
        st.set_page_config(page_title=PRODUCT_NAME, layout="wide")

        services = self.build_services()
        self.account_service = cast(AccountService, services["account_service"])
        self.flow_service = cast(ScheduledFlowService, services["flow_service"])
        self.ar_import_service = cast(ArImportService, services["ar_import_service"])
        self.cash_position_service = cast(
            CashPositionService, services["cash_position_service"]
        )
        self.forecast_service = cast(ForecastService, services["forecast_service"])

        st.sidebar.title(PRODUCT_NAME)
        st.sidebar.caption("Single-user local treasury dashboard.")
        as_of_date = self.select_as_of_date()
        section = st.sidebar.radio("Section", options=NAVIGATION_OPTIONS, index=0)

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
                st.error(str(error))
                st.info(
                    "Please correct the scheduled flows or add the missing FX rate, "
                    "then open the forecast again."
                )
            else:
                ForecastPage(self.forecast_service).render(result)


def main() -> None:
    """Create the application and start the dashboard (REQ-014, REQ-016)."""
    app = App()
    app.run()


if __name__ == "__main__":
    main()
