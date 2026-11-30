"""A library index that keeps its songs in memory."""

from collections.abc import Sequence
from pathlib import Path

from vocatron.core.library.search import matches, search_words
from vocatron.core.library.track import Stamp, Track
from vocatron.engines.protocols import LibraryIndex


class InMemoryIndex:
    """The songs of one index file, by id; shared by every handle opened on the same path."""

    def __init__(self, tracks: dict[str, Track]) -> None:
        self.tracks = tracks
        self.applied: list[tuple[int, int]] = []  # (put, removed) of every ``apply``
        self.closed = False

    def stamps(self) -> dict[str, Stamp]:
        return {track.path: track.stamp for track in self.tracks.values()}

    def names(self) -> set[str]:
        return {track.name.casefold() for track in self.tracks.values()}

    def get(self, item_id: str) -> Track | None:
        return self.tracks.get(item_id)

    def count(self) -> int:
        return len(self.tracks)

    def search(self, query: str, limit: int) -> list[Track]:
        words = search_words(query)
        found = [t for t in self.tracks.values() if matches(words, t.artist, t.title)]
        found.sort(key=lambda t: (t.artist or "", t.title, t.path))  # no relevance: ties only
        return found[: max(limit, 0)]

    def apply(self, put: Sequence[Track], remove: Sequence[str]) -> None:
        gone = set(remove)
        for item_id in [i for i, track in self.tracks.items() if track.path in gone]:
            del self.tracks[item_id]
        self.tracks.update({track.id: track for track in put})
        self.applied.append((len(put), len(remove)))

    def close(self) -> None:
        self.closed = True


class InMemoryLibrary:
    """Opens in-memory indexes; the same path gives the same songs again, like a file."""

    def __init__(self) -> None:
        self.files: dict[Path, dict[str, Track]] = {}
        self.indexes: list[InMemoryIndex] = []  # every handle that was opened, in order

    def exists(self, path: Path) -> bool:
        return path in self.files

    def open(self, path: Path) -> LibraryIndex:
        index = InMemoryIndex(self.files.setdefault(path, {}))
        self.indexes.append(index)
        return index
