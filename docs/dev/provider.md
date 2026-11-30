# Songs on request

A server asks Vocatron for single songs at any time. Each is made with the stages, engines and
settings of `vocatron make`, handed over as one file, and cleaned up
([ADR-0060](../adr/0060-songs-are-made-on-request-one-at-a-time.md)). This page covers the rules
of the line and the function that makes one song; the thread that works through the line and the
HTTP side build on them.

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
