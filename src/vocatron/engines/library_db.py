"""The library index in a SQLite file (ADR-0059).

The file is in WAL mode, so readers are never blocked by the scan that writes. Every thread uses
a connection of its own. The schema version is SQLite's ``user_version``; ``MIGRATIONS`` is the
list of steps, and the version of a file is the number of steps that were applied to it.
"""

import json
import sqlite3
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from vocatron.core.library.search import match_expression
from vocatron.core.library.track import Stamp, Track
from vocatron.core.provider.downloads import Download
from vocatron.core.provider.handover import HandedOver
from vocatron.engines.protocols import LibraryError

BUSY_SECONDS = 30.0  # how long a writer waits for another writer before it gives up

type Migration = Callable[[sqlite3.Connection], None]

COLUMNS = "id, path, size, mtime_ns, artist, title, name, duration, tag_error"
_NAMES = COLUMNS.split(", ")


def _create_tracks(db: sqlite3.Connection) -> None:
    """Version 1: the songs of the folder."""
    db.execute(
        """
        CREATE TABLE tracks (
            id TEXT PRIMARY KEY,
            path TEXT NOT NULL UNIQUE,
            size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            artist TEXT,
            title TEXT NOT NULL,
            name TEXT NOT NULL,
            duration REAL,
            tag_error TEXT
        )
        """
    )


def _create_search(db: sqlite3.Connection) -> None:
    """Version 2: the full-text index over artist and title, filled from the songs there are.

    Its rowid is the rowid of the song in ``tracks``. Words are folded for case and for accents
    on Latin letters; prefix indexes for 2 and 3 characters make the first letters of a word fast.
    """
    db.execute(
        """
        CREATE VIRTUAL TABLE tracks_fts USING fts5(
            artist, title, tokenize = 'unicode61 remove_diacritics 2', prefix = '2 3'
        )
        """
    )
    db.execute(
        "INSERT INTO tracks_fts (rowid, artist, title) "
        "SELECT rowid, COALESCE(artist, ''), title FROM tracks"
    )


def _create_handed_over(db: sqlite3.Connection) -> None:
    """Version 3: the songs that were made on request and handed over (ADR-0060).

    Kept apart from ``tracks``: a scan that drops or changes a song does not touch its record, and
    the request that finds it compares the record with the song as it is.
    """
    db.execute(
        """
        CREATE TABLE handed_over (
            id TEXT PRIMARY KEY,
            file TEXT NOT NULL,
            size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            status TEXT NOT NULL,
            reasons TEXT NOT NULL
        )
        """
    )


def _create_downloads(db: sqlite3.Connection) -> None:
    """Version 4: the downloads of every provider consumer (ADR-0061).

    One row per consumer and item. The consumer is the hash of its key, never the key. ``meta``
    is the consumer's metadata as JSON text, ``NULL`` when it sent none. A download lives on
    when its song leaves the index, so there is no link to ``tracks``.
    """
    db.execute(
        """
        CREATE TABLE downloads (
            consumer TEXT NOT NULL,
            item TEXT NOT NULL,
            status TEXT NOT NULL,
            progress REAL NOT NULL,
            eta REAL,
            timestamp REAL NOT NULL,
            meta TEXT,
            title TEXT NOT NULL,
            artist TEXT NOT NULL,
            path TEXT,
            error TEXT,
            PRIMARY KEY (consumer, item)
        )
        """
    )
    db.execute("CREATE INDEX downloads_by_item ON downloads (item)")


MIGRATIONS: tuple[Migration, ...] = (
    _create_tracks,
    _create_search,
    _create_handed_over,
    _create_downloads,
)
"""The steps from an empty file to the newest schema; step ``n`` leads to version ``n + 1``. A
step is added at the end and never changed afterwards."""


def _row(track: Track) -> tuple[object, ...]:
    """Return the values of ``track`` in the order of ``COLUMNS``."""
    return (
        track.id,
        track.path,
        track.size,
        track.mtime_ns,
        track.artist,
        track.title,
        track.name,
        track.duration,
        track.tag_error,
    )


def _track(row: Sequence[object]) -> Track:
    """Return the song of a row whose values are in the order of ``COLUMNS``."""
    return Track.model_validate(dict(zip(_NAMES, row, strict=True)))


DOWNLOAD_COLUMNS = (
    "consumer, item, status, progress, eta, timestamp, meta, title, artist, path, error"
)


def _download(row: Sequence[object]) -> Download:
    """Return the download of a row whose values are in the order of ``DOWNLOAD_COLUMNS``."""
    names = DOWNLOAD_COLUMNS.split(", ")
    values = dict(zip(names, row, strict=True))
    meta = values["meta"]
    values["meta"] = None if meta is None else json.loads(str(meta))
    return Download.model_validate(values)


