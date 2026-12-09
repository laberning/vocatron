"""Stage 1: the rules of a provider download, one example for each row (ADR-0061)."""

import math
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from vocatron.core.provider.downloads import (
    CheckTrack,
    Download,
    Emit,
    Enqueue,
    Facts,
    Failed,
    Fetch,
    Finished,
    Sent,
    Stopped,
    Withdraw,
    Work,
    clamp_eta,
    clamp_progress,
    cut_text,
    estimated,
    held_for,
    in_stream,
    needs_its_track,
    on_cancel,
    on_fetch,
    on_progress,
    on_result,
    on_wait,
    parse_since,
    request_id,
    thin,
    to_event,
)
from vocatron.core.provider.line import Entry, Line, cancel, enqueue, start_next
from vocatron.core.provider.wire import DownloadState

ICON = "http://localhost:8080/icon.svg"


def fetch(timestamp: float = 100, meta: dict[str, Any] | None = None, **changes: Any) -> Fetch:
    values: dict[str, Any] = {
        "consumer": "c1",
        "item": "song",
        "title": "Silver Rain",
        "artist": "Ada",
        "timestamp": timestamp,
        "meta": meta,
    }
    return Fetch.model_validate(values | changes)


def download(status: str = "pending", **changes: Any) -> Download:
    values: dict[str, Any] = {
        "consumer": "c1",
        "item": "song",
        "status": status,
        "timestamp": 50,
        "meta": {"old": 1},
        "title": "Old Title",
        "artist": "Old Artist",
    }
    if status == "complete":
        values |= {"progress": 1, "path": "/music/a.mp4"}
    if status == "error":
        values |= {"progress": 0.4, "error": "broke"}
    if status == "downloading":
        values |= {"progress": 0.4, "eta": 30}
    if status == "canceled":
        values |= {"progress": 0.2}
    return Download.model_validate(values | changes)


def emitted(effects: tuple[Any, ...]) -> list[Download]:
    return [e.download for e in effects if isinstance(e, Emit)]


# --- fetch: starts a new download ---------------------------------------------------------------


def test_a_fetch_without_a_download_starts_a_pending_one_and_queues_the_song() -> None:
    new, effects = on_fetch(None, Facts(), fetch(100, {"u": 1}))
    assert (new.status, new.progress, new.eta) == ("pending", 0, None)
    assert (new.timestamp, new.meta, new.title, new.artist) == (100, {"u": 1}, "Silver Rain", "Ada")
    assert effects == (Enqueue(request_id("c1", "song"), "song"), Emit(new))


@pytest.mark.parametrize("status", ["canceled", "error"])
def test_a_fetch_after_cancel_or_error_starts_a_new_download(status: str) -> None:
    new, effects = on_fetch(download(status), Facts(), fetch(100))
    assert (new.status, new.progress, new.timestamp, new.meta) == ("pending", 0, 100, None)
    assert new.path is None
    assert new.error is None
    assert any(isinstance(e, Enqueue) for e in effects)
    assert emitted(effects) == [new]


def test_a_complete_download_with_its_track_gone_starts_anew() -> None:
    new, effects = on_fetch(download("complete"), Facts(track_in_place=False), fetch(100))
    assert (new.status, new.progress, new.path, new.timestamp) == ("pending", 0, None, 100)
    assert effects == (Enqueue(request_id("c1", "song"), "song"), Emit(new))


@pytest.mark.parametrize("status", ["pending", "downloading"])
def test_a_download_without_work_behind_it_starts_anew(status: str) -> None:
    new, effects = on_fetch(download(status), Facts(own_work=False), fetch(100))
    assert (new.status, new.progress, new.meta, new.timestamp) == ("pending", 0, None, 100)
    assert any(isinstance(e, Enqueue) for e in effects)


def test_a_new_download_takes_the_state_of_work_that_runs_for_the_song() -> None:
    facts = Facts(song_work=Work(running=True, progress=0.3, seconds_left=49))
    new, effects = on_fetch(None, facts, fetch())
    assert (new.status, new.progress, new.eta) == ("downloading", 0.3, 49)
    assert any(isinstance(e, Enqueue) for e in effects)  # it still joins the work in the line


def test_a_new_download_for_a_song_that_waits_is_pending_with_the_wait() -> None:
    new, _ = on_fetch(None, Facts(song_work=Work(running=False, seconds_left=120)), fetch())
    assert (new.status, new.progress, new.eta) == ("pending", 0, 120)


def test_work_that_waits_gives_progress_zero_whatever_it_says() -> None:
    new, _ = on_fetch(None, Facts(song_work=Work(running=False, progress=0.5)), fetch())
    assert (new.status, new.progress) == ("pending", 0)


