"""Stage 1: the service where the world moves under it: races, failures, the learnt speeds.

Like ``test_service``, on fakes and driven by hand; a hook runs another fetch, a cancel, the
worker or a failure at the moment a race or a fault would come, so each order is tested without
waiting for chance. The threaded tests have a timeout on every wait.
"""

import asyncio
import dataclasses
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from fakes.library import InMemoryIndex
from fakes.provider import (
    ALPHA,
    BETA,
    HANDOVER,
    OTHER,
    OTHER_ID,
    SONG,
    SONG_ID,
    Party,
    fetch,
    first_doing,
    snapshot,
    stored,
    work,
)
from fakes.songs import FakeWorld
from vocatron.core.progress import DEFAULT_SPEEDS, Timings, learn
from vocatron.core.provider.downloads import Download
from vocatron.engines.protocols import LibraryError
from vocatron.provider import service
from vocatron.stages.batch import StopFlag

# ---- the learnt speeds


def learnt_party(world: FakeWorld, factor: float) -> Party:
    """Return a party whose machine has learnt that every stage takes ``factor`` times longer."""
    party = Party(world)
    timings = Timings()
    for stage, speed in DEFAULT_SPEEDS.items():
        timings = learn(timings, stage, "cpu", speed * factor * 100, 100)
    path = Path("/clone/.cache/timings.json")
    world.store.add(path, timings.model_dump_json().encode())
    party.setup = dataclasses.replace(party.setup, timings=path)
    party.service = party.new_service()
    return party


