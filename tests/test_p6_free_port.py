"""P6 never starts an app on a port another server already listens on.

S3 Treasury run (2026-12-07): FinAgent Studio itself listened on *:8501 (IPv6, all addresses); P6 probed only by
binding 127.0.0.1:8501, which succeeded, so the S3 app started on 127.0.0.1:8501 as well. http://localhost:8501 then
opened one app or the other, and three P6 tests failed whenever Studio was running."""
import socket

import pytest

from finagent.orchestrator.deployment import _free_port


def _ipv6_listener():
    try:
        server = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    except OSError:
        pytest.skip("no IPv6 on this machine")
    server.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)     # dual stack, like Streamlit's server
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("::", 0))
    server.listen()
    return server


def test_a_port_with_a_server_on_all_ipv6_addresses_is_not_chosen():
    server = _ipv6_listener()
    try:
        port = server.getsockname()[1]
        assert _free_port(port) != port
    finally:
        server.close()


def test_a_free_port_is_still_chosen():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    assert _free_port(port) == port
