"""Measuring and drawing text in the bundled font (ADR-0009, ADR-0023)."""

from collections.abc import Sequence
from typing import Protocol

import numpy as np
from numpy.typing import NDArray


class TextMeasurer(Protocol):
    """Measures text in the bundled font.

    The unit of ``size`` is the ASS ``Fontsize``: the height of a line cell in pixels. The answer
    is in the same pixels. The real measurer takes it from the font's metrics (HarfBuzz); tests use
    a fake with fixed advances.
    """

    def width(self, text: str, size: float) -> float:
        """Return the advance width of ``text`` at ``size``, without outline or shadow."""
        ...


def runs_width(measurer: TextMeasurer, runs: Sequence[str], size: float) -> float:
    r"""Return the advance width of a text drawn as separate runs, each shaped on its own.

    libass shapes a lyric line one syllable at a time, because every ``\k`` tag with a duration
    starts a new run (ADR-0063): kerning pairs and ligatures do not reach across the boundary of
    two syllables. The width of such a line is the sum of the widths of its syllables, not the
    width of its text.

    Args:
        measurer: The measurer of the font.
        runs: The texts of the runs in reading order, spaces included.
        size: The ASS ``Fontsize``.
    """
    return sum(measurer.width(run, size) for run in runs)


class TextRasteriser(Protocol):
    """Draws text in the bundled font as a map of coverage (the CD+G output, ADR-0023).

    The unit of ``size`` is the same as for ``TextMeasurer``. The real rasteriser draws with Pillow
    where HarfBuzz places the letters; tests use a fake that draws one box per letter.
    """

    def coverage(self, text: str, size: float) -> NDArray[np.uint8]:
        """Return the coverage of ``text`` at ``size``, 0 (nothing) to 255 (full), row by row.

        The array is one line cell high (``round(size)`` rows) and as wide as the advance of the
        text rounded up; its top left corner is the top of the cell at the pen's start. Parts of
        letters outside it are cut off.
        """
        ...
