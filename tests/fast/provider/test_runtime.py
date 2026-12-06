"""Stage 1: the background scan of the provider server, with a fake wait and fake scans."""

import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from fakes.provider import ALPHA, HANDOVER, SONG_ID, Party
from fakes.songs import FakeWorld
from vocatron.core.provider.wire import FetchRequest
from vocatron.core.song import Tags
from vocatron.engines.protocols import LibraryError, Progress
from vocatron.provider import app as app_module
from vocatron.provider.app import create_app
from vocatron.provider.runtime import Runtime, Worker
from vocatron.stages import library
from vocatron.stages.config import Config
from vocatron.stages.library import ScanReport
from vocatron.stages.serve import ServerSetup

MUSIC = Path("/music")
REPORT = ScanReport(found=3, added=2, changed=1, removed=0, unreadable=())


class Scans:
    """A scan that counts its calls and fails when told to."""

    def __init__(self, failures: tuple[int, ...] = ()) -> None:
        self.calls = 0
        self.failures = failures

    def __call__(self, progress: Progress) -> ScanReport:
        self.calls += 1
        if self.calls in self.failures:
            raise LibraryError("the index is locked")
        return REPORT


class Waits:
    """A wait that lets ``rounds`` intervals pass, then says stop; it records the seconds."""

    def __init__(self, rounds: int) -> None:
        self.rounds = rounds
        self.seconds: list[float] = []

    def __call__(self, seconds: float) -> bool:
        self.seconds.append(seconds)
        return len(self.seconds) > self.rounds


def run(scan: Callable[[Progress], ScanReport], interval: float | None, waits: Waits) -> list[str]:
    log: list[str] = []
    runtime = Runtime(scan, interval, log.append, waits)
    runtime.start()
    runtime.stop()
    return log


def test_it_scans_at_the_start_and_after_every_interval() -> None:
    scans, waits = Scans(), Waits(rounds=2)
    log = run(scans, 3600.0, waits)
    assert scans.calls == 3
    assert waits.seconds == [3600.0] * 3
    assert len(log) == 3
    assert "3 songs (2 new, 1 changed, 0 gone, 0 unreadable)" in log[0]


def test_without_an_interval_it_scans_once_and_never_waits() -> None:
    scans, waits = Scans(), Waits(rounds=5)
    run(scans, None, waits)
    assert (scans.calls, waits.seconds) == (1, [])


def test_a_failing_scan_is_logged_and_tried_again_at_the_next_interval() -> None:
    scans, waits = Scans(failures=(1, 2)), Waits(rounds=3)
    log = run(scans, 60.0, waits)
    assert scans.calls == 4
    assert [line.startswith("scan of the music folder failed") for line in log] == [
        True,
        True,
        False,
        False,
    ]
    assert "the index is locked" in log[0]


def test_an_unexpected_error_does_not_end_the_thread_either() -> None:
    calls: list[int] = []

    def scan(progress: Progress) -> ScanReport:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")  # not a LibraryError
        return REPORT

    log = run(scan, 60.0, Waits(rounds=1))
    assert len(calls) == 2
    assert "boom" in log[0]


def test_a_stop_ends_a_scan_that_is_running_after_its_current_file() -> None:
    seen: list[int] = []
    stoppers: list[threading.Thread] = []

    def scan(progress: Progress) -> ScanReport:
        for done in range(1, 100):
            seen.append(done)
            progress(done, 100)
            if done == 3:
                stoppers.append(threading.Thread(target=runtime.stop))
                stoppers[0].start()  # the stop arrives while the scan is reading
                while not runtime.stopping:
                    time.sleep(0.001)
        return REPORT

    log: list[str] = []
    runtime = Runtime(scan, None, log.append)
    runtime.start()
    while not runtime.stopping:  # the scan thread starts the stop at its third file
        time.sleep(0.001)
    stoppers[0].join()
    assert seen == [1, 2, 3, 4]  # the file after the stop is the last
    assert log == []  # a stopped scan reports nothing


def test_stop_ends_the_wait_between_scans_at_once() -> None:
    scans = Scans()
    runtime = Runtime(scans, 3600.0, lambda line: None)  # the real wait: an hour
    runtime.start()
    runtime.stop()  # returns, so the wait ended (the test would hang otherwise)
    assert scans.calls == 1


def test_a_scan_that_hangs_does_not_hold_up_the_stop() -> None:
    release = threading.Event()

    def scan(progress: Progress) -> ScanReport:
        release.wait(10)  # a file that hangs: no progress, so no chance to see the stop
        return REPORT

    log: list[str] = []
    runtime = Runtime(scan, None, log.append, stop_seconds=0.05)
    runtime.start()
    try:
        runtime.stop()  # returns although the scan still runs
        assert log == ["the scan of the music folder did not stop in time: it ends with the server"]
    finally:
        release.set()


# ---- the application starts and stops it


def served(world: FakeWorld, **provider: object) -> TestClient:
    config = Config.model_validate({"provider": provider})
    setup = ServerSetup(MUSIC, config, world.engines, ())
    return TestClient(create_app(setup, log=lambda line: None))


