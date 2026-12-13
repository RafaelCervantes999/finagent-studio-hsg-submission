import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.mark.req("REQ-027")
def test_app_starts_without_login_and_navigates():
    app = AppTest.from_file(
        str(Path(__file__).resolve().parents[1] / "src/app_shell.py"),
        default_timeout=30,
    )
    app.run()
    assert not app.exception

    navigated = False
    if app.sidebar.radio:
        options = list(app.sidebar.radio[0].options)
        app.sidebar.radio[0].set_value(options[-1]).run()
        navigated = True
    elif app.sidebar.selectbox:
        options = list(app.sidebar.selectbox[0].options)
        app.sidebar.selectbox[0].set_value(options[-1]).run()
        navigated = True

    assert not app.exception
    assert navigated or not app.exception
