import pytest
from pathlib import Path
from streamlit.testing.v1 import AppTest


@pytest.mark.req('REQ-001')
def test_smoke_app_account_page():
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'src/app.py'), default_timeout=30)
    app.run()
    assert not app.exception
    if app.text_input:
        app.text_input[0].set_value('Test').run()
        assert not app.exception
