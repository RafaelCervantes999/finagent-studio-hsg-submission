"""Streamlit page that draws the cash position overview (REQ-015, REQ-016)."""

from __future__ import annotations

import html
from decimal import Decimal

import streamlit as st

from src.cash_position_overview import CashPositionOverview
from src.cash_position_row import CashPositionRow
from src.cash_position_service import STALE_THRESHOLD_DAYS, CashPositionService
from src.currency_subtotal import CurrencySubtotal

MESSAGE_KEY: str = "cash_position_message"

#: Fixed colour per currency (colour-vision-safe), so a currency keeps its colour on every chart.
_CURRENCY_COLORS: dict[str, str] = {
    "CHF": "#0072B2",
    "EUR": "#009E73",
    "USD": "#CC79A7",
    "MXN": "#E69F00",
}
_OTHER_COLOR: str = "#94A3B8"


def _money(amount: Decimal) -> str:
    """Returns an amount with thousands separators and two decimals."""
    return f"{amount:,.2f}"


def _color(currency: str) -> str:
    """Returns the fixed chart colour of a currency."""
    return _CURRENCY_COLORS.get(currency, _OTHER_COLOR)


def _kpi(label: str, value: str, unit: str = "", foot: str = "", tone: str = "") -> str:
    """Returns the HTML of one key-figure card."""
    unit_html = f'<span class="ct-kpi-unit">{unit}</span>' if unit else ""
    return (
        f'<div class="ct-kpi {tone}"><div class="ct-kpi-label">{label}</div>'
        f'<div class="ct-kpi-value">{value}{unit_html}</div>'
        f'<div class="ct-kpi-foot">{foot}</div></div>'
    )


