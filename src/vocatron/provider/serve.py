"""Run the provider server with uvicorn until it is stopped (ADR-0058).

Imported by ``vocatron serve`` only when the command runs: the HTTP libraries are an extra.
"""

import signal
from collections.abc import Generator
from contextlib import contextmanager
from types import FrameType
from typing import override

import uvicorn

from vocatron.provider.app import create_app
from vocatron.provider.service import Service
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


GRACE_SECONDS = 5
"""How long uvicorn lets open requests finish after a stop before it ends them."""


class _Server(uvicorn.Server):
    """A uvicorn server that ends the status streams and stops the running song at a signal.

    uvicorn waits for open requests before it stops the application, and a status stream stays
    open for as long as its client does, so the streams end at the signal (the first Ctrl-C),
    together with the stop of the song that is running; uvicorn then goes on as usual.
    """

    def __init__(self, config: uvicorn.Config, service: Service) -> None:
        super().__init__(config)
        self._service = service

    @override
    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        self._service.begin_shutdown()
        super().handle_exit(sig, frame)


def run(setup: ServerSetup) -> int:
    """Serve until Ctrl-C or ``SIGTERM``, then stop cleanly.

    uvicorn finishes the open requests and raises the signal again when it is done; that
    interrupt is the normal end here.

    Returns:
        0 after a stop by a signal, 1 when the server could not start (the address is in use,
        for example; uvicorn has logged why).
    """
    app = create_app(setup)
    server = _Server(
        uvicorn.Config(
            app,
            host=setup.host,
            port=setup.port,
            log_level="info",
            access_log=False,
            timeout_graceful_shutdown=GRACE_SECONDS,  # a stream that nobody ends is cut off
        ),
        app.state.service,
    )
    try:
        with _stop_on_terminate():
            server.run()
    except KeyboardInterrupt:
        return 0
    except SystemExit:
        return 1
    return 0
