"""Stage 1: fetch, cancel, the worker and the snapshot of the downloads, on fakes (ADR-0060, 0061).

The service is driven by hand: the tests call ``work_next(wait=False)`` where the worker thread
would, and fire the timers of held-back events themselves, so nothing waits for time to pass.
A song is made by the real stages with fake engines; a hook of a fake engine (``during``) lets a
test act while the song runs.
"""

import asyncio
import random
import threading
from collections.abc import Callable
from contextlib import closing

import pytest

from fakes.library import InMemoryIndex
from fakes.provider import (
    ALPHA,
    BETA,
    HANDOVER,
    MUSIC,
    OTHER,
    OTHER_ID,
    SONG_ID,
    Party,
    fetch,
    snapshot,
    stored,
    work,
    world_of,
)
from fakes.songs import FakeWorld
from vocatron.core.library.track import item_id
from vocatron.core.provider.downloads import Download
from vocatron.core.provider.wire import FetchRequest
from vocatron.core.report import WORK
from vocatron.core.song import Tags
from vocatron.engines.protocols import LibraryError, SeparationRequest
from vocatron.provider import service
from vocatron.stages.registry import STAGES

TRACK = str(HANDOVER / "Artist - Title.mp4")


SUNG = WORK["separation"]


def canceller(party: Party, consumer: str) -> Callable[[object], None]:
    """Return a hook for a fake engine that cancels the download of ``consumer`` while it works."""

    def cancel(_request: object) -> None:
        party.service.cancel(consumer, SONG_ID)

    return cancel


# ---- fetch and the work


def test_a_fetch_is_pending_then_downloading_then_complete_with_the_track_in_the_handover_folder(
    world: FakeWorld,
) -> None:
    party = Party(world)
    assert fetch(party, meta={"user": 7})
    first = party.hub.of(ALPHA)[0]
    assert (first.status, first.progress, first.timestamp, first.meta) == (
        "pending",
        0,
        100,
        {"user": 7},
    )
    assert first.eta is not None and first.eta > 0  # the expected time of the song
    assert work(party)
    states = party.hub.states(ALPHA)
    assert states[0] == "pending" and states[-1] == "complete"
    assert set(states[1:-1]) <= {"downloading"} and "downloading" in states
    last = party.hub.of(ALPHA)[-1]
    assert (last.progress, last.path, last.eta, last.meta) == (1, TRACK, None, {"user": 7})
    assert world.store.kind(HANDOVER / "Artist - Title.mp4") == "file"
    assert stored(party) == last.model_copy(update={"eta": None})
    assert not work(party)  # nothing left


@pytest.mark.parametrize(
    ("consumer_path", "seen"),
    [
        ("/mnt/party", "/mnt/party/Artist - Title.mp4"),
        ("D:\\Party\\", "D:\\Party\\Artist - Title.mp4"),
        ("\\\\nas\\party", "\\\\nas\\party\\Artist - Title.mp4"),
    ],
)
def test_the_path_is_the_one_the_party_server_sees(
    world: FakeWorld, consumer_path: str, seen: str
) -> None:
    party = Party(world, consumer_path=consumer_path)
    fetch(party)
    work(party)
    assert party.hub.of(ALPHA)[-1].path == seen
    assert party.hub.of(ALPHA)[-1].status == "complete"


def test_progress_rises_with_an_expected_time_that_falls_and_is_sent_at_most_once_a_second(
    world: FakeWorld,
) -> None:
    party = Party(world)
    world.separator.during = lambda _request: world.clock.wait(1.5)
    world.renderer.during = lambda _request: world.clock.wait(1.5)
    fetch(party)
    work(party)
    running = [d for d in party.hub.of(ALPHA) if d.status == "downloading"]
    assert len(running) >= 2
    assert [d.progress for d in running] == sorted(d.progress for d in running)
    assert running[-1].progress > running[0].progress
    etas = [d.eta for d in running if d.eta is not None]
    assert len(etas) == len(running)
    assert etas == sorted(etas, reverse=True)
    times = [
        t
        for t, d in zip(party.hub.times, party.hub.events, strict=True)
        if d.status == "downloading"
    ]
    assert all(b - a >= 1.0 for a, b in zip(times, times[1:], strict=False))


