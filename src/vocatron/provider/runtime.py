"""What runs beside the requests of the provider server: the scan and the songs (ADR-0058).

A ``Worker`` is the thread that makes the requested songs one at a time (ADR-0060); it is started
and stopped with the application like the ``Runtime``, whose thread scans the music folder.

A ``Runtime`` is started and stopped with the application. Its thread scans when it starts and
again at an interval, and reports through the log it is given; a scan that fails is logged and
tried again at the next interval, and nothing a scan does blocks a request. The wait between
scans is injected, so the tests run the loop without time passing.
"""

import threading
from collections.abc import Callable

from vocatron.engines.protocols import Progress
from vocatron.provider.service import Service
from vocatron.stages.library import ScanReport

STOP_SECONDS = 10.0
"""How long ``stop`` waits for the thread: a file that hangs (a network share) must not hold up
the end of the server. The thread is a daemon, so it ends with the process; the index loses at most
the batch it was writing (SQLite rolls an unfinished transaction back)."""

Wait = Callable[[float], bool]
"""Waits for the given seconds; returns ``True`` when the runtime is to stop instead."""


class _Stopped(Exception):
    """Raised by the progress callback of a scan to end it early when the runtime is stopped."""


class Runtime:
    """A background thread that scans at the start and every ``interval`` seconds."""

    def __init__(
        self,
        scan: Callable[[Progress], ScanReport],
        interval: float | None,
        log: Callable[[str], None],
        wait: Wait | None = None,
        stop_seconds: float = STOP_SECONDS,
    ) -> None:
        """Prepare the thread; ``start`` starts it.

        Args:
            scan: Brings the index up to date and returns what it found; it calls the callback it is
                given after each file, which ends the scan once the runtime is stopped (what was
                read is kept: the index is written in batches).
            interval: Seconds between two scans; ``None`` scans once, at the start.
            log: Receives one line for each scan that ran or failed.
            wait: Waits for the interval and says whether to stop; by default it waits on the
                event that ``stop`` sets, so a stop ends the wait at once.
            stop_seconds: The most seconds ``stop`` waits for the thread to end.
        """
        self._scan = scan
        self._interval = interval
        self._log = log
        self._stopped = threading.Event()
        self._wait: Wait = self._stopped.wait if wait is None else wait
        self._stop_seconds = stop_seconds
        self._thread = threading.Thread(target=self._run, name="vocatron-scan", daemon=True)

    def start(self) -> None:
        """Start the thread; the first scan begins at once."""
        self._thread.start()

    def stop(self) -> None:
        """Ask the thread to end and wait for it, at most ``stop_seconds``.

        A running scan ends after its current file; one that is still running when the time is
        up is logged and left to end with the process.
        """
        self._stopped.set()
        if not self._thread.is_alive():
            return
        self._thread.join(self._stop_seconds)
        if self._thread.is_alive():
            self._log("the scan of the music folder did not stop in time: it ends with the server")

    @property
    def stopping(self) -> bool:
        """Whether ``stop`` has been called."""
        return self._stopped.is_set()

    def _run(self) -> None:
        """Scan, wait for the interval and scan again until stopped."""
        while True:
            self._scan_once()
            if self._interval is None or self._wait(self._interval):
                return

    def _scan_once(self) -> None:
        """Run one scan and log what came of it; an error is logged, never raised."""
        try:
            report = self._scan(self._check_stop)
        except _Stopped:
            return
        except Exception as error:
            self._log(f"scan of the music folder failed: {error}")
            return
        self._log(
            f"scanned the music folder: {report.found} songs ({report.added} new, "
            f"{report.changed} changed, {report.removed} gone, {len(report.unreadable)} unreadable)"
        )

    def _check_stop(self, done: int, total: int) -> None:
        """End a running scan when the runtime is stopped."""
        del done, total
        if self.stopping:
            raise _Stopped


class Worker:
    """A background thread that makes the requested songs of a ``Service``, one at a time."""

    def __init__(
        self, service: Service, log: Callable[[str], None], stop_seconds: float = STOP_SECONDS
    ) -> None:
        """Prepare the thread; ``start`` starts it.

        Args:
            service: The downloads; the thread calls ``work_next`` until the service stops.
            log: Receives a line when a song does not stop in time.
            stop_seconds: The most seconds ``stop`` waits for the thread to end.
        """
        self._service = service
        self._log = log
        self._stop_seconds = stop_seconds
        self._thread = threading.Thread(target=self._run, name="vocatron-songs", daemon=True)

    def start(self) -> None:
        """Start the thread; it waits for the first request."""
        self._thread.start()

    def stop(self) -> bool:
        """Stop the service and wait for the thread, at most ``stop_seconds``.

        The running song is asked to stop after its stage, as the first Ctrl-C does. A stage that
        takes longer than the time is left to end with the process; its song is made again by the
        next request (the stages that finished are kept).

        Returns:
            Whether the thread has ended.
        """
        self._service.stop()
        if not self._thread.is_alive():
            return True
        self._thread.join(self._stop_seconds)
        if self._thread.is_alive():
            self._log("a song did not stop in time: it ends with the server")
            return False
        return True

    def _run(self) -> None:
        """Make songs until the service stops."""
        while self._service.work_next():
            pass
