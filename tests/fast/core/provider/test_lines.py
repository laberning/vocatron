"""Stage 1: the lines of a search answer (ADR-0061)."""

import json
import math
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from vocatron.core.library.track import Track
from vocatron.core.provider.lines import (
    MAX_RESULTS,
    length_in_seconds,
    result_lines,
    to_result,
)
from vocatron.core.provider.wire import MAX_LINE, MAX_TEXT, SearchResult

ICON = "http://127.0.0.1:8377/icon.svg"


def track(
    *,
    id: str = "a" * 32,
    artist: str | None = "Ada Example",
    title: str = "Invented Song",
    duration: float | None = 200.5,
) -> Track:
    return Track(
        id=id,
        path="x.mp3",
        size=1,
        mtime_ns=1,
        artist=artist,
        title=title,
        name="x",
        duration=duration,
        tag_error=None,
    )


def result(index: int, title: str = "Invented Song") -> SearchResult:
    ident = f"{index:032d}"
    return SearchResult(id=ident, title=title, artist="A", source="Vocatron", iconUrl=ICON)


def decoded(lines: list[bytes]) -> list[list[dict[str, object]]]:
    return [json.loads(line) for line in lines]


# ---- to_result


def test_a_song_becomes_a_result_with_the_source_vocatron_and_its_length() -> None:
    found = to_result(track(), ICON)
    assert found is not None
    assert json.loads(found.model_dump_json(exclude_none=True)) == {
        "id": "a" * 32,
        "title": "Invented Song",
        "artist": "Ada Example",
        "source": "Vocatron",
        "iconUrl": ICON,
        "duration": 201,
    }


def test_no_artist_is_an_empty_artist() -> None:
    found = to_result(track(artist=None), ICON)
    assert found is not None
    assert found.artist == ""


@pytest.mark.parametrize("duration", [None, 0.0, -3.0, math.inf, math.nan])
def test_a_length_that_is_unknown_or_not_positive_is_left_out(duration: float | None) -> None:
    found = to_result(track(duration=duration), ICON)
    assert found is not None
    assert "duration" not in json.loads(found.model_dump_json(exclude_none=True))


