import pkgutil

import pytest

import src
from src.account_service import AccountService
from src.app import App
from src.ar_import_service import ArImportService
from src.cash_position_service import CashPositionService
from src.forecast_service import ForecastService
from src.scheduled_flow_service import ScheduledFlowService


@pytest.mark.req('REQ-014')
def test_app_starts_without_login_or_role_selection(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    app = App()

    services = app.build_services()

    assert isinstance(services, dict)
    assert hasattr(app, 'run')
    forbidden = ('login', 'role', 'approval', 'authenticate', 'password')
    public_names = [name for name in dir(app) if not name.startswith('_')]
    assert not any(
        any(word in name.lower() for word in forbidden) for name in public_names
    )


@pytest.mark.req('REQ-014')
def test_delivered_feature_set_excludes_out_of_scope_functions():
    forbidden = (
        'budget',
        'actual',
        'bank_connection',
        'connection',
        'user_management',
        'payment',
        'login',
        'role',
        'approval',
    )

    app_public_names = [name for name in dir(App) if not name.startswith('_')]
    assert not any(
        any(word in name.lower() for word in forbidden) for name in app_public_names
    )

    service_classes = [
        AccountService,
        ScheduledFlowService,
        ArImportService,
        CashPositionService,
        ForecastService,
    ]
    for service_class in service_classes:
        public_names = [
            name for name in dir(service_class) if not name.startswith('_')
        ]
        assert not any(
            any(word in name.lower() for word in forbidden) for name in public_names
        )

    module_names = [module.name for module in pkgutil.iter_modules(src.__path__)]
    assert not any(
        any(word in name.lower() for word in forbidden) for name in module_names
    )
