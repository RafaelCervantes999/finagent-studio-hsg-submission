import csv
import pytest

from src.database import Database
from src.account_repository import AccountRepository
from src.scheduled_flow_repository import ScheduledFlowRepository
from src.ar_item_repository import ArItemRepository
from src.value_parser import ValueParser
from src.account_service import AccountService
from src.scheduled_flow_service import ScheduledFlowService
from src.ar_import_service import ArImportService
from src.validation_error import ValidationError


@pytest.fixture
def db(tmp_path):
    database = Database(str(tmp_path / 'test.db'))
    database.initialize_schema()
    return database


@pytest.fixture
def account_repo(db):
    return AccountRepository(db)


@pytest.fixture
def flow_repo(db):
    return ScheduledFlowRepository(db)


@pytest.fixture
def ar_item_repo(db):
    return ArItemRepository(db)


@pytest.fixture
def value_parser():
    return ValueParser()


@pytest.fixture
def account_service(account_repo, value_parser):
    return AccountService(account_repo, value_parser)


@pytest.fixture
def flow_service(flow_repo, account_repo, value_parser):
    return ScheduledFlowService(flow_repo, account_repo, value_parser)


@pytest.fixture
def ar_import_service(ar_item_repo, value_parser):
    return ArImportService(ar_item_repo, value_parser)


@pytest.mark.req('REQ-004')
def test_parse_amount_rejects_more_than_two_decimals(value_parser):
    with pytest.raises(ValidationError) as exc_info:
        value_parser.parse_amount('8000.005 EUR', 'balance')
    assert '2 decimals' in str(exc_info.value).lower()


@pytest.mark.req('REQ-004')
def test_parse_amount_rejects_malformed(value_parser):
    with pytest.raises(ValidationError) as exc_info:
        value_parser.parse_amount('1,234.5 EUR', 'amount')
    assert 'malformed' in str(exc_info.value).lower()


@pytest.mark.req('REQ-004')
def test_parse_amount_rejects_unknown_currency(value_parser):
    with pytest.raises(ValidationError) as exc_info:
        value_parser.parse_amount('100.00 GBP', 'amount')
    assert 'unknown currency' in str(exc_info.value).lower()


@pytest.mark.req('REQ-004')
def test_parse_date_rejects_invalid_date(value_parser):
    with pytest.raises(ValidationError) as exc_info:
        value_parser.parse_date('2026-02-30', 'date')
    assert '2026-02-30' in str(exc_info.value)


@pytest.mark.req('REQ-004')
def test_parse_currency_rejects_unknown_currency(value_parser):
    with pytest.raises(ValidationError) as exc_info:
        value_parser.parse_currency('GBP', 'currency')
    assert 'unknown currency' in str(exc_info.value).lower()


@pytest.mark.req('REQ-004')
def test_account_service_rejects_more_than_two_decimals(account_service, account_repo):
    with pytest.raises(ValidationError) as exc_info:
        account_service.create_account(
            name='Test',
            bank='ZKB',
            currency='EUR',
            balance_text='8000.005',
            balance_date_text='2026-03-15',
        )
    assert '2 decimals' in str(exc_info.value).lower()
    assert account_repo.find_all() == []


@pytest.mark.req('REQ-004')
def test_ar_import_rejects_unknown_currency_row(ar_import_service, ar_item_repo, tmp_path):
    csv_path = tmp_path / 'ar.csv'
    with open(csv_path, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['customer', 'invoice_id', 'currency', 'amount', 'expected_receipt_date'])
        writer.writerow(['Acme', 'INV-001', 'CHF', '1000.00', '2026-04-01'])
        writer.writerow(['Beta', 'INV-002', 'GBP', '2000.00', '2026-04-02'])
    report = ar_import_service.import_csv(str(csv_path))
    assert report.imported_count == 1
    assert len(report.rejected_rows) == 1
    rejected = report.rejected_rows[0]
    assert rejected.row_number == 3
    assert 'unknown currency' in rejected.reason.lower()
    items = ar_item_repo.find_all()
    assert len(items) == 1
    assert items[0].invoice_id == 'INV-001'


@pytest.mark.req('REQ-004')
def test_scheduled_flow_rejects_malformed_amount(account_service, flow_service):
    account = account_service.create_account(
        name='EUR Account',
        bank='ZKB',
        currency='EUR',
        balance_text='10000.00',
        balance_date_text='2026-03-15',
    )
    with pytest.raises(ValidationError) as exc_info:
        flow_service.record_flow(
            description='Malformed',
            account_id=account.account_id,
            currency='EUR',
            amount_text='1,234.5',
            date_text='2026-05-01',
            direction='inflow',
        )
    assert 'malformed' in str(exc_info.value).lower()
    assert flow_service.list_flows() == []
