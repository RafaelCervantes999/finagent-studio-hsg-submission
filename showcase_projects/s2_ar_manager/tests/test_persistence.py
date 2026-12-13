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
from src.json_store import JsonStore
from src.validation_error import ValidationError


@pytest.mark.req("REQ-021")
def test_data_survives_application_restart(tmp_path):
    path = tmp_path / "data.json"
    first = Env(path)
    client = first.client()
    first.eur_rate("0.9425", date(2026, 1, 1))
    draft = first.draft(client)
    first.add_line(draft)
    first.issue(draft)

    second = Env(path)
    assert second.client_service.get_client(client.id).name == "Acme GmbH"
    assert len(second.invoice_repository.list_all()) == 1
    assert len(second.fx_rate_service.list_rates()) == 1


@pytest.mark.req("REQ-021")
def test_unreadable_file_is_reported_and_not_overwritten(tmp_path):
    path = tmp_path / "data.json"
    path.write_text("{not json")
    store = JsonStore(str(path))
    with pytest.raises(ValidationError):
        store.load()
    assert path.read_text() == "{not json"
