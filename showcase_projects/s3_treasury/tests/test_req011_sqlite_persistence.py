import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from src.account_repository import AccountRepository
from src.account_service import AccountService
from src.ar_import_service import ArImportService
from src.ar_item import ArItem
from src.ar_item_repository import ArItemRepository
from src.bank_account import BankAccount
from src.database import Database
from src.money import Money
from src.scheduled_flow import ScheduledFlow
from src.scheduled_flow_repository import ScheduledFlowRepository
from src.scheduled_flow_service import ScheduledFlowService
from src.value_parser import ValueParser


def _make_account() -> BankAccount:
    return BankAccount(
        account_id='acc-1',
        name='Operating',
        bank='Bank',
        currency='CHF',
        balance=Money(Decimal('12500.00'), 'CHF'),
        balance_date=date(2026, 3, 15),
    )


def _make_flow() -> ScheduledFlow:
    return ScheduledFlow(
        flow_id='flow-1',
        description='Rent',
        account_id='acc-1',
        currency='CHF',
        amount=Money(Decimal('1000.00'), 'CHF'),
        flow_date=date(2026, 4, 1),
        direction='outflow',
    )


def _make_ar_item() -> ArItem:
    return ArItem(
        ar_item_id='ar-1',
        customer='Acme',
        invoice_id='INV-1',
        currency='CHF',
        amount=Money(Decimal('2000.00'), 'CHF'),
        expected_receipt_date=date(2026, 4, 10),
    )


@pytest.mark.req('REQ-011')
def test_core_records_survive_restart(tmp_path):
    db_path = tmp_path / 'treasury.db'
    database = Database(str(db_path))
    database.initialize_schema()

    account = _make_account()
    flow = _make_flow()
    ar_item = _make_ar_item()

    AccountRepository(database).save(account)
    ScheduledFlowRepository(database).save(flow)
    ArItemRepository(database).save_many([ar_item])

    restarted_database = Database(str(db_path))
    restarted_database.initialize_schema()

    accounts = AccountRepository(restarted_database).find_all()
    flows = ScheduledFlowRepository(restarted_database).find_all()
    ar_items = ArItemRepository(restarted_database).find_all()

    assert len(accounts) == 1
    stored_account = accounts[0]
    assert stored_account.account_id == account.account_id
    assert stored_account.name == account.name
    assert stored_account.bank == account.bank
    assert stored_account.currency == account.currency
    assert stored_account.balance == account.balance
    assert stored_account.balance_date == account.balance_date

    assert flows == [flow]
    assert ar_items == [ar_item]


@pytest.mark.req('REQ-011')
def test_schema_has_no_history_version_or_audit_tables(tmp_path):
    db_path = tmp_path / 'treasury.db'
    database = Database(str(db_path))
    database.initialize_schema()

    with sqlite3.connect(str(db_path)) as connection:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        ]

    assert tables
    forbidden_words = ('history', 'version', 'audit')
    assert not any(
        any(word in table.lower() for word in forbidden_words) for table in tables
    )


@pytest.mark.req('REQ-011')
def test_account_created_through_service_survives_restart(tmp_path):
    db_path = tmp_path / 'treasury.db'
    database = Database(str(db_path))
    database.initialize_schema()
    account_repository = AccountRepository(database)
    service = AccountService(account_repository, ValueParser())

    created = service.create_account(
        name='Operating',
        bank='Bank',
        currency='CHF',
        balance_text='12500.00',
        balance_date_text='2026-03-15',
    )

    restarted_database = Database(str(db_path))
    restarted_database.initialize_schema()
    accounts = AccountRepository(restarted_database).find_all()

    assert len(accounts) == 1
    stored = accounts[0]
    assert stored.account_id == created.account_id
    assert stored.name == created.name
    assert stored.bank == created.bank
    assert stored.currency == created.currency
    assert stored.balance == created.balance
    assert stored.balance_date == created.balance_date


@pytest.mark.req('REQ-011')
def test_flow_recorded_through_service_survives_restart(tmp_path):
    db_path = tmp_path / 'treasury.db'
    database = Database(str(db_path))
    database.initialize_schema()
    account_repository = AccountRepository(database)
    account_service = AccountService(account_repository, ValueParser())
    account = account_service.create_account(
        name='Operating',
        bank='Bank',
        currency='CHF',
        balance_text='12500.00',
        balance_date_text='2026-03-15',
    )
    flow_repository = ScheduledFlowRepository(database)
    flow_service = ScheduledFlowService(
        flow_repository, account_repository, ValueParser()
    )

    flow = flow_service.record_flow(
        description='Rent',
        account_id=account.account_id,
        currency='CHF',
        amount_text='1000.00',
        date_text='2026-04-01',
        direction='outflow',
    )

    restarted_database = Database(str(db_path))
    restarted_database.initialize_schema()
    flows = ScheduledFlowRepository(restarted_database).find_all()

    assert flows == [flow]


@pytest.mark.req('REQ-011')
def test_ar_import_through_service_survives_restart(tmp_path):
    db_path = tmp_path / 'treasury.db'
    database = Database(str(db_path))
    database.initialize_schema()
    ar_item_repository = ArItemRepository(database)
    service = ArImportService(ar_item_repository, ValueParser())
    csv_path = tmp_path / 'ar.csv'
    csv_path.write_text(
        'customer,invoice_id,currency,amount,expected_receipt_date\n'
        'Acme,INV-1,CHF,1000.00,2026-04-01\n',
        encoding='utf-8',
    )

    report = service.import_csv(str(csv_path))

    assert report.imported_count == 1
    restarted_database = Database(str(db_path))
    restarted_database.initialize_schema()
    ar_items = ArItemRepository(restarted_database).find_all()

    assert len(ar_items) == 1
    stored = ar_items[0]
    assert stored.customer == 'Acme'
    assert stored.invoice_id == 'INV-1'
    assert stored.currency == 'CHF'
    assert stored.amount == Money(Decimal('1000.00'), 'CHF')
    assert stored.expected_receipt_date == date(2026, 4, 1)
