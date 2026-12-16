"""Draws text in the bundled font for the CD+G output, placed by HarfBuzz (ADR-0023, ADR-0063)."""

import math
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

from vocatron.core.font_check import ascent_share
from vocatron.engines.shaping import shaper_for

if TYPE_CHECKING:
    from PIL.ImageFont import FreeTypeFont

FULL = 255


class HarfBuzzRasteriser:
    """The coverage of text in a font file at an ASS ``Fontsize``.

    The text is laid out by HarfBuzz (``TextShaper``), as the measurer does, so the cell has the
    width the layout measured. Pillow (FreeType) only draws: every piece of the text, a letter, a
    combining mark on its own or the letters of a ligature, is drawn where HarfBuzz placed it,
    with Pillow's basic engine so that its own layout never plays a part. The em is ``size``
    times the font's ``em_per_cell``, and the baseline lies at the font's Windows ascent below
    the top of the line cell. Pillow is imported and the font read on first use.
    """

    def __init__(self, font_file: Path) -> None:
        """Remember the font file; nothing is read until the first text is drawn."""
        self._file = font_file
        self._shaper = shaper_for(font_file)
        self._ascent: float | None = None
        self._fonts: dict[float, FreeTypeFont] = {}

    def _font(self, em: float) -> FreeTypeFont:
        """Return the font drawn at ``em`` pixels, with Pillow's basic layout engine."""
        if em not in self._fonts:
            from PIL import ImageFont  # noqa: PLC0415  # heavy import, lazily

            self._fonts[em] = ImageFont.truetype(
                str(self._file), em, layout_engine=ImageFont.Layout.BASIC
            )
        return self._fonts[em]

    def coverage(self, text: str, size: float) -> NDArray[np.uint8]:
        """Return the coverage of ``text`` at ``size``; see ``TextRasteriser.coverage``."""
        from PIL import Image, ImageDraw  # noqa: PLC0415  # heavy import, lazily

        if self._ascent is None:
            self._ascent = ascent_share(self._file.read_bytes())
        shaped = self._shaper.shape(text)
        em = self._shaper.em(size)
        font = self._font(em)
        baseline = size * self._ascent
        rows = max(1, round(size))
        image = Image.new("L", (max(1, math.ceil(shaped.advance * em)), rows), 0)
        draw = ImageDraw.Draw(image)
        for piece in shaped.pieces:
            if not piece.text.isspace():
                position = (piece.x * em, baseline - piece.y * em)
                draw.text(position, piece.text, font=font, fill=FULL, anchor="ls")
        return np.asarray(image, dtype=np.uint8)
