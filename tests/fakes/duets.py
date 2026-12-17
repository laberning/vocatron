"""Duets for the layout tests: looks with fixed timing, a scene checked against every rule, and
random songs of two voices that overlap fully, partly and not at all."""

from hypothesis import strategies as st
from pydantic import JsonValue

from conformance.scene_rules import check_scene
from fakes.measure import FixedMeasurer
from fakes.phrases import line as sung
from fakes.resources import FakeResources
from vocatron.core.layout.build import SongText, layout
from vocatron.core.layout.phrases import Phrase
from vocatron.core.lyrics.document import SingerInfo, Voice
from vocatron.core.profiles.model import Profile, parse_profile
from vocatron.core.scene import Scene

RULE_TIMING: dict[str, JsonValue] = {
    "lead_in": {"min": 1.0, "target": 2.5, "max": 3.0},
    "clear": {"hold": 1.5, "replace_after": 0.33},
}
FRAME = (960, 720)
FIRST: Voice = 1
SECOND: Voice = 2
SYLLABLES = st.sampled_from(["la", "lo", "ti", "ra", "so"])


def look(name: str, overrides: dict[str, JsonValue] | None = None) -> Profile:
    """Return the built-in look ``name`` with fixed timing and ``overrides``."""
    text = FakeResources().builtin_profile(name) or ""
    return parse_profile(name, text, {**RULE_TIMING, **(overrides or {})})


def second(start: float, end: float, text: str) -> Phrase:
    """Return a line of the second voice, drawn in the colour of singer 2."""
    return sung(start, end, text, voice=SECOND, tint="2")


def scene_of(phrases: list[Phrase], profile: Profile) -> Scene:
    """Lay the lines out and check every rule of the scene."""
    info = SongText("Titel", "Künstler", 300.0, {1: SingerInfo(name="Anna")})
    scene = layout(phrases, info, profile, FRAME, FixedMeasurer())
    check_scene(scene, profile)
    return scene


@st.composite
def duet(draw: st.DrawFn) -> list[Phrase]:
    """Two voices that overlap fully, partly and not at all, with long breaks and long lines."""
    phrases: list[Phrase] = []
    for voice in (FIRST, SECOND):
        clock = draw(st.sampled_from([0.0, 1.0, 3.0, 8.0]))
        for _ in range(draw(st.integers(0, 6))):
            start = clock + draw(st.sampled_from([0.0, 0.5, 1.5, 3.0, 5.5, 12.0]))
            length = draw(st.sampled_from([0.6, 1.5, 3.0, 5.0, 9.0]))
            words = draw(st.integers(1, 12))
            text = " ".join(draw(SYLLABLES) for _ in range(words))
            phrases.append(
                sung(
                    start, start + length, text, voice=voice, tint="2" if voice == SECOND else None
                )
            )
            clock = start + length
    return sorted(phrases, key=lambda phrase: phrase.start)


@st.composite
def near(draw: st.DrawFn, phrases: list[Phrase]) -> list[Phrase]:
    """The lines of ``phrases``, each moved and stretched a little; a voice's lines stay apart.

    Random duets rarely hit a shape that needs many lines in a fixed order (for example a pair
    turned by rows whose group turns line by line); this explores the timings around one.
    """
    moved: list[Phrase] = []
    free: dict[Voice, float] = {}  # when each voice's last line ends
    for phrase in phrases:
        start = max(phrase.start + draw(st.sampled_from([-1.0, -0.5, 0.0, 0.5, 1.0])), 0.0)
        start = max(start, free.get(phrase.voice, 0.0))
        end = start + (phrase.end - phrase.start) * draw(st.sampled_from([0.8, 1.0, 1.25]))
        text = "".join(piece.text for piece in phrase.pieces)
        moved.append(sung(start, end, text, voice=phrase.voice, tint=phrase.tint))
        free[phrase.voice] = end
    return sorted(moved, key=lambda phrase: phrase.start)
