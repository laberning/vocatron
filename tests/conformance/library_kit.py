"""The conformance kit of library indexes (ADR-0059): what every ``LibraryOpener`` must do.

An index stores the songs of a music folder, keeps them across a close and a new open, and
changes them in one step, and finds them by the beginnings of the words of artist and title. The
tests in ``tests/fast/engines/test_library_index.py`` run the kit over the in-memory fake and the
SQLite adapter.
"""

import sys
import threading
from collections.abc import Callable
from functools import partial
from pathlib import Path

from vocatron.core.library.track import Stamp, Track, item_id
from vocatron.core.provider.downloads import Download
from vocatron.core.provider.handover import HandedOver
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
    assert not opener.exists(file)
    index = opener.open(file)
    assert opener.exists(file)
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


def _start(work: Callable[[], None], problems: list[BaseException]) -> threading.Thread:
    """Run ``work`` in a thread that puts its failure into ``problems``."""

    def run() -> None:
        try:
            work()
        except BaseException as error:  # any failure of a thread is the finding
            problems.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def check_threads(opener: LibraryOpener, file: Path) -> None:
    """Several threads read while others write; none of them fails, the count never goes down.

    First one thread adds songs, then two at once replace them (remove and put in one ``apply``):
    a reader that saw the index in between would count fewer songs.
    """
    index = opener.open(file)
    stop = threading.Event()
    problems: list[BaseException] = []

    def read() -> None:
        last = 0
        while not stop.is_set():
            count = index.count()
            assert count >= last, "the count went down"
            last = count
            index.stamps()
            index.names()
            assert len(index.search("artist", 200)) >= last, "the search missed songs"

    def replace(first: int) -> None:
        for start in range(first, 200, 40):
            songs = [make_track(f"s/{n}.mp3", size=2) for n in range(start, start + 20)]
            index.apply(songs, [song.path for song in songs])

    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-5)  # switch threads often, or a gap in the fast fake is rarely seen
    readers = [_start(read, problems) for _ in range(4)]
    writers: list[threading.Thread] = []
    try:
        for start in range(0, 200, 20):
            index.apply([make_track(f"s/{n}.mp3") for n in range(start, start + 20)], [])
        writers = [_start(partial(replace, first), problems) for first in (0, 20)]
        for writer in writers:
            writer.join(timeout=30)
    finally:
        stop.set()
        for reader in readers:
            reader.join(timeout=30)
        sys.setswitchinterval(interval)
    assert not any(thread.is_alive() for thread in [*readers, *writers]), "a thread hangs"
    assert problems == []
    assert index.count() == 200
    assert {stamp.size for stamp in index.stamps().values()} == {2}
    index.close()


SONGS: dict[str, tuple[str | None, str]] = {
    "silver": ("Aurora Vale", "Silver Lining"),
    "golden": ("Aurora Vale", "Golden Hour"),
    "rain": ("Boris Quill", "Silver Rain"),
    "cafe": ("\u00c9mile Dufour", "Caf\u00e9 Noir"),
    "autumn": ("Zed Zephyr", "Autumn Leaves"),
    "loud": ("UPPER CASE", "Loud Words"),
    "wind": (None, "Wind Chime"),
    "evening": (
        "\u0422\u0438\u0445\u0438\u0439 \u0425\u043e\u0440",
        "\u0412\u0435\u0447\u0435\u0440",
    ),
    "new": ("Asha Devi", "\u0928\u092f\u093e \u0917\u093e\u0928\u093e"),
}
"""Invented songs by key. The ones that are compared in order have as many words each, so that
their relevance is the same and the order is artist, then title."""

SEARCHES: tuple[tuple[str, int, list[str]], ...] = (
    # (query, limit, keys of the songs expected, in order)
    ("silv", 10, ["silver", "rain"]),  # a beginning; same relevance, so artist decides
    ("aur", 10, ["golden", "silver"]),  # same artist, so title decides
    ("lin silver", 10, ["silver"]),  # two words, in any order
    ("silver lin", 10, ["silver"]),
    ("SILV", 10, ["silver", "rain"]),  # case
    ("cafe", 10, ["cafe"]),  # accents in the tag, none in the query
    ("CAF\u00c9 emile", 10, ["cafe"]),  # accents and case in the query
    ("upper case loud", 10, ["loud"]),
    ("chime wind", 10, ["wind"]),  # a song without an artist
    ("\u0432\u0435\u0447\u0435\u0440 \u0442\u0438\u0445", 10, ["evening"]),  # Cyrillic, case
    ("\u0412\u0415\u0427", 10, ["evening"]),
    ("\u0442\u0438\u0445\u0438\u0439", 10, ["evening"]),  # a letter SQLite does not fold
    ("\u0917\u093e\u0928", 10, ["new"]),  # Devanagari, a vowel sign inside the word
    ("\u0928\u092f\u093e asha", 10, ["new"]),
    ("ilver", 10, []),  # inside a word: not found
    ("silver zzz", 10, []),  # a word that begins none
    ("", 10, []),
    ("  - ' \" * ( ) ", 10, []),  # no letter or digit
    ('"silv', 10, ["silver", "rain"]),  # signs only separate
    ("silv*", 10, ["silver", "rain"]),
    ("silv -rain", 10, ["rain"]),  # not an operator: both words must match
    ("silv OR zed", 10, []),  # OR is a word like any other
    ("NOT silv", 10, []),
    ("NEAR(silv rain)", 10, []),
    ("silv", 1, ["silver"]),  # cut at the limit
    ("silv", 0, []),
    ("silv", -3, []),
)
"""Queries with their limit and the songs they find, best first."""