def test_a_progress_event_that_is_held_back_is_sent_when_its_second_is_over(
    world: FakeWorld,
) -> None:
    party = Party(world)
    seen: list[int] = []

    def later(_request: object) -> None:
        world.clock.wait(0.2)  # a stage ends and the next one starts within the second

    def flush(_request: object) -> None:
        later(_request)
        seen.append(len(party.hub.events))
        world.clock.wait(2.0)
        party.later.fire()  # the timer of the held-back event
        seen.append(len(party.hub.events))

    world.separator.during = later
    world.renderer.during = flush
    fetch(party)
    work(party)
    assert len(party.later.calls) >= 1
    assert seen[1] == seen[0] + 1  # the held-back state was sent by the timer
    flushed = party.hub.events[seen[0]]
    assert flushed.status == "downloading" and flushed.progress > 0
    assert party.hub.states(ALPHA)[-1] == "complete"  # and the song went on to the end


def test_a_timer_that_fires_after_the_song_ended_sends_nothing(world: FakeWorld) -> None:
    party = Party(world)
    fetch(party)
    work(party)
    sent = len(party.hub.events)
    for index in range(len(party.later.calls)):
        party.later.fire(index)
    assert len(party.hub.events) == sent


def test_one_timer_holds_the_latest_state_however_many_events_are_held_back(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party)
    work(party)
    assert len(party.later.calls) <= 1  # no clock moved: everything after the first was held


def test_a_song_that_fails_ends_as_error_with_the_message_of_its_status(world: FakeWorld) -> None:
    world.add_song(MUSIC / "b.mp3", tags=None)
    party = Party(world, "b.mp3")
    fetch(party, item=item_id("b.mp3"))
    work(party)
    last = party.hub.of(ALPHA)[-1]
    assert last.status == "error" and last.error and "not audio" in last.error
    assert last.eta is None and last.path is None
    assert world.store.kind(HANDOVER / "b.mp4") is None


def test_a_song_that_needs_review_completes(world: FakeWorld) -> None:
    world.add_song(MUSIC / "b.mp3", tags=Tags("B", "No length", None))
    party = Party(world, "b.mp3")
    fetch(party, item=item_id("b.mp3"))
    work(party)
    last = party.hub.of(ALPHA)[-1]
    assert last.status == "complete" and last.path == str(HANDOVER / "B - No length.mp4")


def test_an_unexpected_error_in_the_stages_fails_the_download_and_the_worker_goes_on(
    world: FakeWorld,
) -> None:
    party = Party(world, SONG_NAME, OTHER)
    boom = RuntimeError("the disk caught fire")

    def broken(_request: object) -> None:
        raise boom

    world.separator.during = broken
    fetch(party, item=SONG_ID)
    fetch(party, item=OTHER_ID)
    assert work(party)
    assert party.hub.of(ALPHA, SONG_ID)[-1].status == "error"
    assert "disk caught fire" in (party.hub.of(ALPHA, SONG_ID)[-1].error or "")
    world.separator.during = None
    assert work(party)  # the next song is made
    assert party.hub.of(ALPHA, OTHER_ID)[-1].status == "complete"


def test_a_song_that_is_made_is_logged_with_its_start_its_stages_and_its_end(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party)
    assert party.log == []  # a request alone is not logged
    assert work(party)
    assert party.log[0].startswith("making Artist - Title (about ")
    steps = party.log[1:-1]
    made = [stage.name for stage in STAGES if stage.name != "cdg"]  # no CD+G is made: no line
    assert [line.split(": ")[0] for line in steps] == [f"  {WORK[name]}" for name in made]
    assert all(": done in " in line for line in steps)
    assert party.log[-1].startswith("made Artist - Title in ")
    assert party.troubles == []  # every line is the story of the song
    logged = len(party.log)
    fetch(party, consumer=BETA)  # the track is there: complete without a stage
    assert work(party)
    assert party.hub.states(BETA)[-1] == "complete"
    assert len(party.log) == logged  # so nothing was made and nothing is logged


def test_every_stage_has_its_words_for_the_log() -> None:
    assert list(WORK) == [stage.name for stage in STAGES]


def test_the_step_that_makes_cd_g_is_logged_when_cd_g_is_made(world: FakeWorld) -> None:
    class WithCdg(Party):
        outputs = ("mp4", "cdg")

    party = WithCdg(world)
    world.renderer.during = lambda _request: world.clock.wait(40)  # a line is due after it
    fetch(party)
    assert work(party)
    assert party.log[-2].startswith("  making CD+G: done in ")
    assert party.troubles == []
    plain = Party(FakeWorld())
    plain.world.renderer.during = lambda _request: plain.world.clock.wait(40)
    fetch(plain)
    assert work(plain)
    assert not [line for line in plain.log if "CD+G" in line]  # also no progress line for it
    assert plain.log[-2].startswith("  making video: done in ")


