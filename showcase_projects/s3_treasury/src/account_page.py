"""Streamlit page for the bank account registry: list, create, edit and delete accounts (REQ-001, REQ-016)."""

from __future__ import annotations

import html
from datetime import date
from decimal import Decimal

import streamlit as st

from src.account_service import AccountService
from src.bank_account import BankAccount
from src.validation_error import ValidationError

_MESSAGE_KEY = "account_page_message"

#: The currencies the registry accepts (REQ-004), offered as a list instead of free text.
_CURRENCIES: list[str] = ["CHF", "EUR", "USD", "MXN"]
_CURRENCY_COLORS: dict[str, str] = {"CHF": "#0072B2", "EUR": "#009E73", "USD": "#CC79A7", "MXN": "#E69F00"}


def _date_text(value: object) -> str:
    """Returns the ISO text of a picked date, or empty text when nothing was picked."""
    return value.isoformat() if isinstance(value, date) else ""


class AccountPage:
    """Page where the treasury user creates, edits and deletes bank accounts (REQ-001, REQ-016)."""

    account_service: AccountService

    def __init__(self, account_service: AccountService) -> None:
        """Create the page over the account service (REQ-001, REQ-016)."""
        self.account_service = account_service

    def render(self, accounts: list[BankAccount]) -> None:
        """Draws the account list and the account form (REQ-001, REQ-016)."""
        st.markdown(
            '<div class="ct-title">Bank accounts</div>'
            '<div class="ct-sub">Every bank account with its bank, currency, current balance and balance date; '
            "add, edit or delete accounts here.</div>",
            unsafe_allow_html=True,
        )
        self._show_message()
        self._render_summary(accounts)
        self._render_table(accounts)
        st.markdown(
            '<div class="ct-section">Manage accounts</div>'
            '<div class="ct-section-sub">Balances are entered in the account currency; the cash position converts '
            "them to CHF.</div>",
            unsafe_allow_html=True,
        )
        add_tab, edit_tab, delete_tab = st.tabs(
            [":material/add_circle: Add account", ":material/edit: Edit account", ":material/delete: Delete account"],
            key="account_manage_tabs",
        )
        with add_tab:
            self._render_add_form()
        with edit_tab:
            self._render_edit_form(accounts)
        with delete_tab:
            self._render_delete_form(accounts)

    def create_account(
        self,
        name: str,
        bank: str,
        currency: str,
        balance_text: str,
        balance_date_text: str,
    ) -> None:
        """Handles the create action and shows any ValidationError message (REQ-001)."""
        if not name.strip():
            st.session_state[_MESSAGE_KEY] = ("error", "Please enter an account name.")
            st.rerun()
            return
        if not bank.strip():
            st.session_state[_MESSAGE_KEY] = ("error", "Please enter the bank of the account.")
            st.rerun()
            return
        try:
            account = self.account_service.create_account(
                name, bank, currency, balance_text, balance_date_text
            )
        except ValidationError as error:
            st.session_state[_MESSAGE_KEY] = ("error", error.message)
            st.rerun()
            return
        st.session_state[_MESSAGE_KEY] = (
            "success",
            f"Account '{account.name}' was added with a balance of "
            f"{account.balance.amount:,.2f} {account.currency} on {account.balance_date.isoformat()}.",
        )
        st.rerun()

    def edit_account(
        self,
        account_id: str,
        name: str,
        bank: str,
        currency: str,
        balance_text: str,
        balance_date_text: str,
    ) -> None:
        """Handles the edit action and shows any ValidationError message (REQ-001)."""
        if not name.strip():
            st.session_state[_MESSAGE_KEY] = ("error", "Please enter an account name.")
            st.rerun()
            return
        if not bank.strip():
            st.session_state[_MESSAGE_KEY] = ("error", "Please enter the bank of the account.")
            st.rerun()
            return
        try:
            account = self.account_service.update_account(
                account_id, name, bank, currency, balance_text, balance_date_text
            )
        except ValidationError as error:
            st.session_state[_MESSAGE_KEY] = ("error", error.message)
            st.rerun()
            return
        st.session_state[_MESSAGE_KEY] = (
            "success",
            f"Account '{account.name}' was updated to a balance of "
            f"{account.balance.amount:,.2f} {account.currency} on {account.balance_date.isoformat()}.",
        )
        st.rerun()

    def delete_account(self, account_id: str) -> None:
        """Handles the delete action for one account (REQ-001)."""
        try:
            self.account_service.delete_account(account_id)
        except ValidationError as error:
            st.session_state[_MESSAGE_KEY] = ("error", error.message)
            st.rerun()
            return
        st.session_state[_MESSAGE_KEY] = ("success", "The account was deleted.")
        st.rerun()

    def _show_message(self) -> None:
        """Shows the message kept by the last action at the top of the page (REQ-001)."""
        message = st.session_state.pop(_MESSAGE_KEY, None)
        if message is None:
            return
        kind, text = message
        if kind == "success":
            st.success(text)
        else:
            st.error(text)

    def _render_summary(self, accounts: list[BankAccount]) -> None:
        """Shows the number of accounts and the balance total per currency (REQ-001)."""
        totals: dict[str, Decimal] = {}
        for account in accounts:
            totals[account.currency] = totals.get(account.currency, Decimal("0")) + account.balance.amount

        banks = len({account.bank for account in accounts})
        cards = [
            '<div class="ct-kpi ct-kpi-hero"><div class="ct-kpi-label">Accounts</div>'
            f'<div class="ct-kpi-value">{len(accounts)}</div>'
            f'<div class="ct-kpi-foot">At {banks} bank{"s" if banks != 1 else ""}, '
            f"{len(totals)} currenc{'ies' if len(totals) != 1 else 'y'}</div></div>"
        ]
        for currency in sorted(totals):
            count = sum(1 for account in accounts if account.currency == currency)
            color = _CURRENCY_COLORS.get(currency, "#94A3B8")
            cards.append(
                '<div class="ct-kpi ct-kpi-compact"><div class="ct-kpi-label">'
                f'<span class="ct-badge" style="background:{color};color:#FFFFFF">{html.escape(currency)}</span>'
                f'&nbsp; Total</div><div class="ct-kpi-value" title="{totals[currency]:,.2f} '
                f'{html.escape(currency)}">{totals[currency]:,.2f}</div>'
                f'<div class="ct-kpi-foot">{count} account{"s" if count != 1 else ""}</div></div>'
            )
        per_row = 5
        for start in range(0, len(cards), per_row):
            row_cards = cards[start:start + per_row]
            for column, card in zip(st.columns(per_row), row_cards):
                column.markdown(card, unsafe_allow_html=True)
        st.write("")

    def _render_table(self, accounts: list[BankAccount]) -> None:
        """Shows the account list with balance and balance date (REQ-001)."""
        if not accounts:
            st.markdown(
                '<div class="ct-empty"><div class="ct-empty-icon">+</div>'
                '<div class="ct-empty-title">No bank accounts yet</div>'
                "Add your first account in the <b>Add account</b> tab below.</div>",
                unsafe_allow_html=True,
            )
            return
        ordered = sorted(accounts, key=lambda account: (account.name.casefold(), account.account_id))
        rows = [
            {
                "Account": account.name,
                "Bank": account.bank,
                "Currency": account.currency,
                "Balance": account.balance.amount,
                "Balance date": account.balance_date,
            }
            for account in ordered
        ]
        st.dataframe(
            rows,
            hide_index=True,
            width="stretch",
            column_config={
                "Balance": st.column_config.NumberColumn(format="%,.2f"),
                "Balance date": st.column_config.DateColumn(format="YYYY-MM-DD"),
            },
        )

    def _render_add_form(self) -> None:
        """Draws the form that creates a new bank account (REQ-001)."""
        with st.form("account_add_form"):
            left, right = st.columns(2)
            name = left.text_input(
                "Account name", key="account_add_name", placeholder="e.g. Operating account"
            )
            bank = right.text_input("Bank", key="account_add_bank", placeholder="e.g. Alpine Cantonal Bank")
            first, second, third = st.columns(3)
            currency = first.selectbox("Currency", _CURRENCIES, index=0, key="account_add_currency")
            balance_text = second.text_input(
                "Current balance",
                key="account_add_balance",
                placeholder="e.g. 12500.00",
            )
            balance_date = third.date_input(
                "Balance date",
                value=date.today(),
                key="account_add_balance_date",
                format="YYYY-MM-DD",
            )
            submitted = st.form_submit_button(
                "Add account", type="primary", icon=":material/add:"
            )
        if submitted:
            self.create_account(name, bank, currency, balance_text, _date_text(balance_date))

    def _render_edit_form(self, accounts: list[BankAccount]) -> None:
        """Draws the form that edits one existing bank account (REQ-001)."""
        if not accounts:
            st.info("No bank accounts yet. Add one in the Add account tab first.")
            return
        ordered = sorted(accounts, key=lambda account: (account.name.casefold(), account.account_id))
        options = list(range(len(ordered)))
        index = st.selectbox(
            "Account",
            options,
            format_func=lambda position: self._label(ordered[position]),
            key="account_edit_select",
        )
        account = ordered[index]
        currencies = _CURRENCIES if account.currency in _CURRENCIES else [*_CURRENCIES, account.currency]
        with st.form("account_edit_form"):
            left, right = st.columns(2)
            name = left.text_input(
                "Account name", value=account.name, key=f"account_edit_name_{account.account_id}"
            )
            bank = right.text_input(
                "Bank", value=account.bank, key=f"account_edit_bank_{account.account_id}"
            )
            first, second, third = st.columns(3)
            currency = first.selectbox(
                "Currency",
                currencies,
                index=currencies.index(account.currency),
                key=f"account_edit_currency_{account.account_id}",
            )
            balance_text = second.text_input(
                "Current balance",
                value=f"{account.balance.amount:f}",
                key=f"account_edit_balance_{account.account_id}",
            )
            balance_date = third.date_input(
                "Balance date",
                value=account.balance_date,
                key=f"account_edit_balance_date_{account.account_id}",
                format="YYYY-MM-DD",
            )
            submitted = st.form_submit_button(
                "Save changes", type="primary", icon=":material/save:"
            )
        if submitted:
            self.edit_account(
                account.account_id, name, bank, currency, balance_text, _date_text(balance_date)
            )

    def _render_delete_form(self, accounts: list[BankAccount]) -> None:
        """Draws the confirmed delete action for one bank account (REQ-001)."""
        if not accounts:
            st.info("No bank accounts yet. Add one in the Add account tab first.")
            return
        ordered = sorted(accounts, key=lambda account: (account.name.casefold(), account.account_id))
        options = list(range(len(ordered)))
        index = st.selectbox(
            "Account",
            options,
            format_func=lambda position: self._label(ordered[position]),
            key="account_delete_select",
        )
        account = ordered[index]
        st.markdown(
            '<div class="ct-alert ct-alert-crit"><div class="ct-alert-icon">!</div><div>'
            f'<div class="ct-alert-title">{html.escape(account.name)} · {html.escape(account.bank)}</div>'
            f'<div class="ct-alert-body">Balance {account.balance.amount:,.2f} {html.escape(account.currency)}, '
            f"balance date {account.balance_date.isoformat()}. Deleting removes the account from the cash "
            "position and the forecast.</div></div></div>",
            unsafe_allow_html=True,
        )
        with st.form("account_delete_form"):
            confirmed = st.checkbox(
                "I confirm that this account should be deleted.",
                key=f"account_delete_confirm_{account.account_id}",
            )
            submitted = st.form_submit_button("Delete account", icon=":material/delete:")
        if submitted:
            if not confirmed:
                st.session_state[_MESSAGE_KEY] = (
                    "error",
                    "Please tick the confirmation box before deleting the account.",
                )
                st.rerun()
                return
            self.delete_account(account.account_id)

    def _label(self, account: BankAccount) -> str:
        """Returns the business label of an account shown in the selection boxes (REQ-001)."""
        return f"{account.name} ({account.bank}, {account.currency})"