def test_the_application_scans_the_music_folder_when_it_starts() -> None:
    world = FakeWorld()
    world.add_song(MUSIC / "a.mp3", Tags("Invented Band", "Moonlight", 99.0))
    with served(world) as client:
        pass  # the scan runs in the thread; leaving joins it
    assert world.tags.reads == [MUSIC / "a.mp3"]
    assert [i.count() for i in world.library.indexes[:1]] == [1]
    assert client is not None


def test_a_search_answers_from_what_is_indexed_after_the_scan() -> None:
    world = FakeWorld()
    world.add_song(MUSIC / "a.mp3", Tags("Invented Band", "Moonlight", 99.0))
    scanned = threading.Event()
    setup = ServerSetup(MUSIC, Config(), world.engines, ())
    with TestClient(create_app(setup, log=lambda line: scanned.set())) as client:
        assert scanned.wait(10)  # the one line of the first scan
        response = client.post("/api/song/v0/search", json={"query": "moon"})
    assert b"Moonlight" in response.content


def test_a_search_finds_what_a_running_first_scan_has_indexed_so_far(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(library, "BATCH", 1)  # every song is written as soon as it is read
    world = FakeWorld()
    world.add_song(MUSIC / "a.mp3", Tags("Invented Band", "Moonlight", 99.0))
    world.add_song(MUSIC / "b.mp3", Tags("Invented Band", "Moonrise", 99.0))
    reading_b, release = threading.Event(), threading.Event()
    read = world.tags.read

    def slow_read(path: Path) -> Tags:
        if path.name == "b.mp3":
            reading_b.set()
            release.wait(10)  # the first scan is held at its second file
        return read(path)

    monkeypatch.setattr(world.tags, "read", slow_read)
    with served(world, rescan_minutes=0) as client:
        try:
            assert reading_b.wait(10)
            response = client.post("/api/song/v0/search", json={"query": "moon"})
        finally:
            release.set()
    assert response.status_code == 200
    (line,) = response.content.splitlines()
    assert b"Moonlight" in line
    assert b"Moonrise" not in line


def test_a_folder_that_cannot_be_scanned_does_not_stop_the_server() -> None:
    world = FakeWorld()  # no folder at all: the scan raises a usage error
    log: list[str] = []
    setup = ServerSetup(MUSIC, Config(), world.engines, ())
    with TestClient(create_app(setup, log=log.append)) as client:
        assert client.get("/api").status_code == 200
    assert any("failed" in line for line in log)


# ---- the worker of the songs


def wait_for(done: Callable[[], bool]) -> None:
    for _ in range(1000):
        if done():
            return
        time.sleep(0.005)
    pytest.fail("the worker did not do it in time")


def test_the_worker_makes_a_requested_song_and_stops_with_the_service(world: FakeWorld) -> None:
    party = Party(world)
    worker = Worker(party.service, party.log.append)
    worker.start()
    party.service.fetch(ALPHA, SONG_ID, FetchRequest(timestamp=1))
    wait_for(lambda: party.hub.states(ALPHA)[-1:] == ["complete"])
    assert worker.stop()
    assert party.troubles == []
    assert world.store.kind(HANDOVER / "Artist - Title.mp4") == "file"


def test_a_worker_that_was_never_started_stops_at_once(world: FakeWorld) -> None:
    party = Party(world)
    assert Worker(party.service, party.log.append).stop()


def test_a_song_that_does_not_stop_in_time_does_not_hold_up_the_end(world: FakeWorld) -> None:
    party = Party(world)
    inside, release = threading.Event(), threading.Event()

    def stuck(_request: object) -> None:
        inside.set()
        release.wait(10)  # a stage that takes minutes

    world.separator.during = stuck
    worker = Worker(party.service, party.log.append, stop_seconds=0.05)
    worker.start()
    party.service.fetch(ALPHA, SONG_ID, FetchRequest(timestamp=1))
    assert inside.wait(5)
    assert not worker.stop()  # asked to stop, waited 50 ms, left to end with the process
    assert party.troubles == ["a song did not stop in time: it ends with the server"]
    release.set()
    wait_for(worker.stop)  # the thread ends once the stage is over
    assert party.hub.states(ALPHA)[-1] == "downloading"  # it stopped after the stage
    assert world.renderer.requests == []


def test_the_application_stops_its_worker_and_its_streams_with_the_lifespan(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    party = Party(world)

    def no_scan(*_args: object) -> ScanReport:
        return REPORT

    monkeypatch.setattr(app_module, "scan", no_scan)  # the fake store is no place
    # for a scan beside a song that is being made: it is not made for two threads
    app = create_app(party.setup, party.log.append)
    with TestClient(app) as client:  # runs the lifespan: the scan and the worker start
        key = {"Authorization": "Bearer alpha-key"}
        assert (
            client.post(
                f"/api/song/v0/items/{SONG_ID}/fetch", json={"timestamp": 1}, headers=key
            ).status_code
            == 202
        )
        service = app.state.service
        wait_for(lambda: bool(world.renderer.requests))
    assert app.state.hub.closed  # the end of the lifespan ended the streams
    assert not service.work_next(wait=False)
