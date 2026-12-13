"""Bank account row holding one currency, its balance and the balance date used for the stale flag (REQ-001, REQ-007)."""

from datetime import date

from src.money import Money


class BankAccount:
    """One bank account row with exactly one currency, its balance and the balance date used for the stale flag (REQ-001, REQ-007)."""

    account_id: str
    name: str
    bank: str
    currency: str
    balance: Money
    balance_date: date

    def __init__(
        self,
        account_id: str,
        name: str,
        bank: str,
        currency: str,
        balance: Money,
        balance_date: date,
    ) -> None:
        """Create a bank account with its name, bank, currency, current balance and balance date (REQ-001)."""
        self.account_id = account_id
        self.name = name
        self.bank = bank
        self.currency = currency
        self.balance = balance
        self.balance_date = balance_date

    def is_stale(self, as_of_date: date, threshold_days: int) -> bool:
        """Returns True when the balance date is more than threshold_days before the as_of_date (REQ-007)."""
        days_before_as_of = (as_of_date - self.balance_date).days
        return days_before_as_of > threshold_days
