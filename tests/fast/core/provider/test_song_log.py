"""The lines the provider server logs for a song it makes."""

import pytest

from vocatron.core.provider.downloads import Failed, Finished, Result, Stopped
from vocatron.core.provider.song_log import end_line, making_line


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