def test_a_stage_that_takes_long_logs_how_far_the_song_is_every_thirty_seconds(
    world: FakeWorld,
) -> None:
    party = Party(world)
    world.separator.during = lambda _request: world.clock.wait(40)  # one line is due
    world.renderer.during = lambda _request: world.clock.wait(20)  # 20 s after it: none
    fetch(party)
    assert work(party)
    progress = [line for line in party.log if " % of the song done, about " in line]
    assert len(progress) == 1
    # After its 40 s the fake separator reports only that it is through, which is not logged
    # (its own line follows), so the line that is due comes with the next stage that works.
    assert progress[0].startswith("  finding tempo: ") and progress[0].endswith(" left")
    assert 0 < int(progress[0].split(": ")[1].split(" %")[0]) < 100
    assert party.log.index(progress[0]) == party.log.index(f"  {SUNG}: done in 40s") + 1
    assert party.troubles == []


def test_a_stage_that_reports_progress_while_it_works_logs_it_thirty_seconds_apart(
    world: FakeWorld,
) -> None:
    party = Party(world)

    def separate(request: SeparationRequest) -> None:
        world.clock.wait(31)
        request.watch.progress(0.6)  # due: 31 s after the start
        world.clock.wait(29)
        request.watch.progress(0.7)  # 29 s after the last line: not due
        world.clock.wait(1)
        request.watch.progress(0.8)  # due: 30 s after the last line

    world.separator.during = separate
    fetch(party)
    assert work(party)
    progress = [line for line in party.log if " % of the song done, about " in line]
    assert len(progress) == 2
    assert all(line.startswith(f"  {SUNG}: ") for line in progress)
    first, second = (int(line.split(": ")[1].split(" %")[0]) for line in progress)
    assert 0 < first < second < 100
    assert party.log.index(progress[1]) + 1 == party.log.index(f"  {SUNG}: done in 1m 01s")
    assert party.troubles == []


def test_a_song_whose_stages_are_quick_logs_no_progress_line(world: FakeWorld) -> None:
    party = Party(world)
    world.separator.during = lambda _request: world.clock.wait(29)
    fetch(party)
    assert work(party)
    assert not [line for line in party.log if " % of the song done, about " in line]


def test_a_song_that_fails_or_is_stopped_is_logged_with_its_end(world: FakeWorld) -> None:
    party = Party(world, SONG_NAME, OTHER)

    def broken(_request: object) -> None:
        raise OSError("disk caught fire")

    world.separator.during = broken
    fetch(party, item=SONG_ID)
    assert work(party)
    assert party.log[-1].startswith("failed Artist - Title after ")
    assert "disk caught fire" in party.log[-1]

    def cancel(_request: object) -> None:
        party.service.cancel(ALPHA, OTHER_ID)

    world.separator.during = cancel
    fetch(party, item=OTHER_ID)
    assert work(party)
    assert party.log[-1].startswith("stopped Artist - Title (2) after ")
    assert party.troubles == []  # a failure of a song is its story, not a trouble of the server


def test_a_song_that_is_asked_for_again_after_a_stop_logs_the_stages_it_skips(
    world: FakeWorld,
) -> None:
    party = Party(world)
    world.separator.during = canceller(party, ALPHA)
    fetch(party)
    assert work(party)
    assert party.log[-1].startswith("stopped Artist - Title after ")
    world.separator.during = None
    first = len(party.log)
    fetch(party, timestamp=101)
    assert work(party)
    again = party.log[first:]
    assert again[0].startswith("making Artist - Title")
    assert again[1:4] == [
        f"  {WORK[name]}: already done" for name in ("probe", "lyrics", "separation")
    ]
    assert all(": done in " in line for line in again[4:-1])
    assert again[-1].startswith("made Artist - Title in ")
    assert party.troubles == []


