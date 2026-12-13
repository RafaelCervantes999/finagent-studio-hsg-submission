"""Parsing and validation of typed and imported values (REQ-004)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from src.money import Money
from src.validation_error import ValidationError

_ALLOWED_CURRENCIES: frozenset[str] = frozenset({"CHF", "EUR", "USD", "MXN"})

_AMOUNT_PATTERN = re.compile(
    r"^\s*(?P<amount>[+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(?P<currency>[A-Za-z]{3})?\s*$"
)


class ValueParser:
    """Central validator for typed and imported values (REQ-004)."""

    def parse_amount(self, text: str, field: str) -> Money:
        """Returns the parsed amount or raises ValidationError when it is malformed, has more than 2 decimals or carries an unknown currency (REQ-004).

        The text must contain the amount and its currency code, for example
        ``1234.56 EUR``. The amount is never rounded or repaired.
        """
        if text is None:
            raise ValidationError(field, "Please enter an amount.")
        raw = text.strip()
        if not raw:
            raise ValidationError(field, "Please enter an amount.")

        match = _AMOUNT_PATTERN.match(raw)
        if match is None:
            raise ValidationError(
                field,
                f"The amount '{raw}' is a malformed number: please enter digits with at most 2 decimals, for example 1234.56 EUR.",
            )

        amount_text = match.group("amount")
        currency_text = match.group("currency")

        if "." in amount_text:
            fractional = amount_text.split(".", 1)[1]
            if len(fractional) > 2:
                raise ValidationError(
                    field,
                    f"The amount '{raw}' has too many decimals: at most 2 decimals are allowed.",
                )

        if currency_text is None:
            raise ValidationError(
                field,
                f"The amount '{raw}' is missing its currency: please include a currency code, for example 1234.56 EUR.",
            )

        currency = self.parse_currency(currency_text, field)

        try:
            amount = Decimal(amount_text)
        except InvalidOperation:
            raise ValidationError(
                field,
                f"The amount '{raw}' is a malformed number: please enter digits with at most 2 decimals, for example 1234.56 EUR.",
            ) from None

        return Money(amount, currency)

    def parse_date(self, text: str, field: str) -> date:
        """Returns the parsed date or raises ValidationError for an invalid date (REQ-004).

        Dates are accepted in ISO format, for example ``2024-01-31``. The
        rejection message names the offending value and never stores it.
        """
        if text is None:
            raise ValidationError(field, "Please enter a date.")
        raw = text.strip()
        if not raw:
            raise ValidationError(field, "Please enter a date.")
        try:
            return date.fromisoformat(raw)
        except ValueError:
            raise ValidationError(
                field,
                f"The date '{raw}' is an invalid date: please use the format YYYY-MM-DD, for example 2024-01-31.",
            ) from None

    def parse_currency(self, text: str, field: str) -> str:
        """Returns the validated currency code or raises ValidationError for an unknown currency (REQ-004)."""
        if text is None:
            raise ValidationError(field, "Please enter a currency.")
        raw = text.strip()
        if not raw:
            raise ValidationError(field, "Please enter a currency.")
        code = raw.upper()
        if code not in _ALLOWED_CURRENCIES:
            raise ValidationError(
                field,
                f"The currency '{raw}' is an unknown currency: only CHF, EUR, USD and MXN are supported.",
            )
        return code
