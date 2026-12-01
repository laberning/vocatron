"""Scan a music folder into its library index (ADR-0059).

The index is ``vocatron-library.db`` in the output folder. The scan walks the folder (the output
folder and hidden entries left out), compares size and modification time of each file with the
index and reads the tags of the new and changed files only; files that are gone leave the index.
Tags and names follow the rule of ``make`` (``vocatron.stages.songs.read_file``).
"""

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from vocatron.core.errors import UsageError
from vocatron.core.library.scan import plan_scan
from vocatron.core.library.track import FoundFile, Track, item_id
from vocatron.core.names import claim_name
from vocatron.engines.protocols import LibraryIndex, Progress
from vocatron.stages.config import Config
from vocatron.stages.songs import FileRead, output_folder, read_file
from vocatron.stages.stage import Engines

LIBRARY_FILE = "vocatron-library.db"
BATCH = 500  # songs per transaction: a long first scan shows its progress to readers


class Unreadable(NamedTuple):
    """A file whose tags could not be read; it is indexed by its file name."""

    path: str
    error: str


@dataclass(frozen=True)
class ScanReport:
    """What a scan found.

    Attributes:
        found: The number of audio files in the folder.
        added: Files that were new to the index.
        changed: Files that were read again because their size or time changed.
        removed: Files that left the index because they are gone.
        unreadable: The files read in this scan whose tags could not be read.
    """

    found: int
    added: int
    changed: int
    removed: int
    unreadable: tuple[Unreadable, ...]


def library_file(folder: Path, config: Config) -> Path:
    """Return the index file of the music folder ``folder``."""
    return output_folder(folder, config) / LIBRARY_FILE


def _track(file: FoundFile, one: FileRead, name: str) -> Track:
    """Return the song of ``file`` as read (``one``) and named."""
    return Track(
        id=item_id(file.path),
        path=file.path,
        size=file.size,
        mtime_ns=file.mtime_ns,
        artist=one.identity.artist,
        title=one.identity.title,
        name=name,
        duration=None if one.tags is None else one.tags.duration,
        tag_error=one.error,
    )


def _read_batches(
    index: LibraryIndex,
    todo: list[FoundFile],
    folder: Path,
    engines: Engines,
    on_progress: Progress | None,
) -> list[Unreadable]:
    """Read the files in ``todo`` (path order) into the index, ``BATCH`` songs a transaction."""
    taken = index.names()
    unreadable: list[Unreadable] = []
    batch: list[Track] = []
    for done, file in enumerate(todo, start=1):
        one = read_file(engines.tags, folder / file.path)
        kept = index.get(item_id(file.path))  # a changed file keeps its name
        name = claim_name(one.identity.name, taken) if kept is None else kept.name
        taken.add(name.casefold())
        track = _track(file, one, name)
        batch.append(track)
        if track.tag_error is not None:
            unreadable.append(Unreadable(track.path, track.tag_error))
        if len(batch) == BATCH or done == len(todo):
            index.apply(batch, ())
            batch = []
        if on_progress is not None:
            on_progress(done, len(todo))
    return unreadable


def scan(
    folder: Path, config: Config, engines: Engines, on_progress: Progress | None = None
) -> ScanReport:
    """Bring the index of ``folder`` up to date.

    Args:
        folder: The music folder.
        config: The configuration (for the output folder, where the index lies).
        engines: The engines (file store, tag reader, library).
        on_progress: Called with the files read so far and the files to read.

    Returns:
        What the scan found, added, changed and removed, and the files it could not read.

    Raises:
        UsageError: If ``folder`` is not a folder.
        LibraryError: If the index file has a newer schema or is not an index.
    """
    if engines.store.kind(folder) != "folder":
        raise UsageError(f"{folder} is not a folder")
    found = engines.store.walk_audio(folder, (output_folder(folder, config),))
    with closing(engines.library.open(library_file(folder, config))) as index:
        plan = plan_scan(found, index.stamps())
        if plan.gone:
            index.apply((), plan.gone)  # first, so a name that was freed can be taken again
        unreadable = _read_batches(
            index, sorted([*plan.new, *plan.changed]), folder, engines, on_progress
        )
    return ScanReport(
        len(found), len(plan.new), len(plan.changed), len(plan.gone), tuple(unreadable)
    )


def refresh_track(folder: Path, config: Config, engines: Engines, item: str) -> Track | None:
    """Return the song ``item`` as its audio file is now, and renew its row when the file changed.

    A request must not work from a row that the file has outgrown: the size and modification time
    of the file are looked at again, and a file that differs from the row is read again (as a scan
    does; the song keeps its name) and its row replaced before it is returned.

    Args:
        folder: The music folder.
        config: The configuration (for the output folder, where the index lies).
        engines: The engines (file store, tag reader, library).
        item: The item id.

    Returns:
        The song, or ``None`` when the item is not in the index (no index yet) or its file is gone;
        a row whose file is gone is left for the next scan to remove.

    Raises:
        LibraryError: If the index file has a newer schema or is not an index.
    """
    file = library_file(folder, config)
    if not engines.library.exists(file):
        return None
    with closing(engines.library.open(file)) as index:
        track = index.get(item)
        if track is None:
            return None
        stamp = engines.store.stamp(folder / track.path)
        if stamp is None:
            return None
        if stamp == track.stamp:
            return track
        found = FoundFile(track.path, stamp.size, stamp.mtime_ns)
        renewed = _track(found, read_file(engines.tags, folder / track.path), track.name)
        index.apply((renewed,), ())
        return renewed


@dataclass(frozen=True)
class SearchResult:
    """What a search found.

    Attributes:
        songs: The matching songs, best first.
        scanned: The report of the scan that ran first because the folder had no index yet, else
            ``None``.
    """

    songs: tuple[Track, ...]
    scanned: ScanReport | None


def search(
    folder: Path,
    config: Config,
    engines: Engines,
    query: str,
    limit: int,
    on_progress: Progress | None = None,
) -> SearchResult:
    """Find the songs of the music folder ``folder`` that match ``query``.

    The folder is scanned first when it has no index yet; an index that exists is searched as it
    is (``scan`` brings it up to date).

    Args:
        folder: The music folder.
        config: The configuration (for the output folder, where the index lies).
        engines: The engines (file store, tag reader, library).
        query: The words to find; see ``vocatron.core.library.search``.
        limit: The most songs to return.
        on_progress: Passed to the scan, if one runs.

    Raises:
        UsageError: If ``folder`` is not a folder.
        LibraryError: If the index file has a newer schema or is not an index.
    """
    if engines.store.kind(folder) != "folder":
        raise UsageError(f"{folder} is not a folder")
    file = library_file(folder, config)
    scanned = None if engines.library.exists(file) else scan(folder, config, engines, on_progress)
    return SearchResult(search_indexed(folder, config, engines, query, limit), scanned)


def search_indexed(
    folder: Path, config: Config, engines: Engines, query: str, limit: int
) -> tuple[Track, ...]:
    """Find the songs that are indexed so far; never scan.

    The server fills the index in the background, so a search must not wait for a scan: a folder
    without an index yet has no songs to find. The arguments and errors are those of ``search``,
    but for the progress callback and the usage error (the folder is not looked at).
    """
    file = library_file(folder, config)
    if not engines.library.exists(file):
        return ()
    with closing(engines.library.open(file)) as index:
        return tuple(index.search(query, limit))
