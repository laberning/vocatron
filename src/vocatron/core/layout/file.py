"""The stage file of the layout stage: ``layout.json`` (ADR-0006, ADR-0009)."""

from typing import ClassVar, Literal

from vocatron.core.scene import Scene
from vocatron.core.stage_file import StageFile


class LayoutFile(StageFile):
    """``layout.json``: what is on screen when, the scene of the song.

    Every renderer draws this; the ASS file of the video (``lyrics.ass``) is made from it.

    Attributes:
        profile: The name of the style profile that was used.
        scene: The scene.
    """

    SCHEMA_NAME: ClassVar[str] = "layout"
    # a v11 to v17 file reads as v18: v12 adds the line's voice, v13 the mark of the title
    # screen, v14 its pixel letters for CD+G, v15 the mark of the end screen and the symbol of
    # the break screen, v16 drops the path of the break screen, bar and timer (ADR-0040), v17
    # only describes the order of the elements anew (ADR-0066), v18 the rows of a block, which may
    # be lines sung at once, in a slot or in an entry of the scrolling column (ADR-0068)
    schema_version: Literal[11, 12, 13, 14, 15, 16, 17, 18] = 18
    profile: str
    scene: Scene
