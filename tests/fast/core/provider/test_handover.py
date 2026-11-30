"""Stage 1: the hand-over names and rules (ADR-0060)."""

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from vocatron.core.library.track import Track, item_id
from vocatron.core.names import safe_name
from vocatron.core.provider.handover import (
    HandedOver,
    consumer_view,
    handover_name,
    handover_problem,
    made_before,
    temporary_name,
)

TRACK = Track(
    id=item_id("a.mp3"),
    path="a.mp3",
    size=10,
    mtime_ns=20,
    artist="Artist",
    title="Title",
    name="Artist - Title",
    duration=1.0,
    tag_error=None,
)
RECORD = HandedOver(id=TRACK.id, file="Artist - Title.mp4", size=10, mtime_ns=20, status="ok")


def test_the_track_is_named_after_the_song() -> None:
    assert handover_name("Artist - Title") == "Artist - Title.mp4"


def test_the_temporary_name_is_hidden_and_has_no_media_suffix() -> None:
    name = temporary_name("Artist - Title.mp4")
    assert name.startswith(".") and not name.endswith((".mp4", ".mp3", ".m4a", ".mkv"))
    assert name != "Artist - Title.mp4"
    assert len(temporary_name(handover_name(safe_name("x" * 500))).encode()) <= 255


def test_the_path_is_the_file_in_the_hand_over_folder_unless_a_consumer_path_is_set() -> None:
    handover = Path("/media/karaoke")
    file = handover / "Artist - Title.mp4"
    assert consumer_view(file, handover, None) == file
    assert consumer_view(file, handover, Path("/data/media")) == Path(
        "/data/media/Artist - Title.mp4"
    )
    assert consumer_view(handover / "sub" / "x.mp4", handover, Path("/c")) == Path("/c/sub/x.mp4")
    with pytest.raises(ValueError, match="not in the subpath"):
        consumer_view(Path("/elsewhere/x.mp4"), handover, Path("/c"))


@pytest.mark.parametrize(
    ("handover", "named"),
    [
        ("/music", "music"),
        ("/music/karaoke-out", "music"),
        ("/music/a/b", "music"),
        ("/music/karaoke", "music"),
        ("/out", "output"),
        ("/out/deeper", "output"),
    ],
)
def test_a_hand_over_folder_inside_the_music_or_output_folder_is_refused(
    handover: str, named: str
) -> None:
    problem = handover_problem(Path(handover), Path("/music"), Path("/out"))
    assert problem is not None and f"inside the {named} folder" in problem


@pytest.mark.parametrize(
    ("handover", "music", "output", "named"),
    [
        ("/", "/music", "/out", "music"),
        ("/media", "/media/music", "/out", "music"),
        ("/media", "/music", "/media/karaoke", "output"),
        ("/data", "/music", "/data/a/b/out", "output"),
    ],
)
def test_a_hand_over_folder_that_contains_the_music_or_output_folder_is_refused(
    handover: str, music: str, output: str, named: str
) -> None:
    problem = handover_problem(Path(handover), Path(music), Path(output))
    assert problem == f"the hand-over folder {handover} must not contain the {named} folder " + (
        music if named == "music" else output
    )


def test_the_messages_name_both_folders() -> None:
    assert handover_problem(Path("/music/x"), Path("/music"), Path("/out")) == (
        "the hand-over folder /music/x must not be inside the music folder /music"
    )
    assert handover_problem(Path("/out"), Path("/music"), Path("/out")) == (
        "the hand-over folder /out must not be inside the output folder /out"
    )


@pytest.mark.parametrize("handover", ["/media/karaoke", "/musical", "/music2/x", "/outer", "/mu"])
def test_other_folders_are_fine(handover: str) -> None:
    assert handover_problem(Path(handover), Path("/music"), Path("/out")) is None


FOLDERS = st.lists(st.sampled_from(["a", "b", "ab"]), max_size=3).map(
    lambda parts: Path("/", *parts)
)


@given(FOLDERS, FOLDERS, FOLDERS)
def test_any_overlap_in_either_direction_is_refused_and_named(
    handover: Path, music: Path, output: Path
) -> None:
    problem = handover_problem(handover, music, output)
    overlaps = [
        (what, folder, direction)
        for folder, what in ((music, "music"), (output, "output"))
        for direction, hit in (
            ("be inside", handover.is_relative_to(folder)),
            ("contain", folder.is_relative_to(handover)),
        )
        if hit
    ]
    if not overlaps:
        assert problem is None
    else:
        what, folder, direction = overlaps[0]  # the music folder first, "inside" before "contain"
        assert problem == (
            f"the hand-over folder {handover} must not {direction} the {what} folder {folder}"
        )
    # The answer does not depend on which side the two other folders are given.
    assert (handover_problem(handover, output, music) is None) == (problem is None)


def test_a_song_is_made_before_when_everything_is_as_it_was() -> None:
    assert made_before(RECORD, TRACK, track_exists=True)


@pytest.mark.parametrize(
    "changes",
    [{"size": 11}, {"mtime_ns": 21}, {"id": "other"}],
)
def test_a_changed_audio_file_makes_the_song_again(changes: dict[str, int | str]) -> None:
    assert not made_before(RECORD.model_copy(update=changes), TRACK, track_exists=True)


def test_no_record_or_a_missing_track_makes_the_song_again() -> None:
    assert not made_before(None, TRACK, track_exists=True)
    assert not made_before(RECORD, TRACK, track_exists=False)
