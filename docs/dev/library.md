# The library index

The library index is what Vocatron remembers about a music folder: one row per audio file, kept in
a SQLite file, so a large collection can be asked about without reading every file again
([ADR-0059](../adr/0059-a-stored-library-index-with-full-text-search.md)). The user side is in
[Commands](../user/commands.md#library) and [Files and folders](../user/folders.md#the-library-index).

```mermaid
---
config:
  look: handDrawn
---
flowchart LR
    W[walk the folder<br/>path, size, time] --> P{compare with<br/>the index}
    P -- same --> K[keep]
    P -- new or changed --> R[read tags<br/>identify, name]
    P -- gone --> D[remove]
    R --> DB[(vocatron-library.db)]
    D --> DB
```

## Where each part lives

| Part | Module | What it is |
|---|---|---|
| The song and its id | `vocatron.core.library.track` | `Track` (path, size, time, artist, title, name, length, tag error), `FoundFile`, `Stamp` and `item_id`, the first 32 hexadecimal characters of the SHA-256 of the relative path. |
| The comparison | `vocatron.core.library.scan` | `plan_scan` sorts the files found and the paths indexed into new, changed, gone and unchanged. |
| The name rule | `vocatron.core.names` | `claim_name` gives a name or its first free ` (n)`; `resolve_collisions` (for `make`) and the scan both use it. |
| The walk | `FileStore.walk_audio` | Audio files below a folder with size and modification time; hidden entries and the folders to skip are left out. |
| The index | `LibraryIndex`, `LibraryOpener` in `vocatron.engines.protocols` | Stamps, names, one song by id, a count, and `apply` (removals and additions in one transaction). |
| The SQLite adapter | `vocatron.engines.library_db` | WAL mode, a connection per thread, the schema version in `user_version`. |
| The scan | `vocatron.stages.library` | `scan(folder, config, engines, on_progress)` returns a `ScanReport`. |
| The tag rule | `vocatron.stages.songs.read_file` | Reading the tags and working out artist and title; `discover` and the scan both call it. |

## How a scan runs

1. Walk the music folder, skipping the output folder (where the index lies) and hidden entries.
2. `plan_scan` compares the files with the stamps in the index. Files that are gone are removed
   first, so a name they held can be taken again.
3. The new and changed files are read in path order and written in batches of `BATCH` songs, each
   batch one transaction. A reader sees every finished batch, and a scan that is interrupted
   loses only the batch it was in; the next scan reads the files that are still missing.
4. A new file claims its name with `claim_name` against the names in use. A changed file keeps its
   name, so a later file never renames an earlier one.

## The database

- One table, `tracks`, with the id as primary key and the path unique.
- The schema version is `PRAGMA user_version`; it is the number of steps of `MIGRATIONS` that were
  applied. A new schema is a new step at the end of the list, never a change to an earlier step.
  A file with a higher version than the list is refused with a `LibraryError`; so is a file that
  is not a SQLite database, one that cannot be opened, and a change that cannot be written (a
  read-only file, a full disk, another writer for longer than `BUSY_SECONDS`).
- WAL mode lets readers go on while a scan writes. Every thread has its own connection; a writer
  waits up to 30 seconds for another writer.

## Tests

The fake (`tests/fakes/library.py`) and the SQLite adapter pass the same conformance kit
(`tests/conformance/library_kit.py`, run by `tests/fast/engines/test_library_index.py`), which also
has a test with several reading threads. The scan is tested on fakes
(`tests/fast/stages/test_library.py`), the command on fakes and on the real disk
(`tests/fast/cli/test_library_commands.py`).
