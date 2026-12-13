"""P6: the start script of a command-line app has no web address.

A command-line (script) release runs in a terminal and listens on no port, but deploy/run.sh still set APP_HOST and
APP_PORT and its header said they "choose the address". A developer reading the script would look for a page that
never comes. The Streamlit script keeps both (tests/test_p6_deployment.py)."""
from finagent.orchestrator import deployment as d


def test_a_command_line_start_script_sets_no_address_or_port():
    run_sh = d._run_sh("Budget CLI", "src/main.py", "script")
    assert "APP_HOST" not in run_sh and "APP_PORT" not in run_sh
    assert 'exec "$PYTHON" src/main.py "$@"' in run_sh                 # arguments are passed through
    assert "APP_PYTHON" in run_sh                                       # the install shortcut is still explained


def test_the_streamlit_start_script_still_chooses_the_address():
    run_sh = d._run_sh("Budget", "src/app.py", "streamlit")
    assert "APP_HOST / APP_PORT choose the address" in run_sh
    assert 'APP_HOST="${APP_HOST:-127.0.0.1}"' in run_sh
