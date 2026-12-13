"""Streamlit page for recording and reviewing manually entered scheduled flows (REQ-003, REQ-016)."""

from __future__ import annotations

import html
from datetime import date

import streamlit as st

from src.scheduled_flow import ScheduledFlow
from src.scheduled_flow_service import ScheduledFlowService
from src.validation_error import ValidationError

#: The currencies a flow may be recorded in (REQ-004).
_CURRENCIES: list[str] = ["CHF", "EUR", "USD", "MXN"]


class ScheduledFlowPage:
    """Page where the treasury user records and reviews scheduled inflows and outflows (REQ-003, REQ-016)."""

    flow_service: ScheduledFlowService

    def __init__(self, flow_service: ScheduledFlowService) -> None:
        """Create the page with the scheduled flow service it records through (REQ-003, REQ-016)."""
        self.flow_service = flow_service

    def render(self, flows: list[ScheduledFlow]) -> None:
        """Draws the scheduled flow list and the flow form (REQ-003, REQ-016).

        Returns nothing.
        """
        st.markdown(
            '<div class="ct-title">Scheduled flows</div>'
            '<div class="ct-sub">Inflows and outflows you enter by hand; every flow feeds the 90-day forecast.</div>',
            unsafe_allow_html=True,
        )

        kept_message = st.session_state.pop("scheduled_flow_message", None)
        if kept_message is not None:
            level, text = kept_message
            if level == "success":
                st.success(text, icon=":material/check_circle:")
            else:
                st.error(text, icon=":material/error:")

        accounts = self.flow_service.account_repository.find_all()
        account_names = {account.account_id: account.name for account in accounts}

        inflow_count = sum(1 for flow in flows if flow.direction == "inflow")
        outflow_count = sum(1 for flow in flows if flow.direction == "outflow")
        currencies = sorted({flow.currency for flow in flows})
        span = (
            f"{min(flow.flow_date for flow in flows).isoformat()} to {max(flow.flow_date for flow in flows).isoformat()}"
            if flows
            else "No flows recorded yet"
        )
        cards = [
            ("ct-kpi-hero", "Scheduled flows", str(len(flows)), span),
            ("ct-kpi-good", "Inflows", str(inflow_count), "Receipts entered by hand"),
            ("", "Outflows", str(outflow_count), "Payments entered by hand"),
            ("", "Currencies", str(len(currencies)), html.escape(", ".join(currencies)) or "&nbsp;"),
        ]
        for column, (tone, label, value, foot) in zip(st.columns(4), cards):
            column.markdown(
                f'<div class="ct-kpi {tone}"><div class="ct-kpi-label">{label}</div>'
                f'<div class="ct-kpi-value">{value}</div><div class="ct-kpi-foot">{foot}</div></div>',
                unsafe_allow_html=True,
            )
        st.write("")

        st.markdown(
            '<div class="ct-section">Flow schedule</div>'
            '<div class="ct-section-sub">In date order; amounts are in the flow currency.</div>',
            unsafe_allow_html=True,
        )
        if flows:
            ordered_flows = sorted(flows, key=lambda flow: (flow.flow_date, flow.description))
            rows = [
                {
                    "Date": flow.flow_date,
                    "Description": flow.description,
                    "Account": account_names.get(flow.account_id, "Unknown account"),
                    "Direction": "▲ Inflow" if flow.direction == "inflow" else "▼ Outflow",
                    "Amount": flow.amount.amount,
                    "Currency": flow.currency,
                }
                for flow in ordered_flows
            ]
            st.dataframe(
                rows,
                hide_index=True,
                width="stretch",
                column_config={
                    "Date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
                    "Description": st.column_config.TextColumn("Description", width="large"),
                    "Amount": st.column_config.NumberColumn("Amount", format="%,.2f"),
                },
            )
        else:
            st.markdown(
                '<div class="ct-empty"><div class="ct-empty-icon">+</div>'
                '<div class="ct-empty-title">No scheduled flows yet</div>'
                "Record the first inflow or outflow below.</div>",
                unsafe_allow_html=True,
            )

        st.write("")
        st.markdown(
            '<div class="ct-section">Record a scheduled flow</div>'
            '<div class="ct-section-sub">A flow may be in another currency than its account; the forecast converts '
            "it to CHF.</div>",
            unsafe_allow_html=True,
        )
        if not accounts:
            st.info(
                "Add a bank account on the Accounts page first, then record scheduled flows here.",
                icon=":material/info:",
            )
            return

        with st.form("record_scheduled_flow"):
            left, right = st.columns(2)
            description = left.text_input("Description", placeholder="Customer prepayment")
            account_index = right.selectbox(
                "Account",
                options=list(range(len(accounts))),
                format_func=lambda index: f"{accounts[index].name} ({accounts[index].currency})",
            )
            first, second, third, fourth = st.columns([1.2, 1, 1.2, 1.2])
            direction = first.radio("Direction", options=["Inflow", "Outflow"], horizontal=True)
            currency = second.selectbox("Currency (ISO code)", options=_CURRENCIES, index=0)
            amount_text = third.text_input("Amount", placeholder="3000.00")
            flow_date = fourth.date_input("Date", value=date.today(), format="YYYY-MM-DD")
            submitted = st.form_submit_button("Record flow", type="primary", icon=":material/add:")

        if submitted:
            self.record_flow(
                description,
                accounts[account_index].account_id,
                currency,
                amount_text,
                flow_date.isoformat() if isinstance(flow_date, date) else "",
                direction,
            )

    def record_flow(
        self,
        description: str,
        account_id: str,
        currency: str,
        amount_text: str,
        date_text: str,
        direction: str,
    ) -> None:
        """Handles the record action and shows any ValidationError message (REQ-003).

        Returns nothing; the kept success or error message is shown when the page is redrawn.
        """
        try:
            flow = self.flow_service.record_flow(
                description,
                account_id,
                currency,
                amount_text,
                date_text,
                direction,
            )
        except ValidationError as error:
            st.session_state["scheduled_flow_message"] = ("error", str(error))
        else:
            st.session_state["scheduled_flow_message"] = (
                "success",
                f"Recorded {flow.direction} '{flow.description}' of "
                f"{flow.amount.amount:,.2f} {flow.currency} on {flow.flow_date.isoformat()}.",
            )
        st.rerun()