def check_search(opener: LibraryOpener, file: Path) -> None:
    """Run the search cases on ``opener`` with the index file ``file``; a failing check raises."""
    index = opener.open(file)
    tracks = {
        key: make_track(f"{key}.mp3").model_copy(update={"artist": artist, "title": title})
        for key, (artist, title) in SONGS.items()
    }
    assert index.search("silv", 10) == []  # nothing indexed yet
    index.apply(list(tracks.values()), [])
    for query, limit, keys in SEARCHES:
        found = [track.path for track in index.search(query, limit)]
        assert found == [f"{key}.mp3" for key in keys], (query, limit)
    assert index.search("silver lin", 10) == [tracks["silver"]]  # the song as it was stored

    # The search follows the songs: a removal, a change and an addition are seen at once.
    index.apply([], ["rain.mp3"])
    assert [t.path for t in index.search("silv", 10)] == ["silver.mp3"]
    renamed = tracks["silver"].model_copy(update={"artist": "Zoe Quartz", "title": "Copper Moon"})
    index.apply([renamed], [])
    assert index.search("silv", 10) == []
    assert index.search("aur", 10) == [tracks["golden"]]
    assert index.search("copper zoe", 10) == [renamed]
    # A song that moved to another path keeps its row only once.
    moved = renamed.model_copy(update={"path": "new/silver.mp3"})
    index.apply([moved], ["silver.mp3"])
    assert [t.path for t in index.search("copper", 10)] == ["new/silver.mp3"]
    index.close()

    again = opener.open(file)  # a restart
    assert [t.path for t in again.search("copper", 10)] == ["new/silver.mp3"]
    again.close()


def check_handover_records(opener: LibraryOpener, file: Path) -> None:
    """Run the cases of the handed-over songs on ``opener`` with the index file ``file``."""
    index = opener.open(file)
    song = make_track("a.mp3")
    assert index.handed_over(song.id) is None
    first = HandedOver(id=song.id, file="Artist - a.mp3.mp4", size=1, mtime_ns=2, status="ok")
    index.record_handover(first)
    assert index.handed_over(song.id) == first
    assert index.handed_over(item_id("b.mp3")) is None

    # A record replaces the one of the same song; reasons keep their order and their text.
    second = HandedOver(
        id=song.id,
        file="Artist - a.mp3.mp4",
        size=3,
        mtime_ns=4,
        status="review",
        reasons=('alignment: caf\u00e9 "quoted"', "layout: second"),
    )
    index.record_handover(second)
    assert index.handed_over(song.id) == second

    # The record does not depend on the song being in the index, nor on changes to it.
    index.apply([song], [])
    index.apply([], [song.path])
    assert index.handed_over(song.id) == second
    index.close()

    again = opener.open(file)  # a restart
    assert again.handed_over(song.id) == second
    again.close()


def make_download(consumer: str, item: str, **changes: object) -> Download:
    """Return a pending download of ``item`` by ``consumer`` (invented title and artist)."""
    values: dict[str, object] = {
        "consumer": consumer,
        "item": item,
        "status": "pending",
        "timestamp": 1700000000,
        "title": "Title",
        "artist": "Artist",
    }
    return Download.model_validate(values | changes)


def check_downloads(opener: LibraryOpener, file: Path) -> None:
    """Run the cases of the provider downloads on ``opener`` with the index file ``file``."""
    index = opener.open(file)
    assert index.download("a", "x") is None
    assert index.downloads_of("a") == []
    assert index.downloads_for("x") == []

    first = make_download("a", "x")
    index.put_download(first)
    assert index.download("a", "x") == first
    assert index.download("b", "x") is None  # another consumer has none
    assert index.download("a", "y") is None

    # A download replaces the one of the same consumer and item, with every field.
    second = make_download(
        "a",
        "x",
        status="complete",
        progress=1,
        timestamp=1700000000.5,
        meta={"user": 42, "nested": {"list": [1, None, "caf\u00e9"], "t": True}},
        title='Caf\u00e9 "Quoted"',
        artist="",
        path="/music/Caf\u00e9.mp4",
    )
    index.put_download(second)
    assert index.download("a", "x") == second
    failed = make_download("a", "w", status="error", progress=0.25, error="it broke", eta=None)
    downloading = make_download("a", "z", status="downloading", progress=0.5, eta=12.5)
    other = make_download("b", "x", timestamp=3, meta=None)
    for download in (failed, downloading, other):
        index.put_download(download)

    # Lists: every download of one consumer by item id, of one item by consumer.
    assert index.downloads_of("a") == [failed, second, downloading]
    assert index.downloads_of("b") == [other]
    assert index.downloads_of("c") == []
    assert index.downloads_for("x") == [second, other]
    assert index.downloads_for("w") == [failed]

    # Songs and downloads do not depend on each other.
    song = make_track("a.mp3")
    index.apply([song], [])
    index.apply([], [song.path])
    assert index.downloads_of("a") == [failed, second, downloading]
    index.close()

    again = opener.open(file)  # a restart
    assert again.downloads_of("a") == [failed, second, downloading]
    assert again.download("b", "x") == other
    assert again.downloads_for("x") == [second, other]
    again.close()
