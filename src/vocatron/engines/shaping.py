"""Lays text out in the bundled font with HarfBuzz, the same way on every system (ADR-0063)."""

import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from vocatron.core.font_check import em_per_cell

if TYPE_CHECKING:
    from uharfbuzz import Font

LIGATURE_CHARACTERS = range(0xFB00, 0xFB07)  # ff, fi, fl, ffi, ffl, long s t, st (Unicode)
LANGUAGE = "de"  # the language tag of the text; it only picks language specific forms of letters
SCRIPT = "Latn"  # Vocatron supports German and English, so Latin letters, left to right


@dataclass(frozen=True)
class Placed:
    """One piece of the text and where HarfBuzz puts it.

    Attributes:
        text: What is drawn at this place: one letter, or the whole cluster where one glyph stands
            for several letters (a ligature such as "fi") or the letters could not be told apart.
        x: Where the piece starts, in ems from the start of the text, with the font's own offset
            for it (a combining mark stands left of its pen, over the letter before it).
        y: How far the piece stands above the baseline, in ems (a mark over a letter).
    """

    text: str
    x: float
    y: float


@dataclass(frozen=True)
class Shaped:
    """A text laid out by HarfBuzz, in ems (the size of the font is 1).

    Attributes:
        advance: The width of the whole text with the font's kerning.
        pieces: The pieces to draw, in reading order.
    """

    advance: float
    pieces: tuple[Placed, ...]


class TextShaper:
    """Shapes text in one font file; the font is read and HarfBuzz imported on first use.

    Everything is in ems of the font. The scale between an ASS ``Fontsize`` and the em of the font
    (``em`` below) is the one rule for measuring and drawing.
    """

    def __init__(self, font_file: Path) -> None:
        """Remember the font file; nothing is read until the first text is shaped."""
        self._file = font_file
        self._loaded: tuple[Font, int, float] | None = None
        self._shaped: dict[str, Shaped] = {}

    def _load(self) -> tuple[Font, int, float]:
        """Return the font in HarfBuzz, its units per em and the em of one ``Fontsize``."""
        if self._loaded is None:
            import uharfbuzz  # noqa: PLC0415  # native library, only when text is shaped

            data = self._file.read_bytes()
            face = uharfbuzz.Face(data)
            self._loaded = (uharfbuzz.Font(face), face.upem, em_per_cell(data))
        return self._loaded

    def em(self, size: float) -> float:
        """Return the em of the font in pixels at ``size``, an ASS ``Fontsize``.

        This is how libass sizes a font: the height of a line cell is ``size``, and the cell is
        the font's Windows ascent plus descent, not its em.
        """
        return size * self._load()[2]

    def shape(self, text: str) -> Shaped:
        """Return ``text`` laid out left to right, with the kerning and ligatures of the font."""
        if text not in self._shaped:
            self._shaped[text] = self._lay_out(text)
        return self._shaped[text]

    def _lay_out(self, text: str) -> Shaped:
        """Shape ``text`` once and group the glyphs by the letters they stand for."""
        if not text:
            return Shaped(0.0, ())
        import uharfbuzz  # noqa: PLC0415  # native library, only when text is shaped

        font, upem, _ = self._load()
        buffer = uharfbuzz.Buffer()
        buffer.add_str(text)
        buffer.direction = "ltr"
        buffer.script = SCRIPT
        buffer.language = LANGUAGE
        uharfbuzz.shape(font, buffer)
        glyphs = [
            (info.cluster, position.x_offset, position.y_offset, position.x_advance, info.codepoint)
            for info, position in zip(buffer.glyph_infos, buffer.glyph_positions, strict=True)
        ]
        starts = sorted({cluster for cluster, *_ in glyphs})
        ends = [*starts[1:], len(text)]
        pieces: list[Placed] = []
        pen = 0  # font units
        for start, end in zip(starts, ends, strict=True):
            group = [glyph for glyph in glyphs if glyph[0] == start]
            letters = unicodedata.normalize("NFC", text[start:end])
            # a letter for each glyph (a base and its marks), else together (a ligature)
            names = list(letters) if len(group) == len(letters) else [letters]
            if len(names) == 1 and len(letters) > 1:  # a ligature: its own character, if any
                names = [self._ligature(font, group[0][4]) or letters]
            for index, (_, x_offset, y_offset, advance, _glyph) in enumerate(group):
                if index < len(names):
                    pieces.append(Placed(names[index], (pen + x_offset) / upem, y_offset / upem))
                pen += advance
        return Shaped(pen / upem, tuple(pieces))

    @staticmethod
    def _ligature(font: Font, glyph: int) -> str:
        """Return the character of the font that has ``glyph``, or nothing if none has it.

        Pillow draws characters, not glyphs, so a ligature the font also keeps under a character
        (``fi`` as U+FB01) is drawn with it, and looks as HarfBuzz shaped it.
        """
        return next(
            (chr(code) for code in LIGATURE_CHARACTERS if font.get_nominal_glyph(code) == glyph), ""
        )


@lru_cache(maxsize=4)
def shaper_for(font_file: Path) -> TextShaper:
    """Return the one shaper of a font file, so measuring and drawing share it."""
    return TextShaper(font_file)
