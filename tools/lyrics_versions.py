"""Count how often the lyrics version chosen by the recording's length differs (numbers only).

    uv run --no-sync python tools/lyrics_versions.py MUSIC_FOLDER

For every audio file directly in ``MUSIC_FOLDER`` the tool reads tags and length as the probe stage
does, asks LRCLIB as the lyrics stage does (**network**), and chooses a version with the earlier
rule (the largest group of similar texts) and with the current one (a group with a synced record
that fits the length wins first; ADR-0008). It prints the number of songs checked, the songs the
lookup could not answer, the songs without a length, the songs whose choice changes, and for the
old and the new choice how many lie within 2 s of the recording and how far they are on median and
at most. It prints no lyric text and no title. Lars runs it; agents never do.
"""

import statistics
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from vocatron.core.lyrics.versions import LENGTH_TOLERANCE, choose, fits_length
from vocatron.core.song import SongInfo
from vocatron.core.stage_file import Fingerprint
from vocatron.engines.files import LocalFileStore
from vocatron.engines.lrclib import LrclibSource
from vocatron.engines.protocols import LyricsLookupError, LyricsSource, TagReader
from vocatron.engines.tags import TinyTagReader
from vocatron.stages.lyrics import matching_records
from vocatron.stages.songs import read_file

_FINGERPRINT = Fingerprint(inputs={}, settings="", stage_version=0)


class Counts(NamedTuple):
    """What the tool counts.

    Attributes:
        checked: Songs with a length and at least one record with lyrics.
        no_length: Songs whose length is unknown.
        failed: Songs the lookup could not answer.
        no_lyrics: Songs for which no record with lyrics matched.
        changed: Songs whose choice differs between the earlier and the current rule.
        old_gaps: Distance of the earlier choice from the recording, in seconds (``None`` for an
            unknown length of the record), for the checked songs.
        new_gaps: The same for the current choice.
    """

    checked: int
    no_length: int
    failed: int
    no_lyrics: int
    changed: int
    old_gaps: list[float | None]
    new_gaps: list[float | None]


def count(folder: Path, reader: TagReader, source: LyricsSource) -> Counts:
    """Look every audio file of ``folder`` up and count what the two rules choose."""
    checked = no_length = failed = no_lyrics = changed = 0
    old_gaps: list[float | None] = []
    new_gaps: list[float | None] = []
    for path in LocalFileStore().list_audio(folder):
        read = read_file(reader, path)
        duration = read.tags.duration if read.tags is not None else None
        if duration is None:
            no_length += 1
            continue
        info = SongInfo(
            fingerprint=_FINGERPRINT,
            artist=read.identity.artist,
            title=read.identity.title,
            name=path.stem,
            source_file=path.name,
            duration=duration,
        )
        try:
            records = source.find(info.artist, info.title, duration)
        except LyricsLookupError:
            failed += 1
            continue
        matching = matching_records(info, records)
        new, old = choose(matching, duration), choose(matching, duration, length_first=False)
        if new is None or old is None:
            no_lyrics += 1
            continue
        checked += 1
        changed += new.chosen != old.chosen
        old_gaps.append(_gap(old.chosen.duration, duration))
        new_gaps.append(_gap(new.chosen.duration, duration))
    return Counts(checked, no_length, failed, no_lyrics, changed, old_gaps, new_gaps)


def _gap(record_length: float | None, duration: float) -> float | None:
    """Return how far a record's length is from the recording's, or ``None`` if it has none."""
    return None if record_length is None else abs(record_length - duration)


def describe(gaps: list[float | None]) -> str:
    """Return how many choices fit the recording's length and how far the others are."""
    known = [gap for gap in gaps if gap is not None]
    fitting = sum(fits_length(gap, 0.0) for gap in known)
    if not known:
        return f"within {LENGTH_TOLERANCE:g} s: 0 of {len(gaps)}, no length known"
    return (
        f"within {LENGTH_TOLERANCE:g} s: {fitting} of {len(gaps)}, "
        f"median {statistics.median(known):.1f} s, largest {max(known):.1f} s"
    )


def report(counts: Counts) -> list[str]:
    """Return the lines to print: counts and distances only."""
    return [
        f"songs checked: {counts.checked}",
        f"without a length: {counts.no_length}, lookup failed: {counts.failed}, "
        f"no lyrics found: {counts.no_lyrics}",
        f"choice changes under the current rule: {counts.changed}",
        f"earlier choice, {describe(counts.old_gaps)}",
        f"current choice, {describe(counts.new_gaps)}",
    ]


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool; returns the exit code."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1 or not Path(args[0]).is_dir():
        print("usage: lyrics_versions.py MUSIC_FOLDER", file=sys.stderr)
        return 2
    print("\n".join(report(count(Path(args[0]), TinyTagReader(), LrclibSource()))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
