"""Monetary value object keeping exact decimal amounts with their currency (REQ-006, REQ-013)."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from src.validation_error import ValidationError


class Money:
    """Value object that keeps every monetary amount as an exact Decimal together with its currency (REQ-006, REQ-013)."""

    amount: Decimal
    currency: str

    def __init__(self, amount: Decimal, currency: str) -> None:
        """Create a monetary value from an exact decimal amount and its currency (REQ-013)."""
        self.amount = amount
        self.currency = currency

    def add(self, other: Money) -> Money:
        """Returns the sum of two amounts in the same currency (REQ-013)."""
        self._require_same_currency(other)
        return Money(self.amount + other.amount, self.currency)

    def subtract(self, other: Money) -> Money:
        """Returns the difference of two amounts in the same currency (REQ-013)."""
        self._require_same_currency(other)
        return Money(self.amount - other.amount, self.currency)

    def multiply(self, factor: Decimal) -> Money:
        """Returns the product as an exact decimal value, unrounded (REQ-006, REQ-013)."""
        return Money(self.amount * factor, self.currency)

    def round_to_cents(self) -> Money:
        """Returns the amount rounded half-up to 2 decimals (REQ-006, REQ-013)."""
        rounded = self.amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return Money(rounded, self.currency)

    def _require_same_currency(self, other: Money) -> None:
        """Reject combining amounts held in different currencies (REQ-013)."""
        if self.currency != other.currency:
            raise ValidationError(
                "currency",
                f"Amounts in {self.currency} and {other.currency} cannot be combined.",
            )

    def __eq__(self, other: object) -> bool:
        """Return whether both amount and currency are equal."""
        if not isinstance(other, Money):
            return NotImplemented
        return self.amount == other.amount and self.currency == other.currency

    def __repr__(self) -> str:
        """Return a readable representation of the monetary value."""
        return f"Money(amount={self.amount!r}, currency={self.currency!r})"
