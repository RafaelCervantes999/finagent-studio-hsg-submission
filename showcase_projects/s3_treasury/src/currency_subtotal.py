"""Subtotal of all accounts held in one currency (REQ-015)."""

from src.money import Money


class CurrencySubtotal:
    """The subtotal of all accounts held in one currency (REQ-015)."""

    currency: str
    total: Money

    def __init__(self, currency: str, total: Money) -> None:
        """Create the subtotal of one currency from its currency code and summed total (REQ-015)."""
        self.currency = currency
        self.total = total

    def __eq__(self, other: object) -> bool:
        """Return whether both the currency and the total are equal."""
        if not isinstance(other, CurrencySubtotal):
            return NotImplemented
        return self.currency == other.currency and self.total == other.total

    def __repr__(self) -> str:
        """Return a readable representation of the currency subtotal."""
        return f"CurrencySubtotal(currency={self.currency!r}, total={self.total!r})"
