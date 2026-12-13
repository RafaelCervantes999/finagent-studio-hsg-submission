"""Manually entered scheduled inflow or outflow on a given date for a given account (REQ-003)."""

from datetime import date

from src.money import Money


class ScheduledFlow:
    """A manually entered inflow or outflow on a given date for a given account (REQ-003)."""

    flow_id: str
    description: str
    account_id: str
    currency: str
    amount: Money
    flow_date: date
    direction: str

    def __init__(
        self,
        flow_id: str,
        description: str,
        account_id: str,
        currency: str,
        amount: Money,
        flow_date: date,
        direction: str,
    ) -> None:
        """Create a scheduled flow with its description, account, currency, amount, date and direction (REQ-003)."""
        self.flow_id = flow_id
        self.description = description
        self.account_id = account_id
        self.currency = currency
        self.amount = amount
        self.flow_date = flow_date
        self.direction = direction

    def __eq__(self, other: object) -> bool:
        """Return whether both scheduled flows carry the same identifier and the same recorded values."""
        if not isinstance(other, ScheduledFlow):
            return NotImplemented
        return (
            self.flow_id == other.flow_id
            and self.description == other.description
            and self.account_id == other.account_id
            and self.currency == other.currency
            and self.amount == other.amount
            and self.flow_date == other.flow_date
            and self.direction == other.direction
        )

    def __repr__(self) -> str:
        """Return a readable representation of the scheduled flow."""
        return (
            f"ScheduledFlow(flow_id={self.flow_id!r}, description={self.description!r}, "
            f"account_id={self.account_id!r}, currency={self.currency!r}, "
            f"amount={self.amount!r}, flow_date={self.flow_date!r}, direction={self.direction!r})"
        )
