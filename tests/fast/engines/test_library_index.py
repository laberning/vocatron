"""Stage 1: the library index engines pass the conformance kit; SQLite specifics (ADR-0059)."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from conformance.library_kit import check_library, check_threads, make_track
from fakes.library import InMemoryLibrary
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
    with pytest.raises(LibraryError, match=r"schema version 2.*knows up to 1"):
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
    with closing(sqlite3.connect(file, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")  # another scan is writing
        with pytest.raises(LibraryError, match=r"cannot write .*locked"):
            index.apply([make_track("a.mp3")], [])
        other.execute("ROLLBACK")
    index.apply([make_track("a.mp3")], [])  # the writer is gone: it works again
    assert index.count() == 1
    index.close()
