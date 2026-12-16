"""Measures text in the bundled font with HarfBuzz, the way libass sizes it (ADR-0009, ADR-0063)."""

from pathlib import Path

from vocatron.engines.shaping import shaper_for


class HarfBuzzMeasurer:
    """The width of text in a font file at an ASS ``Fontsize``.

    The text is shaped in ems (``TextShaper``), kerning included, so the answer is linear in the
    size and needs no hinting, and it is the same on every system. HarfBuzz is imported and the
    font read on first use.
    """

    def __init__(self, font_file: Path) -> None:
        """Remember the font file; nothing is read until the first measurement."""
        self._shaper = shaper_for(font_file)

    def width(self, text: str, size: float) -> float:
        """Return the advance width of ``text`` at ``size`` (an ASS ``Fontsize``) in pixels."""
        return self._shaper.shape(text).advance * self._shaper.em(size)