def test_the_work_state_is_cut_to_what_the_wire_allows() -> None:
    work = Work(running=True, progress=7, seconds_left=10**9)
    new, _ = on_fetch(None, Facts(song_work=work), fetch())
    assert (new.progress, new.eta) == (1, 86400)


# --- fetch: keeps the work -------------------------------------------------------------------


@pytest.mark.parametrize("status", ["pending", "downloading"])
def test_a_repeat_fetch_with_work_replaces_timestamp_and_meta_and_emits_the_state(
    status: str,
) -> None:
    before = download(status)
    new, effects = on_fetch(before, Facts(own_work=True), fetch(200, {"new": 2}))
    assert new == before.model_copy(update={"timestamp": 200, "meta": {"new": 2}})
    assert effects == (Emit(new),)  # nothing is queued again


def test_a_repeat_fetch_without_meta_removes_it() -> None:
    new, effects = on_fetch(download("downloading"), Facts(own_work=True), fetch(200, None))
    assert new.meta is None
    assert effects == (Emit(new),)


def test_a_repeat_fetch_of_a_complete_download_with_its_track_emits_it_again() -> None:
    before = download("complete")
    new, effects = on_fetch(before, Facts(track_in_place=True), fetch(200, None))
    assert new == before.model_copy(update={"timestamp": 200, "meta": None})
    assert effects == (Emit(new),)


def test_a_complete_download_asks_for_the_file_check_before_anything_else() -> None:
    before = download("complete")
    new, effects = on_fetch(before, Facts(), fetch(200))
    assert (new, effects) == (before, (CheckTrack(),))  # nothing changed, nothing emitted


def test_work_of_other_consumers_does_not_keep_a_download_that_has_none() -> None:
    work = Work(running=True, progress=0.5)
    new, effects = on_fetch(download("pending"), Facts(own_work=False, song_work=work), fetch())
    assert new.status == "downloading"  # started anew, in the state of the shared work
    assert any(isinstance(e, Enqueue) for e in effects)


def test_the_title_stays_with_a_download_that_goes_on() -> None:
    new, _ = on_fetch(download("pending"), Facts(own_work=True), fetch(title="Other"))
    assert (new.title, new.artist) == ("Old Title", "Old Artist")


# --- cancel -------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["pending", "downloading"])
def test_a_cancel_ends_an_unfinished_download_and_keeps_the_progress(status: str) -> None:
    before = download(status)
    new, effects = on_cancel(before)
    assert (new.status, new.progress, new.eta, new.timestamp) == (
        "canceled",
        before.progress,
        None,
        before.timestamp,
    )
    assert effects == (Withdraw(request_id("c1", "song")), Emit(new))


def test_the_work_is_not_stopped_while_another_consumer_waits_for_it() -> None:
    # The cancel withdraws only its own request; the line keeps the song for the other one.
    _, effects = on_cancel(download("downloading"))
    (withdraw,) = (e for e in effects if isinstance(e, Withdraw))
    line = enqueue(enqueue(Line(), withdraw.request, "song"), request_id("c2", "song"), "song")
    line, _ = start_next(line)
    after = cancel(line, withdraw.request)
    assert not after.stop
    assert after.line.running == Entry("song", (request_id("c2", "song"),))
    assert cancel(after.line, request_id("c2", "song")).stop  # the last one stops it


def test_a_cancel_whose_request_was_lost_in_a_restart_stops_nobody_elses_work() -> None:
    _, effects = on_cancel(download("pending"))
    (withdraw,) = (e for e in effects if isinstance(e, Withdraw))
    line, _ = start_next(enqueue(Line(), request_id("c2", "song"), "song"))
    after = cancel(line, withdraw.request)
    assert (after.line, after.stop) == (line, False)


@pytest.mark.parametrize("status", ["complete", "error", "canceled"])
def test_a_cancel_of_a_finished_download_changes_nothing_and_emits_it_again(status: str) -> None:
    before = download(status)
    new, effects = on_cancel(before)
    assert new == before
    assert effects == (Emit(before),)


# --- progress, wait and result ------------------------------------------------------------------


def test_the_first_progress_makes_a_pending_download_downloading() -> None:
    new, effects = on_progress(download("pending"), 0.0, 90)
    assert (new.status, new.progress, new.eta) == ("downloading", 0, 90)
    assert effects == (Emit(new),)


def test_progress_never_falls_and_is_cut_to_zero_and_one() -> None:
    before = download("downloading", progress=0.6)
    assert on_progress(before, 0.2, 30).download.progress == 0.6
    assert on_progress(before, 7, 30).download.progress == 1
    assert on_progress(before, math.nan, 30).download.progress == 0.6
    assert on_progress(before, -3, 30).download.progress == 0.6