def test_an_error_that_escapes_make_requested_fails_the_download_and_is_logged(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world, SONG_NAME, OTHER)

    def broken(*_args: object, **_kwargs: object) -> object:
        raise OSError("the hand-over disk is gone")

    monkeypatch.setattr(service, "make_requested", broken)
    fetch(party, item=SONG_ID)
    fetch(party, item=OTHER_ID)
    assert work(party)
    last = party.hub.of(ALPHA, SONG_ID)[-1]
    assert last.status == "error" and last.error == "the hand-over disk is gone"
    assert party.log == ["failed Artist - Title after 0s: the hand-over disk is gone"]
    monkeypatch.undo()
    assert work(party)  # the worker goes on with the next song
    assert party.hub.of(ALPHA, OTHER_ID)[-1].status == "complete"


SONG_NAME = "Artist - Title.mp3"


def test_songs_are_made_one_at_a_time_in_the_order_of_the_requests(world: FakeWorld) -> None:
    party = Party(world, SONG_NAME, OTHER)
    fetch(party, item=OTHER_ID)
    fetch(party, ALPHA, SONG_ID)
    assert work(party) and party.hub.states(ALPHA, OTHER_ID)[-1] == "complete"
    assert party.hub.states(ALPHA, SONG_ID)[-1] == "pending"
    assert work(party) and party.hub.states(ALPHA, SONG_ID)[-1] == "complete"
    assert not work(party)


def test_the_expected_time_of_a_waiting_song_includes_the_songs_before_it(
    world: FakeWorld,
) -> None:
    party = Party(world, SONG_NAME, OTHER)
    fetch(party, ALPHA, SONG_ID)
    fetch(party, BETA, OTHER_ID)
    first, second = party.hub.of(ALPHA)[0], party.hub.of(BETA)[0]
    assert first.eta is not None and second.eta is not None
    assert second.eta > first.eta
    waiting = {d.item: d.eta for d in snapshot(party, BETA)}
    assert waiting[OTHER_ID] == pytest.approx(second.eta)


# ---- a repeat fetch


def test_a_repeat_fetch_replaces_timestamp_and_meta_and_sends_the_state_again(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party, timestamp=100, meta={"a": 1})
    fetch(party, timestamp=200, meta={"b": 2})
    again = party.hub.of(ALPHA)[-1]
    assert (again.status, again.timestamp, again.meta) == ("pending", 200, {"b": 2})
    fetch(party, timestamp=300)  # without meta: it is removed
    assert party.hub.of(ALPHA)[-1].meta is None
    assert stored(party).meta is None and stored(party).timestamp == 300
    work(party)
    assert world.renderer.requests.__len__() == 1  # one song, one piece of work


def test_a_repeat_fetch_of_a_complete_download_checks_the_file_and_sends_it_again(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party, timestamp=100, meta={"a": 1})
    work(party)
    count = len(party.hub.events)
    fetch(party, timestamp=500, meta=None)
    assert len(party.hub.events) == count + 1
    again = party.hub.of(ALPHA)[-1]
    assert (again.status, again.timestamp, again.meta, again.path) == ("complete", 500, None, TRACK)
    assert not work(party) and len(world.renderer.requests) == 1


def test_a_repeat_fetch_of_a_complete_download_whose_file_is_gone_makes_the_song_again(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party)
    work(party)
    world.store.delete(HANDOVER / "Artist - Title.mp4")
    fetch(party, timestamp=200)
    assert party.hub.of(ALPHA)[-1].status == "pending"
    assert party.hub.of(ALPHA)[-1].timestamp == 200
    assert work(party)
    assert party.hub.of(ALPHA)[-1].status == "complete"
    assert world.store.kind(HANDOVER / "Artist - Title.mp4") == "file"
    assert len(world.renderer.requests) == 2


def test_the_file_of_a_complete_download_is_checked_as_it_is_not_as_it_was_when_asked_before(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party)
    work(party)
    fetch(party, timestamp=2)  # in place: sent again
    assert party.hub.of(ALPHA)[-1].status == "complete"
    world.store.delete(HANDOVER / "Artist - Title.mp4")
    fetch(party, timestamp=3)  # gone now: made again
    assert party.hub.of(ALPHA)[-1].status == "pending"


