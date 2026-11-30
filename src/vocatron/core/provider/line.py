"""The waiting line of requested songs (ADR-0060).

Requests are served in the order they came, one song at a time. A request for a song that is
waiting or being made joins that entry instead of starting another one (unless the running song
is being stopped because its last request was withdrawn). The line is an immutable
value; every operation returns a new one, so the thread that owns it and the threads that look at
it never disagree about what a moment's state was.
"""

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Entry:
    """One song in the line with the requests that want it.

    Attributes:
        song: The id of the song (the item id of the library index).
        requests: The ids of the requests for it, in the order they came; may be empty only for
            the song that is running and was cancelled.
    """

    song: str
    requests: tuple[str, ...]


@dataclass(frozen=True)
class Line:
    """The waiting line.

    Attributes:
        waiting: The songs that wait, first to run first.
        running: The song that is being made, or ``None``.
    """

    waiting: tuple[Entry, ...] = ()
    running: Entry | None = None

    def entries(self) -> tuple[Entry, ...]:
        """Return the running song, if any, then the waiting ones."""
        return (self.running, *self.waiting) if self.running is not None else self.waiting

    def find(self, request: str) -> Entry | None:
        """Return the entry that holds ``request``, or ``None``."""
        return next((entry for entry in self.entries() if request in entry.requests), None)


@dataclass(frozen=True)
class Cancelled:
    """What a cancel did.

    Attributes:
        line: The line after the cancel.
        stop: The running song has no request left and should stop after its stage.
    """

    line: Line
    stop: bool


def enqueue(line: Line, request: str, song: str) -> Line:
    """Add ``request`` for ``song``: it joins the entry of the song if there is one.

    A request that is already in the line stays where it is, whatever song it names. A request
    for the running song whose last request was withdrawn does not join it: that song is being
    stopped, so the request waits at the end of the line like one for another song, and the song
    goes on from its finished stages when it comes up again.
    """
    if line.find(request) is not None:
        return line
    if line.running is not None and line.running.song == song and line.running.requests:
        joined = Entry(song, (*line.running.requests, request))
        return Line(line.waiting, joined)
    waiting = tuple(
        Entry(entry.song, (*entry.requests, request)) if entry.song == song else entry
        for entry in line.waiting
    )
    if waiting == line.waiting:
        waiting = (*line.waiting, Entry(song, (request,)))
    return Line(waiting, line.running)


def cancel(line: Line, request: str) -> Cancelled:
    """Withdraw ``request``.

    A waiting song with no request left leaves the line. The running song goes on while another
    request wants it; when the last one is withdrawn, ``stop`` is true and the song stays the
    running one until ``finish``. An unknown request changes nothing.
    """
    running = line.running
    if running is not None and request in running.requests:
        left = Entry(running.song, tuple(r for r in running.requests if r != request))
        return Cancelled(Line(line.waiting, left), stop=not left.requests)
    waiting: list[Entry] = []
    for entry in line.waiting:
        left = Entry(entry.song, tuple(r for r in entry.requests if r != request))
        if left.requests:
            waiting.append(left)
    return Cancelled(Line(tuple(waiting), running), stop=False)


def start_next(line: Line) -> tuple[Line, Entry | None]:
    """Move the first waiting song to running and return it.

    Nothing changes (and ``None`` comes back) while a song runs or none waits.
    """
    if line.running is not None or not line.waiting:
        return line, None
    first, *rest = line.waiting
    return Line(tuple(rest), first), first


def finish(line: Line) -> Line:
    """End the running song, however it ended.

    Raises:
        ValueError: If no song is running.
    """
    if line.running is None:
        raise ValueError("no song is running")
    return Line(line.waiting)


def waits(line: Line, expected: Mapping[str, float], running_left: float) -> dict[str, float]:
    """Return the expected seconds until each request is done.

    Args:
        line: The line.
        expected: The expected seconds of each waiting song's own work, by song id (a song
            missing here counts zero).
        running_left: The seconds the running song still needs.

    Returns:
        The seconds by request id: the running song's requests wait ``running_left``; a waiting
        song's requests wait for the running song, the songs before them and their own work. The
        values are never negative and never fall along the line.
    """
    total = max(running_left, 0.0) if line.running is not None else 0.0
    waits_by_request: dict[str, float] = {}
    if line.running is not None:
        waits_by_request.update(dict.fromkeys(line.running.requests, total))
    for entry in line.waiting:
        total += max(expected.get(entry.song, 0.0), 0.0)
        waits_by_request.update(dict.fromkeys(entry.requests, total))
    return waits_by_request
