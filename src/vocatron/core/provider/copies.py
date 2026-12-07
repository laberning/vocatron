"""Copies of one song in a search answer: merged when they are one recording, else told apart.

A music folder may hold the same song more than once with the same artist and title: the same
file twice, or a live and a studio version. The consumer shows a result by its title, artist and
length only, so such results look alike. Copies whose lengths lie within ``SAME_RECORDING``
seconds are taken as one recording and shown once; the copies that are left get the name of
their folder after the title, else the name of their file, else their path, whichever first tells
them apart from each other and from every other result.
"""

from collections.abc import Callable, Sequence
from pathlib import PurePosixPath

from vocatron.core.library.search import fold
from vocatron.core.library.track import Track

SAME_RECORDING = 2.0
"""Seconds within which two copies with the same artist and title are one recording."""


def _song(track: Track) -> tuple[str, str]:
    """Return what makes two tracks look alike in a result: artist and title, folded."""
    return fold(track.artist or "").strip(), fold(track.title).strip()


def same_recording(first: Track, second: Track) -> bool:
    """Tell whether two tracks are one recording: same artist and title, lengths within 2 s.

    A track of unknown length is never taken as the same recording: nothing shows that it is.
    """
    if _song(first) != _song(second) or first.duration is None or second.duration is None:
        return False
    return abs(first.duration - second.duration) <= SAME_RECORDING


def _folder(track: Track) -> str:
    """Return the name of the folder of a track; empty for a track at the top of the folder."""
    return PurePosixPath(track.path).parent.name


def _file(track: Track) -> str:
    """Return the name of the file of a track without its extension."""
    return PurePosixPath(track.path).stem


def _whole(track: Track) -> str:
    """Return the path of a track without its extension."""
    return str(PurePosixPath(track.path).with_suffix(""))


def _path(track: Track) -> str:
    """Return the path of a track: unique in the music folder, where copies differ only in kind."""
    return track.path


def _shown_as(track: Track, marker: str) -> tuple[str, str]:
    """Return how a result with ``marker`` compares to others: artist and marked title, folded."""
    artist, title = _song(track)
    return artist, f"{title} ({fold(marker)})"


def _markers(copies: Sequence[Track], taken: set[tuple[str, str]]) -> dict[str, str]:
    """Return the marker of each copy by its id: the first of folder, file, path telling it apart.

    A name tells a copy apart when no other copy left has it and the marked title looks like no
    result already shown (``taken``, which gets the marked titles): a folder named like the file
    of another copy, or a title that already ends in a folder name, cannot make two results alike.

    Args:
        copies: Two or more shown tracks with the same artist and title.
        taken: How the results shown so far look (``_song`` and ``_shown_as``); updated in place.

    Returns:
        The markers by track id; a copy that no name tells apart has none.
    """
    markers: dict[str, str] = {}
    left = list(copies)
    namers: tuple[Callable[[Track], str], ...] = (_folder, _file, _whole, _path)
    for namer in namers:
        names = [namer(track) for track in left]
        for track in left:
            name = namer(track)
            looks = _shown_as(track, name)
            if name and names.count(name) == 1 and looks not in taken:
                markers[track.id] = name
                taken.add(looks)
        left = [track for track in left if track.id not in markers]
    return markers


def distinct(tracks: Sequence[Track]) -> list[tuple[Track, str]]:
    """Return the tracks of a search answer to show, each with the title to show.

    In the order of ``tracks``, a track that is the same recording as one shown before is left
    out (the first copy found stands for them). Where two or more tracks shown have the same
    artist and title (folded), each title gets its marker in brackets: ``Title (Folder)``, else
    the file name, else the path without extension, else the path, whichever first makes the
    result look like no other.

    Args:
        tracks: The found tracks, best match first.

    Returns:
        The tracks to show, in order, with their titles.
    """
    shown: list[Track] = []
    for track in tracks:
        if not any(same_recording(track, kept) for kept in shown):
            shown.append(track)
    alike: dict[tuple[str, str], list[Track]] = {}
    for track in shown:
        alike.setdefault(_song(track), []).append(track)
    taken = set(alike)
    markers: dict[str, str] = {}
    for copies in alike.values():
        if len(copies) > 1:
            markers.update(_markers(copies, taken))
    return [
        (track, f"{track.title} ({markers[track.id]})" if track.id in markers else track.title)
        for track in shown
    ]