def test_progress_that_changes_nothing_gives_no_event() -> None:
    before = download("downloading", progress=0.6, eta=30)
    assert on_progress(before, 0.6, 30) == (before, ())
    assert on_progress(before, 0.6, 31).effects == (Emit(before.model_copy(update={"eta": 31})),)


@pytest.mark.parametrize("status", ["complete", "error", "canceled"])
def test_progress_does_not_touch_a_finished_download(status: str) -> None:
    before = download(status)
    assert on_progress(before, 0.9, 1) == (before, ())
    assert on_wait(before, 5) == (before, ())
    assert on_result(before, Finished("/x/a.mp4")) == (before, ())
    assert on_result(before, Failed("late")) == (before, ())


def test_the_wait_of_a_pending_download_is_updated_and_emitted_when_it_changes() -> None:
    before = download("pending", eta=10)
    new, effects = on_wait(before, 25)
    assert (new.eta, new.status, new.progress) == (25, "pending", 0)
    assert effects == (Emit(new),)
    assert on_wait(new, 25) == (new, ())
    assert on_wait(download("downloading"), 5).effects == ()  # progress carries its time
    assert on_wait(new, None).download.eta is None


def test_a_result_completes_with_progress_one_and_the_path() -> None:
    new, effects = on_result(download("downloading"), Finished("/music/Ada - Silver Rain.mp4"))
    assert (new.status, new.progress, new.path, new.eta) == (
        "complete",
        1,
        "/music/Ada - Silver Rain.mp4",
        None,
    )
    assert effects == (Emit(new),)


def test_a_pending_download_can_complete_at_once() -> None:
    assert on_result(download("pending"), Finished("/m/a.mp4")).download.status == "complete"


def test_a_failure_keeps_the_last_progress_and_a_message_of_at_most_1024_bytes() -> None:
    new, effects = on_result(download("downloading", progress=0.7), Failed("é" * 700))
    assert (new.status, new.progress, new.eta, new.path) == ("error", 0.7, None, None)
    assert new.error is not None
    assert len(new.error.encode()) <= 1024
    assert new.error == "é" * 512
    assert effects == (Emit(new),)


def test_a_failure_without_a_message_still_says_something() -> None:
    assert on_result(download("pending"), Failed("")).download.error


def test_a_path_that_is_not_absolute_is_refused() -> None:
    with pytest.raises(ValidationError):
        on_result(download("pending"), Finished("relative/a.mp4"))


def test_a_stopped_work_changes_nothing() -> None:
    for status in ("pending", "downloading"):
        before = download(status)
        assert on_result(before, Stopped()) == (before, ())


def test_text_is_cut_on_a_character_boundary() -> None:
    assert cut_text("abc", 2) == "ab"
    assert cut_text("aé", 2) == "a"  # the second byte of é would be half a character
    assert cut_text("aé", 3) == "aé"
    assert len(cut_text("x" * 2000).encode()) == 1024


def test_the_numbers_of_the_work_are_cut_to_range() -> None:
    assert (clamp_progress(-1), clamp_progress(0.5), clamp_progress(2)) == (0, 0.5, 1)
    assert clamp_progress(math.nan) == 0
    assert (clamp_eta(-1), clamp_eta(5), clamp_eta(1e9), clamp_eta(math.inf)) == (
        0,
        5,
        86400,
        86400,
    )
    assert clamp_eta(None) is None
    assert clamp_eta(math.nan) is None


# --- the model, the event and the stream ----------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "pending", "progress": 0.1},
        {"status": "complete", "progress": 0.9, "path": "/a"},
        {"status": "complete", "progress": 1},
        {"status": "downloading", "path": "/a"},
        {"status": "error"},
        {"status": "downloading", "error": "x"},
        {"status": "canceled", "eta": 5},
        {"status": "downloading", "eta": 86401},
        {"status": "downloading", "eta": -1},
        {"status": "downloading", "progress": 1.5},
        {"status": "downloading", "progress": -0.1},
    ],
)
def test_a_download_that_breaks_what_its_status_promises_is_refused(
    changes: dict[str, Any],
) -> None:
    base = {"consumer": "c", "item": "i", "timestamp": 1, "title": "T", "artist": ""}
    with pytest.raises(ValidationError):
        Download.model_validate(base | changes)


