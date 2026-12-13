"""Client application service for the Global Accounts Receivable Manager.

Implements REQ-001 (client profiles), REQ-002 (client field validation and
case-insensitive name uniqueness), REQ-003 (client deletion restriction),
REQ-004 (scope of client changes) and REQ-026 (field length limits).

The service is the only place that decides whether a client may be created,
edited or deleted; the repositories below it only read and write data.
"""

from __future__ import annotations

import uuid

from src.client import Client
from src.client_repository import ClientRepository
from src.currency import Currency
from src.invoice_repository import InvoiceRepository
from src.validation_error import ValidationError


class ClientService:
    """Creates, edits, lists and deletes client profiles.

    Implements REQ-001, REQ-002, REQ-003, REQ-004 and REQ-026.

    The service enforces field validation, case-insensitive uniqueness of the
    client name and the rule that a client with invoices cannot be deleted.
    Changing a client's billing currency or default terms only affects invoices
    created afterwards; existing invoices keep their snapshotted values.
    """

    client_repository: ClientRepository
    invoice_repository: InvoiceRepository

    def __init__(
        self,
        client_repository: ClientRepository,
        invoice_repository: InvoiceRepository,
    ) -> None:
        """Create the service over the client and invoice repositories (REQ-001)."""
        self.client_repository = client_repository
        self.invoice_repository = invoice_repository

    def create_client(
        self,
        name: str,
        country: str,
        contact_email: str,
        billing_currency: Currency,
        default_terms_days: int,
    ) -> Client:
        """Create and store a new client profile (REQ-001, REQ-002, REQ-026).

        The field values are validated before the name uniqueness check runs,
        so a form with several mistakes reports the first offending field. A
        client name that already exists, compared case-insensitively, is
        rejected.
        """
        client = Client(
            id=self._new_client_id(),
            name=name,
            country=country,
            contact_email=contact_email,
            billing_currency=billing_currency,
            default_terms_days=default_terms_days,
        )

        # Re-applying the values runs the full field validation of the client
        # and raises for the first invalid field (REQ-002, REQ-026).
        client.update_details(
            name=name,
            country=country,
            contact_email=contact_email,
            billing_currency=billing_currency,
            default_terms_days=default_terms_days,
        )

        self._ensure_name_available(name=client.name, exclude_id="")

        self.client_repository.save(client)
        return client

    def update_client(
        self,
        client_id: str,
        name: str,
        country: str,
        contact_email: str,
        billing_currency: Currency,
        default_terms_days: int,
    ) -> Client:
        """Edit an existing client profile (REQ-001, REQ-002, REQ-004, REQ-026).

        The name uniqueness check ignores the client being edited. Only the
        client master data changes; invoices already created keep the currency
        and terms they stored, while drafts pick up the new terms when issued.
        """
        client = self.client_repository.get(client_id)

        self._ensure_name_available(name=name, exclude_id=client.id)

        client.update_details(
            name=name,
            country=country,
            contact_email=contact_email,
            billing_currency=billing_currency,
            default_terms_days=default_terms_days,
        )

        self.client_repository.save(client)
        return client

    def delete_client(self, client_id: str) -> None:
        """Delete a client, but only when it has no invoices (REQ-003)."""
        client = self.client_repository.get(client_id)

        invoices = self.invoice_repository.list_by_client(client.id)
        if invoices:
            raise ValidationError(
                "client_id",
                "The client '"
                + client.name
                + "' already has invoices and cannot be deleted.",
            )

        self.client_repository.delete(client.id)

    def list_clients(self) -> list[Client]:
        """Return every stored client profile (REQ-001)."""
        return self.client_repository.list_all()

    def get_client(self, client_id: str) -> Client:
        """Return one client profile by its identifier (REQ-001)."""
        return self.client_repository.get(client_id)

    def _ensure_name_available(self, name: str, exclude_id: str) -> None:
        """Reject a client name that already exists, ignoring case (REQ-002)."""
        if not isinstance(name, str) or not name.strip():
            # The client validation already reported the missing name; guard
            # against a direct call with unusable input.
            raise ValidationError("name", "Client name is required.")

        if self.client_repository.exists_by_name(name=name, exclude_id=exclude_id):
            raise ValidationError(
                "name",
                "A client named '"
                + name.strip()
                + "' already exists. Please choose another name.",
            )

    @staticmethod
    def _new_client_id() -> str:
        """Return a fresh, never-reused identifier for a client profile (REQ-001)."""
        return "CLI-" + uuid.uuid4().hex
