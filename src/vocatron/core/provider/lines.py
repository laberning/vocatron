"""The lines of a search answer: results cut into NDJSON lines within the limit (ADR-0061).

A search answer is a stream of lines, each a JSON array of results, none longer than
``MAX_LINE`` bytes (the newline included). Every result is encoded once; a batch is split where
the next result would pass the limit, and a result that is too large alone is left out, as is
a song whose tags break a field limit of the wire (the consumer may drop those anyway).
"""

import math
from collections.abc import Iterable, Iterator

from pydantic import ValidationError

from vocatron.core.library.track import Track
from vocatron.core.provider.serving import PROVIDER_NAME
from vocatron.core.provider.wire import MAX_LINE, SearchResult

MAX_RESULTS = 50
"""Most results of one search: the consumer reads no more than this many of a provider."""

MATCHES_READ = 2 * MAX_RESULTS
"""Matches read from the index for one search, so that ``MAX_RESULTS`` are left after copies
of one recording are merged and songs that break a field limit are left out."""

_OPEN, _CLOSE, _SEPARATOR, _NEWLINE = b"[", b"]", b",", b"\n"
_FRAME = len(_OPEN) + len(_CLOSE) + len(_NEWLINE)
_HALF = 0.5  # seconds; a fraction of a length from here up rounds to the next second


def length_in_seconds(duration: float) -> int:
    """Return a positive, finite length in whole seconds, as the consumer shows it.

    The consumer prints the seconds of a length as they come, so a fraction would show as a
    long decimal. Halves round up, and a length under half a second stays one second: zero
    would not be a length to the consumer. Exact for every float: the fraction is taken apart
    from the whole seconds, never added to them.

    Args:
        duration: A length in seconds, finite and above zero.

    Returns:
        The nearest whole number of seconds, at least 1.
    """
    whole = math.floor(duration)
    nearest = whole + 1 if duration - whole >= _HALF else whole
    return max(1, nearest)


def to_result(track: Track, icon_url: str, title: str | None = None) -> SearchResult | None:
    """Return the search result of ``track``, or ``None`` when a field would break its limit.

    Args:
        track: A song of the index.
        icon_url: The address of the icon of the source.
        title: The title to show, when it is not the track's own (``core.provider.copies``).

    Returns:
        The result with the source ``Vocatron``; no artist is an empty one, and the length is
        left out unless it is known, finite and positive, else given in whole seconds
        (``length_in_seconds``). ``None`` when the id, title, artist or icon address is over its
        limit (the wire model decides).
    """
    duration = track.duration
    known = duration is not None and math.isfinite(duration) and duration > 0
    seconds = length_in_seconds(duration) if known else None
    try:
        return SearchResult(
            id=track.id,
            title=track.title if title is None else title,
            artist=track.artist or "",
            source=PROVIDER_NAME,
            iconUrl=icon_url,
            duration=seconds,
        )
    except ValidationError:
        return None


def result_lines(results: Iterable[SearchResult], limit: int = MAX_LINE) -> Iterator[bytes]:
    """Yield the lines of an answer: JSON arrays of ``results`` in order, each within ``limit``.

    All results go in one line unless it would pass ``limit``; then the line ends before the
    result that does not fit and the next line begins with it. A result that does not fit a line
    alone is dropped. No results give no line.

    Args:
        results: The results, best first.
        limit: The most bytes of a line, the closing newline included.

    Yields:
        One encoded line per batch, ending in a newline.
    """
    batch: list[bytes] = []
    size = _FRAME
    for result in results:
        encoded = result.model_dump_json(exclude_none=True).encode("utf-8")
        if _FRAME + len(encoded) > limit:
            continue
        added = len(encoded) + (len(_SEPARATOR) if batch else 0)
        if batch and size + added > limit:
            yield _line(batch)
            batch.clear()  # the line is built, so the list can be reused
            size = _FRAME
            added = len(encoded)
        batch.append(encoded)
        size += added
    if batch:
        yield _line(batch)


def _line(batch: list[bytes]) -> bytes:
    """Join the encoded results of one batch into a line."""
    return _OPEN + _SEPARATOR.join(batch) + _CLOSE + _NEWLINE
