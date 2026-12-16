---
id: ADR-0063
status: accepted
date: 2026-12-15
superseded_by: null
---

# ADR-0063: Text is laid out with HarfBuzz on every system

Adds to ADR-0009 (the layout measures text the way libass sizes it) and ADR-0023 (CD+G output).

## Context and problem

The layout measures every line in the bundled font, and the CD+G rasteriser draws it. Both use
Pillow. Pillow places letters with full text layout (raqm, with HarfBuzz inside) only when it finds
the FriBiDi library on the system. Many Linux systems have it, Windows does not, and a bare Linux
may not. Without it, Pillow falls back to a basic engine that ignores the kerning of the font
(its `GPOS` table) and does not place combining marks. The same song is then laid out differently
depending on what happens to be installed, and on Windows the CD+G letters lose their kerning.
libass, which draws the MP4 text, has the same gap: through ffmpeg's `subtitles` filter it draws
without kerning on Ubuntu's ffmpeg 8 (libass 0.17.4) and with kerning on a Windows build, so the
layout, which measured with kerning where raqm was found, predicted lines up to about 6 % narrower
than libass drew them.

## Considered options

1. **HarfBuzz through `uharfbuzz` on every system:** Vocatron shapes the text itself and Pillow
   only draws the letters at the given positions.
2. **Supply FriBiDi on Windows**, so that Pillow turns raqm on: there is no official ready-made
   DLL, users would have to fetch one, and every system would still depend on what it finds.
3. **Keep Pillow's choice** and document that Windows lays text out without kerning.

## Decision

Option 1.

- Widths and the position of each letter come from HarfBuzz (`uharfbuzz`, Apache-2.0; HarfBuzz
  itself is MIT), shaping left to right with the font's kerning, on every system. Pillow's own
  layout is no longer used, and nothing asks whether raqm is installed.
- The CD+G rasteriser draws each letter with Pillow's FreeType at the position HarfBuzz gives it.
- The scale between the ASS `Fontsize` and the em of the font stays one rule, shared by measuring,
  shaping and drawing.
- The MP4 is drawn with kerning too: the video uses ffmpeg's `ass` filter with
  `shaping=complex`, and the subtitles carry `Kerning: yes`. libass then shapes with HarfBuzz and
  the font's kerning on every system.
- libass starts a new run at every karaoke tag with a duration and at every change of colour,
  size or font, and kerning never crosses a run. The width of a sung line is therefore the sum of
  its syllables' widths; text without such tags (cards, screens, the lead-in preview) is shaped
  whole. A syllable of no duration, the syllables already sung when an event starts inside a line
  (a glide of a scroll look) and a line shown plain after it was sung join the run before them:
  they are drawn a little narrower (up to about 3 px at 1080p in a line of capitals, nothing on
  ordinary lowercase text) and their letters move by as much when the event changes. The box of a
  line uses the syllable sum, the wider width, so the text stays inside it. Forcing a run there
  would need extra tags in the subtitles and is not done, nor is kerning across syllables, which
  would need another kind of highlight.
- Right-to-left scripts are not shaped; Vocatron supports none yet.

## Consequences

- The same text gives the same layout on Windows, Linux and macOS, and the widths the layout
  predicts are the widths libass draws, within the soft edge of the letters (a slow test checks
  it with kerned pairs, with and without syllables).
- The CD+G draws a line in one piece, kerned across syllables, while its wipe follows the
  syllable widths; the two differ only where a kerned pair falls on a syllable boundary, by a few
  pixels at most.
- Output on Linux changes: kerned MP4 text moves letters by a pixel or two, and the CD+G title by
  one. The layout, CD+G and render stages raise their versions, so stored songs are laid out and
  rendered again (separation and alignment are kept).
- One more dependency with native code; it is pinned in `uv.lock` and listed in `THIRD_PARTY.md`.
