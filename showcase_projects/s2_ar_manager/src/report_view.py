"""Reporting screens for the Global Accounts Receivable Manager.

Implements REQ-017 (overdue list), REQ-018 (aging report), REQ-019 (aging CSV
export) and REQ-020 (dashboard).
"""

from __future__ import annotations

import html
from datetime import date
from decimal import Decimal

import streamlit as st

from src.aging_bucket import AgingBucket
from src.aging_report import AgingReport
from src.aging_service import AgingService
from src.dashboard_service import DashboardService
from src.dashboard_summary import DashboardSummary
from src.invoice import Invoice
from src.invoice_status import InvoiceStatus
from src.money import Money
from src.validation_error import ValidationError


_BUCKET_LABELS: dict[AgingBucket, str] = {
    AgingBucket.CURRENT: "Current",
    AgingBucket.DAYS_1_30: "1-30 days",
    AgingBucket.DAYS_31_60: "31-60 days",
    AgingBucket.DAYS_61_90: "61-90 days",
    AgingBucket.OVER_90: "Over 90 days",
}

_BUCKET_BADGES: dict[AgingBucket, str] = {
    AgingBucket.CURRENT: "\U0001F7E2 Current",
    AgingBucket.DAYS_1_30: "\U0001F7E1 1-30 days",
    AgingBucket.DAYS_31_60: "\U0001F7E0 31-60 days",
    AgingBucket.DAYS_61_90: "\U0001F7E0 61-90 days",
    AgingBucket.OVER_90: "\U0001F534 Over 90 days",
}

_BUCKET_COLORS: dict[AgingBucket, str] = {
    AgingBucket.CURRENT: "#0D9488",
    AgingBucket.DAYS_1_30: "#14B8A6",
    AgingBucket.DAYS_31_60: "#F59E0B",
    AgingBucket.DAYS_61_90: "#F97316",
    AgingBucket.OVER_90: "#DC2626",
}

_STATUS_LABELS: dict[InvoiceStatus, str] = {
    InvoiceStatus.DRAFT: "Draft",
    InvoiceStatus.ISSUED: "Issued",
    InvoiceStatus.PARTIALLY_PAID: "Partially paid",
    InvoiceStatus.PAID: "Paid",
    InvoiceStatus.VOID: "Void",
}

_CURRENCY_COLORS: list[str] = [
    "#0D9488",
    "#0B1F3A",
    "#38BDF8",
    "#6366F1",
    "#94A3B8",
]

_NAVY = "#0B1F3A"
_TEAL = "#0D9488"
_RED = "#DC2626"
_AMBER = "#F59E0B"
_MUTED = "#64748B"

_MESSAGE_KEY = "report_message"


