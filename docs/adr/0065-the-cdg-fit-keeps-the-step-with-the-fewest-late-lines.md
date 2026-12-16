---
id: ADR-0065
status: accepted
date: 2026-12-16
superseded_by: null
---

# ADR-0065: The CD+G fit keeps the step with the fewest late lines

Supersedes ADR-0029 in part: the step that is written when no fallback step is in time. The steps
themselves, their order and the warning in the song log stay as ADR-0029 decided.

## Context and problem

When a song misses the CD+G timing, the `cdg` stage tries its fallback steps one after another
and keeps the first that is in time. When none is in time, ADR-0029 writes the last step. A later
step is not always better: on a duet of the local corpus the last step leaves four lines late,
while the step the look declares leaves two. The track is then worse than it needs to be, and
coarser than the look asks for.

## Considered options

1. Keep the step with the fewest late lines; among those, one whose wipe keeps up; among those,
   the earliest step.
2. Keep the step with the fewest late lines; among those, the earliest step.
3. Keep the last step (as before).

## Decision

Option 1.

- The first step that is in time is still written, and no later step is tried after it.
- When no step is in time, every step is tried, and the one written is the one with the fewest
  late lines. Between steps with as many late lines, a step whose wipe is at most 50 ms behind
  wins over one whose wipe is further behind. Between steps that are still equal, the earliest
  step wins, because it is the closest to the look.
- `cdg.json` records the step written, as before. The song log warns as before.
- The `cdg` stage and the CD+G check of `vocatron profiles check` both use this rule, as they use
  the one fit.

## Consequences

- A song that misses the timing gets a CD+G file with no more late lines than the best step gives.
- The `cdg` stage raises its version, so CD+G files made before are made again.
- When no step is in time, every step is written once to compare them, which takes longer than
  stopping early; songs that are in time are not affected.