@pytest.mark.parametrize("how", ["canceled", "error"])
def test_a_fetch_after_cancel_or_error_starts_a_new_download(world: FakeWorld, how: str) -> None:
    if how == "error":
        world.add_song(MUSIC / "b.mp3", tags=None)
    party = Party(world, "b.mp3" if how == "error" else SONG_NAME)
    item = item_id("b.mp3") if how == "error" else SONG_ID
    fetch(party, item=item, timestamp=10)
    if how == "canceled":
        party.service.cancel(ALPHA, item)
    else:
        work(party)
    assert stored(party, item=item).status == how
    fetch(party, item=item, timestamp=20, meta={"again": True})
    new = party.hub.of(ALPHA)[-1]
    assert (new.status, new.progress, new.timestamp, new.meta, new.error) == (
        "pending",
        0,
        20,
        {"again": True},
        None,
    )


def test_a_file_that_changed_since_the_scan_is_made_again_and_its_row_renewed(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party)
    work(party)
    world.store.add(MUSIC / SONG_NAME, b"a new recording")
    fetch(party, timestamp=2)
    assert party.hub.of(ALPHA)[-1].status == "pending"  # not "complete": the song is outdated
    with closing(world_of(party)) as index:
        row = index.get(SONG_ID)
    assert row is not None and row.size == len(b"a new recording")
    work(party)
    assert party.hub.of(ALPHA)[-1].status == "complete"
    assert len(world.renderer.requests) == 2


def test_a_file_that_is_gone_is_an_unknown_item_and_makes_no_download(world: FakeWorld) -> None:
    party = Party(world)
    world.store.delete(MUSIC / SONG_NAME)
    assert not fetch(party)
    assert party.hub.events == [] and snapshot(party) == []


def test_an_item_that_is_not_in_the_index_is_unknown(world: FakeWorld) -> None:
    party = Party(world)
    assert not fetch(party, item="no-such-item")
    assert not fetch(party, item="..")


def test_before_any_scan_every_item_is_unknown(world: FakeWorld) -> None:
    party = Party(world)
    world.library.files.clear()  # no index file yet
    assert not fetch(party)
    assert not party.service.cancel(ALPHA, SONG_ID)
    assert snapshot(party) == []


# ---- cancel


def test_a_cancel_of_a_waiting_download_makes_it_canceled_and_the_song_is_not_made(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party)
    assert party.service.cancel(ALPHA, SONG_ID)
    last = party.hub.of(ALPHA)[-1]
    assert (last.status, last.progress, last.timestamp, last.eta) == ("canceled", 0, 100, None)
    assert not work(party)
    assert world.separator.requests == []


def test_a_cancel_of_a_finished_download_sends_it_again_unchanged(world: FakeWorld) -> None:
    party = Party(world)
    fetch(party)
    work(party)
    before = stored(party)
    count = len(party.hub.events)
    assert party.service.cancel(ALPHA, SONG_ID)
    assert len(party.hub.events) == count + 1
    assert party.hub.of(ALPHA)[-1] == before and stored(party) == before


def test_a_cancel_without_a_download_is_not_found_and_sends_nothing(world: FakeWorld) -> None:
    party = Party(world)
    assert not party.service.cancel(ALPHA, SONG_ID)
    fetch(party, BETA)
    assert not party.service.cancel(ALPHA, SONG_ID)  # a download of another consumer is not mine
    assert party.hub.of(ALPHA) == []


def test_a_cancel_while_the_song_runs_stops_it_after_the_stage_and_the_next_fetch_goes_on(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party)
    world.separator.during = canceller(party, ALPHA)
    assert work(party)
    assert stored(party).status == "canceled" and stored(party).progress >= 0
    assert party.hub.states(ALPHA)[-1] == "canceled"
    assert world.renderer.requests == []  # stopped after the stage that was running
    assert world.store.kind(HANDOVER / "Artist - Title.mp4") is None
    world.separator.during = None
    fetch(party, timestamp=200)
    assert party.hub.of(ALPHA)[-1].status == "pending"
    assert work(party)
    assert party.hub.of(ALPHA)[-1].status == "complete"
    assert len(world.separator.requests) == 1  # the finished stage was not made again


def test_a_cancel_stops_the_work_only_when_no_other_consumer_waits_for_the_song(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party, ALPHA)
    fetch(party, BETA)
    world.separator.during = canceller(party, ALPHA)
    work(party)
    assert stored(party, ALPHA).status == "canceled"
    assert stored(party, BETA).status == "complete"  # the song was made for the other one
    assert len(world.renderer.requests) == 1
    assert party.hub.states(BETA)[-1] == "complete"


