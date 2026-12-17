---
id: ADR-0068
status: accepted
date: 2026-12-17
superseded_by: null
---

# ADR-0068: The scrolling look shows two lines sung at once in one entry

Supersedes ADR-0067 and ADR-0054 in part: the sentences that let scroll mode show lines sung at
once one after the other. Refines ADR-0033 as amended by ADR-0036: a column entry is a line, or a
stretch of lines sung at once.

## Context and problem

Every look but the scrolling one shows two lines sung at once by two voices together. In scroll
mode such lines are still squeezed one after the other for the whole song, so the first line is
cut short and the second appears late. A line that is being sung must stand still (ADR-0033), so
two overlapping lines cannot be two entries that glide one after the other.

## Considered options

1. One column entry holds every line of a stretch sung at once; it stands still from the earliest
   start to the latest end and then glides on as a whole.
2. Let an entry glide while a line in it is still sung, so a long stretch splits into smaller
   entries.
3. Keep the fallback for the whole song (as before).

## Decision

Option 1.

- A stretch of overlapping lines with both voices is one column entry: the rows of the first
  voice's lines on top, in sung order, then the rows of the second voice, also when the second
  voice starts first. A second-voice line over two first-voice lines makes one entry of all three.
- All rows of the entry share one size; each line may wrap as in the look. The entry stands still
  at the current-line position from the earliest start of its rows to the latest end, and glides
  on as a whole. Each row wipes at its own times.
- An entry holds at most four rows, and only if it fits on screen around the current-line
  position with its countdown. A stretch that does not, or that has one voice only, is shown one
  after the other, and the layout note names only its lines.
- Songs with one voice do not change.

## Consequences

- Duets in the scrolling look show both voices at once, as in the other looks.
- The scene rules for scroll count an entry's start as its earliest row and allow up to four rows
  in an entry of two voices; lines sung at once must be in the same entry.
- The layout stage raises its version.
