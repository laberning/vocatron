# The song provider

Vocatron is a song provider for Karaoke Eternal ([ADR-0058](../adr/0058-vocatron-is-a-song-provider-for-karaoke-eternal.md)):
a small HTTP server that a party server asks to search a music folder, to make a song when a
singer picks it, and to report the progress. The first half of this page is the server and its
contract ([ADR-0061](../adr/0061-the-provider-wire-contract.md)); the second half is how a single
song is made and handed over ([ADR-0060](../adr/0060-songs-are-made-on-request-one-at-a-time.md)).

## The server

A layer `provider` sits between `cli` and `stages` (`cli` > `provider` > `stages` > `engines` >
`lab` > `core`). It holds the web part only; everything that decides is in `core`.

| Part | Module | What it is |
|---|---|---|
| The wire models | `vocatron.core.provider.wire` | Pydantic models of every message with the limits of the description: `ApiDescription`, `SearchRequest`, `SearchResult`, `FetchRequest`, `DownloadState`. Frozen and strict; the field names are those on the wire (`iconUrl`). `wire_schema_files` renders the committed schemas, shape only (`shape_text`). |
| Keys and consumers | `vocatron.core.provider.auth` | `key_problem`, `keys_from` (settings plus `VOCATRON_PROVIDER_KEYS`), `bearer_key` (the header), `identify` (the consumer of a request), `consumer_id` (SHA-256 of the key), `may_listen`. |
| What the server says | `vocatron.core.provider.serving` | `describe` (the answer of `GET /api`), `needs_key` (which paths ask for a key), `icon_url`, `start_problem`. |
| The lines of a search | `vocatron.core.provider.lines` | `to_result` (a song of the index to a `SearchResult`, or `None` when a field limit breaks), `result_lines` (results cut into NDJSON lines of at most 64 KiB), `MAX_RESULTS` (50). |
| The search of what is indexed | `vocatron.stages.library` | `search_indexed` searches the index as it is and never scans: an unscanned folder has no results. |
| The background scan | `vocatron.provider.runtime` | `Runtime` starts a thread with the application (lifespan) that scans at the start and every `provider.rescan_minutes`, logs each scan or failure, and stops with the application; a stop ends a running scan after its current file and waits at most `STOP_SECONDS` (10) for one that hangs, which then ends with the process. The wait is injected, so tests run the loop without time passing. The worker of the songs on request will live in this module too. |
| The start checks | `vocatron.stages.serve` | `prepare_server` checks the folder, the keys and the address and returns a `ServerSetup`; `UsageError` otherwise. |
| The application | `vocatron.provider.app` | `create_app(setup)` returns the Starlette application; `KeyMiddleware` asks for the key on every path under `/api` but discovery. Tests build it with fakes and call it without a socket. |
| Running it | `vocatron.provider.serve` | `run(setup)` runs uvicorn until Ctrl-C or `SIGTERM`. The command imports it only when it runs (`load_server` in `vocatron.cli.app`), because Starlette and uvicorn are the extra `provider`. |
| The settings | `provider.host`, `provider.port`, `provider.keys`, `provider.public_url`, `provider.rescan_minutes` | See [Configuration](../user/config.md#provider). |

Only `vocatron.provider` imports `starlette` and `uvicorn`, `provider` imports engine protocols
only and never `lab`, and its coverage minimum is 80 % (the contracts in `pyproject.toml`, the
minimum in `tools/coverage_layers.py`; `tests/fast/test_import_contracts.py` keeps the contracts
from being dropped). The tests of the application need the unix sockets that an event loop makes
for itself, so `tests/fast/provider/conftest.py` allows those and nothing else; no port is
opened. Starlette's test client needs `httpx2`, a development dependency.

### The contract Vocatron relies on

Pinned to the description at commit `9ed0f9421bcf4ed5e2653665d24d7362274735b4` (ADR-0061), here
in our own words with the test that holds each rule. Auth version 0 and type `song` version 0.

| Rule | Test |
|---|---|
| `GET /api` and `GET /api/` need no key and answer the name, `auth.versions` `[0]` and `types.song.versions` `[0]` as JSON. | `test_app::test_discovery_answers_without_a_key`, `test_discovery_answers_with_a_wrong_key_too`, `test_serving::test_the_description_names_auth_version_0_and_the_song_type_version_0` |
| `auth` is reserved and cannot be a type name; versions are non-negative integers. | `test_wire::test_auth_is_reserved_and_versions_are_non_negative_integers` |
| `GET /api/auth/v0` answers `204` with an empty body for a valid key. | `test_app::test_a_valid_key_gets_204_with_an_empty_body` |
| A missing or wrong key gets `401` as plain text with `WWW-Authenticate: Bearer`, from the check and from every other path under `/api`. | `test_app::test_a_missing_or_wrong_key_gets_401_as_plain_text_with_the_challenge`, `test_every_other_path_under_api_asks_for_a_key_first`, `test_the_key_is_asked_whatever_the_method` |
| The scheme name `Bearer` is matched without regard to case; a key has no white space. | `test_auth::test_the_scheme_name_is_matched_without_case`, `test_an_empty_key_or_one_with_white_space_or_controls_is_refused`, `test_app::test_the_scheme_name_is_matched_without_case` |
| Every other path under `/api` asks for the key before anything else; the answer after it is plain text (`404`, `405`). | `test_app::test_an_unknown_path_with_a_valid_key_is_a_plain_text_404`, `test_a_wrong_method_with_a_valid_key_is_a_plain_text_405`, `test_serving::test_every_other_path_under_api_needs_a_key` |
| The path is judged as the router sees it (decoded), so an encoded path does not get round the key. | `test_app::test_an_encoded_path_does_not_get_round_the_key` |
| One key is one consumer; its identity is the SHA-256 of the key, and the key itself is never stored or logged. | `test_auth::test_the_identity_is_the_sha256_of_the_key_and_not_the_key`, `test_app::test_the_consumer_of_a_request_is_the_hash_of_its_key_and_the_key_is_not_kept`, `test_serve_command::test_with_a_key_no_warning_is_printed_and_the_key_is_never_printed`, `tests/slow/test_serve_real.py` (the log) |
| Without a key every caller is one anonymous consumer, and only on a loopback address. | `test_app::test_without_keys_every_caller_enters_as_one_consumer`, `test_auth::test_without_a_key_a_server_listens_on_loopback_only`, `test_serve::test_without_a_key_only_a_loopback_address_is_allowed` |
| A key with white space stops the start, without naming the key. | `test_serve::test_a_key_with_white_space_is_refused_and_not_shown`, `test_serve_command::test_a_key_with_white_space_ends_with_the_usage_code_and_never_starts` |
| Paths outside `/api` are not part of the contract: the icon is served there without a key, and its address is built from `provider.public_url` or from where the server listens. | `test_app::test_the_icon_is_served_without_a_key_outside_api`, `test_the_icon_address_follows_the_public_address_or_the_listening_address`, `test_serving::test_the_icon_address_is_built_from_the_public_address` |
| `POST /api/song/v0/search` with a valid key answers `200 application/x-ndjson`: id, title, artist (empty when unknown), source `Vocatron`, icon address, and the length only when known and positive. | `test_search::test_a_search_with_a_key_streams_the_matching_songs_as_ndjson`, `test_a_song_without_artist_or_length_is_still_found`, `test_lines::test_a_song_becomes_a_result_with_the_source_vocatron_and_its_length`, `test_a_length_that_is_unknown_or_not_positive_is_left_out` |
| At most 50 results; all in one line unless the line would pass 64 KiB, then split; a result that alone passes the limit, or breaks a field limit, is left out. The limit counts the newline. | `test_search::test_at_most_50_results_are_sent`, `test_a_long_answer_is_split_into_lines_within_64_kib`, `test_a_song_that_breaks_a_field_limit_is_left_out`, `test_lines::test_every_line_is_an_array_within_the_limit_and_only_the_oversized_are_lost`, `test_a_line_is_closed_only_when_the_next_result_would_not_fit`, `test_the_limit_includes_the_newline`, `test_a_result_that_alone_passes_the_limit_is_left_out` |
| A body that is not a JSON object, or a `query` that is missing, not a string or blank, gets `400` as plain text; no valid key gets `401`; only `POST` is allowed. | `test_search::test_a_bad_body_gets_400_as_plain_text`, `test_without_a_valid_key_the_answer_is_401_and_nothing_is_searched`, `test_a_search_is_a_post_only` |
| The answer carries `X-Accel-Buffering: no`; nothing found is an empty stream (the end of the stream is the end of the results). | `test_search::test_the_answer_asks_proxies_not_to_buffer`, `test_nothing_found_is_an_empty_stream` |
| The icon address of a result is built from `provider.public_url`, else from where the server listens. | `test_search::test_the_icon_address_follows_the_public_address_else_the_listening_address` |
| A wildcard address without `provider.public_url` gives a warning at the start (the server still starts). | `test_serving::test_a_wildcard_address_without_a_public_address_is_warned_about`, `test_a_public_address_silences_the_warning`, `test_serve_command::test_a_wildcard_address_without_a_public_url_is_warned_about_and_the_server_starts` |
| The scan runs at the start and every interval, beside the requests: a search never scans and answers from what is indexed. A failing scan is logged and tried again; the server keeps running; a stop ends the thread after the current file, and waits at most 10 s for a scan that hangs. | `test_runtime::test_it_scans_at_the_start_and_after_every_interval`, `test_without_an_interval_it_scans_once_and_never_waits`, `test_a_failing_scan_is_logged_and_tried_again_at_the_next_interval`, `test_an_unexpected_error_does_not_end_the_thread_either`, `test_a_stop_ends_a_scan_that_is_running_after_its_current_file`, `test_stop_ends_the_wait_between_scans_at_once`, `test_a_scan_that_hangs_does_not_hold_up_the_stop`, `test_the_application_scans_the_music_folder_when_it_starts`, `test_a_search_answers_from_what_is_indexed_after_the_scan`, `test_a_search_finds_what_a_running_first_scan_has_indexed_so_far`, `test_a_folder_that_cannot_be_scanned_does_not_stop_the_server`, `test_search::test_a_search_before_any_index_exists_finds_nothing_and_does_not_scan` |
| Field limits (UTF-8 bytes): item id, title and source 1 to 1024, artist at most 1024, id not `.` or `..`, icon address an absolute `http(s)` URL of at most 2048 bytes, `duration` positive, error at most 1024, path absolute without NUL of at most 4096, `meta` at most 4096 bytes as JSON, `eta` from 0 to 86400 and only while pending or downloading, `progress` 0 while pending and 1 when complete. | `tests/fast/core/provider/test_wire.py` (one test per rule, and a property test for `meta`) |
| A `timestamp` is a non-negative finite number, a `query` is not blank, a body that is not an object fails validation. | `test_wire::test_a_timestamp_is_a_non_negative_finite_number`, `test_a_blank_query_is_refused`, `test_a_body_that_is_not_a_json_object_fails_validation` |
| The worst status event stays below the 64 KiB line limit. | `test_wire::test_the_worst_event_stays_below_the_line_limit` |

### The committed schemas

The JSON schemas of the five wire models are `schemas/provider-<name>.v0.json`; the number is the
version of the API, not a `schema_version`. `make schemas` writes them and pins them in
`schemas/SHA256SUMS`, and `test_wire::test_every_wire_model_has_a_committed_schema_that_matches`
fails when a model moved without the schema (and the pin file test when a committed schema
changes). The schemas do not state the limits in bytes, which JSON Schema cannot; the tests do.

A file holds the shape of its model only: `shape_text` leaves out every `description`, so editing
a docstring never touches a pinned file. A change of a shape while the API is at version 0 is a
change of that pin, and the pin belongs to the description fixed in
[ADR-0061](../adr/0061-the-provider-wire-contract.md).

### Running it for real

`tests/slow/test_serve_real.py` starts the real command on a free port, makes the requests over a
socket, and stops it with `SIGINT` and `SIGTERM` (exit code 0); a taken port ends it with 1.

## The downloads

A download is one consumer's request for one item (ADR-0061). The rules are pure functions in
`vocatron.core.provider.downloads`: each takes the download as it is and the facts it needs, and
returns the new download with the effects the caller carries out. Nothing there looks anything
up, reads a clock or does I/O; the fetch and cancel endpoints and the worker call the rules and
carry out the effects.

```mermaid
---
config:
  look: handDrawn
---
flowchart LR
    F[fetch] --> R[rules]
    C[cancel] --> R
    W[work: progress,<br/>result] --> R
    R --> S[(downloads table)]
    R -- Emit --> E[event]
    R -- Enqueue, Withdraw --> L[line]
    R -- CheckTrack --> T[look at the file]
```

| Part | What it is |
|---|---|
| `Download` | consumer, item, status, progress, `eta` (expected seconds), timestamp, meta, title, artist, path, error. The model refuses what its status forbids (see the rules below). |
| `Fetch`, `Facts`, `Work` | The request (with title and artist from the index) and what the caller looked up: is this download's own request in the line (`own_work`), what work runs or waits for the song (`song_work`), is the file still in place (`track_in_place`, `None` while not looked at). |
| `on_fetch`, `on_cancel`, `on_progress`, `on_wait`, `on_result` | The rules; each returns a `Step` (the new download and its effects). `on_wait` updates the expected waiting time of a pending download. |
| Effects | `Emit(download)`, `Enqueue(request, song)`, `Withdraw(request)`, `CheckTrack()`. A request id is `request_id(consumer, item)`. |
| Results of the work | `Finished(path)`, `Failed(message)`, `Stopped()`. |
| `to_event`, `parse_since`, `in_stream`, `thin`, `Sent` | The `DownloadState` of a download (source `Vocatron`); the filter of a stream; which progress events are sent. |

Cases the description leaves open, and what Vocatron does: a complete download whose file was
not looked at yet changes nothing and asks for `CheckTrack` (look, then call again); a download
keeps the title and artist it was started with when a repeat fetch replaces timestamp and meta; a
failure without a message says `the song could not be made`; a stopped work changes no
download; `since` filters only when it is a finite decimal number (`nan`, `inf`, an empty or
other text mean no filter); a clock that goes back lets a progress event pass; an item id that a
consumer sends is not checked here (the endpoint answers `404` for an unknown one, and `404` for a
cancel of a download that does not exist: `on_cancel` takes an existing download).

What the caller of the rules owes them: the file `CheckTrack` asks about is the one Vocatron
handed over (`path` is where the consumer sees it, which may be elsewhere); `Facts.song_work` is
`None` for a song that is being stopped, as `line.enqueue` does not join such a song; `Sent` is
the last event sent of a download, whatever rule made it; a progress event that `thin` holds
back is sent with the download's latest state once the second is over, unless a newer one went
out, so the last progress and estimate always arrive. `eta` is stored as it was when a rule set
it; the description measures it from when an event is sent.

### The rules and their tests

Tests are in `tests/fast/core/provider/test_downloads.py` (examples) and
`test_downloads_properties.py` (random sequences of fetches, cancels, progress, results, lost files
and restarts from three consumers and two items, with the real line as the work and the in-memory
index as the store; after every step it checks the invariants and in the end that the line
drained leaves nothing unfinished). The sequences start from an empty world, from one with work
lost in a restart and a running song two consumers share, and from one where that song is being
stopped, so every run meets those cases.

| Rule | Test |
|---|---|
| No download, one that is `canceled` or `error`, one `complete` with its file gone, or one `pending` or `downloading` without work behind it: a new download with the fetch's `timestamp` and `meta`, the request queued, and an event. | `test_a_fetch_without_a_download_starts_a_pending_one_and_queues_the_song`, `test_a_fetch_after_cancel_or_error_starts_a_new_download`, `test_a_complete_download_with_its_track_gone_starts_anew`, `test_a_download_without_work_behind_it_starts_anew`, `test_work_of_other_consumers_does_not_keep_a_download_that_has_none` |
| The new download is `pending`, or takes the state of work that runs for the song (`downloading` above 0, its expected time). | `test_a_new_download_takes_the_state_of_work_that_runs_for_the_song`, `test_a_new_download_for_a_song_that_waits_is_pending_with_the_wait`, `test_the_work_state_is_cut_to_what_the_wire_allows` |
| A download that is `pending` or `downloading` with its work, or `complete` with its file in place: `timestamp` and `meta` are replaced (none removes `meta`), the work is left, the current state is emitted again. | `test_a_repeat_fetch_with_work_replaces_timestamp_and_meta_and_emits_the_state`, `test_a_repeat_fetch_without_meta_removes_it`, `test_a_repeat_fetch_of_a_complete_download_with_its_track_emits_it_again`, `test_the_title_stays_with_a_download_that_goes_on` |
| The file of a complete download is checked before it is emitted again. | `test_a_complete_download_asks_for_the_file_check_before_anything_else`, the property test (`CheckTrack` is answered, then the fetch decides) |
| A cancel makes `pending` or `downloading` `canceled` (progress and timestamp as they are) and withdraws its own request; the line stops the work only when no other consumer's request is left for it (`line.cancel`), and a request lost in a restart stops nothing. | `test_a_cancel_ends_an_unfinished_download_and_keeps_the_progress`, `test_the_work_is_not_stopped_while_another_consumer_waits_for_it`, `test_a_cancel_whose_request_was_lost_in_a_restart_stops_nobody_elses_work`, the property test (`line.cancel` says stop, and the running song is stopped, exactly when its last request is withdrawn; nobody else's request leaves the line) |
| A finished download stays as it is and is emitted again by a cancel; it is never changed by progress, wait or result. | `test_a_cancel_of_a_finished_download_changes_nothing_and_emits_it_again`, `test_progress_does_not_touch_a_finished_download` |
| Progress is 0 while pending, never falls while downloading, is exactly 1 when complete; canceled and error keep the last value; complete has a path; an error message is at most 1024 bytes (cut on a character boundary). | `test_the_first_progress_makes_a_pending_download_downloading`, `test_progress_never_falls_and_is_cut_to_zero_and_one`, `test_a_result_completes_with_progress_one_and_the_path`, `test_a_failure_keeps_the_last_progress_and_a_message_of_at_most_1024_bytes`, `test_text_is_cut_on_a_character_boundary`, `test_a_download_that_breaks_what_its_status_promises_is_refused`, the property test |
| Progress that changes nothing gives no event; a new waiting time of a pending download gives one. | `test_progress_that_changes_nothing_gives_no_event`, `test_the_wait_of_a_pending_download_is_updated_and_emitted_when_it_changes`, the property test (every change by progress, wait or result is emitted, and nothing else) |
| A stopped work changes no download. | `test_a_stopped_work_changes_nothing` |
| Every accepted fetch and cancel yields at least one event, and every event is a valid `DownloadState` for that consumer only. | the property test; `test_the_event_carries_the_stored_fields_and_the_source_vocatron` |
| A stream with `since` shows exactly the downloads with `timestamp >= since`, in the snapshot and live; `since` is a finite decimal number or no filter. | `test_a_stream_shows_the_downloads_with_a_timestamp_from_since_on`, `test_since_filters_only_when_it_is_a_finite_decimal_number`, `test_a_stream_with_since_shows_exactly_the_downloads_from_that_timestamp_on` |
| Progress events (of `on_progress` and `on_wait`) pass once a second, a change of status always; the events of a fetch, a cancel and a result are never thinned. | `test_progress_events_pass_once_a_second_and_a_new_status_always`, `test_thinning_lets_a_change_of_status_pass_and_the_rest_once_a_second` |
| A consumer's downloads never show in or change by another consumer's requests; two pairs never share a request id. | the property test (the downloads and requests of the others are the same after every fetch and cancel), `test_two_consumers_and_two_items_never_share_a_request_id`, `check_downloads` in the library kit |
| After a restart a waiting or running download has no work behind it; the next fetch starts it again. | the property test (`restart`), `test_a_download_without_work_behind_it_starts_anew` |

