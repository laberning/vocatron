"""Stage 1 tests of the helpers of the demo song's end-to-end test (``tests/demoreal.py``)."""

from pathlib import Path

import pytest

from demoreal import (
    Errors,
    Reference,
    demo_names,
    frame_moments,
    read_reference,
    start_errors,
    title_moment,
    verdict,
    write_reference,
)
from fakes.scenes import entchen_scene
from vocatron.core.scene import BuildUp, Rect, Scene, TimeRange, TitleMark


def test_errors_are_median_and_worst_of_the_absolute_differences() -> None:
    found = [1.0, 2.0, 3.0, 4.0, 5.0]
    reference = [1.1, 1.9, 3.0, 4.5, 5.0]
    errors = start_errors(found, reference)
    assert errors.median == pytest.approx(0.1)
    assert errors.worst == pytest.approx(0.5)
    assert errors.count == 5


def test_lists_of_different_length_or_empty_ones_cannot_be_compared() -> None:
    with pytest.raises(ValueError, match="3 words found, the reference has 2"):
        start_errors([1.0, 2.0, 3.0], [1.0, 2.0])
    with pytest.raises(ValueError, match="no words"):
        start_errors([], [])


def test_the_verdict_names_the_limit_that_was_broken_in_numbers() -> None:
    assert verdict(Errors(0.05, 0.9, 10)) is None
    assert verdict(Errors(0.1, 1.0, 10)) is None  # the limits themselves are allowed
    assert verdict(Errors(0.2, 0.9, 10)) == "median start error 200 ms (limit 100)"
    assert verdict(Errors(0.05, 1.5, 10)) == "worst start error 1.50 s (limit 1.0)"


def test_five_frames_are_chosen_the_title_and_four_moments_inside_lines() -> None:
    scene = entchen_scene()
    moments = frame_moments(scene)
    assert list(moments) == ["title", "first-line", "quarter-line", "middle-line", "late-line"]
    assert moments["title"] == title_moment(scene)
    starts = sorted(line.sing_start for line in scene.lines())
    assert moments["first-line"] == starts[0] + 0.5
    for name in ("quarter-line", "middle-line", "late-line"):
        assert moments[name] - 0.5 in starts


def test_a_reference_survives_writing_and_reading(tmp_path: Path) -> None:
    reference = Reference([1.23456, 2.0], {"title": 1.0, "first-line": 9.5004})
    path = tmp_path / "golden" / "demo" / "words.json"
    write_reference(path, reference)
    assert read_reference(path) == Reference([1.235, 2.0], {"title": 1.0, "first-line": 9.5})


def test_every_language_has_its_own_references_make_folder_sheet_and_log() -> None:
    german, english = demo_names("de"), demo_names("en")
    assert german == ("de", "make-de", "contact-sheet-demo-de.png", "stage2-demo-de.log")
    assert english == ("en", "make-en", "contact-sheet-demo-en.png", "stage2-demo-en.log")
    assert not set(german) & set(english)


def with_title(
    scene: Scene, *, end: float, fade_out: float, wipe_end: float | None, mark: bool = True
) -> Scene:
    """Return ``scene`` with its title screen from 0 s to ``end``, built up until ``wipe_end``.

    ``wipe_end`` ``None`` gives a wordmark without a build-up, ``mark`` false a plain card.
    """
    (card,) = scene.cards("title")
    box = Rect(x=0.0, y=0.0, w=10.0, h=10.0)
    build = (
        None
        if wipe_end is None
        else BuildUp(
            edge=TimeRange(start=0.0, end=1.0), fills=[], wipe=TimeRange(start=1.0, end=wipe_end)
        )
    )
    wordmark = TitleMark(field="#000000", word=box, scale=1.0, frame=box, radius=0.0, build=build)
    changes = {"start": 0.0, "end": end, "fade_out": fade_out, "mark": wordmark if mark else None}
    title = card.model_copy(update=changes)
    others = [element for element in scene.elements if element is not card]
    return scene.model_copy(update={"elements": [title, *others]})


def test_the_title_frame_lies_between_the_end_of_the_build_up_and_the_fade_out() -> None:
    # Built up until 4 s, fading out from 13 s: not the card's middle (7), not without the
    # build-up (6.5), not without the fade-out (9).
    scene = with_title(entchen_scene(), end=14.0, fade_out=1.0, wipe_end=4.0)
    assert title_moment(scene) == 8.5


def test_a_title_screen_without_a_build_up_is_shown_between_its_start_and_its_fade_out() -> None:
    for mark in (True, False):
        scene = with_title(entchen_scene(), end=6.0, fade_out=1.0, wipe_end=None, mark=mark)
        assert title_moment(scene) == 2.5  # not the card's middle (3)


def test_a_title_screen_that_never_stands_complete_is_shown_in_its_middle() -> None:
    scene = with_title(entchen_scene(), end=6.0, fade_out=1.0, wipe_end=5.5)
    assert title_moment(scene) == 3.0


def test_a_song_without_a_title_screen_keeps_the_fixed_second() -> None:
    scene = entchen_scene()
    rest = [e for e in scene.elements if e not in scene.cards("title")]
    assert title_moment(scene.model_copy(update={"elements": rest})) == 1.0
