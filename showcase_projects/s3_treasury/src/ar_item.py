"""Accounts-receivable item imported from the AR schedule CSV (REQ-002)."""

from datetime import date

from src.money import Money


class ArItem:
    """One valid accounts-receivable row imported from the CSV schedule (REQ-002)."""

    ar_item_id: str
    customer: str
    invoice_id: str
    currency: str
    amount: Money
    expected_receipt_date: date

    def __init__(
        self,
        ar_item_id: str,
        customer: str,
        invoice_id: str,
        currency: str,
        amount: Money,
        expected_receipt_date: date,
    ) -> None:
        """Create an AR item from an already validated schedule row (REQ-002)."""
        self.ar_item_id = ar_item_id
        self.customer = customer
        self.invoice_id = invoice_id
        self.currency = currency
        self.amount = amount
        self.expected_receipt_date = expected_receipt_date

    def __eq__(self, other: object) -> bool:
        """Return whether all attributes of both AR items are equal (REQ-002)."""
        if not isinstance(other, ArItem):
            return NotImplemented
        return (
            self.ar_item_id == other.ar_item_id
            and self.customer == other.customer
            and self.invoice_id == other.invoice_id
            and self.currency == other.currency
            and self.amount == other.amount
            and self.expected_receipt_date == other.expected_receipt_date
        )

    def __repr__(self) -> str:
        """Return a readable representation of the AR item (REQ-002)."""
        return (
            "ArItem("
            f"ar_item_id={self.ar_item_id!r}, "
            f"customer={self.customer!r}, "
            f"invoice_id={self.invoice_id!r}, "
            f"currency={self.currency!r}, "
            f"amount={self.amount!r}, "
            f"expected_receipt_date={self.expected_receipt_date!r}"
            ")"
        )