class CashPositionPage:
    """Page that only formats and draws the cash position overview (REQ-015, REQ-016)."""

    cash_position_service: CashPositionService

    def __init__(self, cash_position_service: CashPositionService) -> None:
        """Create the page with the service that computes the overview it draws (REQ-015)."""
        self.cash_position_service = cash_position_service

    def render(self, overview: CashPositionOverview) -> None:
        """Draws the account rows, currency subtotals, total cash and stale flags of the overview (REQ-015, REQ-016).

        Args:
            overview: The already computed cash position overview for its as_of_date.

        Returns:
            None. The overview is drawn on the Streamlit page.
        """
        st.markdown(
            '<div class="ct-title">Cash position</div>'
            '<div class="ct-sub">Every account with its balance in its own currency and in CHF, the subtotal '
            f"per currency and the total cash, as of {overview.as_of_date.strftime('%d %b %Y')}.</div>",
            unsafe_allow_html=True,
        )

        message = st.session_state.pop(MESSAGE_KEY, None)
        if message:
            st.success(str(message))

        if not overview.rows:
            st.markdown(
                '<div class="ct-empty"><div class="ct-empty-icon">+</div>'
                '<div class="ct-empty-title">No bank accounts yet</div>'
                "Add an account on the <b>Accounts</b> page to see the cash position.</div>",
                unsafe_allow_html=True,
            )
            return

        stale_rows: list[CashPositionRow] = [row for row in overview.rows if row.stale]
        missing_rows: list[CashPositionRow] = [
            row for row in overview.rows if row.chf_equivalent is None
        ]

        self._render_flags(stale_rows, missing_rows, overview)
        self._render_key_figures(overview, stale_rows, missing_rows)

        exposure, mix = st.columns([3, 2], gap="medium")
        with exposure:
            self._render_subtotals(overview.subtotals, overview)
        with mix:
            self._render_currency_mix(overview)

        self._render_accounts_table(overview)

        chart, provenance = st.columns([1, 1], gap="medium")
        with chart:
            self._render_chart(overview)
        with provenance:
            self._render_provenance(overview)

    def _render_key_figures(
        self,
        overview: CashPositionOverview,
        stale_rows: list[CashPositionRow],
        missing_rows: list[CashPositionRow],
    ) -> None:
        """Draws the total cash in CHF and the counts of accounts, currencies and stale balances (REQ-015)."""
        banks = len({row.account.bank for row in overview.rows})
        total = overview.total_cash_chf.amount
        foreign = sum(
            (
                row.chf_equivalent.amount_chf.amount
                for row in overview.rows
                if row.chf_equivalent is not None and row.account.currency != "CHF"
            ),
            Decimal("0"),
        )
        foreign_share = f"{foreign / total * 100:.1f}% held in foreign currency" if total > 0 else "&nbsp;"
        stale_tone = "ct-kpi-warn" if stale_rows else "ct-kpi-good"
        stale_foot = (
            f'<span class="ct-badge ct-badge-warn">older than {STALE_THRESHOLD_DAYS} days</span>'
            if stale_rows
            else '<span class="ct-badge ct-badge-good">all balances current</span>'
        )
        cards = [
            _kpi("Total cash", _money(total), "CHF",
                 f"Across {len(overview.rows)} accounts in {len(overview.subtotals)} currencies", "ct-kpi-hero"),
            _kpi("Bank accounts", str(len(overview.rows)), "",
                 f"Held at {banks} bank{'s' if banks != 1 else ''}"),
            _kpi("Currencies", str(len(overview.subtotals)), "", foreign_share),
            _kpi("Stale balances", str(len(stale_rows)), "", stale_foot, stale_tone),
        ]
        for column, card in zip(st.columns(4), cards):
            column.markdown(card, unsafe_allow_html=True)
        if missing_rows:
            st.caption(
                f"{len(missing_rows)} account(s) have no CHF equivalent because no rate is available."
            )

    def _render_accounts_table(self, overview: CashPositionOverview) -> None:
        """Draws one row per account with its own-currency balance, CHF equivalent and stale flag (REQ-015)."""
        st.markdown(
            '<div class="ct-section">Accounts</div>'
            '<div class="ct-section-sub">Sorted by CHF equivalent. A balance is stale when its balance date is '
            f"more than {STALE_THRESHOLD_DAYS} days before the as-of date.</div>",
            unsafe_allow_html=True,
        )
        ordered = sorted(
            overview.rows,
            key=lambda row: (
                row.chf_equivalent is None,
                -row.chf_equivalent.amount_chf.amount
                if row.chf_equivalent is not None
                else Decimal("0"),
                row.account.name,
            ),
        )
        total = overview.total_cash_chf.amount
        table_rows: list[dict[str, object]] = []
        for row in ordered:
            account = row.account
            age = (overview.as_of_date - account.balance_date).days
            chf = row.chf_equivalent.amount_chf.amount if row.chf_equivalent is not None else None
            table_rows.append(
                {
                    "Status": f"⚠️ Stale · {age} days old" if row.stale else "✅ Current",
                    "Account": account.name,
                    "Bank": account.bank,
                    "Currency": account.currency,
                    "Balance": account.balance.amount,
                    "Balance date": account.balance_date,
                    "CHF equivalent": chf,
                    "Share of total": (
                        float(chf / total * 100) if chf is not None and total > 0 else None
                    ),
                    "Note": row.message or "",
                }
            )
        st.dataframe(
            table_rows,
            hide_index=True,
            width="stretch",
            column_config={
                "Status": st.column_config.TextColumn(width="medium"),
                "Balance": st.column_config.NumberColumn(format="%,.2f"),
                "Balance date": st.column_config.DateColumn(format="YYYY-MM-DD"),
                "CHF equivalent": st.column_config.NumberColumn(format="%,.2f"),
                "Share of total": st.column_config.ProgressColumn(
                    format="%.1f%%", min_value=0.0, max_value=100.0, color="#0D9488"
                ),
            },
        )

    def _render_subtotals(
        self, subtotals: list[CurrencySubtotal], overview: CashPositionOverview | None = None
    ) -> None:
        """Draws the subtotal of all accounts held in each currency (REQ-015)."""
        with st.container(key="ct_panel_exposure"):
            st.markdown(
                '<div class="ct-section">Currency exposure</div>'
                '<div class="ct-section-sub">Subtotal per currency in its own currency, its CHF equivalent and '
                "the rate used.</div>",
                unsafe_allow_html=True,
            )
            if not subtotals:
                st.info("No currency subtotals yet.")
                return
            chf_by_currency: dict[str, Decimal] = {}
            rate_by_currency: dict[str, str] = {}
            if overview is not None:
                for row in overview.rows:
                    conversion = row.chf_equivalent
                    if conversion is None:
                        continue
                    currency = row.account.currency
                    chf_by_currency[currency] = (
                        chf_by_currency.get(currency, Decimal("0")) + conversion.amount_chf.amount
                    )
                    rate_by_currency[currency] = f"{conversion.pair} {conversion.rate:.4f}"
            total = overview.total_cash_chf.amount if overview is not None else Decimal("0")
            items: list[str] = []
            for subtotal in sorted(
                subtotals, key=lambda s: -chf_by_currency.get(s.currency, Decimal("0"))
            ):
                currency = html.escape(subtotal.currency)
                chf = chf_by_currency.get(subtotal.currency)
                share = float(chf / total * 100) if chf is not None and total > 0 else 0.0
                chf_text = f"{_money(chf)} CHF" if chf is not None else "no CHF rate"
                rate_text = html.escape(rate_by_currency.get(subtotal.currency, ""))
                items.append(
                    f'<div class="ct-ccy"><div class="ct-ccy-code" style="background:{_color(subtotal.currency)}">'
                    f'{currency}</div><div class="ct-ccy-main"><div class="ct-ccy-top">'
                    f'<span class="ct-ccy-native">{_money(subtotal.total.amount)} {currency}</span>'
                    f'<span class="ct-ccy-chf">{chf_text}</span></div>'
                    f'<div class="ct-bar"><span style="width:{share:.1f}%;background:{_color(subtotal.currency)}">'
                    f'</span></div><div class="ct-ccy-meta"><span>{rate_text}</span>'
                    f"<span>{share:.1f}% of total cash</span></div></div></div>"
                )
            st.markdown("".join(items), unsafe_allow_html=True)

    def _render_currency_mix(self, overview: CashPositionOverview) -> None:
        """Draws the share of each currency in the total cash as a donut chart (REQ-015)."""
        with st.container(key="ct_panel_mix"):
            st.markdown(
                '<div class="ct-section">Cash by currency</div>'
                '<div class="ct-section-sub">CHF equivalent per currency.</div>',
                unsafe_allow_html=True,
            )
            by_currency: dict[str, Decimal] = {}
            for row in overview.rows:
                if row.chf_equivalent is not None and row.chf_equivalent.amount_chf.amount > 0:
                    currency = row.account.currency
                    by_currency[currency] = (
                        by_currency.get(currency, Decimal("0")) + row.chf_equivalent.amount_chf.amount
                    )
            if not by_currency:
                st.info("No CHF equivalents to chart yet.")
                return
            currencies = sorted(by_currency, key=lambda c: -by_currency[c])
            values = [
                {"Currency": currency, "CHF": float(by_currency[currency])} for currency in currencies
            ]
            spec = {
                "data": {"values": values},
                "height": 250,
                "mark": {"type": "arc", "innerRadius": 62, "padAngle": 0.012, "cornerRadius": 3,
                         "stroke": "#FFFFFF", "strokeWidth": 2},
                "encoding": {
                    "theta": {"field": "CHF", "type": "quantitative", "stack": True},
                    "color": {
                        "field": "Currency",
                        "type": "nominal",
                        "sort": currencies,
                        "scale": {"domain": currencies, "range": [_color(c) for c in currencies]},
                        "legend": {"orient": "right", "title": None, "labelFontSize": 12},
                    },
                    "order": {"field": "CHF", "type": "quantitative", "sort": "descending"},
                    "tooltip": [
                        {"field": "Currency", "type": "nominal"},
                        {"field": "CHF", "type": "quantitative", "format": ",.2f", "title": "CHF equivalent"},
                    ],
                },
                "view": {"stroke": None},
            }
            st.vega_lite_chart(spec, width="stretch")

    def _render_provenance(self, overview: CashPositionOverview) -> None:
        """Draws the pair, rate, effective date and source behind every CHF equivalent (REQ-015)."""
        st.markdown(
            '<div class="ct-section">FX conversions applied</div>'
            '<div class="ct-section-sub">Pair, rate, effective date and source behind every CHF figure.</div>',
            unsafe_allow_html=True,
        )
        table_rows: list[dict[str, object]] = []
        for row in overview.rows:
            conversion = row.chf_equivalent
            if conversion is None:
                continue
            table_rows.append(
                {
                    "Account": row.account.name,
                    "Pair": conversion.pair,
                    "Rate": conversion.rate,
                    "Effective date": conversion.effective_date,
                    "Source": conversion.source,
                }
            )
        if not table_rows:
            st.info("No CHF equivalents to show yet.")
            return
        st.dataframe(
            table_rows,
            hide_index=True,
            width="stretch",
            column_config={
                "Pair": st.column_config.TextColumn(width="small"),
                "Rate": st.column_config.NumberColumn(format="%,.4f", width="small"),
                "Effective date": st.column_config.DateColumn(format="YYYY-MM-DD", width="small"),
                "Source": st.column_config.TextColumn(width="small"),
            },
        )

    def _render_chart(self, overview: CashPositionOverview) -> None:
        """Draws the CHF equivalent per account so the accounts can be compared at a glance (REQ-015)."""
        chart_rows: list[dict[str, object]] = []
        for row in overview.rows:
            conversion = row.chf_equivalent
            if conversion is None:
                continue
            amount = conversion.amount_chf.amount
            if amount < 0:
                continue
            chart_rows.append(
                {
                    "Account": row.account.name,
                    "Currency": row.account.currency,
                    "CHF equivalent": float(amount),
                    "Status": "Stale" if row.stale else "Current",
                }
            )
        if len(chart_rows) < 2 or not any(
            entry["CHF equivalent"] > 0 for entry in chart_rows
        ):
            return
        st.markdown(
            '<div class="ct-section">CHF equivalent per account</div>'
            '<div class="ct-section-sub">Bars coloured by account currency; hover for details.</div>',
            unsafe_allow_html=True,
        )
        currencies = sorted({str(entry["Currency"]) for entry in chart_rows})
        spec = {
            "data": {"values": chart_rows},
            "height": {"step": 38},
            "mark": {"type": "bar", "cornerRadiusEnd": 4},
            "encoding": {
                "y": {"field": "Account", "type": "nominal", "sort": "-x", "title": None,
                      "scale": {"paddingInner": 0.3},
                      "axis": {"labelLimit": 200, "labelFontSize": 12, "ticks": False, "domain": False}},
                "x": {"field": "CHF equivalent", "type": "quantitative", "title": "CHF",
                      "axis": {"format": ",.0f", "gridColor": "#EEF2F7", "tickCount": 5}},
                "color": {
                    "field": "Currency",
                    "type": "nominal",
                    "scale": {"domain": currencies, "range": [_color(c) for c in currencies]},
                    "legend": {"orient": "top", "title": None},
                },
                "tooltip": [
                    {"field": "Account", "type": "nominal"},
                    {"field": "Currency", "type": "nominal"},
                    {"field": "CHF equivalent", "type": "quantitative", "format": ",.2f"},
                    {"field": "Status", "type": "nominal"},
                ],
            },
            "view": {"stroke": None},
        }
        st.vega_lite_chart(spec, width="stretch")

    def _render_flags(
        self,
        stale_rows: list[CashPositionRow],
        missing_rows: list[CashPositionRow],
        overview: CashPositionOverview | None = None,
    ) -> None:
        """Draws the stale-balance warning and the missing-rate messages of the overview (REQ-015)."""
        if stale_rows:
            details: list[str] = []
            for row in stale_rows:
                name = html.escape(row.account.name)
                if overview is not None:
                    age = (overview.as_of_date - row.account.balance_date).days
                    details.append(
                        f"<b>{name}</b> (balance date {row.account.balance_date.isoformat()}, {age} days old)"
                    )
                else:
                    details.append(f"<b>{name}</b>")
            count = len(stale_rows)
            st.markdown(
                '<div class="ct-alert ct-alert-warn"><div class="ct-alert-icon">!</div><div>'
                f'<div class="ct-alert-title">{count} stale balance{"s" if count != 1 else ""} — '
                "please record a fresh balance</div>"
                f'<div class="ct-alert-body">Balance is stale for: {", ".join(details)}. '
                f"Balances older than {STALE_THRESHOLD_DAYS} days may not reflect today's cash; update them on "
                "the Accounts page.</div></div></div>",
                unsafe_allow_html=True,
            )
        for row in missing_rows:
            if row.message:
                st.markdown(
                    '<div class="ct-alert ct-alert-crit"><div class="ct-alert-icon">×</div><div>'
                    f'<div class="ct-alert-title">No CHF rate for {html.escape(row.account.name)}</div>'
                    f'<div class="ct-alert-body">{html.escape(row.message)}</div></div></div>',
                    unsafe_allow_html=True,
                )
