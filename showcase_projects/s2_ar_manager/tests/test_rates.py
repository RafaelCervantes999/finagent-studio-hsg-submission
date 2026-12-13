import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_support import Env
from src.currency import Currency
from src.money import Money
from src.validation_error import ValidationError


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path / "data.json")


@pytest.mark.req("REQ-010")
def test_duplicate_rate_for_same_currency_and_date_rejected(env):
    env.eur_rate("0.9400", date(2026, 1, 1))
    with pytest.raises(ValidationError):
        env.eur_rate("0.9425", date(2026, 1, 1))
    assert len(env.fx_rate_service.list_rates()) == 1


@pytest.mark.req("REQ-010")
def test_zero_rate_rejected(env):
    with pytest.raises(ValidationError):
        env.eur_rate("0", date(2026, 1, 1))


@pytest.mark.req("REQ-010")
def test_rate_with_seven_decimals_rejected(env):
    with pytest.raises(ValidationError):
        env.eur_rate("0.9425123", date(2026, 1, 1))


@pytest.mark.req("REQ-010")
def test_future_dated_rate_accepted(env):
    rate = env.eur_rate("0.9500", date(2026, 3, 1))
    assert rate.effective_date == date(2026, 3, 1)
    assert rate.currency == Currency.EUR


@pytest.mark.req("REQ-011")
def test_latest_rate_on_or_before_invoice_date_is_snapshotted(env):
    env.eur_rate("0.9400", date(2026, 1, 1))
    env.eur_rate("0.9425", date(2026, 1, 5))
    client = env.client()
    draft = env.draft(client, date(2026, 1, 10), date(2026, 1, 10))
    env.add_line(draft)
    issued = env.issue(draft, date(2026, 1, 10), date(2026, 1, 10))
    assert issued.exchange_rate == Decimal("0.9425")
    assert issued.rate_effective_date == date(2026, 1, 5)


@pytest.mark.req("REQ-011")
def test_issue_without_applicable_rate_rejected(env):
    client = env.client()
    draft = env.draft(client)
    env.add_line(draft)
    with pytest.raises(ValidationError):
        env.invoice_service.issue_invoice(draft.id, date(2026, 1, 10), date(2026, 1, 10))


@pytest.mark.req("REQ-011")
def test_stored_rate_and_chf_value_unchanged_by_newer_rate(env):
    env.eur_rate("0.9425", date(2026, 1, 5))
    issued = env.issued_eur_invoice()
    assert issued.chf_value == Money(Decimal("1507.99"), "CHF")
    env.eur_rate("0.9500", date(2026, 2, 1))
    stored = env.reload(issued)
    assert stored.exchange_rate == Decimal("0.9425")
    assert stored.rate_effective_date == date(2026, 1, 5)
    assert stored.chf_value == Money(Decimal("1507.99"), "CHF")


@pytest.mark.req("REQ-012")
def test_delete_rate_used_by_issued_invoice_rejected(env):
    rate = env.eur_rate("0.9425", date(2026, 1, 5))
    env.issued_eur_invoice()
    with pytest.raises(ValidationError):
        env.fx_rate_service.delete_rate(rate.id)
    assert len(env.fx_rate_service.list_rates()) == 1


@pytest.mark.req("REQ-012")
def test_delete_unused_rate_accepted(env):
    rate = env.eur_rate("0.9500", date(2026, 3, 1))
    env.fx_rate_service.delete_rate(rate.id)
    assert env.fx_rate_service.list_rates() == []


@pytest.mark.req("REQ-012")
def test_update_unused_rate_accepted(env):
    rate = env.eur_rate("0.9500", date(2026, 3, 1))
    updated = env.fx_rate_service.update_rate(
        rate.id, Decimal("0.9600"), date(2026, 3, 1)
    )
    assert updated.rate == Decimal("0.9600")