def _delete(db: sqlite3.Connection, where: str, values: tuple[str, ...]) -> None:
    """Delete the songs that match ``where`` from the songs and from the search index together."""
    db.execute(
        f"DELETE FROM tracks_fts WHERE rowid IN (SELECT rowid FROM tracks WHERE {where})", values
    )
    db.execute(f"DELETE FROM tracks WHERE {where}", values)


def _roll_back(db: sqlite3.Connection) -> None:
    """Undo the open transaction; SQLite may have undone it already after some errors."""
    if db.in_transaction:
        db.execute("ROLLBACK")


class SqliteIndex:
    """One open library index; every method may be called from any thread."""

    def __init__(self, path: Path, migrations: Sequence[Migration]) -> None:
        """Open ``path`` and bring its schema up to date.

        Raises:
            LibraryError: If the file is not a library index or has a newer schema.
        """
        self._path = path
        self._local = threading.local()
        self._lock = threading.Lock()
        self._connections: list[sqlite3.Connection] = []
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._migrate(migrations)
        except (OSError, sqlite3.OperationalError) as error:
            self.close()
            raise LibraryError(f"cannot open {path}: {error}") from error
        except sqlite3.DatabaseError as error:
            self.close()
            raise LibraryError(f"{path.name} is not a library index: {error}") from error
        except LibraryError:
            self.close()
            raise

    def _connection(self) -> sqlite3.Connection:
        """Return the connection of the calling thread, opening it on first use."""
        db: sqlite3.Connection | None = getattr(self._local, "db", None)
        if db is None:
            # Autocommit: the transactions are written out. Other threads close it, never use it.
            db = sqlite3.connect(
                self._path, timeout=BUSY_SECONDS, isolation_level=None, check_same_thread=False
            )
            with self._lock:  # listed first, so ``close`` also closes one that fails below
                self._connections.append(db)
            db.execute("PRAGMA journal_mode=WAL")
            self._local.db = db
        return db

    def _migrate(self, migrations: Sequence[Migration]) -> None:
        """Run the steps this file has not had yet, in one transaction."""
        db = self._connection()
        db.execute("BEGIN IMMEDIATE")
        try:
            (version,) = db.execute("PRAGMA user_version").fetchone()
            if version > len(migrations):
                raise LibraryError(
                    f"{self._path.name} has schema version {version}, but this Vocatron knows "
                    f"up to {len(migrations)}: use the Vocatron that made it, or delete the file "
                    "to scan again"
                )
            for step in migrations[version:]:
                step(db)
            db.execute(f"PRAGMA user_version = {len(migrations)}")
            db.execute("COMMIT")
        except BaseException:
            _roll_back(db)
            raise

    def stamps(self) -> dict[str, Stamp]:
        """Return the size and modification time of every indexed file, by relative path."""
        rows = self._connection().execute("SELECT path, size, mtime_ns FROM tracks")
        return {path: Stamp(size, mtime_ns) for path, size, mtime_ns in rows}

    def names(self) -> set[str]:
        """Return the names in use, each folded with ``str.casefold``."""
        rows = self._connection().execute("SELECT name FROM tracks")
        return {name.casefold() for (name,) in rows}

    def get(self, item_id: str) -> Track | None:
        """Return the song with this id, or ``None``."""
        row = (
            self._connection()
            .execute(f"SELECT {COLUMNS} FROM tracks WHERE id = ?", (item_id,))
            .fetchone()
        )
        return None if row is None else _track(row)

    def handed_over(self, item_id: str) -> HandedOver | None:
        """Return the record of a handed-over song, or ``None``."""
        row = (
            self._connection()
            .execute(
                "SELECT id, file, size, mtime_ns, status, reasons FROM handed_over WHERE id = ?",
                (item_id,),
            )
            .fetchone()
        )
        if row is None:
            return None
        return HandedOver(
            id=row[0],
            file=row[1],
            size=row[2],
            mtime_ns=row[3],
            status=row[4],
            reasons=tuple(json.loads(row[5])),
        )

    def record_handover(self, record: HandedOver) -> None:
        """Store the record of a handed-over song, replacing an earlier one of the same song.

        Raises:
            LibraryError: If the file cannot be written.
        """
        try:
            self._connection().execute(
                "INSERT OR REPLACE INTO handed_over (id, file, size, mtime_ns, status, reasons) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    record.id,
                    record.file,
                    record.size,
                    record.mtime_ns,
                    record.status,
                    json.dumps(record.reasons),
                ),
            )
        except sqlite3.OperationalError as error:
            raise LibraryError(f"cannot write {self._path}: {error}") from error

    def download(self, consumer: str, item_id: str) -> Download | None:
        """Return the consumer's download of the item, or ``None``."""
        row = (
            self._connection()
            .execute(
                f"SELECT {DOWNLOAD_COLUMNS} FROM downloads WHERE consumer = ? AND item = ?",
                (consumer, item_id),
            )
            .fetchone()
        )
        return None if row is None else _download(row)

    def put_download(self, download: Download) -> None:
        """Store the download, replacing the one of the same consumer and item.

        Raises:
            LibraryError: If the file cannot be written.
        """
        meta = None if download.meta is None else json.dumps(download.meta)
        try:
            self._connection().execute(
                f"INSERT OR REPLACE INTO downloads ({DOWNLOAD_COLUMNS}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    download.consumer,
                    download.item,
                    download.status,
                    download.progress,
                    download.eta,
                    download.timestamp,
                    meta,
                    download.title,
                    download.artist,
                    download.path,
                    download.error,
                ),
            )
        except sqlite3.OperationalError as error:
            raise LibraryError(f"cannot write {self._path}: {error}") from error

    def downloads_of(self, consumer: str) -> list[Download]:
        """Return every download of the consumer, ordered by item id."""
        rows = self._connection().execute(
            f"SELECT {DOWNLOAD_COLUMNS} FROM downloads WHERE consumer = ? ORDER BY item",
            (consumer,),
        )
        return [_download(row) for row in rows]

    def downloads_for(self, item_id: str) -> list[Download]:
        """Return the downloads of the item of every consumer, ordered by consumer."""
        rows = self._connection().execute(
            f"SELECT {DOWNLOAD_COLUMNS} FROM downloads WHERE item = ? ORDER BY consumer",
            (item_id,),
        )
        return [_download(row) for row in rows]

    def count(self) -> int:
        """Return the number of songs in the index."""
        (count,) = self._connection().execute("SELECT COUNT(*) FROM tracks").fetchone()
        return count

    def search(self, query: str, limit: int) -> list[Track]:
        """Return the songs that match ``query``, best first; see ``LibraryIndex.search``."""
        expression = match_expression(query)
        if expression is None or limit < 1:
            return []
        columns = ", ".join(f"t.{name}" for name in _NAMES)
        rows = self._connection().execute(
            f"SELECT {columns} FROM tracks_fts f JOIN tracks t ON t.rowid = f.rowid "
            "WHERE tracks_fts MATCH ? "
            "ORDER BY bm25(tracks_fts), COALESCE(t.artist, ''), t.title, t.path LIMIT ?",
            (expression, limit),
        )
        return [_track(row) for row in rows]

    def apply(self, put: Sequence[Track], remove: Sequence[str]) -> None:
        """Remove the songs with the paths in ``remove``, then add or replace ``put``.

        Raises:
            LibraryError: If the file cannot be written (read-only, full, or held by another
                writer for longer than ``BUSY_SECONDS``).
        """
        db = self._connection()
        try:
            db.execute("BEGIN IMMEDIATE")
            try:
                for path in remove:
                    _delete(db, "path = ?", (path,))
                for track in put:
                    _delete(db, "id = ? OR path = ?", (track.id, track.path))
                    db.execute(
                        f"INSERT INTO tracks ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        _row(track),
                    )
                    db.execute(
                        "INSERT INTO tracks_fts (rowid, artist, title) "
                        "VALUES (last_insert_rowid(), ?, ?)",
                        (track.artist or "", track.title),
                    )
                db.execute("COMMIT")
            except BaseException:
                _roll_back(db)
                raise
        except sqlite3.OperationalError as error:
            raise LibraryError(f"cannot write {self._path}: {error}") from error

    def close(self) -> None:
        """Close the connections of all threads; calling it again does nothing."""
        with self._lock:
            connections = self._connections
            self._connections = []
        for db in connections:
            db.close()
        self._local = threading.local()


class SqliteLibrary:
    """Opens library indexes stored in SQLite files."""

    def __init__(self, migrations: Sequence[Migration] = MIGRATIONS) -> None:
        """Use ``migrations`` as the schema steps (the tests give shorter and longer lists)."""
        self._migrations = migrations

    def exists(self, path: Path) -> bool:
        """Say whether the index file is there; see ``LibraryOpener.exists``."""
        return path.is_file()

    def open(self, path: Path) -> SqliteIndex:
        """Open (or make) the index at ``path``; see ``LibraryOpener.open``."""
        return SqliteIndex(path, self._migrations)
