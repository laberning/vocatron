"""Stage 1: the library scan on fakes (ADR-0059)."""

from pathlib import Path

import pytest

from fakes.songs import FakeWorld
from vocatron.core.errors import UsageError
from vocatron.core.library.track import item_id
from vocatron.core.song import Tags
from vocatron.stages import library
from vocatron.stages.config import Config
from vocatron.stages.library import ScanReport, Unreadable, library_file, scan
from vocatron.stages.songs import discover

MUSIC = Path("/music")
DB = MUSIC / "karaoke" / "vocatron-library.db"


def tracks(world: FakeWorld) -> dict[str, tuple[str | None, str, str, float | None]]:
    """Return path to (artist, title, name, duration) of the index."""
    return {
        t.path: (t.artist, t.title, t.name, t.duration) for t in world.library.files[DB].values()
    }


def run(world: FakeWorld) -> ScanReport:
    return scan(MUSIC, Config(), world.engines)


def test_the_index_lies_in_the_output_folder() -> None:
    assert library_file(MUSIC, Config()) == DB
    config = Config.model_validate({"output": {"folder": "/out"}})
    assert library_file(MUSIC, config) == Path("/out/vocatron-library.db")


def test_a_first_scan_reads_every_file_below_the_folder(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3", Tags("Queen", "Radio Ga Ga", 240.0))
    world.add_song(MUSIC / "Rock" / "b.flac", Tags(None, "Hymn", None))
    world.add_song(MUSIC / "Rock" / "Deep" / "Abba - Waterloo.ogg", tags=Tags(None, None, 3.0))
    report = run(world)
    assert report == ScanReport(3, 3, 0, 0, ())
    assert tracks(world) == {
        "a.mp3": ("Queen", "Radio Ga Ga", "Queen - Radio Ga Ga", 240.0),
        "Rock/b.flac": (None, "Hymn", "Hymn", None),
        "Rock/Deep/Abba - Waterloo.ogg": ("Abba", "Waterloo", "Abba - Waterloo", 3.0),
    }
    assert sorted(world.tags.reads) == sorted(p for p in world.store.files if p.suffix != ".txt")
    assert sorted(world.library.files[DB]) == sorted(
        item_id(p) for p in ("a.mp3", "Rock/b.flac", "Rock/Deep/Abba - Waterloo.ogg")
    )


def test_artist_title_and_length_are_those_make_uses(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3", Tags("Queen", "Radio Ga Ga", 240.0))
    world.add_song(MUSIC / "Abba - Waterloo.mp3", Tags(None, None, None))
    world.add_song(MUSIC / "x.mp3", None)
    world.add_song(MUSIC / "Z - Q.mp3", Tags("Tagged", "", 1.0))
    run(world)
    made = discover(MUSIC, Config(), world.engines)
    assert {
        s.source.name: (s.identity.artist, s.identity.title, s.name, s.tags and s.tags.duration)
        for s in made
    } == tracks_by_file(world)


def tracks_by_file(world: FakeWorld) -> dict[str, tuple[str | None, str, str, float | None]]:
    return {Path(path).name: value for path, value in tracks(world).items()}


def test_an_unchanged_folder_is_not_read_again(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.add_song(MUSIC / "b" / "c.mp3")
    run(world)
    world.tags.reads.clear()
    assert run(world) == ScanReport(2, 0, 0, 0, ())
    assert world.tags.reads == []


def test_the_index_is_there_after_a_restart(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    run(world)
    world.tags.reads.clear()
    world.library.indexes[0].close()  # the first process ended
    assert run(world).added == 0
    assert world.tags.reads == []


def test_a_changed_file_is_read_again_and_a_gone_file_leaves(world: FakeWorld) -> None:
    a = world.add_song(MUSIC / "a.mp3", Tags("A", "One", 1.0), data=b"1234")
    b = world.add_song(MUSIC / "b.mp3", Tags("B", "Two", 2.0))
    c = world.add_song(MUSIC / "c.mp3", Tags("C", "Three", 3.0))
    run(world)
    world.tags.reads.clear()
    world.store.add(a, b"12345")  # other size
    world.store.mtimes[b] = 99  # other time
    del world.store.files[c]
    world.tags.tags[a] = Tags("A", "One", 7.0)
    assert run(world) == ScanReport(2, 0, 2, 1, ())
    assert sorted(world.tags.reads) == [a, b]
    assert sorted(tracks(world)) == ["a.mp3", "b.mp3"]
    assert tracks(world)["a.mp3"][3] == 7.0


def test_a_file_keeps_its_name_and_a_later_file_with_the_same_name_gets_a_number(
    world: FakeWorld,
) -> None:
    same = Tags("Queen", "Song", 1.0)
    world.add_song(MUSIC / "z" / "first.mp3", same)
    run(world)
    world.add_song(MUSIC / "a" / "second.mp3", Tags("QUEEN", "song", 1.0))  # sorts before, case
    world.add_song(MUSIC / "m" / "third.mp3", same)
    assert run(world).added == 2
    names = {path: name for path, (_, _, name, _) in tracks(world).items()}
    assert names == {
        "z/first.mp3": "Queen - Song",
        "a/second.mp3": "QUEEN - song (2)",
        "m/third.mp3": "Queen - Song (3)",
    }


def test_a_changed_file_keeps_its_name_when_its_tags_change(world: FakeWorld) -> None:
    song = world.add_song(MUSIC / "a.mp3", Tags("Old", "Name", 1.0))
    run(world)
    world.tags.tags[song] = Tags("New", "Name", 1.0)
    world.store.add(song, b"longer data")
    run(world)
    assert tracks(world)["a.mp3"][:3] == ("New", "Name", "Old - Name")


def test_a_name_that_was_freed_can_be_taken_again(world: FakeWorld) -> None:
    first = world.add_song(MUSIC / "a.mp3", Tags("A", "T", 1.0))
    run(world)
    del world.store.files[first]
    world.add_song(MUSIC / "b.mp3", Tags("A", "T", 1.0))
    run(world)
    assert tracks(world) == {"b.mp3": ("A", "T", "A - T", 1.0)}


def test_a_file_whose_tags_cannot_be_read_is_indexed_by_its_name(world: FakeWorld) -> None:
    world.add_song(MUSIC / "Abba - Waterloo.mp3", tags=None)
    report = run(world)
    assert report.unreadable == (
        Unreadable("Abba - Waterloo.mp3", "cannot read Abba - Waterloo.mp3: not audio"),
    )
    assert tracks(world) == {"Abba - Waterloo.mp3": ("Abba", "Waterloo", "Abba - Waterloo", None)}
    assert next(iter(world.library.files[DB].values())).tag_error is not None
    world.tags.reads.clear()
    assert run(world).unreadable == ()  # it is not tried again until it changes
    assert world.tags.reads == []


def test_the_output_folder_and_hidden_entries_are_left_out(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.add_song(MUSIC / "karaoke" / "Song" / "stems.flac")
    world.add_song(MUSIC / "karaoke" / "b.mp3")
    world.add_song(MUSIC / ".hidden" / "c.mp3")
    world.add_song(MUSIC / "d" / ".e.mp3")
    world.add_song(MUSIC / "notes.txt")
    assert run(world).found == 1
    assert list(tracks(world)) == ["a.mp3"]


def test_a_folder_that_is_not_a_folder_is_refused(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    with pytest.raises(UsageError, match="not a folder"):
        scan(MUSIC / "a.mp3", Config(), world.engines)
    with pytest.raises(UsageError, match="not a folder"):
        scan(Path("/nowhere"), Config(), world.engines)


def test_songs_go_into_the_index_in_batches_and_the_progress_is_reported(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(library, "BATCH", 2)
    for n in range(5):
        world.add_song(MUSIC / f"{n}.mp3")
    seen: list[tuple[int, int]] = []
    scan(MUSIC, Config(), world.engines, lambda done, total: seen.append((done, total)))
    assert world.library.indexes[0].applied == [(2, 0), (2, 0), (1, 0)]
    assert seen == [(n, 5) for n in range(1, 6)]


def test_a_search_of_what_is_indexed_never_scans(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3", Tags("Invented Band", "First", 10.0))
    config, engines = Config(), world.engines
    assert library.search_indexed(MUSIC, config, engines, "first", 5) == ()
    assert not engines.library.exists(DB)  # no index was made for a search
    assert world.tags.reads == []
    scan(MUSIC, config, engines)
    found = library.search_indexed(MUSIC, config, engines, "first", 5)
    assert [t.title for t in found] == ["First"]


# ---- refresh_track: the song as its file is now


def test_a_song_whose_file_is_as_indexed_is_returned_as_it_is(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3", Tags("Queen", "Radio Ga Ga", 240.0))
    run(world)
    world.tags.reads.clear()
    track = library.refresh_track(MUSIC, Config(), world.engines, item_id("a.mp3"))
    assert track is not None and track.title == "Radio Ga Ga"
    assert world.tags.reads == []  # nothing is read again, nothing is written
    assert world.library.files[DB][item_id("a.mp3")] == track


def test_a_file_that_changed_since_the_scan_is_read_again_and_its_row_renewed(
    world: FakeWorld,
) -> None:
    path = world.add_song(MUSIC / "a.mp3", Tags("Queen", "Radio Ga Ga", 240.0))
    run(world)
    world.tags.tags[path] = Tags("Queen", "Radio Gaga", 241.0)
    world.store.add(path, b"another recording")
    world.store.mtimes[path] = 99
    track = library.refresh_track(MUSIC, Config(), world.engines, item_id("a.mp3"))
    assert track is not None
    assert (track.title, track.duration, track.size, track.mtime_ns) == (
        "Radio Gaga",
        241.0,
        len(b"another recording"),
        99,
    )
    assert track.name == "Queen - Radio Ga Ga"  # a changed file keeps its name
    assert world.library.files[DB][item_id("a.mp3")] == track


def test_a_file_that_is_gone_or_an_item_that_is_not_known_gives_none(world: FakeWorld) -> None:
    path = world.add_song(MUSIC / "a.mp3")
    config = Config()
    assert library.refresh_track(MUSIC, config, world.engines, item_id("a.mp3")) is None  # no index
    run(world)
    assert library.refresh_track(MUSIC, config, world.engines, "nothing") is None
    world.store.delete(path)
    assert library.refresh_track(MUSIC, config, world.engines, item_id("a.mp3")) is None
    assert item_id("a.mp3") in world.library.files[DB]  # the scan removes the row, not this
