"""A library index that keeps its songs in memory."""

from collections.abc import Sequence
from pathlib import Path

from vocatron.core.library.search import matches, search_words
from vocatron.core.library.track import Stamp, Track
from vocatron.core.provider.downloads import Download
from vocatron.core.provider.handover import HandedOver
from vocatron.engines.protocols import LibraryIndex


class InMemoryIndex:
    """The songs of one index file, by id; shared by every handle opened on the same path."""

    def __init__(
        self,
        tracks: dict[str, Track],
        handed: dict[str, HandedOver],
        downloads: dict[tuple[str, str], Download],
    ) -> None:
        self.tracks = tracks
        self.handed = handed
        self.downloads = downloads
        self.applied: list[tuple[int, int]] = []  # (put, removed) of every ``apply``
        self.closed = False

    def stamps(self) -> dict[str, Stamp]:
        return {track.path: track.stamp for track in self.tracks.values()}

    def names(self) -> set[str]:
        return {track.name.casefold() for track in self.tracks.values()}

    def get(self, item_id: str) -> Track | None:
        return self.tracks.get(item_id)

    def handed_over(self, item_id: str) -> HandedOver | None:
        return self.handed.get(item_id)

    def record_handover(self, record: HandedOver) -> None:
        self.handed[record.id] = record

    def download(self, consumer: str, item_id: str) -> Download | None:
        return self.downloads.get((consumer, item_id))

    def put_download(self, download: Download) -> None:
        self.downloads[(download.consumer, download.item)] = download.model_copy(deep=True)

    def downloads_of(self, consumer: str) -> list[Download]:
        return [d for (c, _), d in sorted(self.downloads.items()) if c == consumer]

    def downloads_for(self, item_id: str) -> list[Download]:
        return [d for (_, i), d in sorted(self.downloads.items()) if i == item_id]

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
        self.handed: dict[Path, dict[str, HandedOver]] = {}
        self.downloads: dict[Path, dict[tuple[str, str], Download]] = {}
        self.indexes: list[InMemoryIndex] = []  # every handle that was opened, in order

    def exists(self, path: Path) -> bool:
        return path in self.files

    def open(self, path: Path) -> LibraryIndex:
        index = InMemoryIndex(
            self.files.setdefault(path, {}),
            self.handed.setdefault(path, {}),
            self.downloads.setdefault(path, {}),
        )
        self.indexes.append(index)
        return index