class ReportView:
    """Reporting screen sharing one as-of date across all reports.

    Implements REQ-017, REQ-018, REQ-019 and REQ-020.
    """

    aging_service: AgingService
    dashboard_service: DashboardService

    def __init__(
        self,
        aging_service: AgingService,
        dashboard_service: DashboardService,
    ) -> None:
        """Create the reporting screen with its aging and dashboard services.

        Implements REQ-017, REQ-018, REQ-019 and REQ-020.
        """
        self.aging_service = aging_service
        self.dashboard_service = dashboard_service

    def render_overdue(self, as_of_date: date) -> None:
        """Show every overdue invoice for the as-of date (REQ-017).

        Args:
            as_of_date: Calendar date the overdue list is computed for.
        """
        st.header("Overdue invoices")
        st.caption(
            f"Every issued or partially paid invoice past its due date as of "
            f"{as_of_date.isoformat()}, most overdue first, with its outstanding "
            "balance in the invoice currency and in CHF."
        )
        self._show_message()

        try:
            invoices = self.aging_service.list_overdue(as_of_date)
        except ValidationError as error:
            st.error(error.message)
            return

        if not invoices:
            st.info(
                "No invoice is overdue on this date. Issue an invoice with a due "
                "date before the as-of date to see it listed here."
            )
            return

        client_names = self._client_names()
        overdue_chf = Money(Decimal("0"), "CHF")
        for invoice in invoices:
            overdue_chf = overdue_chf.add(invoice.outstanding_chf())
        oldest = max(invoice.days_overdue(as_of_date) for invoice in invoices)

        self._render_kpi_cards(
            [
                (
                    "Overdue invoices",
                    str(len(invoices)),
                    "Past their due date",
                    _TEAL,
                ),
                (
                    "Overdue (CHF)",
                    self._format_amount(overdue_chf.amount),
                    "Outstanding in CHF",
                    _RED,
                ),
                (
                    "Oldest invoice",
                    f"{oldest} days",
                    "Days past its due date",
                    _AMBER,
                ),
            ]
        )

        rows: list[dict[str, object]] = []
        for invoice in invoices:
            rows.append(
                {
                    "Invoice": invoice.number,
                    "Client": self._client_name(invoice, client_names),
                    "Due date": self._due_date_text(invoice),
                    "Days overdue": invoice.days_overdue(as_of_date),
                    "Currency": invoice.currency.value,
                    "Outstanding": invoice.outstanding().amount,
                    "Outstanding CHF": invoice.outstanding_chf().amount,
                }
            )

        st.dataframe(
            rows,
            hide_index=True,
            width="stretch",
            column_config={
                "Outstanding": st.column_config.NumberColumn(
                    "Outstanding", format="%,.2f"
                ),
                "Outstanding CHF": st.column_config.NumberColumn(
                    "Outstanding CHF", format="%,.2f"
                ),
            },
        )
        st.caption(
            f"{len(rows)} overdue invoice(s) as of {as_of_date.isoformat()}."
        )

    def render_aging(self, as_of_date: date) -> None:
        """Show the bucketed aging report for the as-of date (REQ-018).

        Args:
            as_of_date: Calendar date the aging report is computed for.
        """
        st.header("Aging report")
        st.caption(
            f"Outstanding CHF per invoice as of {as_of_date.isoformat()}, placed "
            "in exactly one aging bucket by how many days it is past its due date."
        )
        self._show_message()

        try:
            report = self.aging_service.build_aging_report(as_of_date)
        except ValidationError as error:
            st.error(error.message)
            return

        if not report.rows:
            st.info(
                "No open invoice balance to age on this date. Issue an invoice "
                "to see it in the aging report."
            )
            return

        over_90 = report.total_for_bucket(AgingBucket.OVER_90)
        self._render_kpi_cards(
            [
                (
                    "Total outstanding (CHF)",
                    self._format_amount(report.total_chf().amount),
                    "All open balances",
                    _TEAL,
                ),
                (
                    "Open invoices",
                    str(len(report.rows)),
                    "With an open balance",
                    _NAVY,
                ),
                (
                    "Over 90 days (CHF)",
                    self._format_amount(over_90.amount),
                    "Oldest bucket",
                    _RED,
                ),
            ]
        )

        rows: list[dict[str, object]] = []
        for row in report.rows:
            rows.append(
                {
                    "Invoice": row.invoice_number,
                    "Client": row.client_name,
                    "Currency": row.currency.value,
                    "Outstanding": row.outstanding.amount,
                    "Outstanding CHF": row.outstanding_chf.amount,
                    "Due date": row.due_date.isoformat(),
                    "Days overdue": row.days_overdue,
                    "Bucket": self._bucket_label(row.bucket),
                }
            )
        st.dataframe(
            rows,
            hide_index=True,
            width="stretch",
            column_config={
                "Outstanding": st.column_config.NumberColumn(
                    "Outstanding", format="%,.2f"
                ),
                "Outstanding CHF": st.column_config.NumberColumn(
                    "Outstanding CHF", format="%,.2f"
                ),
            },
        )

        st.subheader("Totals per bucket")
        with st.container(border=True):
            self._chart_title("Outstanding CHF per aging bucket")
            self._render_aging_chart(report)

        totals_rows: list[dict[str, object]] = []
        for bucket in AgingBucket:
            total = report.total_for_bucket(bucket)
            totals_rows.append(
                {
                    "Bucket": self._bucket_label(bucket),
                    "Outstanding CHF": total.amount,
                }
            )
        st.dataframe(
            totals_rows,
            hide_index=True,
            width="stretch",
            column_config={
                "Outstanding CHF": st.column_config.NumberColumn(
                    "Outstanding CHF", format="%,.2f"
                ),
            },
        )
        st.caption(
            f"Total outstanding CHF: {self._format_money(report.total_chf())} "
            f"as of {as_of_date.isoformat()}."
        )

    def download_csv(self, as_of_date: date) -> None:
        """Offer the aging report as a CSV download (REQ-019).

        Args:
            as_of_date: Calendar date the aging report is computed for.
        """
        st.header("Aging CSV export")
        st.caption(
            "Download the aging report of the chosen as-of date as a CSV file "
            "with one total row per aging bucket."
        )
        self._show_message()

        try:
            csv_text = self.aging_service.export_csv(as_of_date)
        except ValidationError as error:
            st.error(error.message)
            return

        file_name = f"aging_{as_of_date.isoformat()}.csv"
        clicked = st.download_button(
            label="Download aging CSV",
            data=csv_text,
            file_name=file_name,
            mime="text/csv",
            key="aging_csv_download",
        )
        if clicked:
            st.success(f"The aging report was downloaded as {file_name}.")

    def render_dashboard(self, as_of_date: date) -> None:
        """Show the receivables dashboard for the as-of date (REQ-020).

        Args:
            as_of_date: Calendar date the dashboard is computed for.
        """
        st.header("Dashboard")
        st.caption(
            f"Receivables overview as of {as_of_date.isoformat()}: totals and "
            "overdue amounts in CHF, broken down by client and by currency."
        )
        self._show_message()

        try:
            summary = self.dashboard_service.build_dashboard(as_of_date)
            report = self.aging_service.build_aging_report(as_of_date)
        except ValidationError as error:
            st.error(error.message)
            return

        if summary.total_receivables_chf.is_zero():
            st.info(
                "No open receivable on this date. Issue an invoice to see the "
                "dashboard figures."
            )
            return

        client_names = self._client_names()
        total = summary.total_receivables_chf
        overdue = summary.overdue_chf
        overdue_rows = [row for row in report.rows if row.days_overdue > 0]
        share = (
            overdue.amount / total.amount * Decimal("100")
            if total.amount != 0
            else Decimal("0")
        )

        self._render_kpi_cards(
            [
                (
                    "Total receivables (CHF)",
                    self._format_amount(total.amount),
                    "All open balances",
                    _TEAL,
                ),
                (
                    "Overdue (CHF)",
                    self._format_amount(overdue.amount),
                    f"{share:.1f}% of total receivables",
                    _RED,
                ),
                (
                    "Open invoices",
                    str(len(report.rows)),
                    "Invoices with an open balance",
                    _NAVY,
                ),
                (
                    "Overdue invoices",
                    str(len(overdue_rows)),
                    "Past their due date",
                    _AMBER,
                ),
                (
                    "Clients with a balance",
                    str(len(summary.receivables_by_client)),
                    "Receivables by client",
                    _TEAL,
                ),
                (
                    "Currencies with receivables",
                    str(len(summary.receivables_by_currency)),
                    "Original billing currencies",
                    _NAVY,
                ),
            ]
        )

        chart_columns = st.columns([1.35, 1])
        with chart_columns[0]:
            with st.container(border=True):
                self._chart_title("Aging buckets (CHF)")
                self._render_aging_chart(report)
        with chart_columns[1]:
            with st.container(border=True):
                self._chart_title("Receivables by currency (CHF)")
                self._render_currency_chart(summary)

        chart_columns = st.columns([1.35, 1])
        with chart_columns[0]:
            with st.container(border=True):
                self._chart_title("Top 10 clients by receivables (CHF)")
                self._render_client_chart(summary, client_names)
        with chart_columns[1]:
            with st.container(border=True):
                self._chart_title("Invoices by status")
                self._render_status_distribution()

        st.subheader("Most overdue invoices")
        if not overdue_rows:
            st.info("No invoice is overdue on this date.")
        else:
            most_overdue = sorted(
                overdue_rows,
                key=lambda row: row.days_overdue,
                reverse=True,
            )[:10]
            table_rows: list[dict[str, object]] = []
            for row in most_overdue:
                table_rows.append(
                    {
                        "Invoice": row.invoice_number,
                        "Client": row.client_name,
                        "Currency": row.currency.value,
                        "Outstanding": row.outstanding.amount,
                        "Outstanding CHF": row.outstanding_chf.amount,
                        "Due date": row.due_date.isoformat(),
                        "Days overdue": row.days_overdue,
                        "Bucket": self._bucket_badge(row.bucket),
                    }
                )
            st.dataframe(
                table_rows,
                hide_index=True,
                width="stretch",
                column_config={
                    "Outstanding": st.column_config.NumberColumn(
                        "Outstanding", format="%,.2f"
                    ),
                    "Outstanding CHF": st.column_config.NumberColumn(
                        "Outstanding CHF", format="%,.2f"
                    ),
                },
            )

        with st.expander("Detailed tables"):
            st.markdown("**Overdue amounts per currency (original currency)**")
            if summary.overdue_by_currency:
                overdue_table: list[dict[str, object]] = []
                for currency_key in sorted(summary.overdue_by_currency):
                    amount = summary.overdue_by_currency[currency_key]
                    overdue_table.append(
                        {
                            "Currency": currency_key,
                            "Overdue": amount.amount,
                        }
                    )
                st.dataframe(
                    overdue_table,
                    hide_index=True,
                    width="stretch",
                    column_config={
                        "Overdue": st.column_config.NumberColumn(
                            "Overdue", format="%,.2f"
                        ),
                    },
                )
            else:
                st.caption("No invoice is overdue on this date.")

            st.markdown("**Totals per currency (original currency)**")
            original_rows: list[dict[str, object]] = []
            for currency_key in sorted(summary.totals_by_currency):
                amount = summary.totals_by_currency[currency_key]
                original_rows.append(
                    {
                        "Currency": currency_key,
                        "Outstanding": amount.amount,
                    }
                )
            st.dataframe(
                original_rows,
                hide_index=True,
                width="stretch",
                column_config={
                    "Outstanding": st.column_config.NumberColumn(
                        "Outstanding", format="%,.2f"
                    ),
                },
            )

        st.caption(f"Figures as of {as_of_date.isoformat()}.")

    def _render_aging_chart(self, report: AgingReport) -> None:
        """Draw the aging buckets in CHF with the bucket palette (REQ-018, REQ-020)."""
        values: list[dict[str, object]] = []
        for bucket in AgingBucket:
            total = report.total_for_bucket(bucket)
            values.append(
                {
                    "bucket": self._bucket_label(bucket),
                    "amount": float(total.amount),
                    "color": _BUCKET_COLORS[bucket],
                }
            )
        spec: dict[str, object] = {
            "data": {"values": values},
            "mark": {
                "type": "bar",
                "cornerRadiusTopLeft": 4,
                "cornerRadiusTopRight": 4,
            },
            "encoding": {
                "x": {
                    "field": "bucket",
                    "type": "nominal",
                    "sort": [self._bucket_label(bucket) for bucket in AgingBucket],
                    "axis": {"title": None, "labelAngle": 0},
                },
                "y": {
                    "field": "amount",
                    "type": "quantitative",
                    "axis": {"title": "CHF"},
                },
                "color": {
                    "field": "color",
                    "type": "nominal",
                    "scale": None,
                    "legend": None,
                },
                "tooltip": [
                    {"field": "bucket", "type": "nominal", "title": "Bucket"},
                    {
                        "field": "amount",
                        "type": "quantitative",
                        "title": "CHF",
                        "format": ",.2f",
                    },
                ],
            },
        }
        st.vega_lite_chart(spec=spec, width="stretch")

    def _render_client_chart(
        self,
        summary: DashboardSummary,
        client_names: dict[str, str],
    ) -> None:
        """Draw the top 10 clients by CHF receivables (REQ-020)."""
        entries = sorted(
            summary.receivables_by_client.items(),
            key=lambda item: item[1].amount,
            reverse=True,
        )[:10]
        values: list[dict[str, object]] = []
        for client_id, amount in entries:
            values.append(
                {
                    "client": client_names.get(client_id, "Unknown client"),
                    "amount": float(amount.amount),
                }
            )
        spec: dict[str, object] = {
            "data": {"values": values},
            "mark": {"type": "bar", "cornerRadiusEnd": 4, "color": _TEAL},
            "encoding": {
                "y": {
                    "field": "client",
                    "type": "nominal",
                    "sort": "-x",
                    "axis": {"title": None, "labelLimit": 220},
                },
                "x": {
                    "field": "amount",
                    "type": "quantitative",
                    "axis": {"title": "CHF"},
                },
                "tooltip": [
                    {"field": "client", "type": "nominal", "title": "Client"},
                    {
                        "field": "amount",
                        "type": "quantitative",
                        "title": "CHF",
                        "format": ",.2f",
                    },
                ],
            },
        }
        st.vega_lite_chart(spec=spec, width="stretch")

    def _render_currency_chart(self, summary: DashboardSummary) -> None:
        """Draw the CHF receivables share per currency as a donut (REQ-020)."""
        entries = sorted(
            summary.receivables_by_currency.items(),
            key=lambda item: item[1].amount,
            reverse=True,
        )
        values: list[dict[str, object]] = []
        for currency_key, amount in entries:
            values.append(
                {
                    "currency": currency_key,
                    "amount": float(amount.amount),
                }
            )
        spec: dict[str, object] = {
            "data": {"values": values},
            "mark": {"type": "arc", "innerRadius": 55, "outerRadius": 85},
            "encoding": {
                "theta": {"field": "amount", "type": "quantitative"},
                "color": {
                    "field": "currency",
                    "type": "nominal",
                    "scale": {"range": _CURRENCY_COLORS},
                    "legend": {"title": None, "orient": "bottom"},
                },
                "tooltip": [
                    {
                        "field": "currency",
                        "type": "nominal",
                        "title": "Currency",
                    },
                    {
                        "field": "amount",
                        "type": "quantitative",
                        "title": "CHF",
                        "format": ",.2f",
                    },
                ],
            },
        }
        st.vega_lite_chart(spec=spec, width="stretch")

    def _render_status_distribution(self) -> None:
        """Show the number of invoices per status (REQ-020)."""
        invoices = self.aging_service.invoice_repository.list_all()
        counts: dict[InvoiceStatus, int] = {
            status: 0 for status in InvoiceStatus
        }
        for invoice in invoices:
            counts[invoice.status] = counts.get(invoice.status, 0) + 1
        total = len(invoices)
        labels = [_STATUS_LABELS[status] for status in InvoiceStatus]
        values: list[dict[str, object]] = []
        for status in InvoiceStatus:
            count = counts.get(status, 0)
            share = (count / total * 100.0) if total else 0.0
            values.append(
                {
                    "status": _STATUS_LABELS[status],
                    "count": count,
                    "share": share,
                }
            )
        spec: dict[str, object] = {
            "data": {"values": values},
            "layer": [
                {
                    "mark": {
                        "type": "bar",
                        "color": _TEAL,
                        "cornerRadiusEnd": 4,
                    },
                    "encoding": {
                        "y": {
                            "field": "status",
                            "type": "nominal",
                            "sort": labels,
                            "axis": {"title": None},
                        },
                        "x": {
                            "field": "count",
                            "type": "quantitative",
                            "axis": {"title": "Invoices"},
                        },
                        "tooltip": [
                            {
                                "field": "status",
                                "type": "nominal",
                                "title": "Status",
                            },
                            {
                                "field": "count",
                                "type": "quantitative",
                                "title": "Invoices",
                            },
                            {
                                "field": "share",
                                "type": "quantitative",
                                "title": "Share (%)",
                                "format": ".1f",
                            },
                        ],
                    },
                },
                {
                    "mark": {
                        "type": "text",
                        "align": "left",
                        "dx": 3,
                        "color": _NAVY,
                    },
                    "encoding": {
                        "y": {
                            "field": "status",
                            "type": "nominal",
                            "sort": labels,
                        },
                        "x": {"field": "count", "type": "quantitative"},
                        "text": {"field": "count", "type": "quantitative"},
                    },
                },
            ],
        }
        st.vega_lite_chart(spec=spec, width="stretch")

    @classmethod
    def _render_kpi_cards(
        cls,
        cards: list[tuple[str, str, str, str]],
    ) -> None:
        """Render KPI cards three per row (REQ-017, REQ-018, REQ-020)."""
        for start in range(0, len(cards), 3):
            chunk = cards[start : start + 3]
            columns = st.columns(len(chunk))
            for column, (label, value, context, accent) in zip(columns, chunk):
                with column:
                    st.markdown(
                        cls._card_html(label, value, context, accent),
                        unsafe_allow_html=True,
                    )

    @staticmethod
    def _card_html(
        label: str,
        value: str,
        context: str,
        accent: str,
    ) -> str:
        """Return the HTML of one KPI card (REQ-017, REQ-018, REQ-020)."""
        return (
            f'<div style="background:#FFFFFF;border-radius:12px;'
            f'box-shadow:0 1px 3px rgba(11,31,58,0.10),0 6px 16px rgba(11,31,58,0.06);'
            f'padding:14px 16px;border-left:4px solid {accent};margin-bottom:8px;">'
            f'<div style="font-size:0.72rem;letter-spacing:0.05em;text-transform:uppercase;'
            f'color:{_MUTED};font-weight:600;">{html.escape(label)}</div>'
            f'<div style="font-size:1.45rem;font-weight:700;color:{_NAVY};margin-top:4px;">'
            f"{html.escape(value)}</div>"
            f'<div style="font-size:0.75rem;color:{_MUTED};margin-top:2px;">'
            f"{html.escape(context)}</div>"
            f"</div>"
        )

    @staticmethod
    def _chart_title(title: str) -> None:
        """Render the title of a chart card (REQ-018, REQ-020)."""
        st.markdown(
            f'<div style="font-size:0.95rem;font-weight:700;color:{_NAVY};'
            f'margin-bottom:6px;">{html.escape(title)}</div>',
            unsafe_allow_html=True,
        )

    def _client_names(self) -> dict[str, str]:
        """Return the stored client names by client identifier (REQ-017, REQ-020)."""
        return {
            client.id: client.name
            for client in self.aging_service.client_repository.list_all()
        }

    @staticmethod
    def _client_name(invoice: Invoice, client_names: dict[str, str]) -> str:
        """Return the client name of an invoice for display (REQ-017)."""
        return client_names.get(invoice.client_id, "Unknown client")

    @staticmethod
    def _due_date_text(invoice: Invoice) -> str:
        """Return the due date of an invoice as text for display (REQ-017)."""
        if invoice.due_date is None:
            return ""
        return invoice.due_date.isoformat()

    @staticmethod
    def _format_money(money: Money) -> str:
        """Format a monetary amount with thousands separators and its currency (REQ-017, REQ-020)."""
        return f"{money.amount:,.2f} {money.currency}"

    @staticmethod
    def _format_amount(amount: Decimal) -> str:
        """Format an amount with thousands separators for the KPI cards (REQ-017, REQ-018, REQ-020)."""
        return f"{amount:,.2f}"

    @staticmethod
    def _bucket_label(bucket: AgingBucket) -> str:
        """Return the user-facing label of an aging bucket (REQ-018)."""
        return _BUCKET_LABELS[bucket]

    @staticmethod
    def _bucket_badge(bucket: AgingBucket) -> str:
        """Return the badge text of an aging bucket for the tables (REQ-018, REQ-020)."""
        return _BUCKET_BADGES[bucket]

    @staticmethod
    def _show_message() -> None:
        """Show the message kept from the previous action, if any (REQ-017, REQ-018, REQ-019, REQ-020)."""
        message = st.session_state.pop(_MESSAGE_KEY, None)
        if not message:
            return
        kind = message.get("kind", "success")
        text = message.get("text", "")
        if kind == "error":
            st.error(text)
        else:
            st.success(text)

    @staticmethod
    def _keep_message(kind: str, text: str) -> None:
        """Keep a message for the next page run and refresh the page (REQ-017, REQ-018, REQ-019, REQ-020)."""
        st.session_state[_MESSAGE_KEY] = {"kind": kind, "text": text}
        st.rerun()
