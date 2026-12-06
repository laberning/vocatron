"""The lines the provider server logs for a song it makes (ADR-0058).

The server says when it starts a requested song, how each step of the work ended, how far the
song is at intervals while a step works, and what became of the song. A step is a stage of the
pipeline, named by what it does (``WORK``): the one who runs a party reads this log, and need not
know the names of the stages. Requests that make no song (a search, a status stream, a song whose
track is already there) are not logged.
"""

from vocatron.core.progress import format_duration
from vocatron.core.provider.downloads import Failed, Finished, Result
from vocatron.core.status import Action

WORK: dict[str, str] = {
    "probe": "reading the song file",
    "lyrics": "getting the lyrics",
    "separation": "separating the singing from the music",
    "tempo": "finding the tempo",
    "alignment": "timing the words to the singing",
    "syllables": "splitting the words into syllables",
    "layout": "arranging the lines on the screen",
    "render": "making the video",
    "cdg": "making the CD+G files",
}
"""What each stage does, in words for the log; a test keeps it complete for the registry."""

ENDED: dict[Action, str] = {
    "ran": "done in",
    "failed": "failed after",
    "interrupted": "stopped after",
    "outdated": "outdated after",
}
"""How a step ended, before its time; a skipped step took no time and is ``already done``."""


def work_of(stage: str) -> str:
    """Return what a stage does, in words for the log; its name when it has no words yet."""
    return WORK.get(stage, stage)


def step_line(stage: str, action: Action, seconds: float) -> str:
    """Return the line of a finished step, named by what it does.

    ``  separating the singing from the music: done in 1m 12s``.

    Args:
        stage: Name of the stage.
        action: What happened to it.
        seconds: How long it took; left out for a skipped stage, which took no time.

    Returns:
        The line, indented under the line of its song. A stage whose result was still current
        from an earlier run is ``already done``.
    """
    if action == "skipped":
        return f"  {work_of(stage)}: already done"
    return f"  {work_of(stage)}: {ENDED[action]} {format_duration(seconds)}"


PROGRESS_EVERY = 30.0
"""Seconds between two progress lines of a song: a log has no bar that redraws itself."""


def progress_due(last: float, now: float) -> bool:
    """Tell whether a progress line is due: ``PROGRESS_EVERY`` seconds after the last line."""
    return now - last >= PROGRESS_EVERY


def progress_line(stage: str, fraction: float, left: float) -> str:
    """Return the line for how far a song is, with the step that is working.

    ``  making the video: 45 % of the song done, about 2m 10s left``.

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