### The store

`LibraryIndex` has `download(consumer, item)`, `put_download` (replaces the one of the same
consumer and item), `downloads_of(consumer)` (by item id) and `downloads_for(item)` (by consumer).
The table `downloads` is schema version 4 of the library database
([library.md](library.md#the-database)); an older file is migrated when it is opened. The fake
and the SQLite adapter pass `check_downloads`; `test_library_index::test_a_version_3_file_is_migrated_and_gets_the_table_of_downloads`
holds the migration, and the shared kit holds that downloads survive a close and a new open.
A caller that reads a download, applies a rule and writes it back must do so under one lock: the
store does not make the three steps one transaction.

## Songs on request

A server asks Vocatron for single songs at any time. Each is made with the stages, engines and
settings of `vocatron make`, handed over as one file, and cleaned up
([ADR-0060](../adr/0060-songs-are-made-on-request-one-at-a-time.md)). This page covers the rules
of the line and the function that makes one song; the thread that works through the line and the
song endpoints of the server build on them.

```mermaid
---
config:
  look: handDrawn
---
flowchart LR
    Q[request] --> PL{already made?<br/>record, file, track}
    PL -- no --> M[make_song]
    PL -- yes --> P
    M -- ok or review --> H[move the MP4<br/>record, delete work]
    M -- failed --> E([error message])
    M -- stopped --> S([nothing])
    H --> P([path for the party server])
```

## Where each part lives

| Part | Module | What it is |
|---|---|---|
| The line | `vocatron.core.provider.line` | An immutable `Line` of `Entry` values (a song and the requests for it). `enqueue`, `cancel`, `start_next` and `finish` return a new line; `waits` gives the expected seconds of every request. |
| The hand-over rules | `vocatron.core.provider.handover` | The file name in the hand-over folder, the temporary name, `consumer_view`, `handover_problem` (the folder must not be, lie inside or contain the music or output folder; it compares the paths it is given, so the caller passes them resolved), the `HandedOver` record and `made_before`. |
| Moving a file | `FileStore.move_into_place`, `FileStore.delete_folder`, `FileStore.resolve` | The track appears complete or not at all; a folder is deleted with its content; a path is resolved with its symbolic links followed. |
| The downloads | `vocatron.core.provider.downloads`, `LibraryIndex.download`, `put_download`, `downloads_of`, `downloads_for` | The rules of a provider download and their store; see [The downloads](#the-downloads). |
| The record | `LibraryIndex.handed_over`, `LibraryIndex.record_handover` | The table `handed_over` of the library database. |
| Making one song | `vocatron.stages.request` | `song_of`, `plan_requested` and `make_requested`. |
| The settings | `provider.handover`, `provider.consumer_path` | See [Configuration](../user/config.md#provider). |

## The line

Requests are served in the order they came, one song at a time. A request for a song that is
waiting or running joins that entry; withdrawing a request leaves the others alone. A waiting
song with no request left leaves the line. The running song stays the running one when its last
request is withdrawn, and `cancel` says `stop`: the thread asks the batch to stop after the stage
that is running (the first Ctrl-C), and calls `finish` when the song has ended. A request for
that song while it is being stopped does not join it (the stop cannot be taken back): it waits at
the end of the line, and the song goes on from its finished stages when it comes up again.
`waits` adds up the time left of the running song and the expected work of the songs before a
request and its own, so the numbers never fall along the line.

## Making one song

`make_requested(track, folder, config, engines, hooks, timings=..., on_progress=...)` does this:

1. Check `provider.handover` (`handover_folder`): it must be set, and it must not be the music
   or output folder, lie inside one of them or contain one of them, else `UsageError`. The three
   folders are compared resolved by `FileStore.resolve` (symbolic links followed), so a link into
   the music folder counts as the music folder.
2. Look the record of the song up. A record whose size and modification time equal those of the
   indexed audio file, with its track still in the hand-over folder, is the answer: `Handed`
   with `reused=True`, no work.
3. Build the `Song` of the index row (`song_of`: the name the index gave it, the work folder
   below the output folder) and run `make_song` with the options of `make`. A stop request ends
   the song after the running stage (`Stopped`, nothing deleted, the next request goes on from
   the finished stages; a stop asked during the last stage leaves the track in the output
   folder for the next request); a failed song gives `Failed` with the message of its error and
   keeps its work folder.
4. For `ok` and `review`: move the MP4 into the hand-over folder, write the record, then delete the
   files the stage files list directly in the output folder (`Stage.products`) and the work
   folder, each delete on its own. A crash between the steps loses no track: the track is there before the record, and the record
   before the deletion. A failure of the move or the record is a `Failed` and keeps the work.
   The audio file and its lyrics file in the music folder are never deleted.

Progress is computed from the plan of the song (`plan_song`), the learnt speeds (`Timings`), and
the progress of the running stage, by the functions of `vocatron.core.progress`; `on_progress`
gets a `SongProgress` (0 to 1 over the whole song, and the seconds left). Learning new speeds
from a run is the caller's job.

## Tests

`tests/fast/core/provider/` has the property tests of the line (order kept, joined requests, a
cancel never loses another request, a request never joins a song that is being stopped, working
through the line serves every request, waits never negative and never falling) and the rules of the
hand-over. `tests/fast/engines/test_move_into_place.py` runs the moves and the folder delete on the
real disk and the fake, including the copy path and the cleanup after a failed copy;
`check_handover_records` in the library conformance kit runs on both indexes, and
`tests/fast/engines/test_library_index.py` has the migration from version 2.
`tests/fast/stages/test_request.py` covers `make_requested` on fakes, and the stage 2 test
`tests/slow/test_request_real.py` requests a demo song with the real engines.
