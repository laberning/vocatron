"""Builders for the tests of the provider server: a music folder, a service, recorded events."""

import asyncio
import re
import sys
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path
from typing import override

from fakes.songs import FakeWorld
from vocatron.core.library.track import item_id
from vocatron.core.provider.auth import consumer_id
from vocatron.core.provider.downloads import Download
from vocatron.core.provider.wire import FetchRequest
from vocatron.core.report import ENDED, WORK
from vocatron.engines.protocols import LibraryIndex
from vocatron.provider.hub import Hub
from vocatron.provider.service import Service
from vocatron.stages.config import Config
from vocatron.stages.library import library_file, scan
from vocatron.stages.serve import ServerSetup
from vocatron.stages.songs import with_state_folder

ROOT = Path("C:/") if sys.platform == "win32" else Path("/")  # the provider's rule: a drive there
MUSIC = ROOT / "music"
HANDOVER = ROOT / "media" / "handover"
SONG = "Artist - Title.mp3"
OTHER = "Other - Tune.mp3"
SONG_ID = item_id(SONG)
OTHER_ID = item_id(OTHER)
ALPHA = consumer_id("alpha-key")
BETA = consumer_id("beta-key")


def first_doing[**P, R](
    before: Callable[[tuple[object, ...], Mapping[str, object]], object], func: Callable[P, R]
) -> Callable[P, R]:
    """Wrap ``func`` so each call first hands its arguments to ``before``: a spy, or a slow store.

    Args:
        before: Called with the positional and the keyword arguments of each call.
        func: What is called after it, with the same arguments.

    Returns:
        A function of the same signature as ``func``.
    """

    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        before(args, kwargs)
        return func(*args, **kwargs)

    return call


class FakeLater:
    """The ``later`` of a service: nothing runs by itself, a test fires what was scheduled."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, Callable[[], None]]] = []
        self.cancelled = 0

    def __call__(self, seconds: float, action: Callable[[], None]) -> Callable[[], None]:
        self.calls.append((seconds, action))

        def cancel() -> None:
            self.cancelled += 1

        return cancel

    def fire(self, index: int = -1) -> None:
        """Run a scheduled action, as the timer does when its seconds have passed."""
        self.calls[index][1]()


class RecordingHub(Hub):
    """A hub that also keeps every event it was given, in order."""

    def __init__(self, clock: Callable[[], float]) -> None:
        super().__init__()
        self.events: list[Download] = []
        self.times: list[float] = []  # the monotonic time of each event
        self._clock = clock

    @override
    def publish(self, download: Download) -> None:
        self.events.append(download)
        self.times.append(self._clock())
        super().publish(download)

    def of(self, consumer: str, item: str | None = None) -> list[Download]:
        """Return the events of one consumer (and item), in order."""
        return [
            d for d in self.events if d.consumer == consumer and (item is None or d.item == item)
        ]

    def states(self, consumer: str, item: str | None = None) -> list[str]:
        """Return the status of each event of one consumer (and item)."""
        return [d.status for d in self.of(consumer, item)]


_TIME = r"(\d+s|\d+m \d\ds|\d+h \d\dm)"  # what ``format_duration`` writes
_WORK = "|".join(re.escape(work) for work in WORK.values())
_ENDED = "|".join(ENDED.values())
SONG_LINE = re.compile(
    rf"making .+?( \(about {_TIME}\))?"
    rf"|  ({_WORK}): (already done|({_ENDED}) {_TIME})"
    rf"|  ({_WORK}): \d+ % of the song done, about {_TIME} left"
    rf"|made .+ in {_TIME}"
    rf"|failed .+ after {_TIME}: .+"
    rf"|stopped .+ after {_TIME}",
    re.DOTALL,  # a reason may run over lines
)
"""The whole of each line the service logs for a song it makes (``core.provider.song_log``).

Each pattern takes a complete line, with the words for the real stages and their ends and the
time as ``format_duration`` writes it, so a line of trouble passes as the story of a song only if
it has the very shape of one.
"""


class Party:
    """A music folder with songs, scanned, and a ``Service`` on it with its hub and timers."""

    state: Path | None = (
        None  # set by a subclass: the state folder of a server, as ``serve`` has it
    )
    outputs: tuple[str, ...] | None = None  # set by a subclass: what a run makes, else the default

    def __init__(self, world: FakeWorld, *songs: str, **provider: object) -> None:
        self.world = world
        for name in songs or (SONG,):
            if world.store.kind(MUSIC / name) is None:  # a test may have added it with its tags
                world.add_song(MUSIC / name)
        settings: dict[str, object] = {"provider": {"handover": str(HANDOVER), **provider}}
        if self.outputs is not None:
            settings["outputs"] = list(self.outputs)
        self.config = Config.model_validate(settings)
        if self.state is not None:  # as ``vocatron serve`` does: the output outside the music
            state = self.state
            self.config = with_state_folder(MUSIC, self.config, lambda: state, world.store)
        scan(MUSIC, self.config, world.engines)
        self.setup = ServerSetup(MUSIC, self.config, world.engines, ("alpha-key", "beta-key"))
        self.hub = RecordingHub(world.clock.monotonic)
        self.later = FakeLater()
        self.log: list[str] = []
        self.service = self.new_service()

    @property
    def troubles(self) -> list[str]:
        """The logged lines that are not the story of a song (start, stages, end)."""
        return [line for line in self.log if SONG_LINE.fullmatch(line) is None]

    def new_service(self) -> Service:
        """Return a service on the same folder and index with nothing in its line: a restart."""
        return Service(self.setup, self.hub, self.log.append, self.later)


def fetch(party: Party, consumer: str = ALPHA, item: str = SONG_ID, **body: object) -> bool:
    """Fetch ``item`` for ``consumer`` with the timestamp 100 unless ``body`` says otherwise."""
    return party.service.fetch(
        consumer, item, FetchRequest.model_validate({"timestamp": 100} | body)
    )


def work(party: Party) -> bool:
    """Make the next song of the line, as the worker thread would; ``False`` when none waits."""
    return party.service.work_next(wait=False)


def world_of(party: Party) -> LibraryIndex:
    """Open the library index of the party's folder."""
    return party.world.library.open(library_file(MUSIC, party.config))


def stored(party: Party, consumer: str = ALPHA, item: str = SONG_ID) -> Download:
    """Return the download as it is stored in the index."""
    with closing(world_of(party)) as index:
        found = index.download(consumer, item)
    assert found is not None
    return found


def snapshot(party: Party, consumer: str = ALPHA, since: float | None = None) -> list[Download]:
    """Return the snapshot a status stream of ``consumer`` would start with."""
    loop = asyncio.new_event_loop()  # never run: the stream is not read here
    try:
        downloads, stream = party.service.open_stream(consumer, since, loop)
        stream.close()
    finally:
        loop.close()
    return downloads
