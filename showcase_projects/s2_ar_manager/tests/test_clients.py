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
from src.client import Client
from src.currency import Currency
from src.validation_error import ValidationError


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path / "data.json")


@pytest.mark.req("REQ-001")
def test_create_client_stores_exact_values(env):
    created = env.client()
    listed = env.client_service.list_clients()
    assert len(listed) == 1
    stored = env.client_service.get_client(created.id)
    assert stored.name == "Acme GmbH"
    assert stored.country == "Germany"
    assert stored.contact_email == "billing@acme.de"
    assert stored.billing_currency == Currency.EUR
    assert stored.default_terms_days == 30


@pytest.mark.req("REQ-001")
def test_update_client_default_terms(env):
    created = env.client()
    env.client_service.update_client(
        created.id, "Acme GmbH", "Germany", "billing@acme.de", Currency.EUR, 45
    )
    stored = env.client_service.get_client(created.id)
    assert stored.default_terms_days == 45


@pytest.mark.req("REQ-002")
def test_duplicate_client_name_rejected_case_insensitively(env):
    env.client(name="Acme GmbH")
    with pytest.raises(ValidationError):
        env.client(name="acme gmbh")
    assert len(env.client_service.list_clients()) == 1


@pytest.mark.req("REQ-002")
def test_invalid_email_rejected(env):
    with pytest.raises(ValidationError):
        env.client(email="acme.de")


@pytest.mark.req("REQ-002")
def test_out_of_range_terms_rejected(env):
    with pytest.raises(ValidationError):
        env.client(terms=366)


@pytest.mark.req("REQ-002")
def test_client_validation_reports_email_and_terms_together():
    client = Client("CLI-1", "Acme GmbH", "Germany", "acme.de", Currency.EUR, 366)
    messages = client.validate()
    assert len(messages) >= 2


@pytest.mark.req("REQ-002")
def test_unsupported_currency_is_not_representable():
    with pytest.raises(ValueError):
        Currency("SEK")
    assert {c.value for c in Currency} == {"CHF", "EUR", "USD", "GBP", "JPY"}


@pytest.mark.req("REQ-003")
def test_delete_client_with_invoice_rejected(env):
    client = env.client()
    env.draft(client)
    with pytest.raises(ValidationError):
        env.client_service.delete_client(client.id)
    assert env.client_service.get_client(client.id).name == "Acme GmbH"


@pytest.mark.req("REQ-003")
def test_delete_client_without_invoices(env):
    client = env.client(name="Beta Ltd", country="United Kingdom", email="billing@beta.co.uk")
    env.client_service.delete_client(client.id)
    assert env.client_service.list_clients() == []


@pytest.mark.req("REQ-004")
def test_draft_keeps_currency_and_takes_new_terms_on_issue(env):
    client = env.client(currency=Currency.EUR, terms=30)
    env.eur_rate("0.9425", date(2026, 1, 1))
    draft = env.draft(client)
    env.add_line(draft)
    env.client_service.update_client(
        client.id, "Acme GmbH", "Germany", "billing@acme.de", Currency.USD, 45
    )
    stored_draft = env.reload(draft)
    assert stored_draft.currency == Currency.EUR
    issued = env.issue(stored_draft)
    assert issued.terms_days == 45


@pytest.mark.req("REQ-004")
def test_issued_invoice_keeps_snapshotted_terms(env):
    client = env.client(terms=30)
    env.eur_rate("0.9425", date(2026, 1, 1))
    draft = env.draft(client)
    env.add_line(draft)
    issued = env.issue(draft)
    assert issued.terms_days == 30
    assert issued.due_date == date(2026, 2, 9)
    env.client_service.update_client(
        client.id, "Acme GmbH", "Germany", "billing@acme.de", Currency.EUR, 45
    )
    stored = env.reload(issued)
    assert stored.terms_days == 30
    assert stored.due_date == date(2026, 2, 9)


@pytest.mark.req("REQ-026")
def test_client_name_and_country_length_limits(env):
    with pytest.raises(ValidationError):
        env.client(name="A" * 101)
    with pytest.raises(ValidationError):
        env.client(name="Beta Ltd", country="C" * 61)
