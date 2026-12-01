---
id: ADR-0059
status: accepted
date: 2026-11-30
superseded_by: null
---

# ADR-0059: A stored library index with full-text search

## Context and problem

Vocatron reads a folder only while it makes the songs in it: the audio files directly in the
folder, their tags read on every run, names made unique in sorted order (ADR-0006). A provider
(ADR-0058) serves a whole music collection: many thousands of files in nested folders, a search
that must answer while a singer types, ids that the party server remembers, and a restart that
must not read every file again.

## Considered options

1. **A SQLite database with its full-text index (FTS5)**, kept up to date by a scan that only
   reads changed files.
2. **Scan into memory at every start** and search the list.
3. **A JSON file** of the collection, searched in memory.
4. **A search library or server** next to Vocatron.

## Decision

Option 1. SQLite and FTS5 are part of Python's standard library, so there is no new dependency;
a query is an index lookup whatever the size of the collection; and the same file holds the state
of the provider (ADR-0061), so a restart loses nothing.

- **The file.** `vocatron-library.db` in the output folder of the music folder. For
  `vocatron serve` and `vocatron library` that folder lies outside the music folder, so the
  collection is only read and may be read-only: `<state>/<name>-<id>/`, where `<state>` is the
  state folder of Vocatron for the user on this system, `<name>` the safe name of the music
  folder and `<id>` the first 8 hexadecimal characters of the SHA-256 of its resolved path (the
  same music folder always gets the same folder, two never share one). A host who sets
  `output.folder` in the configuration file or `--output` gets that folder instead, anchored as
  for every command (at the folder of the file or the current folder), a folder inside the music
  folder included. `vocatron make` is unchanged and keeps `karaoke/` inside the folder of the
  songs. The file carries a schema version; an older
  version is migrated by code, never dropped, because it holds the names of the songs, the record
  of the songs that were made (ADR-0060) and the state of the provider.
- **What is scanned.** Every audio file (the suffixes `make` accepts) in the music folder and its
  subfolders, without the output folder and without hidden folders and files.
- **The scan rule.** A file whose size and modification time are those of the index is not
  opened. A new or changed file has its tags read; a file that is gone leaves the index (what
  was made of it stays on disk). The index is usable while a scan runs.
- **Artist and title** follow the one rule `make` uses (tags, else the file name split at the
  first ` - `).
- **The item id** is the first 32 hexadecimal characters of the SHA-256 of the file's path
  relative to the music folder, with `/` as the separator. The same file has the same id after a
  restart and after a rescan; a moved or renamed file is a new item.
- **The name** of a song (its track and work folder) is its safe name `Artist - Title`. When a
  file enters the index and that name is taken (compared without case), it gets ` (2)`, ` (3)` and
  so on. A file keeps its name for as long as it is in the index, so a later file never renames
  an earlier one. This differs from a folder given to `make`, where the sorted order decides.
- **The search.** The words of the query are cleaned of everything that is not a letter or a
  digit; every word must begin a word of the artist or the title (`boh rhap` finds "Bohemian
  Rhapsody"); upper and lower case do not matter, and neither do accents on Latin letters.
  SQLite's tokenizer decides what a word is and how it is folded, for the query and for the
  tags alike, so words of any script find themselves. Results are ordered by the relevance
  SQLite computes, then artist, then title, and cut at a limit. A query without a letter or
  digit finds nothing.
- **Commands.** `vocatron library scan <folder>` scans and says what it found, changed and
  removed; `vocatron library search <folder> <words>` prints the matches.
- **Layers.** The search expression, the item id and the comparison of a file with its index row
  are pure functions in `core/library/`. The database is an engine behind a protocol with an
  in-memory fake that passes the same conformance kit. The scan is orchestration in `stages`.

## Consequences

- The first scan of a large collection reads every file's tags once and runs in the background;
  every later start is ready at once.
- Words are found from their beginning only. A match inside a word, or a typing error, finds
  nothing; SQLite's trigram index would allow it at the price of a larger index and a weaker
  order, and can be decided later.
- A song appears in the search whether or not lyrics can be found for it; a song without lyrics
  fails when it is requested (ADR-0060).
- The database file is one more file in the output folder; deleting the output folder still
  removes everything Vocatron made, and the next start scans the music folder again.
- A scan leaves out the output folder when a host has put it inside the music folder.
