---
id: ADR-0067
status: accepted
date: 2026-12-16
superseded_by: "ADR-0068 (in part: scroll mode shows lines sung at once in one entry)"
---

# ADR-0067: Page and one-slot looks show two lines sung at once

Supersedes ADR-0054 in part: the sentence "Page mode, a one-slot look and scroll mode keep
showing such lines one after the other, and the layout notes it." now holds for scroll mode only.
Everything else in ADR-0054, and ADR-0066, stays.

## Context and problem

ADR-0054 shows a second-voice line in the slot below the first-voice line it overlaps, but only in
line mode and blocks. Page looks and the one-slot look with a preview squeeze such lines one after
the other for the whole song, so the first line is cut short and the second starts late on screen.

## Considered options

1. Page: both lines on one page in neighbouring slots. One slot: the two lines share the slot's two
   rows. A stretch that does not fit falls back on its own.
2. One slot: the second voice in the preview row.
3. Keep the fallback for the whole song (as before).

## Decision

Option 1.

- In page mode, a second-voice line that overlaps a first-voice line stands on the same page, in
  the slot below it, also when the second voice starts first; both are on the page before either
  starts and both wipe at the same time. A pair is due at the earlier start of its two lines,
  which matters when the page turns line by line (ADR-0041).
- In a look with one slot of two rows, two such lines share the slot, the first voice in the top
  row and the second voice in the bottom row, each on one row at a common size not below the
  look's minimum size. The preview shows the line after the pair. The preview row is not used
  for the second voice, because a preview has no wipe.
- Where two lines sung at once cannot be shown together (a stretch with more rows than a page; in
  the one-slot look, a line that needs two rows at the minimum size, or a second-voice line over
  two first-voice lines), only those lines are shown one after the other, and the layout note
  names only them. The rest of the song keeps its pairs.
- Scroll mode keeps showing such lines one after the other for now; how it shows them is decided
  separately.
- Nothing grows: the slots, the pages and the CD+G safe area stay as the looks declare them.
  Songs with one voice do not change.

## Consequences

- Duets in the page and one-slot looks, on MP4 and CD+G, show both voices at once.
- The scene rules count a block's start as the start of its earliest row, as rows of two voices can
  be sung at once.
- The layout stage raises its version, and the CD+G files follow it.
