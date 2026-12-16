"""Stage 1: text is drawn in the bundled font the way libass sizes it (ADR-0009, ADR-0023)."""

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import ImageFont

from vocatron.core.font_check import ascent_share
from vocatron.core.measure import runs_width
from vocatron.engines.measure import HarfBuzzMeasurer
from vocatron.engines.raster import HarfBuzzRasteriser
from vocatron.engines.resources import PackageResources
from vocatron.engines.shaping import shaper_for

FONT = PackageResources().font_file()


@pytest.fixture(scope="module")
def rasteriser() -> HarfBuzzRasteriser:
    return HarfBuzzRasteriser(FONT)


def test_the_cell_is_as_high_as_the_font_size_and_as_wide_as_the_text() -> None:
    measurer = HarfBuzzMeasurer(FONT)
    rasteriser = HarfBuzzRasteriser(FONT)
    for text, size in (
        ("Hamburger Wiese", 23.04),
        ("Köpfchen in das Wasser", 40.0),
        ("W", 60.0),
        ("AVATAR To Ty We", 40.0),
    ):
        cover = rasteriser.coverage(text, size)
        assert cover.dtype == np.uint8
        assert cover.shape[0] == round(size)
        assert cover.shape[1] == math.ceil(measurer.width(text, size))  # exactly, on every system


def test_a_letter_stands_on_the_baseline_the_font_gives_the_cell() -> None:
    size = 100.0
    cover = HarfBuzzRasteriser(FONT).coverage("H", size)
    rows = np.nonzero((cover >= 128).any(axis=1))[0]
    baseline = size * ascent_share(FONT.read_bytes())
    assert abs((rows.max() + 1) - baseline) <= 1.5
    assert rows.min() > 0.1 * size  # the cap height leaves room above, inside the cell


def test_the_letters_have_full_ink_and_smooth_edges(rasteriser: HarfBuzzRasteriser) -> None:
    cover = rasteriser.coverage("Hl", 30.0)
    assert cover.max() == 255
    assert ((cover > 0) & (cover < 255)).any()


def test_nothing_is_drawn_for_a_space_and_the_array_is_never_empty(
    rasteriser: HarfBuzzRasteriser,
) -> None:
    assert rasteriser.coverage("", 20.0).shape[1] >= 1
    assert not rasteriser.coverage(" ", 20.0).any()


def test_a_larger_size_draws_more_ink(rasteriser: HarfBuzzRasteriser) -> None:
    small = rasteriser.coverage("Wiese", 20.0).astype(int).sum()
    large = rasteriser.coverage("Wiese", 40.0).astype(int).sum()
    assert large > 3 * small


def test_the_same_text_gives_the_same_picture_and_german_letters_are_drawn(
    rasteriser: HarfBuzzRasteriser,
) -> None:
    first = rasteriser.coverage("Schwänzchen in die Höh", 23.0)
    assert np.array_equal(first, rasteriser.coverage("Schwänzchen in die Höh", 23.0))
    umlauts = rasteriser.coverage("äöüß", 30.0)
    assert (umlauts >= 128).sum() > 100  # not the empty boxes of a missing glyph


def test_the_font_is_read_only_when_a_text_is_drawn(tmp_path: Path) -> None:
    rasteriser = HarfBuzzRasteriser(tmp_path / "missing.ttf")
    with pytest.raises(OSError, match="missing.ttf|cannot open"):
        rasteriser.coverage("a", 10.0)


def test_a_kerned_pair_is_drawn_closer_than_the_letters_alone() -> None:
    rasteriser = HarfBuzzRasteriser(FONT)
    size = 100.0
    pair = rasteriser.coverage("AV", size)
    apart = rasteriser.coverage("A", size).shape[1] + rasteriser.coverage("V", size).shape[1]
    assert pair.shape[1] < apart  # the kerning of the font, whatever Pillow can lay out itself
    ink = np.nonzero((pair >= 128).any(axis=0))[0]
    assert ink.max() + 1 <= pair.shape[1]


