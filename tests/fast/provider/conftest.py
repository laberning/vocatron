"""The provider tests call the application through Starlette's test client.

The client runs the application in an event loop, and an event loop makes a pair of local (unix)
sockets to wake itself up. Those are allowed here; network sockets stay blocked as everywhere in
stage 1 (the application is called in the process, no port is opened).
"""

import pytest
from pytest_socket import disable_socket, enable_socket


@pytest.fixture(autouse=True)
def _local_sockets_only() -> None:
    enable_socket()  # first: the guard of the plugin would otherwise stay under the new one
    disable_socket(allow_unix_socket=True)
