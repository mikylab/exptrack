"""A dashboard must not start on a port something else is listening on.

On Windows the stdlib HTTPServer's SO_REUSEADDR let a second dashboard bind
7399 while an older one was serving it: no error, and requests went to the
other process. The bind must fail instead, so `ui start` reports the clash.
"""
from __future__ import annotations

import socket

import pytest


def test_bind_fails_on_a_port_already_listening():
    from exptrack.dashboard.app import DashboardServer
    from exptrack.dashboard.handler import DashboardHandler

    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # The older dashboard bound with SO_REUSEADDR too (the stdlib default).
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        port = holder.getsockname()[1]
        with pytest.raises(OSError):
            srv = DashboardServer(("127.0.0.1", port), DashboardHandler)
            srv.server_close()
    finally:
        holder.close()
