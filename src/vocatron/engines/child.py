"""Child processes that are watched while they run: the GPU workers and ffmpeg (ADR-0007).

This is the one module that starts and stops child processes and knows how the systems differ
(ADR-0062). A child runs apart from the terminal's Ctrl-C, so that only Vocatron gets it: the
first one lets the stage finish, a second one interrupts the wait here and kills the child. On
Linux and macOS that is a session of its own and the stop kills its process group; on Windows it
is a process group of its own and the stop ends the whole process tree. Its standard output is
read line by line while it runs (the progress lines), its error output is kept for the message of
a failure. A child that overruns its limit is killed as well; nothing is left behind holding the
GPU.
"""

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import IO

READER_JOIN = 5.0  # seconds to wait for the last lines of a child that ended
REAP_WAIT = 5.0  # seconds to wait for a killed child to be gone
WAIT_SLICE = 0.5  # seconds of one wait; Windows cannot interrupt a longer one with Ctrl-C


@dataclass(frozen=True)
class Ended:
    """A child that ended by itself.

    Attributes:
        code: Its exit code (negative for the signal that killed it).
        errors: What it wrote on its error output.
    """

    code: int
    errors: str


def _read(stream: IO[bytes] | None, handle: Callable[[str], None]) -> threading.Thread:
    """Start a thread that hands every line of ``stream`` to ``handle``, and return it."""

    def pump() -> None:
        if stream is not None:
            for raw in stream:
                handle(raw.decode(errors="replace").rstrip("\r\n"))

    thread = threading.Thread(target=pump, daemon=True)
    thread.start()
    return thread


def popen(
    command: Sequence[str],
    stdin: int | IO[bytes] | None = subprocess.DEVNULL,
    stdout: int | IO[bytes] | None = subprocess.PIPE,
    stderr: int | IO[bytes] | None = subprocess.PIPE,
) -> subprocess.Popen[bytes]:
    """Start ``command`` apart from the Ctrl-C of the terminal, with the standard streams given.

    Raises:
        OSError: If it cannot be started (``FileNotFoundError`` when the program is missing).
    """
    if sys.platform == "win32":
        return subprocess.Popen(
            list(command),
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    return subprocess.Popen(
        list(command), stdin=stdin, stdout=stdout, stderr=stderr, start_new_session=True
    )


def _end_tree(process: subprocess.Popen[bytes]) -> None:
    """End ``process`` and everything it started."""
    if sys.platform == "win32":
        with suppress(OSError, subprocess.SubprocessError):  # already gone, or no taskkill
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                capture_output=True,
                check=False,
                timeout=REAP_WAIT,
            )
    else:
        with suppress(ProcessLookupError, PermissionError):  # already gone
            os.killpg(process.pid, signal.SIGKILL)
    process.kill()  # the child itself, should its group or tree be gone already


def kill(process: subprocess.Popen[bytes]) -> None:
    """Kill a child started by ``popen``, with everything it started, and reap it.

    The whole process group (Windows: tree) goes, so no helper process of the child is left
    holding the GPU or a pipe. The wait for it is short and bounded: Python does not reap a child
    itself when a Ctrl-C interrupted the wait for it, and a zombie would linger until Vocatron
    exits.
    """
    _end_tree(process)
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=REAP_WAIT)


def _in_slices[T](step: Callable[[float], T], limit: float) -> T:
    """Call ``step`` with short timeouts until it returns, for at most ``limit`` seconds.

    On Windows a long wait for a child is not interrupted by Ctrl-C, so the second Ctrl-C would
    not stop the run; a slice of ``WAIT_SLICE`` seconds lets it through in time.

    Raises:
        subprocess.TimeoutExpired: If ``step`` still timed out after ``limit`` seconds.
    """
    end = time.monotonic() + limit
    while True:
        left = end - time.monotonic()
        try:
            return step(max(min(WAIT_SLICE, left), 0.0))
        except subprocess.TimeoutExpired as error:
            if left <= WAIT_SLICE:
                raise subprocess.TimeoutExpired(error.cmd, limit) from None


def wait(process: subprocess.Popen[bytes], limit: float) -> int:
    """Wait at most ``limit`` seconds for ``process`` and return its exit code (in slices).

    Raises:
        subprocess.TimeoutExpired: If the child still runs after ``limit`` seconds.
    """
    return _in_slices(lambda timeout: process.wait(timeout=timeout), limit)


def communicate(process: subprocess.Popen[bytes], limit: float) -> tuple[bytes, bytes]:
    """Read ``process``'s output until it ends, at most ``limit`` seconds (in slices).

    Returns:
        Its standard output and error output (empty where they were not piped).

    Raises:
        subprocess.TimeoutExpired: If the child still runs after ``limit`` seconds.
    """
    out, err = _in_slices(lambda timeout: process.communicate(timeout=timeout), limit)
    return out or b"", err or b""


def run_child(command: Sequence[str], limit: float, on_line: Callable[[str], None]) -> Ended:
    """Run ``command`` apart from the terminal's Ctrl-C (``popen``), at most ``limit`` seconds.

    Args:
        command: The program and its arguments.
        limit: How many seconds it may run.
        on_line: Gets every line of its standard output while it runs (from another thread).

    Returns:
        Its exit code and its error output.

    Raises:
        OSError: If it cannot be started (``FileNotFoundError`` when the program is missing).
        subprocess.TimeoutExpired: If it ran longer than ``limit``; it was killed.
    """
    errors: list[str] = []
    process = popen(command)
    with process:  # leaving waits for the child, so a killed one is reaped
        readers: list[threading.Thread] = []
        try:
            readers = [_read(process.stdout, on_line), _read(process.stderr, errors.append)]
            wait(process, limit)
        except BaseException:  # overrun, or a second Ctrl-C: leave no child behind
            kill(process)
            raise
        finally:
            for reader in readers:
                reader.join(timeout=READER_JOIN)
    return Ended(int(process.returncode), "\n".join(errors))
