"""Stage 1: ``vocatron library scan`` on fakes and on the real disk and SQLite (ADR-0059)."""

from dataclasses import replace
from pathlib import Path

import pytest

from fakes.songs import FakeWorld
from fakes.streams import STATE, Streams, state
from fakes.windows import POSIX_PATH_TEXT
from vocatron.cli.commands import Edges, run_library_scan, run_library_search
from vocatron.core.names import state_folder_name
from vocatron.core.song import Tags
from vocatron.engines.files import LocalFileStore
from vocatron.engines.library_db import SqliteLibrary
from vocatron.engines.protocols import LibraryError, LibraryIndex
from vocatron.stages import library

MUSIC = Path("/music")


class Refusing:
    """A library whose index has a schema this Vocatron does not know."""

    def exists(self, path: Path) -> bool:
        return True

    def open(self, path: Path) -> LibraryIndex:
        raise LibraryError("vocatron-library.db has schema version 9")


def scan(streams: Streams, folder: Path = MUSIC) -> int:
    return run_library_scan(folder, output=None, config_file=None, edges=streams.edges)


def test_the_scan_says_what_it_found_added_changed_and_removed(world: FakeWorld) -> None:
    gone = world.add_song(MUSIC / "gone.mp3")
    world.add_song(MUSIC / "a.mp3", Tags("Queen", "Radio Ga Ga", 240.0))
    world.add_song(MUSIC / "sub" / "b.mp3")
    first = Streams(world, state)
    assert scan(first) == 0
    assert first.out.getvalue() == "found 3 songs: 3 added, 0 changed, 0 removed\n"
    del world.store.files[gone]
    world.store.add(MUSIC / "a.mp3", b"other data")
    second = Streams(world, state)
    assert scan(second) == 0
    assert second.out.getvalue() == "found 2 songs: 0 added, 1 changed, 1 removed\n"


def test_the_scan_names_the_files_it_could_not_read(world: FakeWorld) -> None:
    world.add_song(MUSIC / "Abba - Waterloo.mp3", tags=None)
    streams = Streams(world, state)
    assert scan(streams) == 0
    assert streams.out.getvalue().splitlines() == [
        "found 1 song: 1 added, 0 changed, 0 removed",
        "could not read the tags of 1 file (indexed by file name):",
        "  Abba - Waterloo.mp3: cannot read Abba - Waterloo.mp3: not audio",
    ]


