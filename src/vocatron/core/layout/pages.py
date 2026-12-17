"""Pages: page mode cuts the lines into pages and times them (rules 5, 9, 10 and 11)."""

import math
from collections.abc import Sequence
from itertools import accumulate

from vocatron.core.layout.place import (
    Placement,
    Run,
    Times,
    gaps,
    in_order,
    last_hold,
    pair_runs,
)
from vocatron.core.lyrics.document import Voice
from vocatron.core.profiles.model import Profile

type Cost = tuple[int, int, float, tuple[int, ...]]
"""What a way of cutting a run costs, compared as a tuple: pages, pages with fewer lines than
``page.min_lines``, minus the shortest silence at a cut, and the cuts (an earlier cut wins)."""


def _fewest_pages(
    marks: Sequence[int], slots: int, low: int, rows: Sequence[int]
) -> tuple[int, int, tuple[int, ...]] | None:
    """Cut at some of ``marks`` (the run's first line, the allowed cuts, its end) into pages.

    A page holds at most ``slots`` rows: ``rows[i]`` is how many slots line ``i`` takes.

    Returns:
        The fewest pages, then the fewest pages with fewer than ``low`` lines, then the earliest
        cuts, as ``(pages, small pages, cuts)``; ``None`` if no cut makes pages of ``slots``.
    """
    first = marks[0]
    before = [0, *accumulate(rows)]  # the rows of the lines before line ``i``
    best: dict[int, tuple[int, int, tuple[int, ...]]] = {first: (0, 0, ())}
    for number, mark in enumerate(marks[1:], start=1):
        # the marks are distinct and rising and a line takes a row at least, so only the ``slots``
        # marks before can start a page
        window = marks[max(0, number - slots) : number]
        options = [
            (pages + 1, small + (mark - start < low), cuts if start == first else (*cuts, start))
            for start in window
            if start in best and before[mark] - before[start] <= slots
            for pages, small, cuts in [best[start]]
        ]
        if options:
            best[mark] = min(options)
    return best.get(marks[-1])


def page_pairs(
    times: Sequence[Times],
    voices: Sequence[Voice] | None,
    parts: Sequence[int],
    rows: Sequence[int],
    profile: Profile,
) -> list[Run]:
    """Return the pairs of lines sung at once that a page shows together (ADR-0067).

    These are the pairs ``pair_runs`` finds (ADR-0054) whose rows fit a page. Each pair stands on
    one page, the first voice's lines above the second's, whichever voice starts first.

    Args:
        times: When each line is sung, in sung order.
        voices: The voice of every line; ``None`` for lines of one voice.
        parts: For every line, which part of its lyric line it is (``Fitted.part``).
        rows: How many slots every line takes.
        profile: The profile.

    Returns:
        The pairs, each as the indices of its lines top to bottom.
    """
    found = pair_runs(times, voices, parts, profile)
    return [run for run in found if sum(rows[i] for i in run) <= profile.slots]


def _positions(count: int, pairs: Sequence[Run]) -> list[int]:
    """Return the place of every line in the order the page shows them, top to bottom.

    The lines stand in sung order, but a pair stands in the places its lines take in sung order,
    the first voice's lines first (``page_pairs``).
    """
    found = list(range(count))
    for run in pairs:
        for place, index in zip(sorted(run), run, strict=True):
            found[index] = place
    return found


def _cuts_allowed(before: Sequence[float], pairs: Sequence[Run]) -> list[int]:
    """Return the lines a page may start at: after a silence, and not inside a pair."""
    inside = {c for run in pairs for c in range(min(run) + 1, max(run) + 1)}
    return [c for c in range(1, len(before)) if before[c] >= 0 and c not in inside]


def crowded(
    times: Sequence[Times],
    profile: Profile,
    rows: Sequence[int],
    pairs: Sequence[Run] = (),
) -> list[range]:
    """Return the stretches of lines sung at once that need more rows than a page has.

    A stretch is the lines between two places a page may be cut (``cut_pages``) when it holds more
    than one line: it cannot be shown on a page, so its lines have to be shown one after the
    other (ADR-0067).

    Args:
        times: When each line is sung, in order.
        profile: The profile (``slots``).
        rows: How many slots every line takes.
        pairs: The pairs shown together (``page_pairs``), which no page is cut inside.

    Returns:
        The stretches as ranges of line indexes, in order.
    """
    before = [silence.before for silence in gaps(times)]
    marks = [0, *_cuts_allowed(before, pairs), len(times)]
    return [
        range(first, end)
        for first, end in zip(marks, marks[1:], strict=False)
        if end - first > 1 and sum(rows[first:end]) > profile.slots
    ]