def test_the_expected_time_comes_from_the_learnt_speeds_of_this_machine(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    default = Party(FakeWorld())
    fetch(default)
    usual = default.hub.of(ALPHA)[0].eta
    party = learnt_party(world, 10)
    given: list[object] = []
    spy = first_doing(lambda _args, kwargs: given.append(kwargs["timings"]), service.make_requested)
    monkeypatch.setattr(service, "make_requested", spy)
    fetch(party)
    learnt = party.hub.of(ALPHA)[0].eta
    assert usual is not None and learnt is not None
    assert learnt == pytest.approx(10 * usual)
    work(party)
    assert len(given) == 1 and given[0] != Timings()  # the song's own estimate uses them too


def test_the_slow_lookups_of_a_fetch_are_made_without_the_lock(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world)
    locked: list[str] = []

    def watch(name: str) -> None:
        original = getattr(service, name)

        def wrapper(*args: object) -> object:
            if party.service._lock.locked():  # the point of the test
                locked.append(name)
            return original(*args)

        monkeypatch.setattr(service, name, wrapper)

    for name in ("plan_requested", "still_handed_over", "refresh_track", "track_there"):
        watch(name)
    fetch(party)
    work(party)
    fetch(party, timestamp=200)  # a complete download: its track is looked at
    assert party.hub.of(ALPHA)[-1].status == "complete"
    assert [d.status for d in snapshot(party)] == ["complete"]  # and by the snapshot too
    assert locked == []


@pytest.mark.parametrize("made", [False, True])
def test_a_fetch_between_the_snapshot_and_its_look_at_the_track_ends_in_the_state_of_now(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch, made: bool
) -> None:
    """The track is deleted; the consumer asks again (and the song is made) before the look."""

    async def scenario() -> None:
        party = Party(world)
        fetch(party)
        assert work(party)
        world.store.delete(HANDOVER / "Artist - Title.mp4")

        def meanwhile() -> None:
            assert fetch(party, timestamp=200)  # the track is gone: the song is made again
            if made:
                assert work(party)

        interleave(monkeypatch, "track_there", meanwhile)
        downloads, stream = party.service.open_stream(ALPHA, None, asyncio.get_running_loop())
        try:
            seen = [(d.status, d.timestamp) for d in downloads]
            while not seen or seen[-1] != ("complete" if made else "pending", 200):
                event = await stream.next(1)
                assert event is not None
                seen.append((event.status, event.timestamp))
        finally:
            stream.close()
        # the stale complete is left out unless the track is back; the feed carries what follows
        assert seen[0] == (("complete", 100) if made else ("pending", 200))

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_a_shutdown_that_comes_while_the_worker_takes_a_song_stops_that_song(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world)
    fetch(party)

    class LateFlag(StopFlag):
        """A flag made just when the signal comes: the shutdown cannot see it yet."""

        def __init__(self) -> None:
            party.service.begin_shutdown()
            super().__init__()

    monkeypatch.setattr(service, "StopFlag", LateFlag)
    assert not work(party)
    assert world.separator.requests == []  # the song was not started at all
    assert stored(party).status == "pending"  # and is started again by the next fetch


def test_an_index_that_cannot_be_read_fails_the_song_and_the_worker_goes_on(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world, SONG, OTHER)
    fetch(party, item=SONG_ID)
    fetch(party, item=OTHER_ID)
    get = InMemoryIndex.get

    def broken(self: InMemoryIndex, song: str) -> object:
        if song == SONG_ID:
            raise LibraryError("the index is locked")
        return get(self, song)

    monkeypatch.setattr(InMemoryIndex, "get", broken)
    assert work(party)
    last = party.hub.of(ALPHA, SONG_ID)[-1]
    assert last.status == "error" and "the index is locked" in (last.error or "")
    assert any("the index is locked" in line for line in party.log)
    assert work(party)
    assert party.hub.of(ALPHA, OTHER_ID)[-1].status == "complete"


def test_a_result_that_cannot_be_recorded_for_one_consumer_still_reaches_the_others(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world)
    fetch(party, ALPHA)
    fetch(party, BETA)
    put = InMemoryIndex.put_download

    def broken(self: InMemoryIndex, download: Download) -> None:
        if download.status == "complete" and download.consumer == ALPHA:
            raise LibraryError("the index is locked")
        put(self, download)

    monkeypatch.setattr(InMemoryIndex, "put_download", broken)
    assert work(party)
    assert party.hub.of(BETA)[-1].status == "complete"
    assert any("the index is locked" in line for line in party.log)


def test_progress_that_cannot_be_recorded_does_not_fail_the_song(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world)
    fetch(party)
    put = InMemoryIndex.put_download

    def broken(self: InMemoryIndex, download: Download) -> None:
        if download.status == "downloading":
            raise LibraryError("the index is locked")
        put(self, download)

    monkeypatch.setattr(InMemoryIndex, "put_download", broken)
    assert work(party)
    assert party.hub.of(ALPHA)[-1].status == "complete"
    assert any("progress" in line for line in party.log)


def test_no_timer_is_started_once_the_service_stops(world: FakeWorld) -> None:
    party = Party(world, SONG, OTHER)
    fetch(party, item=SONG_ID)
    fetch(party, item=OTHER_ID)  # waits: the end of the first song would move its estimate
    timers: list[int] = []

    def shut_down(_request: object) -> None:
        party.service.stop()
        timers.append(len(party.later.calls))

    world.separator.during = shut_down
    assert work(party)
    assert len(party.later.calls) == timers[0]


def test_a_stream_opened_while_events_flow_from_a_thread_sees_each_one_exactly_once(
    world: FakeWorld,
) -> None:
    """Snapshot and live events are one sequence: the repeat fetches number them 1, 2, 3, ..."""
    party = Party(world)
    rounds = 300
    flowing, opened = threading.Event(), threading.Event()

    def refetch() -> None:
        for number in range(1, rounds + 1):
            fetch(party, timestamp=number)
            if number == rounds // 10:
                flowing.set()  # the stream is opened from now on, while the fetches go on
            if number == rounds // 3:
                opened.wait(5)  # and before this one, whatever the speed of the machine

    async def scenario() -> list[float]:
        fetch(party, timestamp=0)
        thread = threading.Thread(target=refetch)
        thread.start()
        assert await asyncio.to_thread(flowing.wait, 5)
        downloads, stream = await asyncio.to_thread(
            party.service.open_stream, ALPHA, None, asyncio.get_running_loop()
        )
        opened.set()
        seen = [d.timestamp for d in downloads]
        while seen[-1] != rounds:
            event = await stream.next(5)
            assert event is not None
            seen.append(event.timestamp)
        await asyncio.to_thread(thread.join, 5)
        stream.close()
        return seen

    seen = asyncio.run(asyncio.wait_for(scenario(), 20))
    first = int(seen[0])
    assert rounds // 10 <= first <= rounds // 3  # the snapshot was taken in the middle
    assert seen == list(range(first, rounds + 1))  # no gap, nothing twice


# ---- the world changes between the slow lookups of a fetch and its rule


def interleave(monkeypatch: pytest.MonkeyPatch, name: str, meanwhile: Callable[[], None]) -> None:
    """Run ``meanwhile`` once, while the first lookup ``name`` is made without the lock."""
    original = getattr(service, name)
    done: list[bool] = []

    def wrapper(*args: object) -> object:
        if not done:
            done.append(True)
            meanwhile()
        return original(*args)

    monkeypatch.setattr(service, name, wrapper)


def test_a_fetch_and_cancel_that_come_between_the_lookup_and_the_rule_are_overtaken(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world)

    def meanwhile() -> None:
        fetch(party, timestamp=50)  # another fetch of the same consumer gets in first
        party.service.cancel(ALPHA, SONG_ID)  # and is canceled

    interleave(monkeypatch, "plan_requested", meanwhile)
    assert fetch(party, timestamp=100)
    assert party.hub.states(ALPHA) == ["pending", "canceled", "pending"]
    assert (stored(party).status, stored(party).timestamp) == ("pending", 100)
    assert work(party) and party.hub.states(ALPHA)[-1] == "complete"
    assert party.troubles == []


@pytest.mark.parametrize("gone", [False, True])
def test_a_fetch_whose_download_changes_at_every_lookup_ends_in_one_answer_and_event(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch, gone: bool
) -> None:
    """Three rounds: the song is made while it is planned, its track deleted while it is checked."""
    party = Party(world)

    def made_meanwhile() -> None:
        fetch(party, timestamp=50)
        assert work(party)

    def deleted_meanwhile() -> None:
        if gone:
            world.store.delete(HANDOVER / "Artist - Title.mp4")

    interleave(monkeypatch, "plan_requested", made_meanwhile)
    interleave(monkeypatch, "still_handed_over", deleted_meanwhile)
    count = len(party.hub.of(ALPHA))
    assert fetch(party, timestamp=100)
    last, sent = stored(party), party.hub.of(ALPHA)[-1]
    assert len(party.hub.of(ALPHA)) > count  # the fetch sent its event: the state stored now
    assert (sent.status, sent.timestamp) == (last.status, last.timestamp)
    assert (last.status, last.timestamp) == ("pending" if gone else "complete", 100)
    assert work(party) is gone  # a song is made again only for a track that is gone
    assert party.hub.states(ALPHA)[-1] == "complete"
    assert party.service._expected == {}  # the point: no seconds kept for a song out of the line
    assert party.troubles == []


def test_a_request_that_waits_while_its_song_is_stopped_keeps_the_expected_time_of_the_song(
    world: FakeWorld,
) -> None:
    party = Party(world)
    fetch(party, ALPHA)

    def cancel_and_ask_again(_request: object) -> None:
        if not party.hub.of(BETA):
            party.service.cancel(ALPHA, SONG_ID)  # the song stops after this stage
            fetch(party, BETA)  # this request waits for the next run of the song

    world.separator.during = cancel_and_ask_again
    assert work(party)
    (waiting,) = snapshot(party, BETA)
    assert waiting.status == "pending" and waiting.eta is not None and waiting.eta > 0
    world.separator.during = None
    assert work(party) and party.hub.states(BETA)[-1] == "complete"


def test_progress_that_cannot_be_recorded_for_one_consumer_still_reaches_the_others(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world)
    fetch(party, ALPHA)
    fetch(party, BETA)
    put = InMemoryIndex.put_download

    def broken(self: InMemoryIndex, download: Download) -> None:
        if download.status == "downloading" and download.consumer == ALPHA:
            raise LibraryError("the index is locked")
        put(self, download)

    monkeypatch.setattr(InMemoryIndex, "put_download", broken)
    assert work(party)
    assert "downloading" in party.hub.states(
        BETA
    )  # ALPHA comes first in the line, BETA still moves
    assert [party.hub.states(c)[-1] for c in (ALPHA, BETA)] == ["complete", "complete"]
    assert any("progress" in line for line in party.log)
