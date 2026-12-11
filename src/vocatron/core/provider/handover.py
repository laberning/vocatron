"""Handing a finished song over: names, the path the consumer sees, and the record (ADR-0060).

The track is moved into the hand-over folder as ``Artist - Title.mp4``. While it is copied (the
folder is on another file system) it has a temporary name without a media suffix, so a media
scanner never sees half a file. The library database keeps a ``HandedOver`` record for every song
that was handed over, and ``made_before`` says whether a request needs no work.
"""

from pathlib import Path, PurePath

from pydantic import BaseModel, ConfigDict

from vocatron.core.library.track import Track
from vocatron.core.provider.wire import is_absolute_path, is_windows_path

TRACK_SUFFIX = ".mp4"
TEMPORARY_SUFFIX = ".part"


class HandedOver(BaseModel):
    """A song that was made and handed over.

    Attributes:
        id: The item id of the song in the library index.
        file: The name of its track in the hand-over folder.
        size: Size of its audio file when it was made.
        mtime_ns: Modification time of its audio file when it was made, in nanoseconds.
        status: ``ok`` or ``review``.
        reasons: Why the song needs review (empty for ``ok``).
    """

    model_config = ConfigDict(frozen=True)

    id: str
    file: str
    size: int
    mtime_ns: int
    status: str
    reasons: tuple[str, ...] = ()


def handover_name(name: str) -> str:
    """Return the file name of the track of the song named ``name``."""
    return f"{name}{TRACK_SUFFIX}"


def temporary_name(file_name: str) -> str:
    """Return the name a file has while it is copied: hidden and with no media suffix."""
    return f".{file_name}{TEMPORARY_SUFFIX}"


def consumer_path_problem(consumer_path: str | None) -> str | None:
    """Say why ``provider.consumer_path`` cannot be reported to a consumer, or ``None``.

    The path is reported as the path of a finished file, so it must be absolute as the API
    means it (``is_absolute_path``: from ``/``, on a drive or on a UNC share). ``None`` (not set)
    is fine.
    """
    if consumer_path is None or is_absolute_path(consumer_path):
        return None
    return (
        "provider.consumer_path must be an absolute path as the party server sees it "
        "(from /, with a drive letter such as C:\\ or a share such as \\\\server\\share)"
    )


def consumer_view(path: Path, handover: Path, consumer_path: str | None) -> str:
    r"""Return the path of a file in the hand-over folder as the consumer sees it.

    Below ``consumer_path`` the parts of the file's place in the folder are joined in the style
    of that path: with ``\`` when it is a Windows path (``is_windows_path``: on a drive or a
    UNC share), else with ``/``. A separator of either kind at the end of ``consumer_path`` is
    not doubled.

    Args:
        path: The file, inside ``handover``.
        handover: The hand-over folder.
        consumer_path: Where the consumer sees that folder (``provider.consumer_path``), or
            ``None`` when it sees it where Vocatron does.

    Raises:
        ValueError: If ``path`` is not inside ``handover``.
    """
    parts = path.relative_to(handover).parts
    if consumer_path is None:
        return str(path)
    separator = "\\" if is_windows_path(consumer_path) else "/"
    return separator.join((consumer_path.rstrip("\\/"), *parts))


def _inside(path: PurePath, folder: PurePath) -> bool:
    """Tell whether ``path`` is ``folder`` or lies below it (a path is relative to itself)."""
    return path.is_relative_to(folder)


def handover_problem(handover: Path, music: Path, output: Path) -> str | None:
    """Say what is wrong with the hand-over folder, or ``None`` when it is fine.

    The folder holds nothing but finished tracks: it must not be the music folder or the output
    folder, lie inside one of them, or contain one of them (a media scanner of the hand-over
    folder would see the songs, stems and work folders). The paths are compared as given; the
    caller passes them resolved (absolute, with symbolic links followed), so a link into one of
    the folders counts as that folder.
    """
    for folder, what in ((music, "music"), (output, "output")):
        if _inside(handover, folder):
            return f"the hand-over folder {handover} must not be inside the {what} folder {folder}"
        if _inside(folder, handover):
            return f"the hand-over folder {handover} must not contain the {what} folder {folder}"
    return None


def made_before(record: HandedOver | None, track: Track, *, track_exists: bool) -> bool:
    """Tell whether a request for ``track`` needs no work.

    True when the song was handed over, its audio file is as it was (size and modification time)
    and its track is still in the hand-over folder.
    """
    return (
        record is not None
        and track_exists
        and record.id == track.id
        and (record.size, record.mtime_ns) == (track.size, track.mtime_ns)
    )
