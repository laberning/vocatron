"""A text measurer with fixed advances: every character is the same width."""

from typing import override

ADVANCE = 0.5  # of the font size, per character


class FixedMeasurer:
    """Every character, space included, is ``ADVANCE`` times the font size wide."""

    def width(self, text: str, size: float) -> float:
        return len(text) * ADVANCE * size


class KerningMeasurer(FixedMeasurer):
    """Like ``FixedMeasurer``, but the pair ``AV`` is kerned by a tenth of the font size."""

    @override
    def width(self, text: str, size: float) -> float:
        return super().width(text, size) - 0.1 * size * text.count("AV")
