"""The indexed song and its id (ADR-0059)."""

import hashlib
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict

ID_LENGTH = 32  # hexadecimal characters of the SHA-256


class Stamp(NamedTuple):
    """What the scan compares to know whether a file changed: its size and modification time."""

    size: int
    mtime_ns: int


class FoundFile(NamedTuple):
    """An audio file the walk found.

    Attributes:
        path: Path relative to the music folder, with ``/`` as the separator.
        size: Size in bytes.
        mtime_ns: Modification time in nanoseconds.
    """

    path: str
    size: int
    mtime_ns: int

    @property
    def stamp(self) -> Stamp:
        """The size and modification time."""
        return Stamp(self.size, self.mtime_ns)


class Track(BaseModel):
    """One song of the index.

    Attributes:
        id: The item id (``item_id`` of the path).
        path: Path relative to the music folder, with ``/`` as the separator.
        size: Size in bytes when the tags were read.
        mtime_ns: Modification time in nanoseconds when the tags were read.
        artist: The artist, or ``None``.
        title: The title; never empty.
        name: The safe name, unique in the index (compared without case); it stays while the file
            stays.
        duration: Length in seconds, or ``None`` when unknown.
        tag_error: Why the tags could not be read, or ``None``.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    path: str
    size: int
    mtime_ns: int
    artist: str | None
    title: str
    name: str
    duration: float | None
    tag_error: str | None

    @property
    def stamp(self) -> Stamp:
        """The size and modification time of the file as they were read."""
        return Stamp(self.size, self.mtime_ns)


def item_id(relative_path: str) -> str:
    """Return the id of the file at ``relative_path`` (ADR-0059).

    Args:
        relative_path: The path relative to the music folder, with ``/`` as the separator.

    Returns:
        The first 32 hexadecimal characters of the SHA-256 of the path. A moved or renamed file
        has another path and so another id.
    """
    return hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:ID_LENGTH]
