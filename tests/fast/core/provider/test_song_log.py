"""The lines the provider server logs for a song it makes."""

from typing import get_args

import pytest

from vocatron.core.provider.downloads import Failed, Finished, Result, Stopped
from vocatron.core.provider.song_log import (
    ENDED,
    PROGRESS_EVERY,
    WORK,
    end_line,
    making_line,
    progress_due,
    progress_line,
    step_line,
    work_of,
)
from vocatron.core.status import Action


def test_the_start_names_the_song_and_the_expected_time() -> None:
    assert making_line("Artist - Title", 250.0) == "making Artist - Title (about 4m 10s)"


@pytest.mark.parametrize("expected", [0.0, -1.0])
def test_the_start_leaves_out_an_expected_time_that_is_not_known(expected: float) -> None:
    assert making_line("Artist - Title", expected) == "making Artist - Title"


def test_a_short_expected_time_is_still_given() -> None:
    assert making_line("Artist - Title", 0.4) == "making Artist - Title (about 0s)"


@pytest.mark.parametrize(
    ("result", "line"),
    [
        (Finished("/media/Artist - Title.mp4"), "made Artist - Title in 3m 05s"),
        (Failed("no lyrics found"), "failed Artist - Title after 3m 05s: no lyrics found"),
        (Stopped(), "stopped Artist - Title after 3m 05s"),
    ],
)
def test_the_end_says_what_became_of_the_song_and_how_long_it_took(
    result: Result, line: str
) -> None:
    assert end_line("Artist - Title", result, 185.0) == line


def test_a_step_is_named_by_what_it_does_and_says_how_it_ended() -> None:
    sung = "separating the singing from the music"
    assert step_line("separation", "ran", 72.0) == f"  {sung}: done in 1m 12s"
    assert step_line("separation", "skipped", 72.0) == f"  {sung}: already done"
    assert (
        step_line("alignment", "failed", 5.0)
        == "  timing the words to the singing: failed after 5s"
    )
    assert step_line("render", "interrupted", 61.0) == "  making the video: stopped after 1m 01s"
    assert step_line("probe", "outdated", 0.0) == "  reading the song file: outdated after 0s"


def test_every_end_of_a_stage_but_skipped_has_its_words() -> None:
    assert set(ENDED) == set(get_args(Action)) - {"skipped"}


def test_a_stage_without_words_is_named_by_its_name() -> None:
    assert work_of("lyrics") == WORK["lyrics"] == "getting the lyrics"
    assert work_of("mastering") == "mastering"
    assert step_line("mastering", "ran", 3.0) == "  mastering: done in 3s"


def test_a_progress_line_names_the_step_the_percent_of_the_song_and_the_time_left() -> None:
    assert (
        progress_line("separation", 0.45, 130.0)
        == "  separating the singing from the music: 45 % of the song done, about 2m 10s left"
    )
    assert (
        progress_line("render", 0.0, 61.0)
        == "  making the video: 0 % of the song done, about 1m 01s left"
    )
    assert (
        progress_line("render", 0.996, 0.4)
        == "  making the video: 100 % of the song done, about 0s left"
    )


def test_a_progress_line_is_due_thirty_seconds_after_the_last_line() -> None:
    assert PROGRESS_EVERY == 30.0
    assert not progress_due(100.0, 129.9)
    assert progress_due(100.0, 130.0)
    assert progress_due(100.0, 500.0)
