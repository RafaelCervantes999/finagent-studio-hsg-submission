"""SQLite-backed persistence of bank accounts (REQ-001, REQ-011)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import get_type_hints

from src.bank_account import BankAccount
from src.database import Database


class AccountRepository:
    """SQLite-backed persistence of bank accounts (REQ-001, REQ-011)."""

    database: Database

    def __init__(self, database: Database) -> None:
        """Create the repository for the given database and make sure the account table carries every account column (REQ-001, REQ-011)."""
        self.database = database
        self.database.initialize_schema()
        self._ensure_account_columns()

    def _ensure_account_columns(self) -> None:
        """Add the account id, bank and balance date columns when an older account table lacks them (REQ-001, REQ-011)."""
        conn = self.database.connection()
        try:
            existing = {row[1] for row in conn.execute("PRAGMA table_info(accounts)").fetchall()}
            if "account_id" not in existing:
                conn.execute("ALTER TABLE accounts ADD COLUMN account_id TEXT")
            if "bank" not in existing:
                conn.execute("ALTER TABLE accounts ADD COLUMN bank TEXT")
            if "balance_date" not in existing:
                conn.execute("ALTER TABLE accounts ADD COLUMN balance_date TEXT")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_account_id ON accounts(account_id)"
            )
            conn.commit()
        finally:
            conn.close()

    def save(self, account: BankAccount) -> None:
        """Inserts or updates the account row (REQ-001, REQ-011)."""
        conn = self.database.connection()
        try:
            row = conn.execute(
                "SELECT id FROM accounts WHERE account_id = ?",
                (account.account_id,),
            ).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO accounts (account_id, name, bank, currency, balance, balance_date)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        account.account_id,
                        account.name,
                        account.bank,
                        account.currency,
                        str(account.balance.amount),
                        account.balance_date.isoformat(),
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE accounts
                    SET name = ?, bank = ?, currency = ?, balance = ?, balance_date = ?
                    WHERE account_id = ?
                    """,
                    (
                        account.name,
                        account.bank,
                        account.currency,
                        str(account.balance.amount),
                        account.balance_date.isoformat(),
                        account.account_id,
                    ),
                )
            conn.commit()
        finally:
            conn.close()

    def find_all(self) -> list[BankAccount]:
        """Returns all accounts stored in SQLite (REQ-001, REQ-011)."""
        conn = self.database.connection()
        try:
            rows = conn.execute(
                """
                SELECT account_id, name, bank, currency, balance, balance_date
                FROM accounts
                ORDER BY id
                """
            ).fetchall()
        finally:
            conn.close()
        return [self._to_account(row) for row in rows]

    def find_by_id(self, account_id: str) -> BankAccount | None:
        """Returns the account with that id or None when it does not exist (REQ-001, REQ-011)."""
        conn = self.database.connection()
        try:
            row = conn.execute(
                """
                SELECT account_id, name, bank, currency, balance, balance_date
                FROM accounts
                WHERE account_id = ?
                """,
                (account_id,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return self._to_account(row)

    def delete(self, account_id: str) -> None:
        """Deletes the account row with that id (REQ-001, REQ-011)."""
        conn = self.database.connection()
        try:
            conn.execute("DELETE FROM accounts WHERE account_id = ?", (account_id,))
            conn.commit()
        finally:
            conn.close()

    def _to_account(self, row: tuple) -> BankAccount:
        """Returns the bank account built from one stored row (REQ-001, REQ-011)."""
        account_id, name, bank, currency, balance, balance_date = row
        # The balance value type is taken from the bank account itself so this
        # repository depends only on the database and on the account it stores.
        balance_type = get_type_hints(BankAccount)["balance"]
        return BankAccount(
            account_id=account_id,
            name=name,
            bank=bank,
            currency=currency,
            balance=balance_type(Decimal(balance), currency),
            balance_date=date.fromisoformat(balance_date),
        )