@pytest.mark.parametrize(
    "broken",
    [
        {"title": "t" * (MAX_TEXT + 1)},
        {"artist": "a" * (MAX_TEXT + 1)},
        {"title": "ä" * (MAX_TEXT // 2 + 1)},  # the limit counts UTF-8 bytes
        {"id": ".."},
    ],
)
def test_a_song_that_breaks_a_field_limit_has_no_result(broken: dict[str, str]) -> None:
    song = track().model_copy(
        update=broken
    )  # no validation: the index may hold what the wire refuses
    assert to_result(song, ICON) is None


def test_a_song_at_the_field_limit_is_kept() -> None:
    assert to_result(track(title="t" * MAX_TEXT), ICON) is not None


# ---- result_lines


def test_no_result_gives_no_line() -> None:
    assert list(result_lines([])) == []


def test_a_few_results_make_one_line_ending_in_a_newline() -> None:
    lines = list(result_lines([result(i) for i in range(MAX_RESULTS)]))
    assert len(lines) == 1
    assert lines[0].endswith(b"\n")
    assert [r["id"] for r in json.loads(lines[0])] == [f"{i:032d}" for i in range(MAX_RESULTS)]


def test_a_result_that_alone_passes_the_limit_is_left_out() -> None:
    fat = result(1, "t" * 900)
    lines = list(result_lines([result(0), fat, result(2)], limit=700))
    assert [[r["id"] for r in line] for line in decoded(lines)] == [[f"{0:032d}", f"{2:032d}"]]


def test_the_comma_between_results_counts_towards_the_limit() -> None:
    results = [result(i) for i in range(6)]
    two = len(next(result_lines(results[:2])))
    lines = list(result_lines(results, limit=two - 1))  # one byte short of two results
    assert [len(json.loads(line)) for line in lines] == [1] * 6
    assert all(len(line) <= two - 1 for line in lines)


@pytest.mark.parametrize(
    ("duration", "seconds"),
    [
        (268.956734693877536, 269),
        (200.5, 201),
        (2.5, 3),  # halves up, not to the even number
        (200.49, 200),
        (1.0, 1),
        (0.5, 1),
        (0.49999999999999994, 1),
        (0.01, 1),
        (2.0**52 + 1, 2**52 + 1),  # adding a half first would round this one up
    ],
)
def test_a_length_goes_out_in_whole_seconds_and_never_as_zero(
    duration: float, seconds: int
) -> None:
    """The consumer prints the seconds as they come: a fraction would show as a long decimal."""
    found = to_result(track(duration=duration), ICON)
    assert found is not None
    sent = json.loads(found.model_dump_json(exclude_none=True))["duration"]
    assert type(sent) is int  # 269.0 would equal 269 but go out as a fraction
    assert sent == seconds


@given(st.floats(min_value=0, exclude_min=True, allow_nan=False, allow_infinity=False))
def test_a_length_in_seconds_is_the_nearest_whole_number_halves_up_and_at_least_one(
    duration: float,
) -> None:
    seconds = length_in_seconds(duration)
    assert type(seconds) is int
    if duration < 0.5:
        assert seconds == 1
    else:  # exact: within half a second, and a half goes up
        assert seconds - Fraction(1, 2) <= Fraction(duration) < seconds + Fraction(1, 2)


def test_the_limit_includes_the_newline() -> None:
    (line,) = result_lines([result(0)])
    exact = len(line)
    assert list(result_lines([result(0)], limit=exact)) == [line]
    assert list(result_lines([result(0)], limit=exact - 1)) == []


def test_a_batch_is_split_where_the_next_result_would_pass_the_limit() -> None:
    results = [result(i) for i in range(6)]
    one = len(next(result_lines(results[:1])))
    two = len(next(result_lines(results[:2])))
    lines = list(result_lines(results, limit=two))  # room for two
    assert [len(line) for line in lines] == [two, two, two]
    assert one < two


@given(
    sizes=st.lists(st.integers(0, 600), max_size=30),
    limit=st.integers(80, 3000),
)
def test_every_line_is_an_array_within_the_limit_and_only_the_oversized_are_lost(
    sizes: list[int], limit: int
) -> None:
    results = [result(i, "t" * n or "t") for i, n in enumerate(sizes)]
    lines = list(result_lines(results, limit=limit))
    assert all(len(line) <= limit and line.endswith(b"\n") for line in lines)
    kept = [r["id"] for line in decoded(lines) for r in line]
    alone = [len(next(result_lines([r]))) <= limit for r in results]
    assert kept == [r.id for r, fits in zip(results, alone, strict=True) if fits]  # order kept
    assert all(line.count(b"\n") == 1 for line in lines)
    assert all(len(array) >= 1 for array in decoded(lines))


@given(sizes=st.lists(st.integers(1, 400), min_size=2, max_size=20), limit=st.integers(300, 2000))
def test_a_line_is_closed_only_when_the_next_result_would_not_fit(
    sizes: list[int], limit: int
) -> None:
    results = [result(i, "t" * n) for i, n in enumerate(sizes)]
    fitting = [r for r in results if len(next(result_lines([r]))) <= limit]
    lines = list(result_lines(fitting, limit=limit))
    for line, following in zip(lines, lines[1:], strict=False):
        first = json.loads(following)[0]
        merged = (
            line[:-2]
            + b","
            + SearchResult.model_validate(first).model_dump_json(exclude_none=True).encode()
            + b"]\n"
        )
        assert len(merged) > limit  # the next result did not fit the line before it


def test_the_default_limit_is_the_protocol_limit() -> None:
    results = [result(i, "t" * 1000) for i in range(100)]
    lines = list(result_lines(results))
    assert len(lines) > 1
    assert all(len(line) <= MAX_LINE for line in lines)


def test_a_result_may_show_a_title_other_than_the_tracks_own() -> None:
    found = to_result(track(), ICON, "Invented Song (Live)")
    assert found is not None
    assert found.title == "Invented Song (Live)"
    assert found.id == track().id
