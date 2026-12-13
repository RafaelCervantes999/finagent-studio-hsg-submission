import csv
import pytest
from datetime import date
from decimal import Decimal

from src.database import Database
from src.ar_item_repository import ArItemRepository
from src.value_parser import ValueParser
from src.ar_import_service import ArImportService


@pytest.fixture
def db(tmp_path):
    database = Database(str(tmp_path / 'test.db'))
    database.initialize_schema()
    return database


@pytest.fixture
def ar_item_repo(db):
    return ArItemRepository(db)


@pytest.fixture
def value_parser():
    return ValueParser()


@pytest.fixture
def ar_import_service(ar_item_repo, value_parser):
    return ArImportService(ar_item_repo, value_parser)


def _write_csv(path, rows):
    with open(path, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['customer', 'invoice_id', 'currency', 'amount', 'expected_receipt_date'])
        writer.writerows(rows)


@pytest.mark.req('REQ-002')
def test_import_two_valid_rows(ar_import_service, ar_item_repo, tmp_path):
    csv_path = tmp_path / 'ar.csv'
    _write_csv(csv_path, [
        ['Acme', 'INV-001', 'CHF', '1000.00', '2026-04-01'],
        ['Beta', 'INV-002', 'EUR', '2000.00', '2026-04-02'],
    ])
    report = ar_import_service.import_csv(str(csv_path))
    assert report.imported_count == 2
    assert report.rejected_rows == []
    items = ar_item_repo.find_all()
    assert len(items) == 2
    item1 = next(i for i in items if i.invoice_id == 'INV-001')
    assert item1.customer == 'Acme'
    assert item1.currency == 'CHF'
    assert item1.amount.amount == Decimal('1000.00')
    assert item1.amount.currency == 'CHF'
    assert item1.expected_receipt_date == date(2026, 4, 1)
    item2 = next(i for i in items if i.invoice_id == 'INV-002')
    assert item2.customer == 'Beta'
    assert item2.currency == 'EUR'
    assert item2.amount.amount == Decimal('2000.00')
    assert item2.amount.currency == 'EUR'
    assert item2.expected_receipt_date == date(2026, 4, 2)


@pytest.mark.req('REQ-002')
def test_import_rejects_row_with_more_than_two_decimals(ar_import_service, ar_item_repo, tmp_path):
    csv_path = tmp_path / 'ar.csv'
    _write_csv(csv_path, [
        ['Acme', 'INV-001', 'CHF', '1000.00', '2026-04-01'],
        ['Gamma', 'INV-003', 'CHF', '12.345', '2026-04-03'],
        ['Delta', 'INV-004', 'USD', '3000.00', '2026-04-04'],
    ])
    report = ar_import_service.import_csv(str(csv_path))
    assert report.imported_count == 2
    assert len(report.rejected_rows) == 1
    rejected = report.rejected_rows[0]
    assert rejected.row_number == 3
    assert '2 decimals' in rejected.reason.lower()
    items = ar_item_repo.find_all()
    assert len(items) == 2
    assert {i.invoice_id for i in items} == {'INV-001', 'INV-004'}


@pytest.mark.req('REQ-002')
def test_seq_uc02_import_ar_schedule_csv(ar_import_service, ar_item_repo, tmp_path):
    csv_path = tmp_path / 'ar.csv'
    _write_csv(csv_path, [
        ['Acme', 'INV-001', 'CHF', '1000.00', '2026-04-01'],
        ['Beta', 'INV-002', 'EUR', '2000.00', '2026-04-02'],
    ])
    report = ar_import_service.import_csv(str(csv_path))
    assert report.imported_count == 2
    assert report.rejected_rows == []
    items = ar_item_repo.find_all()
    assert len(items) == 2