def _cut_run(
    first: int,
    end: int,
    before: Sequence[float],
    profile: Profile,
    rows: Sequence[int],
    cuts: Sequence[int],
) -> list[tuple[int, int]]:
    """Cut the lines ``first`` to ``end`` (between two long gaps) into pages.

    The fewest pages come first, then as many pages of at least ``page.min_lines`` lines as the
    run allows, then the longest shortest silence at a cut, then the earlier cut. The shortest
    silence is a bottleneck, so each silence is tried as the floor of the cuts allowed, and the
    best of those cuttings wins. Only the lines in ``cuts`` may start a page.
    """
    allowed = [c for c in cuts if first < c < end]
    found: list[Cost] = []
    for floor in [math.inf, *sorted({before[c] for c in allowed}, reverse=True)]:
        marks = [first, *(c for c in allowed if before[c] >= floor), end]
        result = _fewest_pages(marks, profile.slots, profile.page.min_lines, rows)
        if result is not None:
            pages, small, cuts = result
            worst = min((before[c] for c in cuts), default=math.inf)
            found.append((pages, small, -worst, cuts))
    if not found:
        unit = "rows" if profile.page.slot_per_row else "lines"
        raise ValueError(f"lines {first} to {end - 1} do not fit pages of {profile.slots} {unit}")
    bounds = [first, *min(found)[3], end]
    return list(zip(bounds, bounds[1:], strict=False))


def cut_pages(
    times: Sequence[Times],
    profile: Profile,
    rows: Sequence[int] | None = None,
    pairs: Sequence[Run] = (),
) -> list[tuple[int, int]]:
    """Cut the lines into pages: every long gap ends a page, long runs are cut at the pauses.

    A cut is only allowed where all lines before it have been sung. A run between long gaps
    gets the fewest pages, then as many pages of ``page.min_lines`` to ``slots`` lines as it
    allows, then the longest shortest silence at a cut, then the earlier cut.

    Args:
        times: When each line is sung, in order.
        profile: The profile (``slots``, ``page.min_lines``, ``breaks.clear_after``).
        rows: How many slots every line takes (two for a line wrapped onto two rows with
            ``page.slot_per_row``); ``None`` for one each. A page never holds more than ``slots``
            rows, and a line that would not fit in the rows left starts the next page.
        pairs: The pairs of lines sung at once that stay on one page (``page_pairs``); no page
            is cut inside one.

    Returns:
        The pages as ranges ``(first, end)`` of line indexes.

    Raises:
        ValueError: If a stretch of overlapping lines is longer than ``slots``; the layout
            shows such a stretch one line after the other beforehand (``crowded``, ADR-0067).
    """
    rows = [1] * len(times) if rows is None else rows
    before = [silence.before for silence in gaps(times)]
    starts = [0, *(i for i in range(1, len(times)) if before[i] >= profile.breaks.clear_after)]
    ends = [*starts[1:], len(times)]
    cuts = _cuts_allowed(before, pairs)
    pages: list[tuple[int, int]] = []
    for first, end in zip(starts, ends, strict=True):
        pages += _cut_run(first, end, before, profile, rows, cuts)
    return pages


def page_turn(sung: float, start: float, profile: Profile) -> float:
    """Return when the page with its first line at ``start`` appears, after a page sung to ``sung``.

    That is ``max(sung, min(sung + hold, start - lead_in.target))``, no sooner than
    ``lead_in.max`` before ``start`` and never after it: the hold gives way to the lead-in of the
    next page. The one rule of the whole-page turn, for the placement and for rule 9.
    """
    lead = profile.lead_in
    turn = max(sung, min(sung + profile.clear.hold, start - lead.target))
    return min(max(turn, start - lead.max), start)


def _slot_ranges(
    first: int, end: int, profile: Profile, rows: Sequence[int], places: Sequence[int]
) -> dict[int, range]:
    """Return the slots every line of the page ``first`` to ``end`` takes (the page is centred).

    ``places`` is the place of every line among the lines of its page, top to bottom
    (``_positions``).
    """
    top = (profile.slots - sum(rows[first:end])) // 2
    found: dict[int, range] = {}
    for index in sorted(range(first, end), key=lambda i: places[i]):
        found[index] = range(top, top + rows[index])
        top += rows[index]
    return found


def _overlap(one: range, other: range) -> bool:
    """Tell whether two ranges of slots share a slot."""
    return one.start < other.stop and other.start < one.stop


