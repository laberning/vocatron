"""The conformance kit of library indexes (ADR-0059): what every ``LibraryOpener`` must do.

An index stores the songs of a music folder, keeps them across a close and a new open, and
changes them in one step. The tests in ``tests/fast/engines/test_library_index.py`` run the kit
over the in-memory fake and the SQLite adapter.
"""

import threading
from pathlib import Path

from vocatron.core.library.track import Stamp, Track, item_id
from vocatron.engines.protocols import LibraryOpener


def make_track(path: str, name: str | None = None, size: int = 1, mtime_ns: int = 1) -> Track:
    """Return a song at ``path`` (with an invented artist and title)."""
    return Track(
        id=item_id(path),
        path=path,
        size=size,
        mtime_ns=mtime_ns,
        artist="Artist",
        title=path,
        name=name or f"Artist - {path}",
        duration=12.5,
        tag_error=None,
    )


def check_library(opener: LibraryOpener, file: Path) -> None:
    """Run the kit on ``opener`` with the index file ``file``; a failing check raises."""
    index = opener.open(file)
    assert index.count() == 0
    assert index.stamps() == {}
    assert index.get(item_id("a.mp3")) is None

    a, b = make_track("a.mp3"), make_track("sub/b.mp3", name="Mixed CASE")
    index.apply([a, b], [])
    assert index.count() == 2
    assert index.get(a.id) == a
    assert index.stamps() == {"a.mp3": Stamp(1, 1), "sub/b.mp3": Stamp(1, 1)}
    assert index.names() == {"artist - a.mp3", "mixed case"}

    # A song with the id of one in the index replaces it; a removal comes first.
    changed = make_track("a.mp3", size=2, mtime_ns=5)
    index.apply([changed], ["sub/b.mp3"])
    assert index.count() == 1
    assert index.get(a.id) == changed
    assert index.get(b.id) is None
    assert index.names() == {"artist - a.mp3"}

    # A missing value is kept as missing.
    bare = make_track("c.mp3").model_copy(
        update={"artist": None, "duration": None, "tag_error": "x"}
    )
    index.apply([bare], [])
    assert index.get(bare.id) == bare

    index.close()
    index.close()  # closing twice does nothing

    # The index is still there when it is opened again (a restart).
    again = opener.open(file)
    assert again.count() == 2
    assert again.get(changed.id) == changed
    again.close()


def check_threads(opener: LibraryOpener, file: Path) -> None:
    """Several threads read while one writes; none of them fails, the count never goes down."""
    index = opener.open(file)
    stop = threading.Event()
    problems: list[BaseException] = []
    counts: list[int] = []

    def read() -> None:
        try:
            last = 0
            while not stop.is_set():
                count = index.count()
                assert count >= last
                last = count
                index.stamps()
                index.names()
            counts.append(last)
        except BaseException as error:  # any failure of a reader is the finding
            problems.append(error)

    readers = [threading.Thread(target=read) for _ in range(4)]
    for reader in readers:
        reader.start()
    try:
        for start in range(0, 200, 20):
            index.apply([make_track(f"s/{n}.mp3") for n in range(start, start + 20)], [])
    finally:
        stop.set()
        for reader in readers:
            reader.join(timeout=30)
    assert problems == []
    assert index.count() == 200
    index.close()
