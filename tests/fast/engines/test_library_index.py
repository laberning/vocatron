"""Stage 1: the library index engines pass the conformance kit; SQLite specifics (ADR-0059)."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from conformance.library_kit import (
    check_downloads,
    check_handover_records,
    check_library,
    check_search,
    check_threads,
    make_download,
    make_track,
)
from fakes.library import InMemoryLibrary
from vocatron.core.provider.handover import HandedOver
from vocatron.engines import library_db
from vocatron.engines.library_db import MIGRATIONS, SqliteLibrary
from vocatron.engines.protocols import LibraryError, LibraryOpener


@pytest.fixture(params=["fake", "sqlite"])
def opener(request: pytest.FixtureRequest) -> LibraryOpener:
    return InMemoryLibrary() if request.param == "fake" else SqliteLibrary()


def test_the_index_keeps_its_songs_and_changes_them_in_one_step(
    opener: LibraryOpener, tmp_path: Path
) -> None:
    check_library(opener, tmp_path / "karaoke" / "vocatron-library.db")


def test_handed_over_songs_are_recorded(opener: LibraryOpener, tmp_path: Path) -> None:
    check_handover_records(opener, tmp_path / "vocatron-library.db")


def test_provider_downloads_are_stored_and_listed(opener: LibraryOpener, tmp_path: Path) -> None:
    check_downloads(opener, tmp_path / "vocatron-library.db")


def test_the_search_answers_the_shared_cases(opener: LibraryOpener, tmp_path: Path) -> None:
    check_search(opener, tmp_path / "vocatron-library.db")


def test_the_index_can_be_read_from_several_threads_while_it_is_written(
    opener: LibraryOpener, tmp_path: Path
) -> None:
    check_threads(opener, tmp_path / "vocatron-library.db")


def test_a_new_file_gets_the_newest_schema_version(tmp_path: Path) -> None:
    file = tmp_path / "x.db"
    SqliteLibrary().open(file).close()
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (len(MIGRATIONS),)
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)


def _add_column(db: sqlite3.Connection) -> None:
    db.execute("ALTER TABLE tracks ADD COLUMN note TEXT")


def test_an_older_schema_is_migrated_and_keeps_its_songs(tmp_path: Path) -> None:
    file = tmp_path / "x.db"
    old = SqliteLibrary(MIGRATIONS).open(file)
    old.apply([make_track("a.mp3")], [])
    old.close()
    newer = (*MIGRATIONS, _add_column)
    migrated = SqliteLibrary(newer).open(file)
    assert migrated.count() == 1
    migrated.close()
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (len(newer),)
        assert "note" in [row[1] for row in db.execute("PRAGMA table_info(tracks)")]
    SqliteLibrary(newer).open(file).close()  # a second open runs no step again


def test_a_newer_schema_is_refused_with_a_clear_message(tmp_path: Path) -> None:
    file = tmp_path / "x.db"
    SqliteLibrary((*MIGRATIONS, _add_column)).open(file).close()
    with pytest.raises(
        LibraryError, match=rf"schema version {len(MIGRATIONS) + 1}.*knows up to {len(MIGRATIONS)}"
    ):
        SqliteLibrary().open(file)


def test_a_file_that_is_not_a_database_is_refused(tmp_path: Path) -> None:
    file = tmp_path / "x.db"
    file.write_bytes(b"this is not a database" * 100)
    with pytest.raises(LibraryError, match="not a library index"):
        SqliteLibrary().open(file)


def test_a_failed_change_leaves_the_index_as_it_was(tmp_path: Path) -> None:
    index = SqliteLibrary().open(tmp_path / "x.db")
    index.apply([make_track("a.mp3")], [])
    too_big = make_track("b.mp3", mtime_ns=2**70)  # SQLite stores 64 bits
    with pytest.raises(OverflowError):
        index.apply([make_track("c.mp3"), too_big], ["a.mp3"])
    assert index.count() == 1
    assert index.get(make_track("a.mp3").id) is not None
    index.close()


def test_a_folder_where_the_index_cannot_be_made_is_refused(tmp_path: Path) -> None:
    blocker = tmp_path / "karaoke"
    blocker.write_text("a file, not a folder")
    with pytest.raises(LibraryError, match="cannot open"):
        SqliteLibrary().open(blocker / "vocatron-library.db")


def test_an_index_held_by_another_writer_too_long_is_refused_with_a_clear_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(library_db, "BUSY_SECONDS", 0.05)
    file = tmp_path / "x.db"
    index = SqliteLibrary().open(file)
    record = HandedOver(id="x", file="a.mp4", size=1, mtime_ns=1, status="ok")
    for write in (
        lambda: index.apply([make_track("a.mp3")], []),
        lambda: index.record_handover(record),
        lambda: index.put_download(make_download("a", "x")),
    ):
        with closing(sqlite3.connect(file, isolation_level=None)) as other:
            other.execute("BEGIN IMMEDIATE")  # another scan is writing
            with pytest.raises(LibraryError, match=r"cannot write .*locked"):
                write()
            other.execute("ROLLBACK")
        write()  # the writer is gone: it works again
    assert index.count() == 1
    assert index.handed_over("x") == record
    assert index.download("a", "x") == make_download("a", "x")
    index.close()


def test_a_version_1_file_is_migrated_and_its_songs_are_found(tmp_path: Path) -> None:
    file = tmp_path / "x.db"
    with closing(sqlite3.connect(file)) as db:  # a file of schema version 1: only ``tracks``
        MIGRATIONS[0](db)
        db.executemany(
            "INSERT INTO tracks VALUES (?, ?, 1, 1, ?, ?, ?, NULL, NULL)",
            [
                ("1", "a.mp3", "Aurora Vale", "Silver Lining", "Aurora Vale - Silver Lining"),
                ("2", "b.mp3", None, "Wind Chime", "Wind Chime"),
            ],
        )
        db.execute("PRAGMA user_version = 1")
        db.commit()
    index = SqliteLibrary().open(file)
    assert [t.id for t in index.search("silv", 10)] == ["1"]
    assert [t.id for t in index.search("chime", 10)] == ["2"]
    index.close()
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (len(MIGRATIONS),)


def test_the_search_index_has_exactly_the_rows_of_the_songs(tmp_path: Path) -> None:
    file = tmp_path / "x.db"
    index = SqliteLibrary().open(file)
    songs = [make_track(f"{n}.mp3") for n in range(5)]
    index.apply(songs, [])
    index.apply(songs[:3], ["3.mp3"])  # three replaced, one removed
    index.apply([], ["0.mp3"])
    index.close()
    with closing(sqlite3.connect(file)) as db:
        tracks = db.execute("SELECT rowid FROM tracks ORDER BY rowid").fetchall()
        assert db.execute("SELECT rowid FROM tracks_fts ORDER BY rowid").fetchall() == tracks
        assert len(tracks) == 3


def test_a_shorter_text_with_the_same_match_is_found_before_a_longer_one(tmp_path: Path) -> None:
    index = SqliteLibrary().open(tmp_path / "x.db")
    long = make_track("a.mp3").model_copy(
        update={"artist": "Aaa", "title": "Moon over a very wide sea"}
    )
    short = make_track("b.mp3").model_copy(update={"artist": "Zzz", "title": "Moon"})
    index.apply([long, short], [])
    assert [t.path for t in index.search("moon", 10)] == ["b.mp3", "a.mp3"]  # not by artist
    index.close()


def test_a_version_2_file_is_migrated_and_gets_the_table_of_handed_over_songs(
    tmp_path: Path,
) -> None:
    file = tmp_path / "x.db"
    old = SqliteLibrary(MIGRATIONS[:2]).open(file)
    song = make_track("a.mp3")
    old.apply([song], [])
    old.close()
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
    index = SqliteLibrary().open(file)
    assert index.get(song.id) == song
    assert index.handed_over(song.id) is None
    index.record_handover(HandedOver(id=song.id, file="a.mp4", size=1, mtime_ns=1, status="ok"))
    index.close()
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (len(MIGRATIONS),)
        assert len(MIGRATIONS) == 4


def test_a_version_3_file_is_migrated_and_gets_the_table_of_downloads(tmp_path: Path) -> None:
    file = tmp_path / "x.db"
    old = SqliteLibrary(MIGRATIONS[:3]).open(file)
    song = make_track("a.mp3")
    old.apply([song], [])
    record = HandedOver(id=song.id, file="a.mp4", size=1, mtime_ns=1, status="ok")
    old.record_handover(record)
    old.close()
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (3,)
    index = SqliteLibrary().open(file)
    assert index.get(song.id) == song  # what was there is kept
    assert index.handed_over(song.id) == record
    assert index.downloads_of("a") == []
    download = make_download("a", song.id)
    index.put_download(download)
    index.close()
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (4,)
    again = SqliteLibrary().open(file)
    assert again.download("a", song.id) == download
    again.close()