def test_a_long_scan_shows_how_far_it_is(world: FakeWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(library, "BATCH", 2)
    monkeypatch.setattr("vocatron.cli.commands.BATCH", 2)
    for n in range(5):
        world.add_song(MUSIC / f"{n}.mp3")
    streams = Streams(world, state)
    scan(streams)
    assert streams.out.getvalue().splitlines()[:2] == ["read 2 of 5 files", "read 4 of 5 files"]


@POSIX_PATH_TEXT
def test_a_path_that_is_not_a_folder_is_a_usage_error(world: FakeWorld) -> None:
    streams = Streams(world, state)
    assert scan(streams, Path("/nowhere")) == 2
    assert streams.err.getvalue() == "error: /nowhere is not a folder\n"


def test_an_index_that_cannot_be_used_is_a_usage_error_with_its_message(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    streams = Streams(world, state)
    edges = replace(streams.edges, engines=replace(world.engines, library=Refusing()))
    assert run_library_scan(MUSIC, output=None, config_file=None, edges=edges) == 2
    assert "schema version 9" in streams.err.getvalue()


def real_edges_of(streams: Streams, world: FakeWorld, tmp_path: Path) -> Edges:
    """Edges with the real disk and SQLite, and a state folder of the test."""
    engines = replace(world.engines, store=LocalFileStore(), library=SqliteLibrary())
    return replace(streams.edges, engines=engines, state=lambda: tmp_path / "state")


def test_the_real_disk_and_sqlite_keep_the_index_between_runs_in_the_state_folder(
    world: FakeWorld, tmp_path: Path
) -> None:
    music = tmp_path / "music"
    song = music / "Rock" / "a.mp3"
    song.parent.mkdir(parents=True)
    song.write_bytes(b"audio")
    world.tags.tags[song] = Tags("Queen", "Radio Ga Ga", 240.0)
    streams = Streams(world, state)
    edges = real_edges_of(streams, world, tmp_path)
    before = sorted(music.rglob("*"))
    assert run_library_scan(music, output=None, config_file=None, edges=edges) == 0
    (index,) = (tmp_path / "state").glob(f"{state_folder_name(music.resolve())}/*.db")
    assert index.name == "vocatron-library.db"
    world.tags.reads.clear()
    assert run_library_scan(music, output=None, config_file=None, edges=edges) == 0
    assert world.tags.reads == []
    assert sorted(music.rglob("*")) == before  # nothing was written into the music folder
    assert streams.out.getvalue().splitlines() == [
        "found 1 song: 1 added, 0 changed, 0 removed",
        "found 1 song: 0 added, 0 changed, 0 removed",
    ]


def test_an_output_folder_inside_the_music_folder_is_left_out_of_the_scan(
    world: FakeWorld, tmp_path: Path
) -> None:
    song = tmp_path / "Rock" / "a.mp3"
    song.parent.mkdir()
    song.write_bytes(b"audio")
    (tmp_path / "karaoke").mkdir()
    (tmp_path / "karaoke" / "made.mp3").write_bytes(b"audio")
    world.tags.tags[song] = Tags("Queen", "Radio Ga Ga", 240.0)
    edges = real_edges_of(Streams(world, state), world, tmp_path)
    output = str(tmp_path / "karaoke")
    assert run_library_scan(tmp_path, output=output, config_file=None, edges=edges) == 0
    assert (tmp_path / "karaoke" / "vocatron-library.db").is_file()


def test_a_wrong_configuration_is_a_usage_error_and_nothing_is_scanned(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.write_text(Path("/work/vocatron.yaml"), "no_such_setting: 1\n")
    streams = Streams(world, state)
    assert scan(streams) == 2
    assert streams.err.getvalue().startswith("error:")
    assert world.library.indexes == []


def search(streams: Streams, query: str, limit: int = 50, folder: Path = MUSIC) -> int:
    return run_library_search(
        folder, query, limit, output=None, config_file=None, edges=streams.edges
    )


def add_catalogue(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3", Tags("Queen", "Radio Ga Ga", 240.0))
    world.add_song(MUSIC / "b.mp3", Tags("Queen", "Bohemian Rhapsody", 355.0))
    world.add_song(MUSIC / "c.mp3", Tags(None, "Rhapsody in Blue", None))


def test_a_search_prints_artist_title_and_length_best_first(world: FakeWorld) -> None:
    add_catalogue(world)
    scan(Streams(world, state))
    streams = Streams(world, state)
    assert search(streams, "rhap") == 0
    assert streams.out.getvalue().splitlines() == [
        "-      Rhapsody in Blue  -",
        "Queen  Bohemian Rhapsody  5:55",
    ]


def test_a_search_in_a_folder_without_an_index_scans_it_first(world: FakeWorld) -> None:
    add_catalogue(world)
    streams = Streams(world, state)
    assert search(streams, "queen radio") == 0
    assert streams.out.getvalue().splitlines() == [
        "found 3 songs: 3 added, 0 changed, 0 removed",
        "Queen  Radio Ga Ga  4:00",
    ]


def test_a_search_does_not_scan_again_when_the_index_is_there(world: FakeWorld) -> None:
    add_catalogue(world)
    scan(Streams(world, state))
    reads = len(world.tags.reads)
    streams = Streams(world, state)
    assert search(streams, "queen") == 0
    assert len(world.tags.reads) == reads
    assert not streams.out.getvalue().startswith("found")


def test_nothing_found_is_said_and_is_not_an_error(world: FakeWorld) -> None:
    add_catalogue(world)
    for query in ("zzz", "", "- ' \""):
        streams = Streams(world, state)
        assert search(streams, query) == 0
        assert streams.out.getvalue().splitlines()[-1] == "no songs match"


def test_the_limit_cuts_the_list(world: FakeWorld) -> None:
    add_catalogue(world)
    streams = Streams(world, state)
    assert search(streams, "queen", limit=1) == 0
    assert len(streams.out.getvalue().splitlines()) == 2  # the scan line and one song


@POSIX_PATH_TEXT
def test_a_search_in_a_path_that_is_not_a_folder_is_a_usage_error(world: FakeWorld) -> None:
    streams = Streams(world, state)
    assert search(streams, "queen", folder=Path("/nowhere")) == 2
    assert streams.err.getvalue() == "error: /nowhere is not a folder\n"


def test_an_unusable_index_stops_a_search_with_its_message(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    streams = Streams(world, state)
    edges = replace(streams.edges, engines=replace(world.engines, library=Refusing()))
    assert run_library_search(MUSIC, "a", 5, output=None, config_file=None, edges=edges) == 2
    assert "schema version 9" in streams.err.getvalue()


def test_a_wrong_configuration_stops_a_search_too(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.write_text(Path("/work/vocatron.yaml"), "no_such_setting: 1\n")
    streams = Streams(world, state)
    assert search(streams, "a") == 2
    assert streams.err.getvalue().startswith("error:")
    assert world.library.indexes == []


def test_a_scan_keeps_its_index_in_the_state_folder_and_writes_nothing_into_the_music(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.read_only.add(MUSIC)
    streams = Streams(world, state)
    assert scan(streams) == 0
    assert list(world.library.files) == [STATE / state_folder_name(MUSIC) / library.LIBRARY_FILE]
    assert not [p for p in world.store.writes if p.is_relative_to(MUSIC)]


def test_a_search_uses_the_same_index_as_the_scan_and_an_output_setting_wins(
    world: FakeWorld,
) -> None:
    add_catalogue(world)
    streams = Streams(world, state)
    assert scan(streams) == 0
    assert search(streams, "queen") == 0
    assert streams.out.getvalue().count("found") == 1  # the search did not scan again
    assert len(world.library.files) == 1
    assert run_library_scan(MUSIC, output="elsewhere", config_file=None, edges=streams.edges) == 0
    assert Path("/work/elsewhere") / library.LIBRARY_FILE in world.library.files


def test_with_an_output_folder_set_the_state_folder_is_never_asked(world: FakeWorld) -> None:
    add_catalogue(world)
    streams = Streams(world)  # its state folder fails the test when it is asked
    assert run_library_scan(MUSIC, output="/srv/index", config_file=None, edges=streams.edges) == 0
    world.store.write_text(Path("/work/vocatron.yaml"), "output:\n  folder: /srv/index\n")
    assert search(streams, "queen") == 0
    assert list(world.library.files) == [Path("/srv/index") / library.LIBRARY_FILE]
    assert "found" not in streams.out.getvalue().splitlines()[-1]
