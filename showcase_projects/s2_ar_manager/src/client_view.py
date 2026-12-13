"""Client screen of the Global Accounts Receivable Manager.

Implements REQ-001 (client profiles), REQ-002 (client field validation),
REQ-003 (client deletion restriction) and REQ-026 (field length limits) on
screen: the page lists every client profile, offers a form to create a client,
a form to edit an existing client and a confirmed deletion action.
"""

from __future__ import annotations

import streamlit as st

from src.client import Client
from src.client_service import ClientService
from src.currency import Currency
from src.validation_error import ValidationError

_MESSAGE_KEY = "client_view_message"


class ClientView:
    """Client screen: list, create, edit and delete client profiles.

    Implements REQ-001, REQ-002, REQ-003 and REQ-026.

    Every action of the requirements has a widget on this page: the create form
    calls :meth:`submit_client`, the edit form calls :meth:`update_client` and
    the confirmed deletion form calls :meth:`delete_client`. Validation
    messages of the client service are shown to the user as errors.
    """

    client_service: ClientService

    def __init__(self, client_service: ClientService) -> None:
        """Create the view over the client service (REQ-001)."""
        self.client_service = client_service

    def render_client_list(self) -> None:
        """Render the client page with its list and its actions (REQ-001, REQ-003)."""
        st.header("Clients")
        st.caption(
            "Maintain client profiles with their billing currency and default "
            "payment terms, and see which clients are registered."
        )
        self._show_kept_message()

        clients = self.client_service.list_clients()

        if clients:
            st.dataframe(
                self._client_rows(clients),
                hide_index=True,
                width="stretch",
            )
        else:
            st.info("No clients yet. Create the first client with the form below.")

        self._render_create_form()
        self._render_edit_form(clients)
        self._render_delete_form(clients)

    def submit_client(
        self,
        name: str,
        country: str,
        contact_email: str,
        billing_currency: Currency,
        default_terms_days: int,
    ) -> None:
        """Create a client from the form values and keep the outcome (REQ-001, REQ-002, REQ-026)."""
        try:
            client = self.client_service.create_client(
                name=name,
                country=country,
                contact_email=contact_email,
                billing_currency=billing_currency,
                default_terms_days=default_terms_days,
            )
        except ValidationError as error:
            self._keep_message("error", error.message)
            st.rerun()
            return

        self._keep_message("success", "The client '" + client.name + "' was saved.")
        st.rerun()

    def update_client(
        self,
        client_id: str,
        name: str,
        country: str,
        contact_email: str,
        billing_currency: Currency,
        default_terms_days: int,
    ) -> None:
        """Save the edited master data of an existing client (REQ-001, REQ-002, REQ-026)."""
        try:
            client = self.client_service.update_client(
                client_id=client_id,
                name=name,
                country=country,
                contact_email=contact_email,
                billing_currency=billing_currency,
                default_terms_days=default_terms_days,
            )
        except ValidationError as error:
            self._keep_message("error", error.message)
            st.rerun()
            return

        self._keep_message(
            "success", "The changes to the client '" + client.name + "' were saved."
        )
        st.rerun()

    def delete_client(self, client_id: str) -> None:
        """Delete a client that has no invoices and keep the outcome (REQ-003)."""
        client = self.client_service.get_client(client_id)
        client_name = client.name

        try:
            self.client_service.delete_client(client_id)
        except ValidationError as error:
            self._keep_message("error", error.message)
            st.rerun()
            return

        self._keep_message(
            "success", "The client '" + client_name + "' was deleted."
        )
        st.rerun()

    def _render_create_form(self) -> None:
        """Render the form that creates a new client profile (REQ-001, REQ-002, REQ-026)."""
        st.subheader("New client")
        with st.form("client_create_form", clear_on_submit=True):
            name = st.text_input("Client name", key="create_client_name")
            country = st.text_input("Country", key="create_client_country")
            contact_email = st.text_input(
                "Contact email", key="create_client_email"
            )
            billing_currency = st.selectbox(
                "Billing currency",
                options=list(Currency),
                format_func=lambda currency: currency.value,
                key="create_client_currency",
            )
            default_terms_days = st.number_input(
                "Default payment terms (days)",
                min_value=0,
                value=30,
                step=1,
                key="create_client_terms",
            )
            submitted = st.form_submit_button("Save client")

        if submitted:
            self.submit_client(
                name=name,
                country=country,
                contact_email=contact_email,
                billing_currency=billing_currency,
                default_terms_days=int(default_terms_days),
            )

    def _render_edit_form(self, clients: list[Client]) -> None:
        """Render the form that edits an existing client profile (REQ-001, REQ-002, REQ-026)."""
        st.subheader("Edit client")
        if not clients:
            st.info("There is no client to edit yet. Create one first.")
            return

        selected_name = st.selectbox(
            "Client to edit",
            options=[client.name for client in clients],
            key="edit_client_selection",
        )
        client = self._find_client(clients, selected_name)

        currency_options = list(Currency)
        try:
            currency_index = currency_options.index(client.billing_currency)
        except ValueError:
            currency_index = 0

        with st.form("client_edit_form"):
            name = st.text_input(
                "Client name",
                value=client.name,
                key="edit_client_name_" + client.id,
            )
            country = st.text_input(
                "Country",
                value=client.country,
                key="edit_client_country_" + client.id,
            )
            contact_email = st.text_input(
                "Contact email",
                value=client.contact_email,
                key="edit_client_email_" + client.id,
            )
            billing_currency = st.selectbox(
                "Billing currency",
                options=currency_options,
                index=currency_index,
                format_func=lambda currency: currency.value,
                key="edit_client_currency_" + client.id,
            )
            default_terms_days = st.number_input(
                "Default payment terms (days)",
                min_value=0,
                value=int(client.default_terms_days),
                step=1,
                key="edit_client_terms_" + client.id,
            )
            submitted = st.form_submit_button("Save changes")

        if submitted:
            self.update_client(
                client_id=client.id,
                name=name,
                country=country,
                contact_email=contact_email,
                billing_currency=billing_currency,
                default_terms_days=int(default_terms_days),
            )

    def _render_delete_form(self, clients: list[Client]) -> None:
        """Render the confirmed deletion of a client without invoices (REQ-003)."""
        st.subheader("Delete client")
        if not clients:
            st.info("There is no client to delete yet.")
            return

        selected_name = st.selectbox(
            "Client to delete",
            options=[client.name for client in clients],
            key="delete_client_selection",
        )
        client = self._find_client(clients, selected_name)

        with st.form("client_delete_form"):
            confirmed = st.checkbox(
                "I confirm that the client '"
                + client.name
                + "' should be deleted.",
                key="delete_client_confirmation_" + client.id,
            )
            submitted = st.form_submit_button("Delete client")

        if submitted:
            if not confirmed:
                self._keep_message(
                    "error",
                    "Please tick the confirmation box before deleting the client.",
                )
                st.rerun()
                return
            self.delete_client(client.id)

    @staticmethod
    def _find_client(clients: list[Client], name: str) -> Client:
        """Return the client with the given business name (REQ-001)."""
        for client in clients:
            if client.name == name:
                return client
        raise ValidationError(
            "name", "The selected client is no longer available. Please reload the page."
        )

    @staticmethod
    def _client_rows(clients: list[Client]) -> list[dict]:
        """Build the readable table rows of the client list (REQ-001)."""
        return [
            {
                "Client": client.name,
                "Country": client.country,
                "Contact email": client.contact_email,
                "Billing currency": client.billing_currency.value,
                "Default terms (days)": client.default_terms_days,
            }
            for client in clients
        ]

    @staticmethod
    def _keep_message(kind: str, text: str) -> None:
        """Keep the outcome of an action for the next page run (REQ-001, REQ-003)."""
        st.session_state[_MESSAGE_KEY] = {"kind": kind, "text": text}

    @staticmethod
    def _show_kept_message() -> None:
        """Show and clear the outcome kept from the previous action (REQ-001, REQ-003)."""
        if _MESSAGE_KEY not in st.session_state:
            return
        message = st.session_state[_MESSAGE_KEY]
        del st.session_state[_MESSAGE_KEY]
        if message["kind"] == "error":
            st.error(message["text"])
        else:
            st.success(message["text"])
