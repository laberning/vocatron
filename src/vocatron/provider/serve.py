"""Run the provider server with uvicorn until it is stopped (ADR-0058).

Imported by ``vocatron serve`` only when the command runs: the HTTP libraries are an extra.
"""

import signal
from collections.abc import Generator
from contextlib import contextmanager
from types import FrameType

import uvicorn

from vocatron.provider.app import create_app
from vocatron.stages.serve import ServerSetup


def _stop(signum: int, frame: FrameType | None) -> None:
    """Turn the signal into the interrupt that ends a run in the main thread."""
    del signum, frame
    raise KeyboardInterrupt


@contextmanager
def _stop_on_terminate() -> Generator[None]:
    """Let ``SIGTERM`` end the server as Ctrl-C does, so a stop by a service manager is clean."""
    previous = signal.signal(signal.SIGTERM, _stop)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def run(setup: ServerSetup) -> int:
    """Serve until Ctrl-C or ``SIGTERM``, then stop cleanly.

    uvicorn finishes the open requests and raises the signal again when it is done; that
    interrupt is the normal end here.

    Returns:
        0 after a stop by a signal, 1 when the server could not start (the address is in use,
        for example; uvicorn has logged why).
    """
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(setup),
            host=setup.host,
            port=setup.port,
            log_level="info",
            access_log=False,
        )
    )
    try:
        with _stop_on_terminate():
            server.run()
    except KeyboardInterrupt:
        return 0
    except SystemExit:
        return 1
    return 0
