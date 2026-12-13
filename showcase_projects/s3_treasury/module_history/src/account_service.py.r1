"""Service that validates and persists bank account create, edit and delete operations (REQ-001, REQ-004)."""

from __future__ import annotations

import uuid
from datetime import date

from src.account_repository import AccountRepository
from src.bank_account import BankAccount
from src.money import Money
from src.validation_error import ValidationError
from src.value_parser import ValueParser


class AccountService:
    """Validates bank account data and persists create, edit and delete operations (REQ-001, REQ-004)."""

    account_repository: AccountRepository
    value_parser: ValueParser

    def __init__(self, account_repository: AccountRepository, value_parser: ValueParser) -> None:
        """Create the service over the account store and the shared value parser (REQ-001, REQ-004)."""
        self.account_repository = account_repository
        self.value_parser = value_parser

    def create_account(
        self,
        name: str,
        bank: str,
        currency: str,
        balance_text: str,
        balance_date_text: str,
    ) -> BankAccount:
        """Returns the stored account after validating its currency, amount and balance date (REQ-001, REQ-004).

        Raises ValidationError when the currency is not supported, the amount is
        malformed or has more than 2 decimals, or the balance date is invalid;
        nothing is stored in that case.
        """
        currency_code: str = self.value_parser.parse_currency(currency, "Currency")
        balance: Money = self._parse_balance(balance_text, currency_code)
        balance_date: date = self.value_parser.parse_date(balance_date_text, "Balance date")

        account = BankAccount(
            account_id=uuid.uuid4().hex,
            name=name,
            bank=bank,
            currency=currency_code,
            balance=balance,
            balance_date=balance_date,
        )
        self.account_repository.save(account)
        return account

    def update_account(
        self,
        account_id: str,
        name: str,
        bank: str,
        currency: str,
        balance_text: str,
        balance_date_text: str,
    ) -> BankAccount:
        """Returns the updated account and leaves its scheduled flows unchanged (REQ-001, REQ-004).

        Raises ValidationError when the account no longer exists, the currency is
        not supported, the amount is malformed or has more than 2 decimals, or
        the balance date is invalid; nothing is changed in that case.
        """
        existing = self.account_repository.find_by_id(account_id)
        if existing is None:
            raise ValidationError(
                "Account",
                "This account no longer exists: please reload the account list and try again.",
            )

        currency_code: str = self.value_parser.parse_currency(currency, "Currency")
        balance: Money = self._parse_balance(balance_text, currency_code)
        balance_date: date = self.value_parser.parse_date(balance_date_text, "Balance date")

        updated = BankAccount(
            account_id=existing.account_id,
            name=name,
            bank=bank,
            currency=currency_code,
            balance=balance,
            balance_date=balance_date,
        )
        self.account_repository.save(updated)
        return updated

    def delete_account(self, account_id: str) -> None:
        """Deletes the account with that id (REQ-001)."""
        self.account_repository.delete(account_id)

    def list_accounts(self) -> list[BankAccount]:
        """Returns all stored accounts ordered by name (REQ-001, REQ-015)."""
        accounts = self.account_repository.find_all()
        return sorted(accounts, key=lambda account: (account.name.casefold(), account.account_id))

    def _parse_balance(self, balance_text: str, currency_code: str) -> Money:
        """Returns the validated balance amount in the given currency, never rounded or repaired (REQ-004)."""
        text = "" if balance_text is None else balance_text.strip()
        if not text:
            raise ValidationError("Balance", "Please enter a balance.")
        return self.value_parser.parse_amount(f"{text} {currency_code}", "Balance")
