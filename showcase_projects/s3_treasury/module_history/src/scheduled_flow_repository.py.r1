"""SQLite-backed persistence for manually entered scheduled flows (REQ-003, REQ-011)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.database import Database
from src.money import Money
from src.scheduled_flow import ScheduledFlow


class ScheduledFlowRepository:
    """Stores and retrieves scheduled flows in SQLite (REQ-003, REQ-011)."""

    database: Database

    def __init__(self, database: Database) -> None:
        """Create a repository using the given database (REQ-011)."""
        self.database = database

    def _ensure_schema(self) -> None:
        """Ensure the scheduled flow table has the columns needed for a complete flow (REQ-003, REQ-011)."""
        self.database.initialize_schema()
        conn = self.database.connection()
        try:
            rows = conn.execute("PRAGMA table_info(scheduled_flows)").fetchall()
            columns = {row[1] for row in rows}
            if "flow_id" not in columns:
                conn.execute("ALTER TABLE scheduled_flows ADD COLUMN flow_id TEXT")
            if "account_id" not in columns:
                conn.execute("ALTER TABLE scheduled_flows ADD COLUMN account_id TEXT")
            conn.commit()
        finally:
            conn.close()

    def save(self, flow: ScheduledFlow) -> None:
        """Insert the scheduled flow row (REQ-003, REQ-011)."""
        self._ensure_schema()
        conn = self.database.connection()
        try:
            conn.execute(
                """
                INSERT INTO scheduled_flows
                    (flow_id, description, amount, currency, due_date, direction, account_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    flow.flow_id,
                    flow.description,
                    str(flow.amount.amount),
                    flow.currency,
                    flow.flow_date.isoformat(),
                    flow.direction,
                    flow.account_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def find_all(self) -> list[ScheduledFlow]:
        """Returns all scheduled flows stored in SQLite (REQ-003, REQ-011)."""
        self._ensure_schema()
        conn = self.database.connection()
        try:
            rows = conn.execute(
                """
                SELECT id, flow_id, description, account_id, amount, currency, due_date, direction
                FROM scheduled_flows
                ORDER BY id
                """
            ).fetchall()
        finally:
            conn.close()

        flows: list[ScheduledFlow] = []
        for row in rows:
            flow_id = row[1] if row[1] is not None else str(row[0])
            description = row[2]
            account_id = row[3] if row[3] is not None else ""
            amount_text = row[4]
            currency = row[5]
            due_date_text = row[6]
            direction = row[7]
            try:
                amount = Money(Decimal(str(amount_text)), currency)
                flow_date = date.fromisoformat(due_date_text)
            except (ValueError, TypeError, ArithmeticError) as exc:
                raise ValueError(
                    f"Could not read the scheduled flow data in database file {self.database.path!r}."
                ) from exc
            flows.append(
                ScheduledFlow(
                    flow_id=str(flow_id),
                    description=description,
                    account_id=account_id,
                    currency=currency,
                    amount=amount,
                    flow_date=flow_date,
                    direction=direction,
                )
            )
        return flows
