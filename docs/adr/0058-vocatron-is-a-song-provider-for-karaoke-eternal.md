---
id: ADR-0058
status: accepted
date: 2026-11-30
superseded_by: null
---

# ADR-0058: Vocatron is a song provider for Karaoke Eternal

Supersedes ADR-0007 in part (the list of layers) and adds to ADR-0002 (two libraries).

## Context and problem

Vocatron makes karaoke tracks from a folder of songs in a run that someone starts. A party needs
the other direction: a singer picks a song, and the track is made then. Karaoke Eternal, an open
karaoke party server, defines a **song provider API** for exactly this: a provider is a small HTTP
server that the party server asks to search a catalogue and to fetch a song, and that reports the
progress until the finished file lies in a media folder of the party server. With it a music
collection becomes a karaoke library: every song in it can be picked, and is made on request.

The questions: does this part belong to Vocatron, how is it kept apart from the command-line tool,
and with which HTTP library is it built.

## Considered options

1. **An optional part of Vocatron**: a command `vocatron serve`, a layer of its own, the HTTP
   libraries in an extra.
2. **A project of its own** that uses Vocatron as a library or calls its commands.
3. **No provider**; users make their songs in advance.

For the HTTP library: **Starlette with uvicorn**, FastAPI with uvicorn, or the standard library
alone.

## Decision

Option 1, with Starlette and uvicorn.

- **Why not a project of its own.** The provider needs what only the inside of Vocatron knows: the
  plan of a song, its progress and expected time, its status, and whether a stored result is
  current. A separate project would freeze these as a public interface, or parse the output of
  commands.
- **Why Starlette.** The API has two streaming endpoints (lines of JSON, server-sent events) with
  keepalive and clean disconnects, which Starlette and uvicorn handle and the standard library
  leaves to own code. FastAPI adds a generated description of the API that cannot describe the
  streams or the behaviour, which are the hard part; the contract is ADR-0061.
- **Scope.** Vocatron provides the type `song`, version 0, with auth version 0, as a provider for
  one music folder. It implements the API from its public description; no code of Karaoke Eternal
  or of its reference provider is copied.
- **Naming.** The repository names Karaoke Eternal and its provider API where this part is
  decided, documented and tested. It is the one karaoke program the repository names.
- **Command.** `vocatron serve <music folder>` starts the provider. The libraries of the server
  are the extra `provider` (`starlette`, `uvicorn`); a clone always has them (the development
  group includes the extra, so `make setup` and CI install them); the extra is what an install of
  the package alone would add. Without them the command says so and ends with the usage exit
  code; every other command works without it.
- **Layers.** A layer `provider` sits between `cli` and `stages`:

  ```mermaid
  ---
  config:
    look: handDrawn
  ---
  flowchart LR
      CLI[cli<br/>commands] --> PR[provider<br/>HTTP app, runtime]
      PR --> ST[stages<br/>orchestration]
      ST --> EN[engines<br/>adapters]
      EN --> CO[core<br/>rules, models]
      CLI --> ST
  ```

  | Where | What of the provider lives there |
  |---|---|
  | `core/provider/`, `core/library/` | Everything that decides: the wire models, the rules of a download, the filter of a status stream, the item id, the search expression, the line limits. Pure, as all of `core`. |
  | `engines` | The library database (ADR-0059) behind protocols, each with a fake. |
  | `stages` | Scanning a folder into the index, and making one requested song and handing it over (ADR-0060); engine protocols only. |
  | `provider` | The HTTP application, the worker that makes the requested songs, and the delivery of events to the open streams. It decides nothing that a test in `core` could decide. |
  | `cli` | The commands `serve` and `library`; imports `provider` only inside `serve`. |

- **Import contracts.** The layers contract becomes `cli` > `provider` > `stages` > `engines` >
  `lab` > `core`. Only `vocatron.provider` imports `starlette` and `uvicorn`. `provider` uses
  engine protocols only, as `stages` does. `provider` does not import `lab`.
- **Coverage.** `provider` has the threshold of `cli` (80 % on the fast stage): it is an edge, its
  rules are in `core`.

## Consequences

- A host points Vocatron at a music folder and adds it to Karaoke Eternal as a provider; singers
  find and pick the songs there.
- The command-line tool stays as it is, and installs no web server unless asked.
- Vocatron follows a foreign API in its version 0; ADR-0061 says how it is pinned and what a
  change of it means.
- Two more libraries enter `THIRD_PARTY.md` and the licence check.