def test_when_every_consumer_cancels_the_song_stops(world: FakeWorld) -> None:
    party = Party(world)
    fetch(party, ALPHA)
    fetch(party, BETA)

    def both(_request: object) -> None:
        party.service.cancel(ALPHA, SONG_ID)
        party.service.cancel(BETA, SONG_ID)

    world.separator.during = both
    work(party)
    assert [stored(party, c).status for c in (ALPHA, BETA)] == ["canceled", "canceled"]
    assert world.renderer.requests == []


# ---- consumers


def test_two_consumers_that_fetch_the_same_song_share_the_work_and_see_only_their_own(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party, ALPHA, timestamp=10, meta={"who": "alpha"})
    fetch(party, BETA, timestamp=20, meta={"who": "beta"})
    work(party)
    assert len(world.separator.requests) == 1 and len(world.renderer.requests) == 1
    for consumer, stamp, who in ((ALPHA, 10, "alpha"), (BETA, 20, "beta")):
        events = party.hub.of(consumer)
        assert all(d.timestamp == stamp and d.meta == {"who": who} for d in events)
        assert events[-1].status == "complete" and events[-1].path == TRACK
    assert snapshot(party, ALPHA)[0].meta == {"who": "alpha"}


def test_a_fetch_that_joins_work_that_runs_starts_in_the_state_of_that_work(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party, ALPHA)
    world.clock.wait(2.0)
    joined: list[Download] = []

    def during(_request: object) -> None:
        if not joined:
            fetch(party, BETA)
            joined.append(party.hub.of(BETA)[0])

    world.separator.during = during
    work(party)
    assert joined[0].status == "downloading" and joined[0].progress >= 0
    assert party.hub.states(BETA)[-1] == "complete"
    assert len(world.renderer.requests) == 1


# ---- the snapshot of a stream


def test_the_snapshot_holds_the_downloads_of_the_consumer_from_since_on_and_no_others(
    world: FakeWorld,
) -> None:
    party = Party(world, SONG_NAME, OTHER)
    fetch(party, ALPHA, SONG_ID, timestamp=10)
    fetch(party, ALPHA, OTHER_ID, timestamp=30)
    fetch(party, BETA, SONG_ID, timestamp=40)
    assert [(d.item, d.timestamp) for d in snapshot(party, ALPHA)] == sorted(
        [(SONG_ID, 10), (OTHER_ID, 30)]
    )
    assert [(d.item, d.timestamp) for d in snapshot(party, ALPHA, since=30)] == [(OTHER_ID, 30)]
    assert [(d.item, d.timestamp) for d in snapshot(party, BETA)] == [(SONG_ID, 40)]
    assert snapshot(party, "somebody else") == []


def test_no_event_is_lost_or_doubled_between_the_snapshot_and_the_live_events(
    world: FakeWorld,
) -> None:
    async def scenario() -> list[Download]:
        party = Party(world)
        loop = asyncio.get_running_loop()
        fetch(party)
        downloads, stream = party.service.open_stream(ALPHA, None, loop)
        before = [d.status for d in downloads]
        await asyncio.to_thread(party.service.work_next, wait=False)
        live: list[Download] = []
        while not live or live[-1].status != "complete":
            event = await stream.next(1)
            assert event is not None
            live.append(event)
        assert before == ["pending"]  # what had happened is in the snapshot ...
        assert [d.status for d in live][-1] == "complete"  # ... what followed comes live
        assert party.hub.states(ALPHA) == ["pending", *[d.status for d in live]]
        return live

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_a_complete_download_whose_track_was_deleted_by_hand_is_left_out_of_the_snapshot(
    world: FakeWorld,
) -> None:
    party = Party(world, SONG_NAME, OTHER)
    fetch(party, ALPHA, SONG_ID)
    fetch(party, ALPHA, OTHER_ID)
    assert work(party) and work(party)
    assert sorted((d.item, d.status) for d in snapshot(party)) == sorted(
        [(SONG_ID, "complete"), (OTHER_ID, "complete")]
    )
    world.store.delete(HANDOVER / "Artist - Title.mp4")
    assert [(d.item, d.status) for d in snapshot(party)] == [(OTHER_ID, "complete")]
    assert party.hub.states(ALPHA, SONG_ID)[-1] == "complete"  # nothing new is sent for it
    fetch(party, ALPHA, SONG_ID, timestamp=200)  # the consumer asks again: it is made again
    assert work(party)
    assert sorted((d.item, d.status) for d in snapshot(party)) == sorted(
        [(SONG_ID, "complete"), (OTHER_ID, "complete")]
    )


