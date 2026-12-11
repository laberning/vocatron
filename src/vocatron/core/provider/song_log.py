"""The lines the provider server logs for a song it makes (ADR-0058).

The server says when it starts a requested song, how each step of the work ended (``step_line``
of ``core.report``, as the console of a batch does), how far the song is at intervals while a
step works, and what became of the song. Requests that make no song (a search, a status stream,
a song whose track is already there) are not logged.
"""

from vocatron.core.progress import format_duration
from vocatron.core.provider.downloads import Failed, Finished, Result
from vocatron.core.report import work_of

PROGRESS_EVERY = 30.0
"""Seconds between two progress lines of a song: a log has no bar that redraws itself."""


def progress_due(last: float, now: float) -> bool:
    """Tell whether a progress line is due: ``PROGRESS_EVERY`` seconds after the last line."""
    return now - last >= PROGRESS_EVERY


def progress_line(stage: str, fraction: float, left: float) -> str:
    """Return the line for how far a song is, with the step that is working.

    ``  making video: 45 % of the song done, about 2m 10s left``.

    Args:
        stage: The stage that is working.
        fraction: How far the whole song is, from 0 to 1.
        left: The expected seconds the song still needs.

    Returns:
        The line, indented under the line of its song like the lines of the steps.
    """
    done = f"{round(100 * fraction)} % of the song done"
    return f"  {work_of(stage)}: {done}, about {format_duration(left)} left"


def making_line(name: str, expected: float) -> str:
    """Return the line for the start of a song: ``making Artist - Title (about 4m 10s)``.

    Args:
        name: The name of the song in the index.
        expected: The expected seconds of its work; zero or less when nothing is known.

    Returns:
        The line, without the expected time when it is not known.
    """
    about = f" (about {format_duration(expected)})" if expected > 0 else ""
    return f"making {name}{about}"


def end_line(name: str, result: Result, seconds: float) -> str:
    """Return the line for the end of a song: made, failed with its reason, or stopped.

    Args:
        name: The name of the song in the index.
        result: What became of the work.
        seconds: How long the work took.

    Returns:
        ``made <name> in <time>``, ``failed <name> after <time>: <reason>`` or
        ``stopped <name> after <time>``.
    """
    took = format_duration(seconds)
    match result:
        case Finished():
            return f"made {name} in {took}"
        case Failed(message=message):
            return f"failed {name} after {took}: {message}"
        case _:
            return f"stopped {name} after {took}"
