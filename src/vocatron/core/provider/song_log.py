"""The lines the provider server logs for a song it makes (ADR-0058).

The server says when it starts a requested song, how each stage ended (``stage_line`` of
``core.report``, as the console of a batch does) and what became of the song. Requests that
make no song (a search, a status stream, a song whose track is already there) are not logged.
"""

from vocatron.core.progress import format_duration
from vocatron.core.provider.downloads import Failed, Finished, Result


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
