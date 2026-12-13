"""Deterministic 90-day CHF cash forecast with three AR collection scenarios and a collections-delay assumption (REQ-008, REQ-009, REQ-010, REQ-012, REQ-017)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from src.account_repository import AccountRepository
from src.ar_item_repository import ArItemRepository
from src.forecast_point import ForecastPoint
from src.forecast_result import ForecastResult
from src.forecast_scenario import ForecastScenario
from src.forecast_summary import ForecastSummary
from src.fx_service import FxService
from src.money import Money
from src.scheduled_flow import ScheduledFlow
from src.scheduled_flow_repository import ScheduledFlowRepository
from src.validation_error import ValidationError

HORIZON_DAYS: int = 90

MIN_COLLECTIONS_DELAY_DAYS: int = 0
MAX_COLLECTIONS_DELAY_DAYS: int = 60

SCENARIO_FACTORS: list[tuple[str, Decimal]] = [
    ("base", Decimal("0.90")),
    ("optimistic", Decimal("1.00")),
    ("pessimistic", Decimal("0.75")),
]


class ForecastService:
    """Builds the 90-day daily CHF forecast and the three AR collection scenarios with plain rule-based arithmetic and the collections-delay assumption (REQ-008, REQ-009, REQ-012, REQ-017)."""

    account_repository: AccountRepository
    ar_item_repository: ArItemRepository
    flow_repository: ScheduledFlowRepository
    fx_service: FxService

    def __init__(
        self,
        account_repository: AccountRepository,
        ar_item_repository: ArItemRepository,
        flow_repository: ScheduledFlowRepository,
        fx_service: FxService,
    ) -> None:
        """Create the service from the account, AR item and scheduled flow repositories plus the FX service (REQ-008, REQ-012)."""
        self.account_repository = account_repository
        self.ar_item_repository = ar_item_repository
        self.flow_repository = flow_repository
        self.fx_service = fx_service

    def generate_forecast(
        self,
        as_of_date: date,
        collections_delay_days: int = 0,
    ) -> ForecastResult:
        """Returns the three scenarios with their 90 daily CHF points, the 30/60/90-day summaries and the collections delay used, computed by the same rule-based arithmetic on every run (REQ-008, REQ-009, REQ-010, REQ-012, REQ-017).

        Args:
            as_of_date: The date the forecast starts from; the first forecast day is the next day
                and the horizon ends 90 days after as_of_date.
            collections_delay_days: Whole days from 0 to 60 (default 0) by which every AR item's
                expected receipt date is shifted later before the scenario collection factor is
                applied; items shifted past the 90-day horizon drop out. Scheduled flows keep
                their undelayed dates and are counted in full in every scenario.

        Returns:
            The ForecastResult holding the three scenarios with 90 daily CHF points, their
            30/60/90-day summaries and the collections delay used.

        Raises:
            ValidationError: If collections_delay_days is not a whole number of days from 0 to 60;
                the value is neither rounded nor stored, and nothing is computed from it.
        """
        delay_days = self._validate_collections_delay(collections_delay_days)

        opening_balance = self._opening_cash_chf(as_of_date)
        first_day = as_of_date + timedelta(days=1)
        days: list[date] = [first_day + timedelta(days=offset) for offset in range(HORIZON_DAYS)]
        last_day = days[-1]

        ar_receipts = self._shifted_ar_receipts(as_of_date, delay_days)
        flows = self.flow_repository.find_all()
        flow_effects = self._flow_effects_chf(flows, as_of_date, first_day, last_day)

        scenarios: list[ForecastScenario] = []
        summaries: list[ForecastSummary] = []
        for scenario_name, factor in SCENARIO_FACTORS:
            collected_by_date: dict[date, Money] = {}
            for receipt_date, amount_chf in ar_receipts:
                collected = amount_chf.multiply(factor).round_to_cents()
                existing = collected_by_date.get(receipt_date)
                if existing is None:
                    collected_by_date[receipt_date] = collected
                else:
                    collected_by_date[receipt_date] = existing.add(collected)

            points: list[ForecastPoint] = []
            balance = opening_balance
            for day in days:
                receipt = collected_by_date.get(day)
                if receipt is not None:
                    balance = balance.add(receipt)
                effect = flow_effects.get(day)
                if effect is not None:
                    balance = balance.add(effect)
                points.append(ForecastPoint(day, balance))

            scenario = ForecastScenario(scenario_name, points)
            scenarios.append(scenario)
            summaries.append(self.summarize(scenario, as_of_date, delay_days))

        return ForecastResult(as_of_date, delay_days, scenarios, summaries)

    def _ar_receipts_chf(
        self,
        as_of_date: date,
        collections_delay_days: int = 0,
    ) -> dict[date, Money]:
        """Returns the CHF AR receipts keyed by their receipt date shifted later by collections_delay_days, dropping every item whose shifted date lies past the 90-day horizon (REQ-008, REQ-009, REQ-017).

        The amounts are the full CHF equivalents of the AR items, converted at the as_of_date
        rate and rounded half-up to cents; the scenario collection factor is applied by the
        caller, not here.

        Raises:
            ValidationError: If collections_delay_days is not a whole number of days from 0 to 60.
        """
        receipts: dict[date, Money] = {}
        for receipt_date, amount_chf in self._shifted_ar_receipts(as_of_date, collections_delay_days):
            existing = receipts.get(receipt_date)
            if existing is None:
                receipts[receipt_date] = amount_chf
            else:
                receipts[receipt_date] = existing.add(amount_chf)
        return receipts

    def summarize(
        self,
        scenario: ForecastScenario,
        as_of_date: date,
        collections_delay_days: int = 0,
    ) -> ForecastSummary:
        """Returns the 30/60/90-day balances and dates of one scenario, together with the collections delay used (REQ-010, REQ-017).

        Args:
            scenario: The scenario whose daily points hold the balances.
            as_of_date: The date the 30, 60 and 90 day offsets are counted from.
            collections_delay_days: The collections delay (whole days, 0 to 60) that was applied
                to the AR receipt dates of that scenario; 0 when no delay was applied.

        Returns:
            The ForecastSummary with the 30/60/90-day dates, their balances and the delay used.
        """
        day_30 = as_of_date + timedelta(days=30)
        day_60 = as_of_date + timedelta(days=60)
        day_90 = as_of_date + timedelta(days=90)
        return ForecastSummary(
            scenario_name=scenario.name,
            collections_delay_days=collections_delay_days,
            day_30=day_30,
            day_60=day_60,
            day_90=day_90,
            balance_30d=scenario.balance_on(30),
            balance_60d=scenario.balance_on(60),
            balance_90d=scenario.balance_on(90),
        )

    def _validate_collections_delay(self, collections_delay_days: int) -> int:
        """Returns the accepted collections delay in whole days, rejecting everything outside 0 to 60 (REQ-017)."""
        if isinstance(collections_delay_days, bool) or not isinstance(collections_delay_days, int):
            raise ValidationError(
                "collections_delay_days",
                "Please enter the collections delay as a whole number of days from 0 to 60.",
            )
        if (
            collections_delay_days < MIN_COLLECTIONS_DELAY_DAYS
            or collections_delay_days > MAX_COLLECTIONS_DELAY_DAYS
        ):
            raise ValidationError(
                "collections_delay_days",
                f"The collections delay must be a whole number of days from {MIN_COLLECTIONS_DELAY_DAYS} to "
                f"{MAX_COLLECTIONS_DELAY_DAYS}; {collections_delay_days} days is not allowed.",
            )
        return collections_delay_days

    def _shifted_ar_receipts(
        self,
        as_of_date: date,
        collections_delay_days: int,
    ) -> list[tuple[date, Money]]:
        """Returns one CHF AR receipt per item whose expected receipt date, shifted later by the collections delay, lies inside the 90-day horizon (REQ-008, REQ-009, REQ-017)."""
        delay_days = self._validate_collections_delay(collections_delay_days)
        first_day = as_of_date + timedelta(days=1)
        last_day = as_of_date + timedelta(days=HORIZON_DAYS)

        receipts: list[tuple[date, Money]] = []
        for item in self.ar_item_repository.find_all():
            receipt_date = item.expected_receipt_date + timedelta(days=delay_days)
            if receipt_date < first_day or receipt_date > last_day:
                continue
            converted = self.fx_service.convert(item.amount, as_of_date)
            receipts.append((receipt_date, converted.amount_chf))
        return receipts

    def _opening_cash_chf(self, as_of_date: date) -> Money:
        """Returns the total cash of all accounts converted to CHF on as_of_date (REQ-008)."""
        total = Decimal("0")
        for account in self.account_repository.find_all():
            converted = self.fx_service.convert(account.balance, as_of_date)
            total += converted.amount_chf.amount
        return Money(total, "CHF")

    def _flow_effects_chf(
        self,
        flows: list[ScheduledFlow],
        as_of_date: date,
        window_start: date,
        window_end: date,
    ) -> dict[date, Money]:
        """Returns the signed CHF effect of the scheduled flows per date on their undelayed dates, identical in every scenario and for every collections delay (REQ-008, REQ-009, REQ-017)."""
        effects: dict[date, Money] = {}
        for flow in flows:
            flow_date = flow.flow_date
            if flow_date < window_start or flow_date > window_end:
                continue
            converted = self.fx_service.convert(flow.amount, as_of_date).amount_chf
            direction = flow.direction.strip().lower()
            existing = effects.get(flow_date)
            if existing is None:
                existing = Money(Decimal("0"), "CHF")
            if direction == "inflow":
                effects[flow_date] = existing.add(converted)
            elif direction == "outflow":
                effects[flow_date] = existing.subtract(converted)
            else:
                raise ValidationError(
                    "direction",
                    f"The scheduled flow {flow.description} has no valid direction; please use inflow or outflow.",
                )
        return effects
