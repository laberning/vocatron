---
id: ADR-0066
status: accepted
date: 2026-12-16
superseded_by: null
---

# ADR-0066: A wide pair turns by rows

Supersedes ADR-0054 in part: the sentence "In blocks, a pair that does not fit one block takes the
rows of both blocks while it is sung." Every other part of ADR-0054 stays. ADR-0038 is unchanged.

## Context and problem

In the four-line stack, two lines sung at once by two voices form a pair. When the pair has more
rows than a block (a line split over two rows next to another line), it takes both blocks, so it
can appear only once the whole stack is free: that is when the group before it has been sung,
which is often the moment the pair starts. On the duets of the local corpus such pairs appear
between 0.3 s and 0.9 s before they are sung, below the lead-in a single line gets.

## Considered options

1. Show the rows of a wide pair block by block, each as soon as its block frees.
2. Steer the group before a wide pair into the lower block, so the upper block frees in time.
3. Turn a wide pair by rows: row k of the first voice above row k of the second voice form one
   group of at most a block; a row without a partner forms a group of its own.

## Decision

Option 3.

- In blocks, a pair with more rows than a block is placed as row groups: the first group holds the
  first row of each line, the next group the second rows, and so on; a row without a partner is
  a group of its own. Each row group takes a block like any other group (ADR-0038), so it gets the
  lead-in of a group of one voice.
- No group takes more than one block.
- In each row group the first voice stands above the second voice, as ADR-0054 decides for pairs.
  A row group may wrap into the upper block, as the parts of a split line already may.
- A pair that fits one block, line mode with one row per slot, and songs with one voice do not
  change.

## Consequences

- Wide pairs in the four-line stack appear as early as a group of one voice; the special case
  for groups over both blocks goes away in placement and in the scene rules.
- The second row of a voice may stand in the upper block above the first row of the other voice
  that follows it; the colours and the wipe still tell the voices apart.
- A row group may hold a line sung after a line of the next group (the first voice's second row
  is sung before the second voice's first row, which stands in the first group). The scene keeps
  its lines in sung order, and the rules on the order of appearance take the lines group by
  group, in a group in sung order.
- The layout stage raises its version, and the CD+G files follow it.
