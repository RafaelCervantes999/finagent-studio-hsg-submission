import pytest
from datetime import date
from decimal import Decimal

from src.database import Database
from src.account_repository import AccountRepository
from src.scheduled_flow_repository import ScheduledFlowRepository
from src.value_parser import ValueParser
from src.account_service import AccountService
from src.scheduled_flow_service import ScheduledFlowService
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
def value_parser():
    return ValueParser()


@pytest.fixture
def account_service(account_repo, value_parser):
    return AccountService(account_repo, value_parser)


@pytest.fixture
def flow_service(flow_repo, account_repo, value_parser):
    return ScheduledFlowService(flow_repo, account_repo, value_parser)


@pytest.mark.req('REQ-003')
def test_record_inflow(account_service, flow_service):
    account = account_service.create_account(
        name='EUR Account',
        bank='ZKB',
        currency='EUR',
        balance_text='10000.00',
        balance_date_text='2026-03-15',
    )
    flow_service.record_flow(
        description='Customer prepayment',
        account_id=account.account_id,
        currency='EUR',
        amount_text='3000.00',
        date_text='2026-05-01',
        direction='inflow',
    )
    flows = flow_service.list_flows()
    assert len(flows) == 1
    stored = flows[0]
    assert stored.description == 'Customer prepayment'
    assert stored.account_id == account.account_id
    assert stored.currency == 'EUR'
    assert stored.amount.amount == Decimal('3000.00')
    assert stored.amount.currency == 'EUR'
    assert stored.flow_date == date(2026, 5, 1)
    assert stored.direction == 'inflow'


@pytest.mark.req('REQ-003')
def test_record_flow_rejects_invalid_date(account_service, flow_service):
    account = account_service.create_account(
        name='EUR Account',
        bank='ZKB',
        currency='EUR',
        balance_text='10000.00',
        balance_date_text='2026-03-15',
    )
    with pytest.raises(ValidationError) as exc_info:
        flow_service.record_flow(
            description='Invalid date',
            account_id=account.account_id,
            currency='EUR',
            amount_text='3000.00',
            date_text='2026-02-30',
            direction='inflow',
        )
    assert '2026-02-30' in str(exc_info.value)
    assert flow_service.list_flows() == []


@pytest.mark.req('REQ-003')
def test_seq_uc03_record_scheduled_flows(account_service, flow_service):
    account = account_service.create_account(
        name='EUR Account',
        bank='ZKB',
        currency='EUR',
        balance_text='10000.00',
        balance_date_text='2026-03-15',
    )
    flow = flow_service.record_flow(
        description='Customer prepayment',
        account_id=account.account_id,
        currency='EUR',
        amount_text='3000.00',
        date_text='2026-05-01',
        direction='inflow',
    )
    assert flow.description == 'Customer prepayment'
    flows = flow_service.list_flows()
    assert len(flows) == 1
    assert flows[0].direction == 'inflow'
