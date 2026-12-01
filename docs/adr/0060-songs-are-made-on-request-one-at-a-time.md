---
id: ADR-0060
status: accepted
date: 2026-11-30
superseded_by: null
---

# ADR-0060: Songs are made on request, one at a time, and handed over as a file

## Context and problem

A provider (ADR-0058) gets requests for single songs at any time, from singers who wait. The
party server does not receive the track over the network: the provider API hands over a **path**.
The provider writes the finished file into a media folder of the party server and reports where
it is, as the party server sees it. What is made when, what a waiting singer is told, what is
handed over, what stays on disk, and what happens to a song that is not good.

A run of `vocatron make` keeps everything: the track in the output folder and the work folder
with the stems and stage files, so a later run can skip what is current. A provider serves a
whole collection; kept like that, every sung song would leave several times its size behind, and
a second copy of a track nobody looks at.

## Considered options

1. **One waiting line, one song at a time; the track is moved to a hand-over folder of its own,
   and the work of the song is deleted.**
2. **Keep the output and work folders as `make` does**, and put a hard link or a copy into the
   hand-over folder. Hard links do not work across drives, on some network and container
   mounts, or on every file system; a copy doubles the space.
3. **The output folder as the media folder of the party server.** It also holds the work folders
   with stems and audio files, which a media scanner must not see.
4. **Several songs at once.** The GPU stages need most of the memory of one card each.

## Decision

Option 1.

- **The line.** Requests are served in the order they came. One song is made at a time, with the
  stages, engines and settings of `vocatron make`. A second request for a song that is waiting or
  being made joins that work.
- **The hand-over folder** (`provider.handover`) is a folder of its own, a media folder of the
  party server, and holds nothing but finished tracks. `vocatron serve` refuses to start without
  the setting, or when the folder lies inside the music folder or the output folder, or contains
  one of them; the folders are compared as they really are, with symbolic links followed.
- **The hand-over.** When a song is made, its MP4 is moved there as `Artist - Title.mp4` (the
  name of the song, ADR-0059): renamed where the two folders are on one file system, else copied
  under a temporary name without a media suffix, renamed, and the original deleted. No
  half-written file is ever seen in the hand-over folder, on any operating system.
- **What is deleted.** After the hand-over the work folder of the song and its other outputs in
  the output folder are deleted. The handed-over track is the only copy. The lyrics file that a
  lookup found stays, so lyrics are looked up once. For a requested song it is kept in the
  folder `lyrics` of the output folder, which lies outside the music folder (ADR-0059): this is
  the named exception to ADR-0008, which stays as it is for `vocatron make`, because the
  provider writes nothing into the music collection. A lyrics file next to the song still wins.
- **Made before.** The library database (ADR-0059) records for each handed-over song its file
  name, the size and modification time its audio file had, and its status with the reasons. A
  request for a song with such a record, an unchanged audio file and its track still in the
  hand-over folder does no work. A changed audio file, or a track that is gone, makes the song
  again from the start.
- **What is handed over.** A song with the status `ok` or `review` is handed over: a `review`
  track can be sung, and the provider API has no field for a warning. A song with the status
  `failed` (no lyrics found, for example) ends as an error with the message of its status; its
  work folder stays, with the log that says why.
- **Progress and expected time** are those of the console: the plan of the song, the learnt
  speeds of this machine and the progress of the running stage. The expected time of a waiting
  request includes the songs before it.
- **Cancel.** A waiting request leaves the line. A running song stops after the stage that is
  running, as the first Ctrl-C does. Its work folder stays, and the next request for the song
  goes on from it by the skip rule of the batch (ADR-0006). A song stops only when no request
  for it is left.
- **The path that is reported** is the file in the hand-over folder, or, with
  `provider.consumer_path` set, the same file below that folder (the party server sees the folder
  elsewhere, for example in a container). It must be an absolute path as the wire model accepts
  one for `path` (one rule, `is_absolute_path`: from `/`, a drive letter with `\` or `/`, or a
  UNC share such as `\\server\share`); a value that is not stops the start. The file name is
  joined in the style of that path: with `\` for a drive or a share, else with `/`.
- **Layers.** The order of the line, the expected times, the hand-over name and the decision
  whether a song was made before are pure functions in `core/provider/`. Making one requested
  song, handing it over and cleaning up is one function in `stages`; the file store gets one
  operation that moves a file into place atomically. The thread that works through the line is
  in `provider`.

## Consequences

- The wait for a song is the time of the songs before it plus its own; the singer sees it.
- A collection served this way costs the space of its tracks and nothing more. The output folder
  (outside the music folder, ADR-0059) holds the library database, the lyrics found online and
  the work of songs that failed or were cancelled.
- A handed-over track is not made again when Vocatron, a model or the look changes: its stems
  are gone, so a new version means deleting the track and requesting the song again, at the full
  time. `vocatron make` on the same folder still keeps everything.
- Nobody hears a track before it is sung. Whether the provider API can carry a quality note is a
  question to its maintainer; until then the status in the library database is the only place
  that says a song needs review.
- Only the MP4 is handed over; a CD+G output is made and deleted, so `outputs` should stay at
  the video for a provider.
