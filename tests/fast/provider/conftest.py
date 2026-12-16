"""The provider tests call the application through Starlette's test client.

The client runs the application in an event loop, and an event loop makes a pair of local sockets
to wake itself up: unix sockets on Linux and macOS, connected sockets on the loopback on Windows
(ADR-0062). Those are allowed here; connections to the network stay blocked as everywhere in
stage 1 (the application is called in the process, no port is opened).
"""

import sys

import pytest
from pytest_socket import disable_socket, enable_socket, socket_allow_hosts


@pytest.fixture(autouse=True)
def _local_sockets_only() -> None:
    enable_socket()  # first: the guard of the plugin would otherwise stay under the new one
    if (
        sys.platform == "win32"
    ):  # no unix sockets there: sockets may exist, only the loopback connects
        socket_allow_hosts(["127.0.0.1", "::1"])
    else:
        disable_socket(allow_unix_socket=True)