def test_the_event_carries_the_stored_fields_and_the_source_vocatron() -> None:
    event = to_event(download("downloading", meta={"u": 1}), ICON)
    assert event == DownloadState(
        id="song",
        status="downloading",
        progress=0.4,
        eta=30,
        timestamp=50,
        title="Old Title",
        artist="Old Artist",
        source="Vocatron",
        iconUrl=ICON,
        meta={"u": 1},
    )
    done = to_event(download("complete"), ICON)
    assert (done.path, done.progress, done.eta, done.error) == ("/music/a.mp4", 1, None, None)
    failed = to_event(download("error"), ICON)
    assert (failed.error, failed.progress, failed.path) == ("broke", 0.4, None)
    assert to_event(download("canceled"), ICON).eta is None


@pytest.mark.parametrize(
    ("timestamp", "since", "shown"),
    [(5, None, True), (5, 5, True), (5, 4.9, True), (5, 5.1, False), (0, 0, True), (5, -3, True)],
)
def test_a_stream_shows_the_downloads_with_a_timestamp_from_since_on(
    timestamp: float, since: float | None, shown: bool
) -> None:
    assert in_stream(download(timestamp=timestamp), since) is shown


@pytest.mark.parametrize(
    ("status", "needs"),
    [
        ("pending", False),
        ("downloading", False),
        ("complete", True),
        ("error", False),
        ("canceled", False),
    ],
)
def test_only_a_complete_download_is_shown_in_a_snapshot_only_while_its_track_is_there(
    status: str, needs: bool
) -> None:
    assert needs_its_track(download(status)) is needs


@pytest.mark.parametrize(
    ("text", "since"),
    [
        ("100", 100),
        ("1700000000.5", 1700000000.5),
        ("-3", -3),
        (" 7 ", 7),
        ("+2", 2),
        (".5", 0.5),
        ("5.", 5),
        ("1e3", 1000),
        ("1E-1", 0.1),
        (None, None),
        ("", None),
        ("  ", None),
        ("abc", None),
        ("nan", None),
        ("inf", None),
        ("-Infinity", None),
        ("1e999", None),
        ("1_000", None),
        ("0x10", None),
        ("12abc", None),
        ("١٢", None),
    ],
)
def test_since_filters_only_when_it_is_a_finite_decimal_number(
    text: str | None, since: float | None
) -> None:
    assert parse_since(text) == since


def test_progress_events_pass_once_a_second_and_a_new_status_always() -> None:
    now = download("downloading")
    assert thin(None, 0, now)
    assert not thin(Sent("downloading", 10.0), 10.5, now)
    assert not thin(Sent("downloading", 10.0), 10.999, now)
    assert thin(Sent("downloading", 10.0), 11.0, now)
    assert thin(Sent("pending", 10.0), 10.1, now)  # a change of status
    assert thin(Sent("downloading", 10.0), 9.0, now)  # a clock that went back
    assert thin(Sent("downloading", 10.0), 10.5, download("complete"))


def test_two_consumers_and_two_items_never_share_a_request_id() -> None:
    assert request_id("ab", "c") != request_id("a", "bc")
    assert request_id("a", "b") != request_id("a", "c")


# --- the estimate of the moment and the held-back event ------------------------------------------


@pytest.mark.parametrize("status", ["pending", "downloading"])
def test_an_event_carries_the_estimate_of_the_moment_not_the_stored_one(status: str) -> None:
    stored = download(status, eta=999)
    assert estimated(stored, 42).eta == 42
    assert estimated(stored, None).eta is None  # nothing is known: say nothing (after a restart)
    assert estimated(stored, 10**9).eta == 86400  # cut to what the wire allows
    assert estimated(stored, 42).progress == stored.progress


@pytest.mark.parametrize("status", ["complete", "error", "canceled"])
def test_a_finished_download_has_no_estimate_to_send(status: str) -> None:
    assert estimated(download(status), 42) == download(status)


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [(0.0, 1.0), (0.25, 0.75), (0.999, 0.001), (1.0, 0.0), (5.0, 0.0), (-3.0, 0.0)],
)
def test_a_held_back_event_waits_for_the_rest_of_the_second(
    elapsed: float, expected: float
) -> None:
    assert held_for(Sent("downloading", 10.0), 10.0 + elapsed) == pytest.approx(expected)


@given(st.integers(0, 100), st.integers(-80, 80))
def test_the_held_back_event_passes_thinning_once_its_time_has_come(at: int, step: int) -> None:
    previous = Sent("downloading", float(at))
    now = at + step / 16  # sixteenths are exact in binary, so the sums below do not round
    later = now + held_for(previous, now)
    assert thin(previous, later, download("downloading"))
    if 0 <= step / 16 < 1:  # held back: the moment before it is still too early
        assert not thin(previous, later - 1 / 1024, download("downloading"))
