"""Together: the lines sung at once that a look cannot show side by side (ADR-0067)."""

from collections.abc import Iterable, Sequence
from itertools import pairwise

from vocatron.core.layout.fit import Fitted, fit_pair
from vocatron.core.layout.pages import crowded, page_pairs
from vocatron.core.layout.phrases import Phrase, one_after_another
from vocatron.core.layout.place import PAIR_SLOTS, Times, gaps
from vocatron.core.lyrics.document import FIRST_VOICE, SECOND_VOICE
from vocatron.core.measure import TextMeasurer
from vocatron.core.profiles.model import Profile
from vocatron.core.scene import rounded


def stretches(phrases: Sequence[Phrase]) -> list[range]:
    """Return the stretches of lines that overlap in time, each as a range of indexes.

    A stretch holds lines in a chain: every line but the first starts before the latest end of
    the lines before it (no silence before it, ``place.gaps``). Lines that only touch do not
    overlap. A line that overlaps nothing is in no stretch.

    Args:
        phrases: The lines ordered by their start.

    Returns:
        The stretches of two lines or more, in order.
    """
    silences = gaps([Times(phrase.start, phrase.end) for phrase in phrases])
    count = len(phrases)
    marks = [0, *(i for i in range(1, count) if silences[i].before >= 0), count]
    return [range(first, end) for first, end in pairwise(marks) if end - first > 1]


def in_stretches(phrases: Sequence[Phrase], chosen: Iterable[int]) -> list[int]:
    """Return the indexes of all lines of the stretches (``stretches``) that hold a chosen line."""
    wanted = set(chosen)
    return [i for group in stretches(phrases) if wanted.intersection(group) for i in group]


def one_after_another_in(phrases: Sequence[Phrase], chosen: Iterable[int]) -> list[Phrase]:
    """Show the stretches that hold a chosen line one after the other; leave the rest as it is.

    Args:
        phrases: The lines ordered by their start.
        chosen: Indexes of lines; every stretch (``stretches``) with one of them is squeezed.

    Returns:
        The lines in the same order.
    """
    wanted = set(chosen)
    found = list(phrases)
    for group in stretches(phrases):
        if wanted.intersection(group):
            stop = group.stop
            found[group.start : stop] = one_after_another(found[group.start : stop])
            # two lines that start together make the later one move, which can push it into the
            # lines after it: those follow one after the other too
            while stop < len(found) and found[stop].start < found[stop - 1].end:
                stop += 1
                found[group.start : stop] = one_after_another(found[group.start : stop])
    return found


def page_rows(fitted: Sequence[Fitted], profile: Profile) -> list[int]:
    """Return how many slots every line takes on a page."""
    return [len(item.parts) if profile.page.slot_per_row else 1 for item in fitted]


def page_loose(fitted: Sequence[Fitted], owners: Sequence[int], profile: Profile) -> set[int]:
    """Return the phrases of the stretches sung at once that no page has the rows for.

    Args:
        fitted: The lines in sung order.
        owners: The index of the phrase every line comes from.
        profile: The page look.
    """
    times = [Times(rounded(item.start), rounded(item.end)) for item in fitted]
    rows = page_rows(fitted, profile)
    pairs = page_pairs(
        times, [item.phrase.voice for item in fitted], [item.part for item in fitted], rows, profile
    )
    return {owners[i] for stretch in crowded(times, profile, rows, pairs) for i in stretch}


def one_slot_pairs(  # the look, how to measure and the size window of the slot
    phrases: Sequence[Phrase],
    profile: Profile,
    measurer: TextMeasurer,
    size: float,
    min_size: float,
    limit: float,
) -> tuple[dict[int, Fitted], set[int], set[int]]:
    """Find the lines sung at once that the one slot of a look holds side by side (ADR-0067).

    Two lines of different voices that overlap and each fit one row at a common size not below
    ``min_size`` share the slot's rows, the first voice on top. Longer chains of overlaps have
    no room.

    Args:
        phrases: The lines ordered by their start.
        profile: The look.
        measurer: Measures the text.
        size: The font size.
        min_size: The smallest font size.
        limit: The widest a row may be.

    Returns:
        The pairs by the index of their first line, the indexes of their second lines, and the
        indexes of the lines of the stretches that have no room (all of them in a look whose slot
        has one row). Nothing for a look that has more than one slot, or is not a line look.
    """
    if profile.mode != "line" or profile.slots >= PAIR_SLOTS:
        return {}, set(), set()
    pairs: dict[int, Fitted] = {}
    seconds: set[int] = set()
    loose: set[int] = set()
    for group in stretches(phrases):
        low, high = phrases[group.start], phrases[group.stop - 1]
        joined = None
        mixed = {low.voice, high.voice} == {FIRST_VOICE, SECOND_VOICE}
        if profile.line_rows >= PAIR_SLOTS and len(group) == PAIR_SLOTS and mixed:
            top, bottom = (low, high) if low.voice == FIRST_VOICE else (high, low)
            joined = fit_pair(top, bottom, measurer, size, min_size, limit, pop=profile.pop)
        if joined is None:
            loose.update(group)
        else:
            pairs[group.start] = joined
            seconds.add(group.stop - 1)
    return pairs, seconds, loose
