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
| Keys and consumers | `vocatron.core.provider.auth` | `key_problem` (printable ASCII only), `keys_from` (settings plus `VOCATRON_PROVIDER_KEYS`), `bearer_key` (the header), `identify` (the consumer of a request), `consumer_id` (SHA-256 of the key), `may_listen`. |
| What the server says | `vocatron.core.provider.serving` | `describe` (the answer of `GET /api`), `needs_key` (which paths ask for a key), `icon_url`, `start_problem`. |
| The lines of a search | `vocatron.core.provider.lines` | `to_result` (a song of the index to a `SearchResult`, or `None` when a field limit breaks), `result_lines` (results cut into NDJSON lines of at most 64 KiB), `MAX_RESULTS` (50), `MATCHES_READ` (100: matches read from the index, so that 50 results are left after copies are merged and songs over a field limit are left out). |
| Copies of one song in a search | `vocatron.core.provider.copies` | `distinct` (copies with the same artist and title: one recording, `same_recording` within `SAME_RECORDING` = 2 s, is shown once; other copies get their folder, else file, else path in the title, the first that no other copy or result shows). |
| The search of what is indexed | `vocatron.stages.library` | `search_indexed` searches the index as it is and never scans: an unscanned folder has no results. |
| The background scan | `vocatron.provider.runtime` | `Runtime` starts a thread with the application (lifespan) that scans at the start and every `provider.rescan_minutes`, logs each scan or failure, and stops with the application; a stop ends a running scan after its current file and waits at most `STOP_SECONDS` (10) for one that hangs, which then ends with the process. The wait is injected, so tests run the loop without time passing. `Worker` is the thread of the songs on request: it calls `Service.work_next` until the service stops; `stop` asks the running song to stop after its stage (the first Ctrl-C) and waits at most `STOP_SECONDS` for it, then leaves the thread to end with the process. |
| The downloads | `vocatron.provider.service` | `Service` carries out the effects of the rules (see [Carrying out the rules](#carrying-out-the-rules)): `fetch`, `cancel`, `open_stream` (snapshot and feed under one lock), `work_next` (one song of the line), `begin_shutdown` (no lock; also from a signal handler), `stop`, `close`. It decides nothing a test in `core` could decide. |
| Delivery of events | `vocatron.provider.hub` | `Hub` holds the open status streams by consumer; `publish` works from any thread and never waits for a stream. A `Subscription` has a bounded buffer (`STREAM_BUFFER`, 1000) and is woken through its loop; a reader that falls so far behind that its buffer is full is closed, and the consumer gets its downloads again from the snapshot when it reconnects. `close` ends every stream without taking a lock (it runs in the signal handler of the first Ctrl-C). |
| The rules around the line | `vocatron.core.provider.facts`, `vocatron.core.provider.events` | `Outlook` (the line, the expected seconds and the numbers of the running song), `work_for` and `facts_of` (the `Facts` of a fetch from the line), `on_line` (progress for a request of the running song, else its waiting time), `sse_event` and `KEEPALIVE`, `KEEPALIVE_SECONDS` (15). |
| The start checks | `vocatron.stages.serve` | `prepare_server` checks the folder, the hand-over folder (`handover_folder`: set, and not the music or output folder, inside or around one; symbolic links followed), the keys and the address and returns a `ServerSetup`; `UsageError` otherwise. |
| The application | `vocatron.provider.app` | `create_app(setup)` returns the Starlette application; `KeyMiddleware` asks for the key on every path under `/api` but discovery. The routes of fetch, cancel and status hand the request to the `Service`; `stream_events` writes a status stream from a snapshot and a `Feed`. The lifespan starts the scan and the worker and stops both within `STOP_SECONDS`. Tests build it with fakes and call it without a socket. |
| Running it | `vocatron.provider.serve` | `run(setup)` runs uvicorn until Ctrl-C or `SIGTERM`; at the signal the streams end and the running song is asked to stop (uvicorn waits for open requests, and a status stream never ends by itself), and open requests are cut off after `GRACE_SECONDS`. The command imports it only when it runs (`load_server` in `vocatron.cli.app`), because Starlette and uvicorn are the extra `provider`. |
| Where it writes | `vocatron.stages.songs.with_state_folder`, `vocatron.cli.app.state_folder` | The server writes nothing into the music folder (ADR-0059, ADR-0060). `Edges.state` asks for the state folder of Vocatron for the user (`vocatron.cli.app.state_folder`, `platformdirs.user_state_path`); only `with_state_folder` calls it, and only when `output.folder` is not set, so no other command depends on the home folder of the user, and a system that cannot name one gives a `UsageError` (exit code 2). The tests pass a folder of their own; `tests/conftest.py` fails a test that asks for the real one and gives every process a test starts an `XDG_STATE_HOME` of its own. The fake `Streams` of the command tests fails a test whose command asks for it, unless the test passes `state` (the `serve` and `library` tests do). `run_serve` and the `library` commands call `with_state_folder`, so the output folder of the music folder is `<state>/<name>-<id>` (`state_folder_name`, a pure rule in `core.names`) unless `output.folder` is set; `prepare_server` and the hand-over check see only that config. A requested song (`song_of`) has `Song.lookup_dir` set to `<output>/lyrics`, where the lyrics stage keeps what a lookup found (`stored_path`, one rule for reading and writing: `candidates` lists the file next to the audio first, then the kept one); `vocatron make` leaves it `None` and keeps the file next to the song (ADR-0008). `FakeWorld`'s file store has `read_only` to test that a music folder that cannot be written works (`test_nothing_written`). |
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
| The scheme name `Bearer` is matched without regard to case; a key holds printable ASCII only. | `test_auth::test_the_scheme_name_is_matched_without_case`, `test_an_empty_key_or_one_with_a_character_outside_printable_ascii_is_refused`, `test_app::test_the_scheme_name_is_matched_without_case` |
| Every other path under `/api` asks for the key before anything else; the answer after it is plain text (`404`, `405`). | `test_app::test_an_unknown_path_with_a_valid_key_is_a_plain_text_404`, `test_a_wrong_method_with_a_valid_key_is_a_plain_text_405`, `test_serving::test_every_other_path_under_api_needs_a_key` |
| The path is judged as the router sees it (decoded), so an encoded path does not get round the key. | `test_app::test_an_encoded_path_does_not_get_round_the_key` |
| One key is one consumer; its identity is the SHA-256 of the key, and the key itself is never stored or logged. | `test_auth::test_the_identity_is_the_sha256_of_the_key_and_not_the_key`, `test_app::test_the_consumer_of_a_request_is_the_hash_of_its_key_and_the_key_is_not_kept`, `test_serve_command::test_with_a_key_no_warning_is_printed_and_the_key_is_never_printed`, `tests/slow/test_serve_real.py` (the log) |
| Without a key every caller is one anonymous consumer, and only on a loopback address. | `test_app::test_without_keys_every_caller_enters_as_one_consumer`, `test_auth::test_without_a_key_a_server_listens_on_loopback_only`, `test_serve::test_without_a_key_only_a_loopback_address_is_allowed` |
| A key with a character outside printable ASCII stops the start, naming the rule and not the key. | `test_serve::test_a_key_with_white_space_or_a_non_ascii_character_is_refused_and_not_shown`, `test_serve_command::test_a_key_with_white_space_ends_with_the_usage_code_and_never_starts` |
| A `provider.consumer_path` that is not absolute (the rule of the wire path: `/`, a drive or a UNC share) stops the start; the file name is joined to it in its own style (`\` for a drive or a share). | `test_wire::test_a_path_on_a_share_needs_a_server_and_a_share_name`, `test_handover::test_a_consumer_path_must_be_absolute_as_the_wire_path_is`, `test_handover::test_the_consumer_path_is_joined_in_its_own_style`, `test_service::test_the_path_is_the_one_the_party_server_sees`, `test_serve::test_a_consumer_path_that_is_not_absolute_stops_the_start`, `test_serve_command::test_a_relative_consumer_path_ends_with_the_usage_code_and_never_starts` |
| Paths outside `/api` are not part of the contract: the icon is served there without a key, and its address is built from `provider.public_url` or from where the server listens. | `test_app::test_the_icon_is_served_without_a_key_outside_api`, `test_the_icon_address_follows_the_public_address_or_the_listening_address`, `test_serving::test_the_icon_address_is_built_from_the_public_address` |
| `POST /api/song/v0/search` with a valid key answers `200 application/x-ndjson`: id, title, artist (empty when unknown), source `Vocatron`, icon address, and the length only when known and positive. | `test_search::test_a_search_with_a_key_streams_the_matching_songs_as_ndjson`, `test_a_song_without_artist_or_length_is_still_found`, `test_lines::test_a_song_becomes_a_result_with_the_source_vocatron_and_its_length`, `test_a_length_that_is_unknown_or_not_positive_is_left_out` |
| At most 50 results; all in one line unless the line would pass 64 KiB, then split; a result that alone passes the limit, or breaks a field limit, is left out. The limit counts the newline. | `test_search::test_at_most_50_results_are_sent`, `test_a_long_answer_is_split_into_lines_within_64_kib`, `test_a_song_that_breaks_a_field_limit_is_left_out`, `test_lines::test_every_line_is_an_array_within_the_limit_and_only_the_oversized_are_lost`, `test_a_line_is_closed_only_when_the_next_result_would_not_fit`, `test_the_limit_includes_the_newline`, `test_a_result_that_alone_passes_the_limit_is_left_out` |
| Copies with the same artist and title (compared without case and accents) and lengths within 2 s are shown once, as the first found; other copies with the same artist and title, including those of unknown length, get the name of their folder after the title, else of their file, else their path; a marked title over the field limit falls back to the plain one. | `test_copies` (all), `test_search::test_merged_copies_and_songs_over_a_field_limit_do_not_cut_the_answer_below_50`, `test_copies_of_one_recording_are_found_once_and_other_versions_by_their_folder`, `test_a_marked_title_over_the_limit_falls_back_to_the_plain_title`, `test_lines::test_a_result_may_show_a_title_other_than_the_tracks_own` |
| A body that is not a JSON object, or a `query` that is missing, not a string or blank, gets `400` as plain text; no valid key gets `401`; only `POST` is allowed. | `test_search::test_a_bad_body_gets_400_as_plain_text`, `test_without_a_valid_key_the_answer_is_401_and_nothing_is_searched`, `test_a_search_is_a_post_only` |
| The answer carries `X-Accel-Buffering: no`; nothing found is an empty stream (the end of the stream is the end of the results). | `test_search::test_the_answer_asks_proxies_not_to_buffer`, `test_nothing_found_is_an_empty_stream` |
| The icon address of a result is built from `provider.public_url`, else from where the server listens. | `test_search::test_the_icon_address_follows_the_public_address_else_the_listening_address` |
| A wildcard address without `provider.public_url` gives a warning at the start (the server still starts). | `test_serving::test_a_wildcard_address_without_a_public_address_is_warned_about`, `test_a_public_address_silences_the_warning`, `test_serve_command::test_a_wildcard_address_without_a_public_url_is_warned_about_and_the_server_starts` |
| The scan runs at the start and every interval, beside the requests: a search never scans and answers from what is indexed. A failing scan is logged and tried again; the server keeps running; a stop ends the thread after the current file, and waits at most 10 s for a scan that hangs. | `test_runtime::test_it_scans_at_the_start_and_after_every_interval`, `test_without_an_interval_it_scans_once_and_never_waits`, `test_a_failing_scan_is_logged_and_tried_again_at_the_next_interval`, `test_an_unexpected_error_does_not_end_the_thread_either`, `test_a_stop_ends_a_scan_that_is_running_after_its_current_file`, `test_stop_ends_the_wait_between_scans_at_once`, `test_a_scan_that_hangs_does_not_hold_up_the_stop`, `test_the_application_scans_the_music_folder_when_it_starts`, `test_a_search_answers_from_what_is_indexed_after_the_scan`, `test_a_search_finds_what_a_running_first_scan_has_indexed_so_far`, `test_a_folder_that_cannot_be_scanned_does_not_stop_the_server`, `test_search::test_a_search_before_any_index_exists_finds_nothing_and_does_not_scan` |
| Field limits (UTF-8 bytes): item id, title and source 1 to 1024, artist at most 1024, id not `.` or `..`, icon address an absolute `http(s)` URL of at most 2048 bytes, `duration` a positive whole number of seconds (a length is rounded by `nearest_second` of `core.progress`, halves up as everywhere a length is shown, and never to zero), error at most 1024, path absolute without NUL of at most 4096, `meta` at most 4096 bytes as JSON, `eta` from 0 to 86400 and only while pending or downloading, `progress` 0 while pending and 1 when complete. | `tests/fast/core/provider/test_wire.py` (one test per rule, and a property test for `meta`) |
| A `timestamp` is a non-negative finite number, a `query` is not blank, a body that is not an object fails validation. | `test_wire::test_a_timestamp_is_a_non_negative_finite_number`, `test_a_blank_query_is_refused`, `test_a_body_that_is_not_a_json_object_fails_validation` |
| The worst status event stays below the 64 KiB line limit. | `test_wire::test_the_worst_event_stays_below_the_line_limit` |
| `POST /api/song/v0/items/:itemId/fetch` answers `202` with an empty body for a known item of a body with a `timestamp` (non-negative, finite) and an optional `meta` object of at most 4096 bytes; `400` otherwise, as plain text; `404` for an item the index does not know and for one whose audio file is gone. The id is decoded as one path segment. | `test_songs::test_a_fetch_of_a_known_item_answers_202_without_a_body_and_starts_a_download`, `test_a_bad_timestamp_or_meta_is_a_400_as_plain_text_and_starts_nothing`, `test_a_timestamp_of_zero_and_a_meta_of_exactly_4_kib_are_accepted`, `test_an_unknown_item_is_a_404_as_plain_text_even_when_a_download_exists`, `test_the_item_id_is_decoded_from_the_path_as_one_segment`, `test_fetch_and_cancel_take_post_only_and_need_a_key`, `test_service::test_a_file_that_is_gone_is_an_unknown_item_and_makes_no_download`, `test_an_item_that_is_not_in_the_index_is_unknown`, `test_before_any_scan_every_item_is_unknown`, `test_a_song_whose_title_breaks_a_limit_of_the_wire_is_an_unknown_item` |
| A fetch looks at the audio file as it is now: a changed file has its row renewed and the song is made again; a complete download whose file is in place is sent again, one whose file is gone starts anew. | `test_service::test_a_file_that_changed_since_the_scan_is_made_again_and_its_row_renewed`, `test_a_repeat_fetch_of_a_complete_download_checks_the_file_and_sends_it_again`, `test_a_repeat_fetch_of_a_complete_download_whose_file_is_gone_makes_the_song_again`, `test_the_file_of_a_complete_download_is_checked_as_it_is_not_as_it_was_when_asked_before`, `tests/fast/stages/test_library.py::test_a_file_that_changed_since_the_scan_is_read_again_and_its_row_renewed` |
| A repeat fetch replaces `timestamp` and `meta` and sends the state again; a fetch after `canceled` or `error` starts a new download. | `test_service::test_a_repeat_fetch_replaces_timestamp_and_meta_and_sends_the_state_again`, `test_a_fetch_after_cancel_or_error_starts_a_new_download` |
| A fetch is `pending`, then `downloading` with rising progress and an expected time, then `complete` with progress 1 and the path of the track as the consumer sees it; `review` songs complete; a failed song ends as `error` with its message. | `test_service::test_a_fetch_is_pending_then_downloading_then_complete_with_the_track_in_the_handover_folder`, `test_the_path_is_the_one_the_party_server_sees`, `test_progress_rises_with_an_expected_time_that_falls_and_is_sent_at_most_once_a_second`, `test_a_song_that_fails_ends_as_error_with_the_message_of_its_status`, `test_a_song_that_needs_review_completes`, `test_an_unexpected_error_in_the_stages_fails_the_download_and_the_worker_goes_on`, `test_an_error_that_escapes_make_requested_fails_the_download_and_is_logged`, `tests/slow/test_provider_fetch_real.py` (the real engines) |
| `POST .../cancel` answers `202`; a `pending` or `downloading` download becomes `canceled` and the work stops only when no other consumer waits for the song; a finished download is sent again unchanged; `404` without a download of that consumer (also for an item that is gone or unknown). | `test_songs::test_a_cancel_of_a_download_answers_202_and_makes_it_canceled`, `test_a_cancel_without_a_download_of_the_consumer_is_a_404_even_for_an_unknown_item`, `test_a_download_of_an_item_that_is_gone_can_still_be_canceled`, `test_service::test_a_cancel_of_a_waiting_download_makes_it_canceled_and_the_song_is_not_made`, `test_a_cancel_of_a_finished_download_sends_it_again_unchanged`, `test_a_cancel_without_a_download_is_not_found_and_sends_nothing`, `test_a_cancel_while_the_song_runs_stops_it_after_the_stage_and_the_next_fetch_goes_on`, `test_a_cancel_stops_the_work_only_when_no_other_consumer_waits_for_the_song`, `test_when_every_consumer_cancels_the_song_stops` |
| `GET .../status` sends its headers (`text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`) before the snapshot is read, then the snapshot, then live events; every accepted fetch and cancel gives an event. | `test_songs::test_the_headers_come_at_once_before_the_snapshot_is_read`, `test_the_snapshot_comes_first_then_the_live_events_in_order`, `test_every_accepted_fetch_and_cancel_makes_an_event_on_the_open_stream`, `test_the_events_after_a_disconnect_are_recovered_from_the_snapshot_of_the_next_stream`, `tests/slow/test_serve_real.py::test_fetch_and_cancel_answer_over_a_socket_and_a_stream_opens_with_its_headers` |
| No event is lost or doubled between the snapshot and the live events (both are made under the lock that the rules run under); a stream never carries another consumer's downloads; `since` filters the snapshot and the live events. | `test_service::test_no_event_is_lost_or_doubled_between_the_snapshot_and_the_live_events`, `test_service_races::test_a_stream_opened_while_events_flow_from_a_thread_sees_each_one_exactly_once`, `test_the_snapshot_holds_the_downloads_of_the_consumer_from_since_on_and_no_others`, `test_songs::test_a_consumer_never_sees_or_changes_the_downloads_of_another`, `test_a_stream_with_since_shows_only_downloads_from_that_timestamp_on_live_and_in_the_snapshot`, `test_a_since_that_is_not_a_finite_number_is_no_filter`, `test_hub::test_a_stream_with_since_gets_only_the_downloads_from_that_timestamp_on`, `test_an_event_reaches_the_open_streams_of_its_consumer_only` |
| A complete download whose track is no longer in the hand-over folder (deleted by hand) is left out of the snapshot of a stream (`needs_its_track`); a download in any other state stays. A fetch then makes the song again; a fetch between the snapshot and its look at the folder is on the feed. | `test_downloads::test_only_a_complete_download_is_shown_in_a_snapshot_only_while_its_track_is_there`, `test_service::test_a_complete_download_whose_track_was_deleted_by_hand_is_left_out_of_the_snapshot`, `test_a_download_that_is_not_complete_stays_in_the_snapshot_without_a_track`, `test_service_races::test_a_fetch_between_the_snapshot_and_its_look_at_the_track_ends_in_the_state_of_now`, `test_the_slow_lookups_of_a_fetch_are_made_without_the_lock` |
| A comment line (`: keepalive`) at least every 15 seconds while nothing else is sent; the wait is injected (`Feed.next(timeout)` returns `None` after the timeout), so the generator is tested without time. | `test_songs::test_the_generator_sends_the_snapshot_then_each_event_and_a_comment_for_every_silence`, `test_a_comment_line_is_sent_while_nothing_else_is`, `test_events::test_the_keepalive_comes_often_enough_for_proxies_and_the_consumers_silence_rule` |
| A stream that disconnects, also while it is still opening, leaves the hub; a stream whose buffer is full is closed; a shutdown ends the streams from a signal handler. | `test_songs::test_a_stream_that_disconnects_is_removed_from_the_hub`, `test_a_stream_that_disconnects_before_it_was_opened_is_removed_too`, `test_a_shutdown_ends_the_open_streams`, `test_hub::test_a_stream_that_falls_too_far_behind_is_closed_and_forgotten_instead_of_growing`, `test_the_hub_can_be_closed_from_a_signal_handler_while_it_is_busy`, `test_serve::test_the_first_signal_ends_the_streams_and_goes_on_to_uvicorn`, `tests/slow/test_serve_real.py::test_fetch_and_cancel_answer_over_a_socket_and_a_stream_opens_with_its_headers` (the stop with a stream open) |
| Events cross from threads to the loop in order, each once, without waiting for the reader. | `test_hub::test_events_come_in_the_order_they_were_published`, `test_an_event_from_another_thread_wakes_a_reader_that_is_waiting`, `test_events_published_by_many_threads_are_all_delivered_once`, `test_publishing_after_the_loop_is_gone_does_not_fail` |
| Songs are made one at a time in the order of the requests; two consumers that fetch the same song share the work, each seeing only its own `timestamp` and `meta`. | `test_service::test_songs_are_made_one_at_a_time_in_the_order_of_the_requests`, `test_two_consumers_that_fetch_the_same_song_share_the_work_and_see_only_their_own`, `test_a_fetch_that_joins_work_that_runs_starts_in_the_state_of_that_work` |
| Downloads survive a restart; one that was waiting or running is not repaired at the start and is started again by the next fetch. | `test_service::test_after_a_restart_an_unfinished_download_is_left_alone_until_the_next_fetch`, `test_finished_downloads_survive_a_restart` |
| A download is read, changed by a rule and written under one lock, by the worker and the endpoints alike; the files are looked at without it, and a fetch whose download changed meanwhile (another fetch, a cancel, the song made, the track deleted) applies the rule to the download as it is then: at most three rounds, one answer, one event. | `test_service::test_every_read_and_write_of_a_download_happens_under_the_one_lock`, `test_fetches_cancels_and_the_worker_in_threads_leave_every_download_consistent`, `test_service_races::test_the_slow_lookups_of_a_fetch_are_made_without_the_lock`, `test_service_races::test_a_fetch_and_cancel_that_come_between_the_lookup_and_the_rule_are_overtaken`, `test_service_races::test_a_fetch_whose_download_changes_at_every_lookup_ends_in_one_answer_and_event` |
| The log of the server tells the story of each song it makes and nothing else: the start with the expected time (at the first stage), each stage as a step named by what it does, as the console of a batch prints it (`WORK` and `step_line` in `core.report`; a stage that makes nothing in this run, `idle_stages`, gets no line), a line for how far the song is every 30 seconds while a stage works (`PROGRESS_EVERY`; not for a stage that reports it is through), and the end as made, failed with the reason, or stopped (`core.provider.song_log`). A request that needs no stage (the track is already there), a search and a status stream log nothing. | `test_song_log` and `test_report::test_the_line_of_a_stage_says_what_it_does_and_how_it_ended` (the lines), `test_service::test_every_stage_has_its_words_for_the_log`, `test_a_song_that_is_made_is_logged_with_its_start_its_stages_and_its_end`, `test_the_step_that_makes_cd_g_is_logged_when_cd_g_is_made`, `test_a_song_that_fails_or_is_stopped_is_logged_with_its_end`, `test_a_stage_that_takes_long_logs_how_far_the_song_is_every_thirty_seconds`, `test_a_song_whose_stages_are_quick_logs_no_progress_line`, `test_a_song_that_is_asked_for_again_after_a_stop_logs_the_stages_it_skips` |
| The worker survives what goes wrong with one song: an index that cannot be read, a result that cannot be recorded for one consumer, progress that cannot be recorded for one consumer. | `test_service_races::test_an_index_that_cannot_be_read_fails_the_song_and_the_worker_goes_on`, `test_service_races::test_a_result_that_cannot_be_recorded_for_one_consumer_still_reaches_the_others`, `test_service_races::test_progress_that_cannot_be_recorded_does_not_fail_the_song`, `test_service_races::test_progress_that_cannot_be_recorded_for_one_consumer_still_reaches_the_others`, `test_a_result_that_cannot_be_recorded_is_logged_and_the_worker_goes_on` |
| Progress and waiting-time events are thinned (`thin`): at most one a second for a download; the event that was held back is sent once its second is over. | `test_service::test_progress_rises_with_an_expected_time_that_falls_and_is_sent_at_most_once_a_second`, `test_a_progress_event_that_is_held_back_is_sent_when_its_second_is_over`, `test_a_timer_that_fires_after_the_song_ended_sends_nothing`, `test_one_timer_holds_the_latest_state_however_many_events_are_held_back`, `test_downloads::test_the_held_back_event_passes_thinning_once_its_time_has_come` |
| The `eta` of an event is the estimate of the moment it is sent, from the line and the learnt speeds of this machine; none for a download whose work a restart lost. | `test_service::test_the_snapshot_carries_the_estimate_of_the_moment_and_none_for_work_a_restart_lost`, `test_service_races::test_the_expected_time_comes_from_the_learnt_speeds_of_this_machine`, `tests/fast/cli/test_serve_command.py::test_the_server_estimates_with_the_learnt_speeds_of_make`, `test_facts::test_a_request_of_the_running_song_takes_its_progress_and_time_left`, `test_a_waiting_request_takes_the_time_until_it_is_done`, `test_the_expected_time_of_a_waiting_song_includes_the_songs_before_it`, `test_service_races::test_a_request_that_waits_while_its_song_is_stopped_keeps_the_expected_time_of_the_song`, `test_downloads::test_an_event_carries_the_estimate_of_the_moment_not_the_stored_one` |
| The start refuses a missing or forbidden hand-over folder. | `tests/fast/stages/test_serve.py::test_a_start_needs_a_handover_folder_and_the_one_the_rules_allow`, `test_a_link_into_the_music_folder_is_forbidden_like_the_folder`, `tests/fast/cli/test_serve_command.py::test_a_start_without_a_handover_folder_is_refused_before_the_server_runs`, `tests/slow/test_serve_real.py::test_a_start_without_a_handover_folder_is_refused` |
| The shutdown (Ctrl-C, `SIGTERM`) ends the streams, asks the running song to stop after its stage and returns within a bounded time. | `test_service::test_a_shutdown_asks_the_running_song_to_stop_and_ends_the_streams`, `test_a_stop_wakes_a_worker_that_waits_for_a_request_and_cancels_the_timers`, `test_service_races::test_a_shutdown_that_comes_while_the_worker_takes_a_song_stops_that_song`, `test_service_races::test_no_timer_is_started_once_the_service_stops`, `test_runtime::test_a_song_that_does_not_stop_in_time_does_not_hold_up_the_end`, `test_the_application_stops_its_worker_and_its_streams_with_the_lifespan` |

### The committed schemas

The JSON schemas of the five wire models are `schemas/provider-<name>.v0.json`; the number is the
version of the API, not a `schema_version`. `make schemas` writes new ones and never changes a
committed one, and `test_wire::test_every_wire_model_has_a_committed_schema_that_matches` fails
when a model moved without the schema (and the pin file test when a committed schema changes).

`make schemas-provider` is the deliberate act for these five files only: it writes them again from
the models and sets their lines in `schemas/SHA256SUMS`, touching nothing else
(`test_export_schemas`). Use it for a correction of Vocatron's reading of API version 0, or for
a narrowing of what Vocatron sends within what the description allows (`duration` of a search
result is a whole number of seconds, where the description allows any number), and review the
diff of the schemas and of the pin file. The models of what Vocatron receives (`SearchRequest`,
`FetchRequest`) are never narrower than the description. A change of the description itself moves the
pin (ADR-0061) with a new ADR, not with this target alone. The schemas do not state the limits
in bytes, which JSON Schema cannot; the tests do.

A file holds the shape of its model only: `shape_text` leaves out every `description`, so editing
a docstring never touches a pinned file. A change of a shape while the API is at version 0 is a
change of that pin, and the pin belongs to the description fixed in
[ADR-0061](../adr/0061-the-provider-wire-contract.md).

### Running it for real

`tests/slow/test_serve_real.py` starts the real command on a free port, makes the requests over a
socket, and stops it with `SIGINT` and `SIGTERM` (exit code 0); a taken port ends it with 1.

### What a trial with Karaoke Eternal taught

The provider was tried from search to singing with a real Karaoke Eternal. The contract held; what
the trial changed was about how things look and what the log tells:

- **Lengths in whole seconds.** The party server prints the seconds of a length as they come, so
  a fraction showed as a long decimal. Lengths go out as whole seconds (`length_in_seconds`), and
  every length that is shown rounds the same way (`nearest_second`).
- **Copies of one song.** A result is shown by title, artist and length only, so copies with the
  same tags looked alike. One recording is shown once, versions get a marker
  (`core.provider.copies`), and 100 matches are read so the answer still has 50 results.
- **A deleted track.** A host may delete a track from the hand-over folder by hand. The snapshot
  of a stream leaves such a `complete` download out (`needs_its_track`); the party server then
  asks again, and the fetch makes the song again.
- **The log.** Whoever runs the party reads the console of the server: it names each step of a
  song in a few words, with a progress line every 30 seconds (`core.provider.song_log`, `WORK`
  and `step_line` in `core.report`).
- **Not ours to fix.** Two words of an online lyrics text can come joined, as the source has them;
  a lyrics file next to the song corrects it.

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

### Carrying out the rules

`vocatron.provider.service.Service` calls the rules of this section and carries out their
effects. The rule for each thing stays in `core`: `facts_of` (the facts of a fetch from the line),
`on_line` (whether the line moves a download's progress or its waiting time), `estimated` (the estimate of an event), `held_for` (when a held-back event may go), `thin`, and the
rules above. The service only keeps the line and the numbers of the running song, and does what
the effects say, in their order.

```mermaid
---
config:
  look: handDrawn
---
flowchart LR
    E[fetch, cancel] --> L{{one lock}}
    W[worker:<br/>progress, result] --> L
    L --> RU[rules<br/>core]
    RU --> ST[(downloads)]
    RU --> HUB[hub]
    HUB --> S[status streams]
```

- **One lock.** A fetch, a cancel, a progress report and a result each read the download, apply a
  rule, write it back and give the event to the hub while holding the one lock of the service. The
  snapshot of a stream is read and the stream subscribed under the same lock, so an event is
  either in the snapshot or live, never both and never neither. No file is looked at under it:
  the song is made outside it, and what a fetch needs from the files (the audio file as it is now,
  the handed-over track of a complete download, the plan and expected seconds of a song) is looked
  up without the lock, after which the rule is applied again to the download as it is then. The
  store is read and written in the thread that holds the lock; the event loop never takes it (the
  endpoints and the snapshot run in the thread pool). The snapshot reads the hand-over record of
  each complete download under the lock and looks for its track after (`track_there`, which
  `still_handed_over` uses too): a complete download whose track is gone from the hand-over
  folder is left out, since the consumer asks again for a song it misses. An event that comes
  between the two is on the feed already, so the consumer ends with the state of now.
- **Order of the effects.** `Enqueue` and `Withdraw` come before `Emit` in a step, and are carried
  out in that order. A `CheckTrack` is answered by looking at the handed-over file (the record of
  the song and the track in the hand-over folder, `still_handed_over`, the same check
  `make_requested` makes) and calling the rule again. The
  audio file itself is looked at before the rule (`refresh_track`), so a changed file is read
  again and a missing one is an unknown item.
- **Estimates.** Every event that is sent, the snapshot included, carries the estimate of that
  moment: `waits` of the line for a request that is in it (the running song's time left, plus the
  expected work of the songs before it and its own), `None` for an unfinished download without
  work behind it. The stored `eta` is not sent. The expected seconds of a song come from its plan
  and the learnt speeds of this machine, the file `make` learns into (`.cache/timings.json` in the
  clone, `ServerSetup.timings`), read again for each song; the server does not learn itself.
  The service keeps the expected seconds of exactly the songs in the line: a song that is stopped
  while a new request for it waits keeps them for that request.
- **Thinning.** Progress and waiting-time events pass `thin`. One that is held back is not
  written; one timer per download (`later`, injected) sends the latest state when `held_for`
  seconds are over, through the same rule, and does nothing when the state has not changed or the
  download has ended. Events of a fetch, a cancel and a result are never held.
- **The worker.** `work_next` takes the first waiting song, makes it with `make_requested`
  (the stop flag of the song is asked to stop when `line.cancel` says so, and at shutdown), and
  gives the result to the downloads of the song's requests; a song that raises, whose row left the
  index, or whose row cannot be read, ends them as `error`, and the worker goes on. A result that
  cannot be recorded for one download is logged and does not keep it from the others; progress
  that cannot be recorded for one download is logged and fails neither the song nor the progress
  of the others. The progress of the song updates the download of every request for it and the
  expected time of the ones waiting.
- **Shutdown.** `begin_shutdown` takes no lock: it sets the flag, asks the running song to stop
  and closes the hub (the streams end). The worker puts the stop flag of the next song in place
  before its last look at the flag, so a shutdown that comes just then either stops that song or
  keeps it from starting. Once the service stops, no progress event is sent and no timer started. A download that was running stays `downloading`, like
  after a crash: the next fetch makes the song again from its finished stages.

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
song endpoints of the server ([The downloads](#the-downloads)) build on them.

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