def test_a_letter_is_drawn_where_harfbuzz_puts_it() -> None:
    rasteriser = HarfBuzzRasteriser(FONT)
    size = 100.0
    em = shaper_for(FONT).em(size)
    shaped = shaper_for(FONT).shape("HH")
    cover = rasteriser.coverage("HH", size)
    alone = np.nonzero((rasteriser.coverage("H", size) >= 128).any(axis=0))[0]
    start = round(shaped.pieces[1].x * em)  # where HarfBuzz puts the second H
    inked = np.nonzero((cover >= 128).any(axis=0))[0]
    # its ink starts where the ink of an H alone starts, moved to that place (one pixel of rounding)
    assert abs(int(inked[inked >= start].min()) - (start + int(alone.min()))) <= 1


def test_a_ligature_and_the_letters_written_as_one_are_drawn_alike() -> None:
    rasteriser = HarfBuzzRasteriser(FONT)
    assert np.array_equal(rasteriser.coverage("fi", 40.0), rasteriser.coverage("\ufb01", 40.0))
    assert rasteriser.coverage("office", 40.0).any()


def test_a_letter_written_as_two_code_points_looks_like_its_composed_form() -> None:
    rasteriser = HarfBuzzRasteriser(FONT)
    for size in (23.04, 40.0):
        composed = rasteriser.coverage("Köpfchen", size)
        assert np.array_equal(rasteriser.coverage("Ko\u0308pfchen", size), composed)
    assert np.array_equal(rasteriser.coverage("a\u0308", 60.0), rasteriser.coverage("ä", 60.0))


def test_a_combining_mark_is_drawn_over_its_letter_where_the_font_puts_it() -> None:
    rasteriser = HarfBuzzRasteriser(FONT)
    size = 100.0
    letter = rasteriser.coverage("a\u0301", size)  # no more than the letter
    marked = rasteriser.coverage("a\u0301\u0302", size)  # a second mark has no composed letter
    assert marked.shape == letter.shape  # a mark has no advance of its own
    extra = (marked >= 128) & ~(letter >= 128)
    assert extra.sum() > 20  # ink of the mark that the letter alone does not have
    rows, columns = np.nonzero(extra)
    assert columns.min() > 0 and columns.max() < marked.shape[1]  # inside the cell of the letter
    assert rows.max() < np.nonzero((letter >= 128).any(axis=1))[0].min() + size * 0.3


def test_pillow_lays_nothing_out_itself_so_it_does_not_matter_whether_it_has_raqm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engines: list[object] = []
    truetype = ImageFont.truetype

    def spy(*args: Any, **kwargs: Any) -> ImageFont.FreeTypeFont:
        engines.append(kwargs.get("layout_engine"))
        return truetype(*args, **kwargs)

    monkeypatch.setattr(ImageFont, "truetype", spy)
    HarfBuzzRasteriser(FONT).coverage("Köpfchen AV", 33.0)
    assert engines == [ImageFont.Layout.BASIC]  # one font, always the basic engine


def test_a_line_drawn_in_one_piece_ends_within_a_pixel_of_its_syllable_widths() -> None:
    # the CD+G draws a line whole, kerned across syllables, and wipes it by the syllable widths of
    # the layout (the runs of libass, ADR-0063); at the CD+G size they stay within a pixel
    measurer = HarfBuzzMeasurer(FONT)
    size = 20.0
    syllables = ("TA", "VER", "NE ", "VOR ", "DEM ", "WALD")
    drawn = HarfBuzzRasteriser(FONT).coverage("".join(syllables), size).shape[1]
    measured = runs_width(measurer, syllables, size)
    assert measured - measurer.width("".join(syllables), size) > 0.3  # kerned across syllables
    assert abs(drawn - measured) <= 1.0
