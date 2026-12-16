"""Stage 1: text is laid out with HarfBuzz, the same on every system (ADR-0063).

The expected numbers are fixed ems of the bundled font (Noto Sans, 1000 units per em), so they
hold on Linux, Windows and macOS alike: nothing here depends on what the system has installed.
"""

from pathlib import Path

import pytest

from vocatron.engines.resources import PackageResources
from vocatron.engines.shaping import Shaped, TextShaper, shaper_for

FONT = PackageResources().font_file()


@pytest.fixture(scope="module")
def shaper() -> TextShaper:
    return TextShaper(FONT)


def test_text_has_the_advance_the_font_gives_it(shaper: TextShaper) -> None:
    assert shaper.shape("Hamburger Wiese").advance == pytest.approx(8.956, abs=1e-9)
    assert shaper.shape("H").advance == pytest.approx(0.765, abs=1e-9)
    assert shaper.shape("").advance == 0.0
    assert shaper.shape("") == Shaped(0.0, ())


def test_a_kerned_pair_is_narrower_than_the_sum_of_its_letters(shaper: TextShaper) -> None:
    # the GPOS kerning of the font, which Pillow's basic engine (Windows) does not apply
    assert shaper.shape("AV").advance == pytest.approx(1.302, abs=1e-9)
    assert shaper.shape("A").advance + shaper.shape("V").advance == pytest.approx(1.342)
    assert shaper.shape("To").advance < shaper.shape("T").advance + shaper.shape("o").advance
    assert shaper.shape("AVATAR").advance == pytest.approx(3.739, abs=1e-9)


def test_every_letter_starts_where_the_text_before_it_ends(shaper: TextShaper) -> None:
    shaped = shaper.shape("AVATAR")
    starts = [piece.x for piece in shaped.pieces]
    assert [piece.text for piece in shaped.pieces] == list("AVATAR")
    assert starts == pytest.approx([0.0, 0.652, 1.262, 1.884, 2.391, 3.083])
    assert starts[1] == pytest.approx(shaper.shape("AV").advance - shaper.shape("V").advance)


def test_a_ligature_is_one_piece_drawn_with_its_character_in_the_font(shaper: TextShaper) -> None:
    shaped = shaper.shape("fi")
    assert [piece.text for piece in shaped.pieces] == ["ﬁ"]
    assert shaped.advance == pytest.approx(0.685, abs=1e-9)
    assert [piece.text for piece in shaper.shape("office").pieces] == ["o", "\ufb03", "c", "e"]


def test_a_composed_letter_and_its_two_code_points_are_laid_out_alike(shaper: TextShaper) -> None:
    assert shaper.shape("Köpfchen") == shaper.shape("Köpfchen")
    assert [piece.text for piece in shaper.shape("ö").pieces] == ["ö"]


def test_a_combining_mark_the_font_cannot_compose_stands_over_its_letter(
    shaper: TextShaper,
) -> None:
    shaped = shaper.shape("á̂")  # two marks on an a, no single letter for it
    letter, mark = shaped.pieces
    assert letter.text == "á"
    assert mark.text == "̂"
    assert mark.y == pytest.approx(0.22)  # raised over the letter
    assert 0 < mark.x < shaped.advance  # inside the advance of the letter, not after it
    assert shaped.advance == pytest.approx(shaper.shape("á").advance)


def test_the_em_of_a_size_is_the_cell_scaled_to_the_font(shaper: TextShaper) -> None:
    assert shaper.em(1519.0) == pytest.approx(1000.0)  # Noto Sans: 1519 units of ascent+descent
    assert shaper.em(60.0) == pytest.approx(60 * 1000 / 1519)


def test_german_and_other_latin_text_is_laid_out_left_to_right(shaper: TextShaper) -> None:
    shaped = shaper.shape("Schwänzchen in die Höh, ÄÖÜß")
    starts = [piece.x for piece in shaped.pieces]
    assert starts == sorted(starts)
    assert all(piece.y == 0.0 for piece in shaped.pieces)
    assert starts[-1] < shaped.advance


def test_a_text_is_shaped_once_and_the_font_is_read_only_when_needed(tmp_path: Path) -> None:
    missing = TextShaper(tmp_path / "missing.ttf")
    with pytest.raises(OSError, match="missing.ttf|cannot open"):
        missing.shape("a")
    assert missing.shape("") == Shaped(0.0, ())  # nothing to shape, nothing read
    shaper = TextShaper(FONT)
    assert shaper.shape("Wasser") is shaper.shape("Wasser")


def test_a_font_has_one_shared_shaper() -> None:
    assert shaper_for(FONT) is shaper_for(FONT)