def test_a_download_that_is_not_complete_stays_in_the_snapshot_without_a_track(
    world: FakeWorld,
) -> None:
    party = Party(world)
    world.separator.during = canceller(party, ALPHA)
    fetch(party)
    assert work(party)
    assert [d.status for d in snapshot(party)] == ["canceled"]


def test_the_snapshot_carries_the_estimate_of_the_moment_and_none_for_work_a_restart_lost(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party)
    waiting = snapshot(party)[0]
    assert waiting.eta is not None and waiting.eta > 0
    with closing(world_of(party)) as index:
        index.put_download(stored(party).model_copy(update={"eta": 12345.0}))
    assert snapshot(party)[0].eta == pytest.approx(waiting.eta)  # not the stored 12345
    restarted = party.new_service()
    loop = asyncio.new_event_loop()
    try:
        downloads, stream = restarted.open_stream(ALPHA, None, loop)
        stream.close()
    finally:
        loop.close()
    assert [(d.status, d.eta) for d in downloads] == [("pending", None)]  # no work, no estimate


# ---- restart


@pytest.mark.parametrize("status", ["pending", "downloading"])
def test_after_a_restart_an_unfinished_download_is_left_alone_until_the_next_fetch(
    world: FakeWorld, status: str
) -> None:
    party = Party(world)
    fetch(party, meta={"a": 1})
    if status == "downloading":
        world.separator.during = lambda _request: party.service.begin_shutdown()
        work(party)
        world.separator.during = None
        assert stored(party).status == "downloading"  # stopped by the shutdown: not canceled
    restarted = party.new_service()
    assert not restarted.work_next(wait=False)  # nothing is repaired or started at the start
    assert stored(party).status == status
    events = len(party.hub.events)
    assert restarted.fetch(ALPHA, SONG_ID, FetchRequest(timestamp=300))
    assert party.hub.of(ALPHA)[-1].status in {"pending", "downloading"}
    assert len(party.hub.events) == events + 1
    assert restarted.work_next(wait=False)
    assert party.hub.of(ALPHA)[-1].status == "complete"
    assert stored(party).timestamp == 300


def test_finished_downloads_survive_a_restart(world: FakeWorld) -> None:
    party = Party(world)
    fetch(party)
    work(party)
    restarted = party.new_service()
    assert restarted.fetch(ALPHA, SONG_ID, FetchRequest(timestamp=5))
    assert party.hub.of(ALPHA)[-1].status == "complete"
    assert not restarted.work_next(wait=False)
    assert len(world.renderer.requests) == 1


# ---- shutdown


def test_a_shutdown_asks_the_running_song_to_stop_and_ends_the_streams(world: FakeWorld) -> None:
    party = Party(world)
    fetch(party)
    world.separator.during = lambda _request: party.service.begin_shutdown()
    assert work(party)
    assert world.renderer.requests == []  # stopped after the stage, as the first Ctrl-C does
    assert party.hub.closed
    assert stored(party).status == "downloading"  # not finished, not canceled: a restart goes on
    assert not party.service.work_next(wait=False)
    assert not party.service.work_next()  # a stopped service does not wait for work


def test_a_stop_wakes_a_worker_that_waits_for_a_request_and_cancels_the_timers(
    world: FakeWorld,
) -> None:
    party = Party(world)
    result: list[bool] = []
    thread = threading.Thread(target=lambda: result.append(party.service.work_next()))
    thread.start()
    party.service.stop()
    thread.join(5)
    assert not thread.is_alive() and result == [False]


# ---- one lock


def test_every_read_and_write_of_a_download_happens_under_the_one_lock(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world)
    unlocked: list[str] = []

    def guarded(name: str) -> None:
        original = getattr(InMemoryIndex, name)

        def wrapper(self: InMemoryIndex, *args: object) -> object:
            if not party.service._lock.locked():  # the point of the test
                unlocked.append(name)
            return original(self, *args)

        monkeypatch.setattr(InMemoryIndex, name, wrapper)

    for name in ("download", "put_download", "downloads_of", "downloads_for"):
        guarded(name)
    fetch(party, ALPHA)
    fetch(party, BETA, timestamp=3)
    party.service.cancel(BETA, SONG_ID)
    work(party)
    fetch(party, ALPHA, timestamp=4)
    snapshot(party)
    assert unlocked == []


