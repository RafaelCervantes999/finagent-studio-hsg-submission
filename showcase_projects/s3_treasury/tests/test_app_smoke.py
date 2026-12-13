from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest


APP_PATH = Path(__file__).resolve().parents[1] / 'src' / 'app.py'


@pytest.mark.req('REQ-016')
def test_app_starts_without_exception():
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.run()
    assert not app.exception


@pytest.mark.req('REQ-016')
def test_app_select_as_of_date_without_exception():
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.run()
    assert not app.exception

    if app.date_input:
        app.date_input[0].set_value(date(2026, 3, 15)).run()
        assert not app.exception