def _turn_by_line(
    times: Sequence[Times],
    pages: Sequence[tuple[int, int]],
    profile: Profile,
    rows: Sequence[int],
    whole: tuple[list[float], list[float]],
    pairs: Sequence[Run] = (),
) -> tuple[list[float], list[float]]:
    """Return the shows and hides of every line when pages turn line by line (``page.turn: line``).

    ``whole`` holds the shows and hides of every line as the whole-page turn has them. Inside a
    run (no long gap before the page) the line of the new page for a slot appears once the old
    page's lines in that slot have been sung and ``clear.replace_after`` has passed, giving way to
    ``lead_in.min`` as a slot in line mode does, never after its own first syllable and not before
    the line above it appeared. The first line appears no more than ``lead_in.max`` ahead. A slot
    the old page did not use is freed when the old page's first line has been sung. An old line goes
    when the first new line that takes a slot of it appears, or, if no line does, at the whole-page
    turn but not before the first line of the new page appears (the screen is never empty); lines
    go in the order they were sung.
    """
    lead, ra = profile.lead_in, profile.clear.replace_after
    shows, hides = list(whole[0]), list(whole[1])
    before = [silence.before for silence in gaps(times)]
    places = _positions(len(times), pairs)
    ranges = {
        i: slots
        for (first, end) in pages
        for i, slots in _slot_ranges(first, end, profile, rows, places).items()
    }
    pair_of = {i: run for run in pairs for i in run}
    for (old_first, old_end), (first, end) in zip(pages, pages[1:], strict=False):
        if before[first] >= profile.breaks.clear_after:
            continue  # after a long gap the whole page turns
        old = range(old_first, old_end)
        for i in range(first, end):
            run = pair_of.get(i)
            start = times[i].start if run is None else min(times[j].start for j in run)
            sung = [times[j].end for j in old if _overlap(ranges[i], ranges[j])]
            gate = max(sung, default=times[old_first].end)
            free = min(max(gate, min(gate + ra, start - lead.min)), start)
            if i == first:
                free = min(max(free, start - lead.max), start)
            shows[i] = max(free, shows[i - 1])  # a page is never the first, so ``i`` is at least 1
            if run is not None and i == max(run):  # the lines of a pair appear together
                together = max(shows[j] for j in run)
                for j in run:
                    shows[j] = together
        for j in old:
            replaced = [shows[i] for i in range(first, end) if _overlap(ranges[i], ranges[j])]
            hides[j] = min(replaced, default=max(hides[j], shows[first]))
    return shows, in_order(hides, [t.end for t in times])


def place_pages(
    times: Sequence[Times],
    first_show: float,
    profile: Profile,
    rows: Sequence[int] | None = None,
    pairs: Sequence[Run] = (),
) -> list[Placement]:
    """Give every line a slot, an appearance time and a time to go, a page at a time.

    A page of ``k`` rows fills the slots ``o`` to ``o + k - 1`` with ``o = (slots - k) // 2``, so
    a short page sits as near the middle of the block as whole slots allow; a line of two rows
    (``rows``) takes two neighbouring slots and is placed at the first. The first page appears
    at ``first_show``. The page after a page sung to ``e``, whose first line starts at ``s``,
    appears at ``page_turn(e, s)`` (``max(e, min(e + hold, s - lead_in.target))``, never after
    ``s``: the hold gives way to the lead-in of the next page). The page before it goes then, so
    the screen is never empty in a gap shorter than ``breaks.clear_after``; before a long gap it
    goes when the hold is over if that is sooner. The last page goes ``last_hold`` after the last
    line (the hold gives way to the end screen).
    Every line of a page appears and goes with its page, unless the profile turns line by line
    (``page.turn: line``, ADR-0041): inside a run of lines the next page then builds from the top
    while the old one is still sung (``_turn_by_line``); after a long gap the whole page turns.

    Args:
        times: When each line is sung, in order.
        first_show: When the first page appears (after the title).
        profile: The profile.
        rows: How many slots every line takes, as for ``cut_pages``; ``None`` for one each.
        pairs: The pairs of lines sung at once (``page_pairs``, ADR-0067): each stands on one page,
            the first voice's lines above the second's, and appears and goes together; with
            ``page.turn: line`` it is due when the earlier of its lines starts.

    Returns:
        The placement of every line (its first slot).
    """
    if not times:
        return []
    rows = [1] * len(times) if rows is None else rows
    pages = cut_pages(times, profile, rows, pairs)
    before = [silence.before for silence in gaps(times)]
    sung = [max(line.end for line in times[first:end]) for first, end in pages]
    shows = [first_show]
    hides: list[float] = []
    for number, (first, _) in enumerate(pages[1:], start=1):
        turn = page_turn(sung[number - 1], times[first].start, profile)
        long = before[first] >= profile.breaks.clear_after
        hides.append(min(sung[number - 1] + profile.clear.hold, turn) if long else turn)
        shows.append(turn)
    hides.append(last_hold(times, profile))
    number_of = [number for number, (first, end) in enumerate(pages) for _ in range(first, end)]
    line_shows = [shows[number] for number in number_of]
    line_hides = [hides[number] for number in number_of]
    if profile.page.turn == "line":
        line_shows, line_hides = _turn_by_line(
            times, pages, profile, rows, (line_shows, line_hides), pairs
        )
    places = _positions(len(times), pairs)
    placements: list[Placement | None] = [None] * len(times)
    for number, (first, end) in enumerate(pages):
        for index, slots in _slot_ranges(first, end, profile, rows, places).items():
            placements[index] = Placement(slots.start, line_shows[index], line_hides[index], number)
    return [placement for placement in placements if placement is not None]
