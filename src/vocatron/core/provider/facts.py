"""What the line says about a download: the facts its rules need and its expected time (ADR-0060).

The caller holds the waiting line and the numbers of the song that runs; these functions turn them
into the ``Facts`` of ``vocatron.core.provider.downloads`` and into the expected seconds of a
request. Pure: nothing here looks at a clock or a file.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from vocatron.core.provider.downloads import Download, Facts, Step, Work, on_progress, on_wait
from vocatron.core.provider.line import Line, waits


@dataclass(frozen=True)
class Outlook:
    """The line and what is known about the time it needs.

    Attributes:
        line: The waiting line.
        expected: The expected seconds of each song's own work, by song id.
        fraction: How far the running song is, from 0 to 1.
        left: The seconds the running song still needs.
    """

    line: Line
    expected: Mapping[str, float]
    fraction: float = 0.0
    left: float = 0.0

    def waits(self) -> dict[str, float]:
        """Return the expected seconds until each request in the line is done."""
        return waits(self.line, self.expected, self.left)


def work_for(outlook: Outlook, song: str) -> Work | None:
    """Return the work that runs or waits for ``song``, or ``None`` when there is none.

    The running song counts only while a request still wants it: one whose last request was
    withdrawn is being stopped, and a new request does not join it (``line.enqueue``).
    """
    running = outlook.line.running
    if running is not None and running.song == song and running.requests:
        return Work(running=True, progress=outlook.fraction, seconds_left=outlook.left)
    for entry in outlook.line.waiting:
        if entry.song == song:
            return Work(running=False, seconds_left=outlook.waits().get(entry.requests[0]))
    return None


def facts_of(
    outlook: Outlook, request: str, song: str, *, track_in_place: bool | None = None
) -> Facts:
    """Return the facts for the fetch of ``song`` whose request would be ``request``.

    Args:
        outlook: The line and its numbers.
        request: The id of the download's own request.
        song: The id of the song.
        track_in_place: Whether the file of a complete download is still there, if it was looked
            at.
    """
    return Facts(
        own_work=outlook.line.find(request) is not None,
        song_work=work_for(outlook, song),
        track_in_place=track_in_place,
    )


def on_line(download: Download, outlook: Outlook, request: str) -> Step:
    """Apply what the line says now to the download of ``request``.

    The download of a request of the running song takes its progress and time left
    (``on_progress``); any other takes the expected time until its request is done (``on_wait``;
    none when the request is not in the line).
    """
    running = outlook.line.running
    if running is not None and request in running.requests:
        return on_progress(download, outlook.fraction, outlook.left)
    return on_wait(download, outlook.waits().get(request))
