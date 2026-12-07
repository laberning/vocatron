"""Copies of one song in a search answer: merged when they are one recording, else told apart."""

from hypothesis import given
from hypothesis import strategies as st

from vocatron.core.library.track import Track, item_id
from vocatron.core.provider.copies import SAME_RECORDING, distinct, same_recording


def track(
    path: str,
    title: str = "Invented Song",
    artist: str | None = "Invented Band",
    duration: float | None = 200.0,
) -> Track:
    return Track(
        id=item_id(path),
        path=path,
        size=1,
        mtime_ns=1,
        artist=artist,
        title=title,
        name=path,
        duration=duration,
        tag_error=None,
    )


def shown(tracks: list[Track]) -> list[tuple[str, str]]:
    return [(t.path, title) for t, title in distinct(tracks)]


def test_songs_that_differ_are_shown_as_they_are() -> None:
    tracks = [track("a.mp3", "One"), track("b.mp3", "Two"), track("c.mp3", "One", "Other")]
    assert shown(tracks) == [("a.mp3", "One"), ("b.mp3", "Two"), ("c.mp3", "One")]


def test_copies_of_one_recording_are_shown_once_as_the_first_found() -> None:
    tracks = [
        track("Hits/song.mp3", duration=200.0),
        track("Other.mp3", "Other"),
        track("Best of/song.mp3", duration=200.0 + SAME_RECORDING),
    ]
    assert shown(tracks) == [("Hits/song.mp3", "Invented Song"), ("Other.mp3", "Other")]


def test_artist_and_title_are_compared_without_case_accents_or_outer_spaces() -> None:
    first = track("a.mp3", "Café Song", "The Band")
    assert same_recording(first, track("b.mp3", " cafe song", "THE BAND "))
    assert not same_recording(first, track("c.mp3", "Café Songs", "The Band"))
    assert not same_recording(first, track("d.mp3", "Café Song", None))


def test_versions_of_different_length_are_told_apart_by_their_folder() -> None:
    tracks = [
        track("Studio/song.mp3", duration=200.0),
        track("Live 2019/song.mp3", duration=200.0 + SAME_RECORDING + 0.1),
    ]
    assert shown(tracks) == [
        ("Studio/song.mp3", "Invented Song (Studio)"),
        ("Live 2019/song.mp3", "Invented Song (Live 2019)"),
    ]


def test_a_copy_of_unknown_length_is_never_merged_but_told_apart() -> None:
    tracks = [track("A/song.mp3", duration=None), track("B/song.mp3", duration=None)]
    assert shown(tracks) == [
        ("A/song.mp3", "Invented Song (A)"),
        ("B/song.mp3", "Invented Song (B)"),
    ]


def test_the_file_name_tells_copies_apart_where_the_folder_does_not() -> None:
    tracks = [
        track("Mix/song.mp3", duration=100.0),
        track("Mix/song (live).mp3", duration=300.0),
        track("top.mp3", duration=500.0),  # at the top of the music folder: no folder name
    ]
    assert shown(tracks) == [
        ("Mix/song.mp3", "Invented Song (song)"),
        ("Mix/song (live).mp3", "Invented Song (song (live))"),
        ("top.mp3", "Invented Song (top)"),
    ]


def test_the_path_tells_copies_apart_where_folder_and_file_do_not() -> None:
    tracks = [
        track("Pop/Hits/song.mp3", duration=100.0),
        track("Rock/Hits/song.mp3", duration=300.0),
        track("Live/song.mp3", duration=500.0),
    ]
    assert shown(tracks) == [
        ("Pop/Hits/song.mp3", "Invented Song (Pop/Hits/song)"),
        ("Rock/Hits/song.mp3", "Invented Song (Rock/Hits/song)"),
        ("Live/song.mp3", "Invented Song (Live)"),
    ]


def test_a_marker_taken_by_another_copy_is_not_used_again() -> None:
    # the folder of the third copy is named like the file of the second
    tracks = [
        track("X/s.mp3", duration=100.0),
        track("X/t.mp3", duration=300.0),
        track("t/u.mp3", duration=500.0),
    ]
    assert shown(tracks) == [
        ("X/s.mp3", "Invented Song (s)"),
        ("X/t.mp3", "Invented Song (X/t)"),
        ("t/u.mp3", "Invented Song (t)"),
    ]


def test_a_marked_title_never_looks_like_another_result() -> None:
    tracks = [
        track("Live/song.mp3", duration=100.0),
        track("Studio/song.mp3", duration=300.0),
        track("other.mp3", "Invented Song (live)", duration=500.0),
    ]
    assert shown(tracks) == [
        ("Live/song.mp3", "Invented Song (song)"),
        ("Studio/song.mp3", "Invented Song (Studio)"),
        ("other.mp3", "Invented Song (live)"),
    ]


def test_copies_that_differ_only_in_their_extension_are_told_apart_by_the_whole_path() -> None:
    tracks = [track("A/song.mp3", duration=100.0), track("A/song.flac", duration=300.0)]
    assert shown(tracks) == [
        ("A/song.mp3", "Invented Song (A/song.mp3)"),
        ("A/song.flac", "Invented Song (A/song.flac)"),
    ]


def test_a_chain_of_close_lengths_keeps_the_first_and_the_one_not_close_to_it() -> None:
    step = SAME_RECORDING * 0.75
    tracks = [
        track("A/song.mp3", duration=200.0),
        track("B/song.mp3", duration=200.0 + step),
        track("C/song.mp3", duration=200.0 + 2 * step),
    ]
    assert shown(tracks) == [
        ("A/song.mp3", "Invented Song (A)"),
        ("C/song.mp3", "Invented Song (C)"),
    ]


@given(
    st.lists(
        st.tuples(
            st.sampled_from(["A", "B", "x", "A/B", "C/B", "A/x", ""]),
            st.sampled_from(["x", "y", "A"]),
            st.sampled_from(["mp3", "flac"]),
            st.sampled_from(["One", "one", "Two", "One (A)", "One (x)"]),
            st.one_of(st.none(), st.floats(100.0, 110.0)),
        ),
        max_size=8,
    )
)
def test_every_title_shown_is_unique_for_its_artist_and_no_two_shown_are_one_recording(
    rows: list[tuple[str, str, str, str, float | None]],
) -> None:
    by_path = {
        f"{folder}/{file}.{kind}".lstrip("/"): (title, duration)
        for folder, file, kind, title, duration in rows
    }
    tracks = [track(path, title, duration=duration) for path, (title, duration) in by_path.items()]
    result = distinct(tracks)
    kept = [t for t, _ in result]
    assert kept == [t for t in tracks if t in kept]  # the order of the answer stays
    titles = [title.casefold() for _, title in result]
    assert len(set(titles)) == len(titles)
    for index, first in enumerate(kept):
        assert not any(same_recording(first, second) for second in kept[index + 1 :])
    for left in tracks:  # every track left out is a copy of one that is shown
        assert left in kept or any(same_recording(left, k) for k in kept)
