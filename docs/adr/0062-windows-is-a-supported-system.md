---
id: ADR-0062
status: accepted
date: 2026-12-14
superseded_by: null
---

# ADR-0062: Windows is a supported system

Adds to ADR-0002 (platform) and ADR-0004 (where the tests run).

## Context and problem

Vocatron was developed for Linux, WSL2 included. Every Python dependency and both builds of PyTorch
exist for Windows, but parts of the code cannot work there: child processes are stopped with a
POSIX signal to their process group, they are kept away from Ctrl-C by a POSIX session, a file is
synced through a read-only handle, and some text is read in the encoding of the system. Nothing
tests Windows, so more could break unnoticed.

## Considered options

1. **Support Windows natively**, with the differences in one place and the fast tests on Windows
   in CI.
2. **WSL2 only**, with better instructions for it.

## Decision

Option 1, for Windows 11 on x86-64.

- The child processes that Vocatron watches and may have to stop (workers, renders, encoders)
  are started and stopped in one module of `engines`. On Linux such a child keeps a session of
  its own and its whole group is killed. On Windows it gets a process group of its own, so that
  Ctrl-C reaches Vocatron only, and stopping it ends the whole process tree. Short calls with
  their own timeout (the machine checks) and programs a worker starts inside its own group (the
  decoder of the audio) stay plain `subprocess` calls: they end with their caller.
- No other module asks which system it runs on where the child module or a portable call can
  serve.
- Text of files and programs is read as UTF-8 explicitly, never in the encoding of the system.
- The CD+G rasteriser draws text where the layout measured it. How text is laid out is decided in
  ADR-0063: HarfBuzz on every system, so Windows needs no special path.
- Lyrics are composed to NFC where they are read, the file next to the song and a lookup record
  (`parse_numbered`); the user's file is not rewritten. The same text then gives the same result
  whichever form a tool wrote it in (ADR-0063 places combining marks with HarfBuzz as well).
- The defaults do not depend on the system. `fdkaac` stays the default audio encoder; the Windows
  instructions set `audio.encoder: ffmpeg-aac`, as there is no automatic fallback.
- CI runs the fast tests on Windows with the CPU build of PyTorch. The other checks do not depend
  on the system and run on Linux only. A test that cannot run on Windows is skipped there with
  its reason next to it.
- Development stays on Linux: `make` and its targets are not ported. Setup on Windows uses `uv`
  directly.

## Consequences

- Stages 2 and 3 are not automated on Windows; a real song on the CPU and on an NVIDIA GPU is
  tried by hand when child processes, paths or rendering change.
- New code that starts a program it may have to stop goes through the child module.
- Text layout is the same on Windows and Linux (ADR-0063). Timing is the same as on Linux, and
  the pixel-exact goldens run on both.
- macOS stays untested.
