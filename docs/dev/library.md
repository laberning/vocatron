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
| The search words | `vocatron.core.library.search` | `search_words` (letters and digits with their marks, as written), `match_expression` (the FTS5 expression, or `None`) and `matches` (the same rule in plain Python with `fold`, for the fake). |
| The scan | `vocatron.stages.library` | `scan(folder, config, engines, on_progress)` returns a `ScanReport`; `search(...)` scans first when there is no index, then asks it. |
| The output folder | `vocatron.stages.songs.with_state_folder` | The one function that gives `serve` and `library` their output folder: `<state>/<name>-<id>` (`vocatron.core.names.state_folder_name`) unless `output.folder` is set by the file or `--output` (`model_fields_set` tells), else the configured one. `library_file` and the scan's skip of the output folder follow from `config.output.folder`, so nothing else changes. |
| The tag rule | `vocatron.stages.songs.read_file` | Reading the tags and working out artist and title; `discover` and the scan both call it. |

## How a scan runs

1. Walk the music folder, skipping the output folder (where the index lies; it lies inside the music folder only when the host set `output.folder` there) and hidden entries.
2. `plan_scan` compares the files with the stamps in the index. Files that are gone are removed
   first, so a name they held can be taken again.
3. The new and changed files are read in path order and written in batches of `BATCH` songs, each
   batch one transaction. A reader sees every finished batch, and a scan that is interrupted
   loses only the batch it was in; the next scan reads the files that are still missing.
4. A new file claims its name with `claim_name` against the names in use. A changed file keeps its
   name, so a later file never renames an earlier one.

## The database

- Four tables. `tracks` has the id as primary key and the path unique. `tracks_fts` is an FTS5
  table over artist and title (`unicode61 remove_diacritics 2`, prefix indexes for 2 and 3
  characters) whose rowid is the rowid of the song in `tracks`; a missing artist is stored as
  empty text. `handed_over` (schema version 3) has one row per song that was made on request and
  handed over, by the song's id: its track's file name, the size and modification time its audio
  file had, the status and the reasons (see [Songs on request](provider.md)). A scan does not touch
  it, so a song that is dropped and comes back is still known. `downloads` (schema version 4)
  has one row per provider consumer and item (primary key both, an index on the item): status,
  progress, expected seconds, timestamp, the consumer's metadata as JSON text, title, artist, path
  and error (see [The downloads](provider.md#the-downloads)). The consumer is the hash of its key.
  A scan does not touch it either: a download outlives the song's place in the index.
- The schema version is `PRAGMA user_version`; it is the number of steps of `MIGRATIONS` that were
  applied. A new schema is a new step at the end of the list, never a change to an earlier step.
  A file with a higher version than the list is refused with a `LibraryError`; so is a file that
  is not a SQLite database, one that cannot be opened, and a change that cannot be written (a
  read-only file, a full disk, another writer for longer than `BUSY_SECONDS`).
- WAL mode lets readers go on while a scan writes. Every thread has its own connection; a writer
  waits up to 30 seconds for another writer.

## The search

```mermaid
---
config:
  look: handDrawn
---
flowchart LR
    Q[query text] --> W[search_words<br/>letters, digits, marks]
    W --> E["match_expression<br/>quoted words with a star, AND"]
    E --> F[(tracks_fts MATCH)]
    F --> O[order by bm25,<br/>artist, title, path]
    O --> L[cut at the limit]
```

- `search_words` splits the text into words: runs of letters and digits (Unicode `L*`, `N*`, `Co`,
  the characters `unicode61` keeps) with the marks that follow them; everything else only
  separates words. `match_expression` quotes each word, adds the prefix star and joins them with
  `AND`, so no input can be an FTS5 operator or a syntax error; no word gives `None` and the
  search returns nothing (`limit` below 1 too, since SQLite reads a negative `LIMIT` as no limit).
- The words are not folded in Python: FTS5 runs the quoted word through the same tokenizer as the
  tags, so case and accents are folded the same way on both sides, and a word of the common scripts
  finds the tag it was copied from. Folding in Python would break this where SQLite folds less (a
  Cyrillic `й` would become `и` in the query but stay `й` in the index). A word that SQLite cuts
  into several tokens (Devanagari vowel signs are separators to it) becomes a phrase of
  consecutive tokens, which the tag has in the same order.
- `LibraryIndex.search(query, limit)` returns the songs ordered by `bm25(tracks_fts)` (lower is
  better; shorter text around the match wins), then artist (none first), title and path.
- `apply` keeps `tracks_fts` in step in the same transaction: every song it removes or replaces
  (by id or by path) is deleted from both tables, every song it adds is inserted into both. The
  migration to version 2 fills the table from the songs of a version 1 file.
- Limits: only word beginnings match. `unicode61` with `remove_diacritics 2` strips accents from
  Latin letters only; in other scripts case does not matter, but accents must be typed as in the
  tag (`ελλαδα` does not find "Ελλάδα"). Its character table is older than Python's: characters
  Unicode added later count as letters to SQLite, so a tag with one between two words is one word
  to SQLite and two to Python, and a word of one of the few letters SQLite does not know finds
  nothing. A query never fails. The fake folds every script in Python (`fold`, NFD without marks,
  lower case); it agrees with SQLite on ASCII and Latin-1, which the property test checks, and
  the shared cases add Cyrillic and Devanagari. The fake has no relevance: it orders by artist,
  title and path, so the shared cases only compare orders between songs of the same relevance.

## Tests

The fake (`tests/fakes/library.py`) and the SQLite adapter pass the same conformance kit
(`tests/conformance/library_kit.py`, run by `tests/fast/engines/test_library_index.py`), which also
has a test with several reading threads and the shared search cases (`check_search`: prefix, two
words, accents, case, signs, nothing found, limit, and a search that follows added, changed,
moved and removed songs). The kit's `check_downloads` holds the downloads (replace, every field and a nested `meta` back,
the lists by consumer and by item, a restart, independence from the songs). The SQLite tests add the
migrations of a version 1, 2 and 3 file, the rows of both
tables and the relevance order. `tests/fast/core/library/test_search.py` has the property tests of the
words and expression: every expression is accepted by a real FTS5 table, the fake's rule gives
the same answer as SQLite on Latin-1, and the words of a tag in Latin, Greek, Cyrillic, Arabic,
Devanagari, Thai, kana, CJK or Hangul find it in SQLite. `tests/slow/test_library_search_speed.py`
searches 100,000 invented songs (about 20 ms; the limit of 100 ms holds for the best of three
tries of each query). The scan is tested on fakes
(`tests/fast/stages/test_library.py`), the command on fakes and on the real disk
(`tests/fast/cli/test_library_commands.py`).
