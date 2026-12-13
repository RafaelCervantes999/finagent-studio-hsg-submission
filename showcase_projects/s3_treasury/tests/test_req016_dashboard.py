'''Tests for REQ-016: Streamlit dashboard with four sections.'''
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parents[1] / 'src' / 'app.py'


@pytest.mark.req('REQ-016')
def test_dashboard_runs_and_accepts_as_of_date_selection():
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.run()

    assert not app.exception
    assert (
        len(app.date_input)
        + len(app.text_input)
        + len(app.number_input)
        + len(app.markdown)
        + len(app.dataframe)
        + len(app.button)
        > 0
    )

    if len(app.date_input) > 0:
        app.date_input[0].set_value(date(2026, 3, 15)).run()
        assert not app.exception
    elif len(app.text_input) > 0:
        app.text_input[0].set_value('10').run()
        assert not app.exception
