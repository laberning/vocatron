---
id: ADR-0061
status: accepted
date: 2026-11-30
superseded_by: null
---

# ADR-0061: The provider wire contract is pinned, modelled and tested here

## Context and problem

The song provider API of Karaoke Eternal (ADR-0058) is described in prose with normative words,
in the README of its reference provider, and in the types of that project. There is no
machine-readable description, and the API is at version 0. Vocatron needs a contract it can test
against without a party server, and a rule for what happens when the API changes.

## Considered options

1. **Own models and own contract tests**, pinned to a named state of the description.
2. **Run the test suite of the reference provider** against Vocatron. It tests that project's
   application in its own process, not a server over HTTP.
3. **Test only against a running party server.** Slow, and it shows one consumer's reading.

## Decision

Option 1.

- **The pin.** Vocatron implements auth version 0 and `song` version 0 as described at commit
  `9ed0f9421bcf4ed5e2653665d24d7362274735b4` (2026-11-04) of
  <https://github.com/bhj/reference-provider-song>. `docs/dev/provider.md` restates the rules
  Vocatron relies on in its own words, each with the test that holds it.
- **The models.** Every message is a Pydantic model in `core/provider/` with the limits of the
  description (lengths in UTF-8 bytes, value ranges). Their JSON schemas are committed in
  `schemas/` and checked like those of the stage files (ADR-0006), so a change of a shape is a
  visible change. The normal `make schemas` never rewrites a committed file; the separate
  target `make schemas-provider` rewrites these five files from the models and sets their lines in
  `schemas/SHA256SUMS`, and nothing else. It is for a correction of Vocatron's reading of API
  version 0, or for a narrowing of what Vocatron sends within what the description allows (such
  as whole seconds where it allows any number), reviewed in the diff; what Vocatron receives is
  never narrower than the description. A change of the description itself moves the pin above
  and comes with a new ADR.
- **The rules** are pure functions in `core/provider/` with property tests: what a fetch and a
  cancel do to a download in each of its states, which downloads a status stream with `since`
  shows, how search results are cut into lines of at most 64 KiB, and that every accepted fetch
  or cancel yields at least one event.
- **Contract tests** run the HTTP application in the fast stage, with requests and expected
  responses written by hand from the description. No test code of the reference provider is
  copied.
- **Consumers.** Every key is one consumer; its identity is the SHA-256 of the key, the key
  itself is never stored. Keys come from `provider.keys` or the environment variable
  `VOCATRON_PROVIDER_KEYS`. A key holds printable ASCII characters only (0x21 to 0x7E); an empty
  key or one with any other character stops the start, with a message that names the rule and
  never shows the key. Without a key the server accepts every caller as one consumer, and
  only on a loopback address; on any other address it refuses to start without a key.
- **State.** The downloads of every consumer (item, status, progress, timestamp, meta, path,
  error) are stored in the library database (ADR-0059). After a restart a download that was
  waiting or running has no work behind it; the next fetch starts it again, as the description
  asks.
- **Search results** name one source, `Vocatron`, with the length of the song, at most 50 per
  search (counted after copies are merged and results over a field limit are left out; up to
  100 matches are read from the index for them), in one line unless the line limit splits it.
  The party server shows a result by title, artist and length only, so copies of a song with
  the same artist and title are shown once when their lengths lie within 2 seconds (one
  recording), and otherwise each with the name of its folder (else of its file, else its path)
  after the title.
- **The icon** is the Vocatron mark, served without a key outside `/api`; its address is built
  from `provider.public_url`, else from the address the server listens on.
- **Streams.** A status stream sends its headers at once and a comment line every 15 seconds
  while nothing else is sent. Its snapshot leaves out a complete download whose track is no
  longer in the hand-over folder (deleted by hand): the consumer asks again for a song it
  misses, and the fetch makes it again.
- **A change of the API.** A new version is implemented next to version 0 and offered in the
  discovery; version 0 goes when the party server no longer speaks it. A change of the
  description of version 0 moves the pin with a new ADR.

## Consequences

- The contract is checked in every run of the fast stage, without a network and without a party
  server.
- The models and tests are Vocatron's reading of a prose description; a trial with a real party
  server stays necessary, outside the repository.
- The committed schemas can be offered to the maintainer of the API as a machine-readable
  description.
