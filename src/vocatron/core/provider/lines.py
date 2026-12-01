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

_OPEN, _CLOSE, _SEPARATOR, _NEWLINE = b"[", b"]", b",", b"\n"
_FRAME = len(_OPEN) + len(_CLOSE) + len(_NEWLINE)


def to_result(track: Track, icon_url: str) -> SearchResult | None:
    """Return the search result of ``track``, or ``None`` when a field would break its limit.

    Args:
        track: A song of the index.
        icon_url: The address of the icon of the source.

    Returns:
        The result with the source ``Vocatron``; no artist is an empty one, and the length is
        left out unless it is known, finite and positive. ``None`` when the id, title, artist
        or icon address is over its limit (the wire model decides).
    """
    duration = track.duration
    known = duration is not None and math.isfinite(duration) and duration > 0
    try:
        return SearchResult(
            id=track.id,
            title=track.title,
            artist=track.artist or "",
            source=PROVIDER_NAME,
            iconUrl=icon_url,
            duration=duration if known else None,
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
