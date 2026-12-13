import pytest
from datetime import date
from decimal import Decimal

from src.database import Database
from src.account_repository import AccountRepository
from src.scheduled_flow_repository import ScheduledFlowRepository
from src.value_parser import ValueParser
from src.account_service import AccountService
from src.scheduled_flow_service import ScheduledFlowService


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
def value_parser():
    return ValueParser()


@pytest.fixture
def account_service(account_repo, value_parser):
    return AccountService(account_repo, value_parser)


@pytest.fixture
def flow_service(flow_repo, account_repo, value_parser):
    return ScheduledFlowService(flow_repo, account_repo, value_parser)


@pytest.mark.req('REQ-001')
def test_create_account_appears_in_list(account_service):
    account_service.create_account(
        name='Operating CHF',
        bank='ZKB',
        currency='CHF',
        balance_text='12500.00',
        balance_date_text='2026-03-15',
    )
    accounts = account_service.list_accounts()
    assert len(accounts) == 1
    stored = accounts[0]
    assert stored.name == 'Operating CHF'
    assert stored.bank == 'ZKB'
    assert stored.currency == 'CHF'
    assert stored.balance.amount == Decimal('12500.00')
    assert stored.balance.currency == 'CHF'
    assert stored.balance_date == date(2026, 3, 15)


@pytest.mark.req('REQ-001')
def test_edit_account_balance_leaves_scheduled_flow_unchanged(account_service, flow_service):
    account = account_service.create_account(
        name='Operating CHF',
        bank='ZKB',
        currency='CHF',
        balance_text='12500.00',
        balance_date_text='2026-03-15',
    )
    flow = flow_service.record_flow(
        description='Rent',
        account_id=account.account_id,
        currency='CHF',
        amount_text='2000.00',
        date_text='2026-04-01',
        direction='outflow',
    )
    account_service.update_account(
        account_id=account.account_id,
        name='Operating CHF',
        bank='ZKB',
        currency='CHF',
        balance_text='13000.00',
        balance_date_text='2026-03-15',
    )
    accounts = account_service.list_accounts()
    assert len(accounts) == 1
    stored = accounts[0]
    assert stored.balance.amount == Decimal('13000.00')
    assert stored.balance.currency == 'CHF'
    flows = flow_service.list_flows()
    assert len(flows) == 1
    assert flows[0] == flow


@pytest.mark.req('REQ-001')
def test_delete_account(account_service):
    account = account_service.create_account(
        name='Operating CHF',
        bank='ZKB',
        currency='CHF',
        balance_text='12500.00',
        balance_date_text='2026-03-15',
    )
    account_service.delete_account(account.account_id)
    assert account_service.list_accounts() == []


@pytest.mark.req('REQ-001')
def test_seq_uc01_manage_bank_accounts(account_service):
    account = account_service.create_account(
        name='Operating CHF',
        bank='ZKB',
        currency='CHF',
        balance_text='12500.00',
        balance_date_text='2026-03-15',
    )
    assert account.name == 'Operating CHF'
    accounts = account_service.list_accounts()
    assert len(accounts) == 1
    account_service.update_account(
        account_id=account.account_id,
        name='Operating CHF',
        bank='ZKB',
        currency='CHF',
        balance_text='13000.00',
        balance_date_text='2026-03-15',
    )
    updated = account_service.list_accounts()[0]
    assert updated.balance.amount == Decimal('13000.00')
    account_service.delete_account(account.account_id)
    assert account_service.list_accounts() == []
