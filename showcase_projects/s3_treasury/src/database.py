import sqlite3


class Database:
    """Owns the SQLite database file and its schema (REQ-011)."""

    def __init__(self, path: str) -> None:
        self.path = path

    def connection(self) -> sqlite3.Connection:
        """Returns an open connection to the SQLite database file (REQ-011)."""
        return sqlite3.connect(self.path)

    def initialize_schema(self) -> None:
        """Creates the account, scheduled flow and AR item tables if they do not exist (REQ-011)."""
        conn = self.connection()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    balance TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scheduled_flows (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    description TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    due_date TEXT NOT NULL,
                    direction TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ar_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    invoice_number TEXT NOT NULL,
                    client_name TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    due_date TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()
