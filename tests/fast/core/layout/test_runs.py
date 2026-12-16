"""Stage 1: a lyric line is measured as libass draws it: a run for every syllable (ADR-0063)."""

import pytest

from fakes.measure import KerningMeasurer
from fakes.scenes import profile
from vocatron.core.layout.build import SongText, layout
from vocatron.core.layout.fit import pop_room, popped_width
from vocatron.core.layout.phrases import Phrase, Piece, phrases_from
from vocatron.core.layout.sample import timed_song
from vocatron.core.measure import runs_width
from vocatron.core.profiles.model import Pop

MEASURER = KerningMeasurer()
SIZE = 10.0
NO_POP = Pop()


def phrase(*texts: str) -> Phrase:
    return Phrase("1", tuple(Piece(text, i * 0.5, i * 0.5 + 0.4) for i, text in enumerate(texts)))


def test_runs_are_measured_one_by_one_and_summed() -> None:
    assert runs_width(MEASURER, ["AV", "AV"], SIZE) == pytest.approx(2 * 9.0)
    assert runs_width(MEASURER, ["AVAV"], SIZE) == pytest.approx(
        18.0
    )  # one run: the pair inside it is kerned, twice
    assert runs_width(MEASURER, [], SIZE) == 0.0


def test_a_pair_over_the_edge_of_two_syllables_is_not_kerned() -> None:
    kerned_inside = phrase("AV", "xx")
    kerned_across = phrase("A", "Vxx")  # the pair AV is split between two runs
    assert popped_width(kerned_inside, MEASURER, SIZE, NO_POP) == pytest.approx(9.0 + 10.0)
    assert popped_width(kerned_across, MEASURER, SIZE, NO_POP) == pytest.approx(5.0 + 15.0)
    assert MEASURER.width(kerned_across.text, SIZE) == pytest.approx(19.0)  # the text as a whole


def test_the_spans_of_a_line_follow_the_runs() -> None:
    song = timed_song("AVAVAV Tango\n", start=9.0)
    look = profile()
    scene = layout(
        phrases_from(song.words, song.lines, look.font.case),
        SongText("Titel", "Künstler", 30.0, {}),
        look,
        (960, 720),
        MEASURER,
    )
    (line,) = scene.lines()
    widths = [MEASURER.width(span.text, line.size) for span in line.spans]
    assert len(line.spans) > 1
    assert [round(span.x1 - span.x0, 3) for span in line.spans] == pytest.approx(
        [round(w, 3) for w in widths], abs=2e-3
    )
    assert line.spans[0].x0 == 0.0
    assert all(a.x1 == b.x0 for a, b in zip(line.spans, line.spans[1:], strict=False))


def test_a_popping_word_grows_by_the_width_of_its_syllables() -> None:
    word = phrase("A", "Vxx ", "yy")  # the pair AV is split between the two syllables of a word
    room = pop_room(word, MEASURER, SIZE, Pop(scale=1.1, time=0.25))
    assert room == pytest.approx(0.1 * (5.0 + 15.0))  # not kerned, as libass draws it
    last = phrase("xx ", "A", "Vx", "yy")  # the last word, without a space after it
    assert pop_room(last, MEASURER, SIZE, Pop(scale=1.1, time=0.25)) == pytest.approx(
        0.1 * (5.0 + 10.0 + 10.0)
    )
