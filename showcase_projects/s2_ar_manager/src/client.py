"""Client master data for the Global Accounts Receivable Manager.

Implements REQ-001 (client profiles), REQ-002 (client field validation),
REQ-004 (scope of client changes) and REQ-026 (field length limits).
"""

from __future__ import annotations

import re

from src.currency import Currency
from src.validation_error import ValidationError

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_MAX_NAME_LENGTH = 100
_MAX_COUNTRY_LENGTH = 60
_MIN_TERMS_DAYS = 0
_MAX_TERMS_DAYS = 365


class Client:
    """A client profile with billing currency and default payment terms.

    Implements REQ-001, REQ-002, REQ-004 and REQ-026.

    The client's billing currency and default terms are master data. Changing
    them affects only invoices created afterwards; already issued invoices keep
    their snapshotted currency and terms. Name uniqueness is enforced by the
    client service/repository because it requires knowledge of all clients.
    """

    id: str
    name: str
    country: str
    contact_email: str
    billing_currency: Currency
    default_terms_days: int

    def __init__(
        self,
        id: str,
        name: str,
        country: str,
        contact_email: str,
        billing_currency: Currency,
        default_terms_days: int,
    ) -> None:
        """Create a client profile with the given master data (REQ-001)."""
        self.id = id
        self.name = name
        self.country = country
        self.contact_email = contact_email
        self.billing_currency = billing_currency
        self.default_terms_days = default_terms_days

    def validate(self) -> list[str]:
        """Return validation messages for the current client data.

        Implements REQ-002 and REQ-026. The returned messages are suitable for
        display to the user and do not contain requirement identifiers.
        """
        return [
            message
            for _field, message in self._validation_errors(
                name=self.name,
                country=self.country,
                contact_email=self.contact_email,
                billing_currency=self.billing_currency,
                default_terms_days=self.default_terms_days,
            )
        ]

    def update_details(
        self,
        name: str,
        country: str,
        contact_email: str,
        billing_currency: Currency,
        default_terms_days: int,
    ) -> None:
        """Update the client's master data after validating the new values.

        Implements REQ-001 and REQ-004. The update is atomic: if any field is
        invalid, no attribute is changed and a ValidationError is raised for the
        first invalid field. Existing invoices are not touched; they keep their
        snapshotted currency and terms.
        """
        errors = self._validation_errors(
            name=name,
            country=country,
            contact_email=contact_email,
            billing_currency=billing_currency,
            default_terms_days=default_terms_days,
        )
        if errors:
            field, message = errors[0]
            raise ValidationError(field, message)

        self.name = name
        self.country = country
        self.contact_email = contact_email
        self.billing_currency = billing_currency
        self.default_terms_days = default_terms_days

    @staticmethod
    def _validation_errors(
        name: str,
        country: str,
        contact_email: str,
        billing_currency: Currency,
        default_terms_days: int,
    ) -> list[tuple[str, str]]:
        """Collect field-level validation errors for client master data.

        Implements REQ-002 and REQ-026.
        """
        errors: list[tuple[str, str]] = []

        if not isinstance(name, str) or not name.strip():
            errors.append(("name", "Client name is required."))
        elif len(name) > _MAX_NAME_LENGTH:
            errors.append(
                (
                    "name",
                    f"Client name must be at most {_MAX_NAME_LENGTH} characters.",
                )
            )

        if not isinstance(country, str) or not country.strip():
            errors.append(("country", "Country is required."))
        elif len(country) > _MAX_COUNTRY_LENGTH:
            errors.append(
                (
                    "country",
                    f"Country must be at most {_MAX_COUNTRY_LENGTH} characters.",
                )
            )

        if not isinstance(contact_email, str) or not contact_email.strip():
            errors.append(("contact_email", "Contact email is required."))
        elif not _EMAIL_PATTERN.fullmatch(contact_email.strip()):
            errors.append(
                (
                    "contact_email",
                    "Contact email must be a valid address such as name@example.com.",
                )
            )

        if not isinstance(billing_currency, Currency):
            errors.append(
                (
                    "billing_currency",
                    "Billing currency must be one of CHF, EUR, USD, GBP or JPY.",
                )
            )

        if isinstance(default_terms_days, bool) or not isinstance(
            default_terms_days, int
        ):
            errors.append(
                (
                    "default_terms_days",
                    "Default terms must be a whole number of days.",
                )
            )
        elif not (_MIN_TERMS_DAYS <= default_terms_days <= _MAX_TERMS_DAYS):
            errors.append(
                (
                    "default_terms_days",
                    f"Default terms must be between {_MIN_TERMS_DAYS} and "
                    f"{_MAX_TERMS_DAYS} days.",
                )
            )

        return errors
