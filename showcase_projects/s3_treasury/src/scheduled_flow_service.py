"""Service for recording and listing manually entered scheduled flows (REQ-003, REQ-004)."""

from __future__ import annotations

import uuid

from src.account_repository import AccountRepository
from src.scheduled_flow import ScheduledFlow
from src.scheduled_flow_repository import ScheduledFlowRepository
from src.validation_error import ValidationError
from src.value_parser import ValueParser


class ScheduledFlowService:
    """Validates and stores manually entered scheduled flows (REQ-003, REQ-004)."""

    flow_repository: ScheduledFlowRepository
    account_repository: AccountRepository
    value_parser: ValueParser

    def __init__(
        self,
        flow_repository: ScheduledFlowRepository,
        account_repository: AccountRepository,
        value_parser: ValueParser,
    ) -> None:
        """Create the service with its flow repository, account repository and value parser (REQ-003, REQ-004)."""
        self.flow_repository = flow_repository
        self.account_repository = account_repository
        self.value_parser = value_parser

    def record_flow(
        self,
        description: str,
        account_id: str,
        currency: str,
        amount_text: str,
        date_text: str,
        direction: str,
    ) -> ScheduledFlow:
        """Returns the stored flow after validating its amount, currency, date and account (REQ-003, REQ-004)."""
        if description is None or not description.strip():
            raise ValidationError("Description", "Please enter a description.")
        if account_id is None or not account_id.strip():
            raise ValidationError("Account", "Please select an account.")
        if amount_text is None or not amount_text.strip():
            raise ValidationError("Amount", "Please enter an amount.")
        if date_text is None or not date_text.strip():
            raise ValidationError("Date", "Please enter a date.")
        if direction is None or not direction.strip():
            raise ValidationError("Direction", "Please choose inflow or outflow.")

        normalized_direction = direction.strip().lower()
        if normalized_direction not in ("inflow", "outflow"):
            raise ValidationError("Direction", "Please choose inflow or outflow.")

        currency_code = self.value_parser.parse_currency(currency, "Currency")
        amount = self.value_parser.parse_amount(
            f"{amount_text.strip()} {currency_code}", "Amount"
        )
        flow_date = self.value_parser.parse_date(date_text, "Date")

        account = self.account_repository.find_by_id(account_id)
        if account is None:
            raise ValidationError("Account", "The selected account does not exist.")

        flow = ScheduledFlow(
            flow_id=uuid.uuid4().hex,
            description=description,
            account_id=account_id,
            currency=currency_code,
            amount=amount,
            flow_date=flow_date,
            direction=normalized_direction,
        )
        self.flow_repository.save(flow)
        return flow

    def list_flows(self) -> list[ScheduledFlow]:
        """Returns all stored scheduled flows ordered by date (REQ-003)."""
        flows = self.flow_repository.find_all()
        return sorted(flows, key=lambda flow: flow.flow_date)
