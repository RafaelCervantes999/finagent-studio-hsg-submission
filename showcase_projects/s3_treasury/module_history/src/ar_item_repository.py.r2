"""SQLite persistence for imported accounts-receivable items (REQ-002, REQ-011)."""

import sqlite3
from datetime import date
from decimal import Decimal

from src.ar_item import ArItem
from src.database import Database
from src.money import Money


def _ensure_ar_item_id_column(conn: sqlite3.Connection) -> None:
    """Adds the ar_item_id column to the ar_items table when an existing database lacks it (REQ-011)."""
    cursor = conn.execute("PRAGMA table_info(ar_items)")
    columns = [row[1] for row in cursor.fetchall()]
    if "ar_item_id" not in columns:
        conn.execute("ALTER TABLE ar_items ADD COLUMN ar_item_id TEXT")
        conn.commit()


class ArItemRepository:
    """SQLite-backed persistence of imported AR items (REQ-002, REQ-011)."""

    database: Database

    def __init__(self, database: Database) -> None:
        """Create a repository using the given database (REQ-002, REQ-011)."""
        self.database = database

    def save_many(self, items: list[ArItem]) -> None:
        """Inserts all valid AR items of one import in a single transaction (REQ-002, REQ-011)."""
        if not items:
            return
        try:
            self.database.initialize_schema()
            conn = self.database.connection()
            try:
                _ensure_ar_item_id_column(conn)
                with conn:
                    conn.executemany(
                        """
                        INSERT INTO ar_items (
                            ar_item_id,
                            invoice_number,
                            client_name,
                            amount,
                            currency,
                            due_date
                        )
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                str(item.ar_item_id),
                                item.invoice_id,
                                item.customer,
                                str(item.amount.amount),
                                item.currency,
                                item.expected_receipt_date.isoformat(),
                            )
                            for item in items
                        ],
                    )
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise RuntimeError(
                f"Could not save AR items to database file '{self.database.path}'."
            ) from exc

    def find_all(self) -> list[ArItem]:
        """Returns all imported AR items stored in SQLite (REQ-002, REQ-011)."""
        try:
            self.database.initialize_schema()
            conn = self.database.connection()
            try:
                _ensure_ar_item_id_column(conn)
                cursor = conn.execute(
                    """
                    SELECT id, ar_item_id, invoice_number, client_name, amount, currency, due_date
                    FROM ar_items
                    ORDER BY id
                    """
                )
                rows = cursor.fetchall()
            finally:
                conn.close()
            return [
                ArItem(
                    ar_item_id=(row[1] if row[1] is not None else str(row[0])),
                    customer=row[3],
                    invoice_id=row[2],
                    currency=row[5],
                    amount=Money(Decimal(row[4]), row[5]),
                    expected_receipt_date=date.fromisoformat(row[6]),
                )
                for row in rows
            ]
        except (sqlite3.Error, ValueError, ArithmeticError) as exc:
            raise RuntimeError(
                f"Could not read AR items from database file '{self.database.path}'."
            ) from exc
