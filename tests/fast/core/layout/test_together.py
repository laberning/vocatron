"""Stage 1: lines sung at once in the page looks and the look with one slot (ADR-0067)."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from fakes.duets import SECOND, duet, look, scene_of, second
from fakes.measure import FixedMeasurer
from fakes.phrases import line as sung
from fakes.rule_breaks import edit, hits
from vocatron.core.layout.fit import SHRINK_MARGIN, Fitted, fit_pair
from vocatron.core.layout.pages import crowded, cut_pages, page_pairs, place_pages
from vocatron.core.layout.phrases import Phrase, one_after_another
from vocatron.core.layout.place import Placement, Times
from vocatron.core.layout.together import (
    MAX_ENTRY_ROWS,
    in_stretches,
    one_after_another_in,
    one_slot_pairs,
    overlap_note,
    page_rows,
    scroll_entries,
    stretches,
)
from vocatron.core.lyrics.document import Voice
from vocatron.core.measure import TextMeasurer
from vocatron.core.profiles.model import Pop, Profile
from vocatron.core.scene import PreviewElement, Scene

PAGE = look("blue-page")  # four slots, whole pages
PAGE_BY_LINE = look("blue-page", {"page": {"min_lines": 2, "turn": "line"}})
TWO_SLOT_PAGE = PAGE.model_copy(
    update={"slots": 2, "page": PAGE.page.model_copy(update={"min_lines": 1})}
)
ONE_SLOT = look("one-line-preview")


def notes(scene: Scene) -> list[str]:
    return [s.message for s in scene.shortfalls if s.kind == "overlap"]


def times(*spans: tuple[float, float]) -> list[Times]:
    return [Times(start, end) for start, end in spans]


# ---------------------------------------------------------------- stretches


def test_a_stretch_is_a_chain_of_lines_that_overlap() -> None:
    lines = [sung(0, 4), second(2, 6, "la"), sung(5, 9), sung(12, 14), sung(14, 16)]
    assert stretches(lines) == [range(0, 3)]  # lines that only touch do not overlap


def test_lines_that_overlap_nothing_have_no_stretch() -> None:
    assert stretches([sung(0, 2), sung(3, 5)]) == []
    assert stretches([]) == []


def test_a_stretch_at_the_end_of_the_song_is_found() -> None:
    assert stretches([sung(0, 2), sung(3, 6), second(4, 7, "la")]) == [range(1, 3)]


def test_the_stretches_with_a_chosen_line_are_named_whole() -> None:
    lines = [sung(0, 4), second(2, 6, "la"), sung(10, 14), second(12, 16, "la")]
    assert in_stretches(lines, [3]) == [2, 3]
    assert in_stretches(lines, [0, 3]) == [0, 1, 2, 3]
    assert in_stretches(lines, []) == []


def test_only_the_stretches_with_a_chosen_line_are_shown_one_after_the_other() -> None:
    lines = [sung(0, 4), second(2, 6, "la"), sung(10, 14), second(12, 16, "la")]
    squeezed = one_after_another_in(lines, [0])
    assert squeezed[0].end <= squeezed[1].start + 1e-9
    assert squeezed[2:] == lines[2:]  # the other stretch is left as it is
    assert one_after_another_in(lines, []) == lines


def test_a_line_moved_by_the_squeeze_pushes_the_lines_it_runs_into_along() -> None:
    # two lines that start together share the time of the first; the second moves to its middle
    # and runs into the line after it, which is not in the stretch: that line stays where it is
    # and the second line is squeezed again
    lines = [sung(0, 4), second(0.05, 4, "la"), sung(5, 9), sung(12, 14)]
    squeezed = one_after_another_in(lines, [0])
    assert all(a.end <= b.start + 1e-9 for a, b in zip(squeezed, squeezed[1:], strict=False))
    assert (squeezed[2].start, squeezed[2].end) == (5, 9)
    assert squeezed[3] == lines[3]


# ---------------------------------------------------------------- pages: pairs and cutting


def test_a_pair_whose_rows_fit_a_page_is_kept_and_a_larger_one_is_not() -> None:
    spans = times((10, 14), (12, 16))
    voices: list[Voice] = [1, 2]
    assert page_pairs(spans, voices, [0, 0], [1, 1], PAGE) == [(0, 1)]
    assert page_pairs(spans, voices, [0, 0], [3, 3], PAGE) == []  # six rows, four slots
    assert page_pairs(spans, None, [0, 0], [1, 1], PAGE) == []  # a song of one voice


def test_the_first_voice_stands_on_top_whichever_voice_starts_first() -> None:
    spans = times((10, 14), (12, 16))
    assert page_pairs(spans, [SECOND, 1], [0, 0], [1, 1], PAGE) == [(1, 0)]


def test_no_page_is_cut_inside_a_pair() -> None:
    # a lyric line sung in two parts with the other voice's line in between: the second part starts
    # after both are sung, so a silence-free cut would fall inside the pair
    spans = times((10, 12), (11, 13), (13, 15), (15.2, 16), (16.1, 17), (17.1, 18), (18.1, 19))
    voices: list[Voice] = [1, 2, 1, 1, 1, 1, 1]
    parts = [0, 0, 1, 0, 0, 0, 0]
    narrow = PAGE.model_copy(update={"slots": 4})
    pairs = page_pairs(spans, voices, parts, [1] * 7, narrow)
    assert pairs == [(0, 2, 1)]
    cuts = cut_pages(spans, narrow, pairs=pairs)
    assert all(first not in (1, 2) for first, _ in cuts)
    assert cuts[0][0] == 0 and cuts[0][1] >= 3


def test_a_stretch_with_more_rows_than_a_page_is_crowded() -> None:
    spans = times((10, 20), (11, 21), (12, 22), (30, 31))
    assert crowded(spans, TWO_SLOT_PAGE, [1, 1, 1, 1]) == [range(0, 3)]
    assert crowded(spans, PAGE, [1, 1, 1, 1]) == []
    assert crowded(spans, TWO_SLOT_PAGE, [1, 1, 1, 1], [(0, 1)]) == [range(0, 3)]


def test_a_single_line_with_more_rows_than_a_page_is_left_to_cut_pages() -> None:
    assert crowded(times((10, 12)), TWO_SLOT_PAGE, [3]) == []
    with pytest.raises(ValueError, match="do not fit"):
        cut_pages(times((10, 12)), TWO_SLOT_PAGE, [3])


def test_the_pair_of_a_page_stands_first_voice_above_and_appears_together() -> None:
    spans = times((10, 14), (11, 15))  # the second voice starts first
    placed = place_pages(spans, 7.0, PAGE, pairs=[(1, 0)])
    assert placed[1].slot < placed[0].slot
    assert placed[0].show == placed[1].show == 7.0
    assert placed[0].page == placed[1].page == 0
    assert sorted(p.slot for p in placed) == [1, 2]  # centred


def slots_and_shows(placed: list[Placement]) -> list[tuple[int, float]]:
    return [(p.slot, p.show) for p in placed]


def test_a_pair_is_due_as_the_earlier_line_starts_when_pages_turn_line_by_line() -> None:
    # the second page starts with a pair; its second-voice line starts first, so it is the one
    # that decides when the pair is due
    spans = times((10, 11), (11.2, 12.2), (12.4, 13.4), (13.6, 14.6), (14.8, 16), (14.5, 17.5))
    pairs = [(5, 4)]
    chosen = PAGE_BY_LINE.model_copy(update={"slots": 4})
    placed = place_pages(spans, 7.0, chosen, pairs=pairs)
    assert placed[4].show == placed[5].show
    assert placed[4].show <= 14.5
    assert placed[5].slot == placed[4].slot - 1


# ---------------------------------------------------------------- pages: the scene


@pytest.mark.parametrize("turn", ["page", "line"])
@pytest.mark.parametrize("name", ["blue-page", "full-page", "tall-page"])
def test_a_second_voice_line_stands_on_the_page_below_the_first_voice_line(
    name: str, turn: str
) -> None:
    chosen = look(name, {"page": {"min_lines": 1, "turn": turn}})
    phrases = [sung(10, 14, "aa bb"), second(12, 16, "cc dd"), sung(20, 24, "ee ff")]
    scene = scene_of(phrases, chosen)
    first, other, later = scene.lines()
    assert notes(scene) == []
    assert first.page == other.page == later.page == 0
    assert first.slot + 1 == other.slot  # below, in the next slot
    assert first.start == other.start < first.sing_start  # on screen before either starts
    assert (first.sing_start, other.sing_start) == (10, 12)  # no line is cut short


def test_the_first_voice_stays_on_top_when_the_second_voice_starts_first() -> None:
    phrases = [second(10, 14, "aa bb"), sung(12, 16, "cc dd"), sung(20, 24, "ee ff")]
    scene = scene_of(phrases, PAGE)
    other, first, _ = scene.lines()
    assert first.slot + 1 == other.slot
    assert other.start == first.start < other.sing_start


def test_a_pair_on_a_later_page_turns_in_with_the_old_page_line_by_line() -> None:
    old = [
        sung(10, 11, "aa"),
        sung(11.3, 12.3, "bb"),
        sung(12.6, 13.6, "cc"),
        sung(13.9, 14.9, "dd"),
    ]
    phrases = [*old, sung(15.2, 19, "ee ff"), second(15.6, 18, "gg hh")]
    scene = scene_of(phrases, PAGE_BY_LINE)
    *_, upper, lower = scene.lines()
    assert upper.page == lower.page == 1
    assert upper.slot + 1 == lower.slot
    assert upper.start == lower.start <= upper.sing_start


def test_a_pair_counts_as_two_lines_when_a_page_is_cut() -> None:
    phrases = [
        sung(10, 14, "aa bb"),
        second(11, 15, "cc dd"),
        sung(16, 18),
        sung(18.5, 20),
        sung(21, 23),
    ]
    scene = scene_of(phrases, PAGE)
    assert [line.page for line in scene.lines()] == [0, 0, 1, 1, 1]  # five lines, two pages


def test_a_stretch_longer_than_a_page_is_shown_one_after_the_other_and_named() -> None:
    before, after = sung(2, 5, "pp qq"), sung(40, 44, "rr ss")
    chain = [sung(10, 20, "aa bb"), second(11, 21, "cc dd"), sung(15, 25, "ee ff")]
    scene = scene_of([before, *chain, after], TWO_SLOT_PAGE)
    lead = scene.lead
    assert notes(scene) == ["lines 2, 3, 4 sung at once are shown one after the other in this look"]
    lines = scene.lines()
    assert all(
        a.sing_end <= b.sing_start + 0.01 for a, b in zip(lines[1:4], lines[2:4], strict=False)
    )
    assert (lines[0].sing_start, lines[0].sing_end) == (
        2 + lead,
        5 + lead,
    )  # the rest keeps its times
    assert (lines[4].sing_start, lines[4].sing_end) == (40 + lead, 44 + lead)


def test_the_rest_of_the_song_keeps_its_pairs_next_to_a_stretch_with_no_room() -> None:
    chain = [sung(10, 20, "aa bb"), second(11, 21, "cc dd"), sung(15, 25, "ee ff")]
    pair = [sung(60, 64, "gg hh"), second(62, 66, "ii jj")]
    scene = scene_of([*chain, *pair], TWO_SLOT_PAGE)
    assert notes(scene) == ["lines 1, 2, 3 sung at once are shown one after the other in this look"]
    top, bottom = scene.lines()[3:]
    assert top.page == bottom.page
    assert top.start == bottom.start and top.slot + 1 == bottom.slot


def test_a_page_of_one_slot_cannot_show_a_pair_and_says_so() -> None:
    one = PAGE.model_copy(
        update={"slots": 1, "page": PAGE.page.model_copy(update={"min_lines": 1})}
    )
    scene = scene_of([sung(10, 14, "aa bb"), second(12, 16, "cc dd")], one)
    assert notes(scene) == ["lines 1, 2 sung at once are shown one after the other in this look"]


def test_a_song_of_one_voice_is_laid_out_as_before_in_pages_and_one_slot() -> None:
    phrases = [sung(10, 14, "aa bb"), sung(15, 19, "cc dd"), sung(30, 34, "ee ff")]
    for chosen in (PAGE, PAGE_BY_LINE, ONE_SLOT):
        scene = scene_of(phrases, chosen)
        assert notes(scene) == []
        assert [(x.sing_start, x.sing_end) for x in scene.lines()] == [(10, 14), (15, 19), (30, 34)]


# ---------------------------------------------------------------- one slot


def test_two_lines_sung_at_once_share_the_slot_first_voice_on_top() -> None:
    phrases = [sung(10, 14, "aa bb"), second(12, 16, "cc dd"), sung(20, 24, "ee ff")]
    scene = scene_of(phrases, ONE_SLOT)
    top, bottom, later = scene.lines()
    assert notes(scene) == []
    assert (top.slot, bottom.slot, top.row, bottom.row) == (0, 0, 0, 1)
    assert (top.voice, bottom.voice) == (1, SECOND)
    assert (top.start, top.end) == (bottom.start, bottom.end)
    assert top.start < top.sing_start  # on screen before either starts
    assert (top.sing_start, top.sing_end, bottom.sing_start, bottom.sing_end) == (10, 14, 12, 16)
    assert top.size == bottom.size
    assert later.row == 0


def test_the_first_voice_is_on_top_when_the_second_voice_starts_first() -> None:
    scene = scene_of([second(10, 14, "aa bb"), sung(12, 16, "cc dd"), sung(20, 24, "ee")], ONE_SLOT)
    top, bottom, _ = scene.lines()
    assert (top.voice, bottom.voice) == (1, SECOND)
    assert top.start == bottom.start < bottom.sing_start  # due as the second voice starts


def test_the_pair_is_on_screen_until_both_are_sung_and_the_line_after_it_previews() -> None:
    phrases = [sung(10, 14, "aa bb"), second(12, 16, "cc dd"), sung(18.5, 22, "ee ff")]
    scene = scene_of(phrases, ONE_SLOT)
    top, bottom, later = scene.lines()
    assert top.end >= max(top.sing_end, bottom.sing_end)
    previews = [e for e in scene.elements if isinstance(e, PreviewElement)]
    assert [p.of_line for p in previews] == [2]  # the line after the pair
    assert previews[0].line.text == later.text
    assert previews[0].start < later.start


def test_both_rows_share_a_size_that_both_lines_fit_at_and_not_below_the_minimum() -> None:
    wide = "aa bb cc dd ee ff gg hh ii jj"  # too wide for one row at the full size, not at the min
    scene = scene_of([sung(10, 14, wide), second(12, 16, "cc dd")], ONE_SLOT)
    top, bottom = scene.lines()
    assert top.size == bottom.size
    assert (
        ONE_SLOT.font.min_size * scene.safe.h - 0.01 <= top.size < ONE_SLOT.font.size * scene.safe.h
    )


def test_a_line_that_needs_two_rows_has_no_room_beside_another() -> None:
    wide = " ".join(["aaaa"] * 12)  # wider than a row even at the smallest size
    scene = scene_of([sung(10, 14, wide), second(12, 16, "cc dd")], ONE_SLOT)
    assert notes(scene) == ["lines 1, 2 sung at once are shown one after the other in this look"]
    lines = scene.lines()
    assert lines[0].sing_end <= lines[-1].sing_start + 0.01


def test_a_second_voice_line_over_two_first_voice_lines_has_no_room() -> None:
    phrases = [
        sung(2, 5, "pp qq"),
        sung(10, 14, "aa bb"),
        second(12, 20, "cc dd"),
        sung(16, 22, "ee ff"),
        sung(40, 44, "rr ss"),
    ]
    scene = scene_of(phrases, ONE_SLOT)
    assert notes(scene) == ["lines 2, 3, 4 sung at once are shown one after the other in this look"]
    lines, lead = scene.lines(), scene.lead
    assert (lines[0].sing_start, lines[0].sing_end) == (2 + lead, 5 + lead)  # the others stay
    assert (lines[-1].sing_start, lines[-1].sing_end) == (40 + lead, 44 + lead)


def test_the_pairs_around_a_stretch_with_no_room_are_kept() -> None:
    phrases = [
        sung(10, 14, "aa bb"),
        second(12, 16, "cc dd"),
        sung(30, 34, "ee ff"),
        second(31, 40, "gg hh"),
        sung(35, 45, "ii jj"),
        sung(60, 64, "kk ll"),
        second(62, 66, "mm nn"),
    ]
    scene = scene_of(phrases, ONE_SLOT)
    assert notes(scene) == ["lines 3, 4, 5 sung at once are shown one after the other in this look"]
    rows = [(x.slot, x.row) for x in scene.lines()]
    assert rows[:2] == [(0, 0), (0, 1)] and rows[-2:] == [(0, 0), (0, 1)]


def test_a_look_with_one_row_per_slot_has_no_room_for_two_lines() -> None:
    one_row = ONE_SLOT.model_copy(update={"line_rows": 1})
    scene = scene_of([sung(10, 14, "aa bb"), second(12, 16, "cc dd")], one_row)
    assert notes(scene) == ["lines 1, 2 sung at once are shown one after the other in this look"]


def test_the_countdown_before_a_pair_counts_in_its_earlier_line() -> None:
    scene = scene_of([second(30, 34, "aa bb"), sung(32, 36, "cc dd")], ONE_SLOT)
    countdowns = [e for e in scene.elements if e.kind == "countdown"]
    assert [round(c.end, 2) for c in countdowns] == [pytest.approx(30.0, abs=0.6)]


def test_rule_17_lets_two_lines_of_two_voices_share_a_slot_in_two_rows_only() -> None:
    scene = scene_of([sung(10, 14, "aa bb"), second(12, 16, "cc dd")], ONE_SLOT)
    assert "17" not in hits(scene, ONE_SLOT)
    same_voice = edit(scene, "line", 1, voice=1)
    assert "17" in hits(same_voice, ONE_SLOT)
    same_row = edit(scene, "line", 1, row=0)
    assert "17" in hits(same_row, ONE_SLOT)


def test_rule_4_lets_the_rows_of_two_voices_be_sung_at_once_and_those_of_one_voice_not() -> None:
    scene = scene_of([sung(10, 14, "aa bb"), second(12, 16, "cc dd")], ONE_SLOT)
    assert "4" not in hits(scene, ONE_SLOT)
    assert "4" in hits(edit(scene, "line", 1, voice=1), ONE_SLOT)


# ---------------------------------------------------------------- fitting a pair

MEASURER: TextMeasurer = FixedMeasurer()


def test_fit_pair_makes_both_lines_one_row_at_the_smaller_size() -> None:
    narrow, wide = sung(0, 2, "aa bb"), second(0, 2, "aa bb cc dd ee")
    item = fit_pair(narrow, wide, MEASURER, 10.0, 5.0, 40.0)
    assert item is not None
    assert item.rows == (narrow, wide) and item.phrase == narrow
    assert item.size == pytest.approx(10.0 * 40.0 / (14 * 5.0) * 0.999)  # the wide line sets it
    assert (item.start, item.end) == (0, 2)


def test_fit_pair_keeps_the_full_size_when_both_fit() -> None:
    item = fit_pair(sung(0, 2, "aa"), second(1, 3, "bb"), MEASURER, 10.0, 5.0, 100.0)
    assert item is not None and item.size == 10.0
    assert (item.start, item.end) == (0, 3)


def test_fit_pair_is_none_when_a_line_needs_more_than_a_row_at_the_minimum_size() -> None:
    assert (
        fit_pair(sung(0, 2, "aa bb cc dd ee"), second(0, 2, "aa"), MEASURER, 10.0, 9.0, 40.0)
        is None
    )
    assert (
        fit_pair(
            sung(0, 2, "aa"), second(0, 2, "aaaaaaaaaaaaaaaaaaaaaaaa"), MEASURER, 10.0, 9.0, 40.0
        )
        is None
    )


def test_the_start_of_a_block_is_its_earliest_row() -> None:
    item = fit_pair(sung(5, 8, "aa"), second(2, 9, "bb"), MEASURER, 10.0, 5.0, 100.0)
    assert item is not None
    assert item.start == 2 and item.end == 9


# ---------------------------------------------------------------- the rules hold for random pairs


def looks(name: str, turn: str, slots: int | None) -> Profile:
    chosen = look(name)
    if chosen.mode != "page":
        return chosen
    chosen = chosen.model_copy(update={"page": chosen.page.model_copy(update={"turn": turn})})
    if slots is None or chosen.page.slot_per_row:
        return chosen
    size = min(0.12, 0.8 / (1.34 * slots + 0.3))
    font = chosen.font.model_copy(update={"size": size, "min_size": 0.66 * size})
    page = chosen.page.model_copy(update={"min_lines": min(chosen.page.min_lines, slots)})
    return chosen.model_copy(update={"slots": slots, "font": font, "page": page})


@settings(max_examples=120, deadline=None)
@given(
    phrases=duet(),
    name=st.sampled_from(
        ["blue-page", "full-page", "tall-page", "one-line-preview", "lyric-scroll"]
    ),
    turn=st.sampled_from(["page", "line"]),
    slots=st.sampled_from([None, 2, 3, 4, 6]),
)
def test_the_rules_hold_for_two_voices_in_pages_and_the_one_slot_look(
    phrases: list[Phrase], name: str, turn: str, slots: int | None
) -> None:
    scene = scene_of(phrases, looks(name, turn, slots))  # and nothing raises
    shown = {line.text: line for line in scene.lines()}
    assert len(scene.lines()) >= len(shown)
    for note in notes(scene):
        assert note.startswith("lines ") and note.endswith("one after the other in this look")


# ---------------------------------------------------------------- the edges of the pieces


def test_a_pair_whose_rows_just_fill_the_page_is_kept() -> None:
    spans = times((10, 14), (12, 16))
    assert page_pairs(spans, [1, SECOND], [0, 0], [1, 1], TWO_SLOT_PAGE) == [(0, 1)]


def test_no_page_is_cut_after_the_first_line_of_a_pair() -> None:
    # a lyric line of two parts with the other voice's line sung over the second part: the second
    # part starts after the first one ended, and the pair has three lines
    spans = times((10, 12), (12.5, 14), (13, 16), (16.2, 17))
    voices: list[Voice] = [1, 1, SECOND, 1]
    three = PAGE.model_copy(
        update={"slots": 3, "page": PAGE.page.model_copy(update={"min_lines": 1})}
    )
    pairs = page_pairs(spans, voices, [0, 1, 0, 0], [1, 1, 1, 1], three)
    assert pairs == [(0, 1, 2)]
    assert cut_pages(spans, three, pairs=pairs) == [(0, 3), (3, 4)]
    assert crowded(spans, three, [1, 1, 1, 1], pairs) == []


def test_a_stretch_in_the_middle_of_the_song_is_named_by_its_own_lines() -> None:
    spans = times((1, 2), (3, 4), (10, 20), (11, 21), (12, 22), (40, 41), (50, 70))
    assert crowded(spans, TWO_SLOT_PAGE, [1, 1, 1, 1, 1, 1, 1]) == [range(2, 5)]
    assert crowded(spans, TWO_SLOT_PAGE, [1, 1, 1, 1, 1, 1, 5]) == [range(2, 5)]  # not one line


def test_page_rows_count_a_wrapped_line_once_unless_it_has_a_slot_per_row() -> None:
    wrapped = Fitted(sung(0, 2, "aa bb"), 10.0, rows=(sung(0, 1, "aa"), sung(1, 2, "bb")))
    per_row = PAGE.model_copy(update={"page": PAGE.page.model_copy(update={"slot_per_row": True})})
    assert page_rows([wrapped, Fitted(sung(3, 4), 10.0)], PAGE) == [1, 1]
    assert page_rows([wrapped, Fitted(sung(3, 4), 10.0)], per_row) == [2, 1]


def test_a_look_that_is_not_one_slot_of_two_rows_finds_no_pairs_and_no_loose_lines() -> None:
    lines = [sung(10, 14, "aa bb"), second(12, 16, "cc dd")]
    for name in ("two-line-turns", "blue-page", "lyric-scroll"):
        chosen = look(name)
        assert one_slot_pairs(lines, chosen, MEASURER, 10.0, 5.0, 100.0) == ({}, set(), set())
    one_page_slot = PAGE.model_copy(update={"slots": 1})
    assert one_slot_pairs(lines, one_page_slot, MEASURER, 10.0, 5.0, 100.0) == ({}, set(), set())


def test_the_pairs_of_a_one_slot_look_are_fitted_with_the_pop_of_the_look() -> None:
    lines = [sung(10, 14, "aa bb"), second(12, 16, "cc dd")]
    popping = ONE_SLOT.model_copy(update={"pop": Pop(scale=1.15, time=1.0)})
    plain, _, _ = one_slot_pairs(lines, ONE_SLOT, MEASURER, 10.0, 5.0, 25.5)
    popped, _, _ = one_slot_pairs(lines, popping, MEASURER, 10.0, 5.0, 25.5)
    assert plain[0].size == 10.0 and popped[0].size < 10.0


def test_a_line_exactly_as_wide_as_the_row_keeps_the_full_size() -> None:
    item = fit_pair(sung(0, 2, "aa"), second(0, 2, "bb"), MEASURER, 10.0, 5.0, 10.0)
    assert item is not None and item.size == 10.0


def test_a_line_that_shrinks_exactly_to_the_minimum_size_still_fits() -> None:
    wide, narrow = second(0, 2, "aa bb cc dd ee"), sung(0, 2, "aa")  # 70 pixels at size 10
    exactly = 10.0 * 40.0 / 70.0 * SHRINK_MARGIN
    assert fit_pair(narrow, wide, MEASURER, 10.0, exactly, 40.0) is not None
    assert fit_pair(narrow, wide, MEASURER, 10.0, exactly + 1e-9, 40.0) is None


# ---------------------------------------------------------------- the scrolling column (ADR-0068)

SCROLL = look("lyric-scroll")


def entries(
    phrases: list[Phrase], profile: Profile = SCROLL, room: bool = True
) -> tuple[dict[int, Fitted], set[int], set[int]]:
    return scroll_entries(phrases, profile, MEASURER, 10.0, 5.0, 200.0, has_room=lambda _: room)


def test_two_lines_sung_at_once_are_one_entry_first_voice_on_top() -> None:
    top, bottom = sung(12, 16, "cc dd"), second(10, 14, "aa bb")
    found, members, loose = entries([bottom, top, sung(30, 34, "ee")])
    assert list(found) == [0] and members == {1} and loose == set()
    assert found[0].parts == (top, bottom)  # the second voice starts first, the first stays on top
    assert (found[0].start, found[0].end) == (10, 16)


def test_a_second_voice_line_over_two_first_voice_lines_is_one_entry_of_all_three() -> None:
    one, two, over = sung(10, 12, "aa"), sung(13, 15, "bb"), second(11, 16, "cc")
    found, members, loose = entries([one, over, two])
    assert found[0].parts == (one, two, over)
    assert members == {1, 2} and loose == set()


def test_an_entry_holds_at_most_the_rows_of_the_cap_and_a_larger_stretch_is_loose() -> None:
    firsts = [sung(10 + 3 * i, 12 + 3 * i, "aa") for i in range(MAX_ENTRY_ROWS)]
    over = second(11, 10 + 3 * MAX_ENTRY_ROWS, "bb")
    phrases = sorted([*firsts, over], key=lambda line: line.start)
    found, members, loose = entries(phrases)
    assert (found, members) == ({}, set()) and loose == set(range(len(phrases)))
    found, _, loose = entries(sorted([*firsts[:-1], over], key=lambda line: line.start))
    assert len(found[0].parts) == MAX_ENTRY_ROWS and loose == set()


def test_a_wrapped_line_counts_its_rows_for_the_cap() -> None:
    wide = " ".join(["aaaa"] * 12)  # two rows at 200 pixels, shrunk not below the minimum
    profile = SCROLL  # two rows a line
    found, _, loose = entries([sung(10, 14, wide), second(11, 15, wide)], profile)
    assert len(found[0].parts) == MAX_ENTRY_ROWS and loose == set()
    found, _, loose = entries(
        [sung(10, 14, wide), second(11, 16, wide), sung(14.5, 17, wide)], profile
    )
    assert found == {} and loose == {0, 1, 2}  # six rows


def test_a_stretch_the_column_has_no_room_for_is_loose_and_the_rest_keeps_its_entries() -> None:
    phrases = [sung(10, 14, "aa"), second(12, 16, "bb"), sung(30, 34, "cc"), second(31, 35, "dd")]
    found, members, loose = entries(phrases, room=False)
    assert (found, members) == ({}, set()) and loose == {0, 1, 2, 3}
    rooms = iter([True, False])
    found, members, loose = scroll_entries(
        phrases, SCROLL, MEASURER, 10.0, 5.0, 200.0, has_room=lambda _: next(rooms)
    )
    assert list(found) == [0] and members == {1} and loose == {2, 3}


def test_a_stretch_of_one_voice_only_is_loose() -> None:
    found, members, loose = entries([sung(10, 14, "aa"), sung(13.9, 16, "bb")])
    assert (found, members) == ({}, set()) and loose == {0, 1}


def test_a_line_that_would_be_split_has_no_room_in_an_entry() -> None:
    wide = " ".join(["aaaa"] * 40)  # more than two rows at the smallest size
    found, _, loose = entries([sung(10, 14, wide), second(12, 16, "bb")])
    assert found == {} and loose == {0, 1}


def test_a_look_that_does_not_scroll_has_no_entries() -> None:
    assert entries([sung(10, 14, "aa"), second(12, 16, "bb")], look("blue-page")) == (
        {},
        set(),
        set(),
    )


@settings(max_examples=150, deadline=None)
@given(phrases=duet())
def test_squeezing_the_stretches_one_by_one_is_squeezing_the_whole_song(
    phrases: list[Phrase],
) -> None:
    assert one_after_another_in(phrases, range(len(phrases))) == one_after_another(phrases)


def test_the_entries_of_a_scroll_are_fitted_with_the_pop_of_the_look() -> None:
    lines = [sung(10, 14, "aaaaa"), second(12, 16, "bbbbb")]
    one_row = look("lyric-scroll", {"line_rows": 1})
    popping = one_row.model_copy(update={"pop": Pop(scale=1.15, time=1.0)})
    plain, _, _ = scroll_entries(lines, one_row, MEASURER, 10.0, 5.0, 25.5, has_room=lambda _: True)
    popped, _, _ = scroll_entries(
        lines, popping, MEASURER, 10.0, 5.0, 25.5, has_room=lambda _: True
    )
    assert plain[0].size == 10.0 and popped[0].size < 10.0


@pytest.mark.parametrize(("count", "said"), [(0, None), (20, ""), (21, " and 1 more")])
def test_the_overlap_note_names_at_most_twenty_lines_counted_from_one(
    count: int, said: str | None
) -> None:
    found = overlap_note(list(range(count)))
    if said is None:
        assert found == []
        return
    [note] = found
    listed = ", ".join(str(n) for n in range(1, 21))
    assert (note.kind, note.message) == (
        "overlap",
        f"lines {listed}{said} sung at once are shown one after the other in this look",
    )