def hammer(party: Party, consumer: str, seed: int) -> None:
    """Fetch and cancel the two songs at random, as a consumer that is never quiet."""
    rng = random.Random(seed)
    for number in range(25):
        item = rng.choice([SONG_ID, OTHER_ID])
        if rng.random() < 0.7:
            party.service.fetch(consumer, item, FetchRequest(timestamp=number))
        else:
            party.service.cancel(consumer, item)


def unfinished(party: Party) -> bool:
    return any(
        d.status in {"pending", "downloading"} for c in (ALPHA, BETA) for d in snapshot(party, c)
    )


def test_fetches_cancels_and_the_worker_in_threads_leave_every_download_consistent(
    world: FakeWorld,
) -> None:
    party = Party(world, SONG_NAME, OTHER)

    def make_songs() -> None:
        while party.service.work_next():
            pass

    runner = threading.Thread(target=make_songs, name="test-worker")
    runner.start()
    clients = [
        threading.Thread(target=hammer, args=(party, consumer, seed))
        for seed, consumer in enumerate((ALPHA, BETA, ALPHA))
    ]
    for thread in clients:
        thread.start()
    for thread in clients:
        thread.join(30)
    for _ in range(500):  # what was asked for is made or canceled; then the worker is stopped
        if not unfinished(party):
            break
        threading.Event().wait(0.01)
    party.service.stop()
    runner.join(30)
    assert not runner.is_alive() and not any(t.is_alive() for t in clients)
    for consumer in (ALPHA, BETA):
        for item in (SONG_ID, OTHER_ID):
            events = party.hub.of(consumer, item)
            if events:  # the last event of a download is its state, and no other consumer's
                assert events[-1].status == stored(party, consumer, item).status
                assert all(d.consumer == consumer for d in events)
    assert party.troubles == []  # nothing went wrong in the worker


# ---- the corners


def test_the_timer_runs_its_action_in_a_thread_and_can_be_canceled() -> None:
    ran = threading.Event()
    service.timer(0.01, ran.set)
    assert ran.wait(5)
    never = threading.Event()
    service.timer(0.3, never.set)()  # canceled at once
    assert not never.wait(0.5)


def test_a_song_whose_title_breaks_a_limit_of_the_wire_is_an_unknown_item(world: FakeWorld) -> None:
    party = Party(world)
    with closing(world_of(party)) as index:
        row = index.get(SONG_ID)
        assert row is not None
        index.apply([row.model_copy(update={"title": "t" * 2000})], ())
    assert not fetch(party)  # the search leaves such a song out, so it is not fetchable either
    assert party.hub.events == []


def test_a_song_that_left_the_index_while_it_waited_fails_its_download(world: FakeWorld) -> None:
    party = Party(world)
    fetch(party)
    with closing(world_of(party)) as index:
        index.apply((), ["Artist - Title.mp3"])
    assert work(party)
    last = party.hub.of(ALPHA)[-1]
    assert last.status == "error" and "no longer in the library" in (last.error or "")


def test_a_result_that_cannot_be_recorded_is_logged_and_the_worker_goes_on(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world, SONG_NAME, OTHER)
    fetch(party, item=SONG_ID)
    fetch(party, item=OTHER_ID)
    put = InMemoryIndex.put_download

    def broken(self: InMemoryIndex, download: Download) -> None:
        if download.status == "complete" and download.item == SONG_ID:
            raise LibraryError("the index is locked")
        put(self, download)

    monkeypatch.setattr(InMemoryIndex, "put_download", broken)
    assert work(party)
    assert any("the index is locked" in line for line in party.log)
    assert work(party)  # the line was ended all the same: the next song is made
    assert party.hub.of(ALPHA, OTHER_ID)[-1].status == "complete"


def test_a_relative_handover_path_cannot_be_reported_and_fails_the_download(
    world: FakeWorld,
) -> None:
    party = Party(world, consumer_path="relative/party")
    fetch(party)
    work(party)
    last = party.hub.of(ALPHA)[-1]
    assert last.status == "error" and "cannot be reported" in (last.error or "")


def test_the_index_is_closed_when_the_service_is_done(world: FakeWorld) -> None:
    party = Party(world)
    fetch(party)
    with closing(world_of(party)) as index:
        assert isinstance(index, InMemoryIndex)
    party.service.close()
    party.service.close()  # twice does nothing
    assert party.service.cancel(ALPHA, SONG_ID)  # and it opens again when it is used
