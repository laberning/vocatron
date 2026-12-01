"""Stage 1: property tests of the download rules against a small model of the work (ADR-0061).

Random sequences of fetches, cancels, progress, results, lost files and restarts from several
consumers run through the rules with the real waiting line as the work and the in-memory index
as the store. After every step the invariants of the rules must hold.
"""

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from fakes.library import InMemoryLibrary
from vocatron.core.provider.downloads import (
    ACTIVE,
    CheckTrack,
    Download,
    Effect,
    Emit,
    Enqueue,
    Facts,
    Failed,
    Fetch,
    Finished,
    Sent,
    Step,
    Stopped,
    Withdraw,
    Work,
    clamp_progress,
    in_stream,
    on_cancel,
    on_fetch,
    on_progress,
    on_result,
    on_wait,
    request_id,
    thin,
    to_event,
)
from vocatron.core.provider.line import Line, cancel, enqueue, finish, start_next
from vocatron.engines.protocols import LibraryIndex

CONSUMERS = ("c1", "c2", "c3")
ITEMS = ("x", "y")
ICON = "http://localhost/icon.svg"
FINAL = {"complete", "error", "canceled"}
NEXT_STATES = {
    "pending": {"pending", "downloading", "complete", "error", "canceled"},
    "downloading": {"downloading", "complete", "error", "canceled"},
    "complete": {"complete"},
    "error": {"error"},
    "canceled": {"canceled"},
}

keys = st.tuples(st.sampled_from(CONSUMERS), st.sampled_from(ITEMS))
metas = st.one_of(st.none(), st.fixed_dictionaries({"n": st.integers(0, 5)}))
timestamps = st.one_of(st.integers(0, 10), st.floats(0, 10, allow_nan=False))
fractions = st.one_of(st.floats(-1, 2), st.just(float("nan")))
seconds = st.one_of(st.none(), st.floats(-5, 10**6), st.just(float("nan")))
OPERATIONS = st.lists(
    st.one_of(
        st.tuples(st.just("fetch"), keys, timestamps, metas),
        st.tuples(st.just("cancel"), keys),
        # The same fetch and cancel, aimed at the running song and at work lost in a restart:
        # without them a random key rarely meets a song that is being stopped.
        st.tuples(st.just("fetch running"), st.sampled_from(CONSUMERS), timestamps, metas),
        st.tuples(st.just("cancel running"), st.integers(0, 2)),
        st.tuples(st.just("cancel lost"), st.integers(0, 5)),
        st.tuples(st.just("start")),
        st.tuples(st.just("progress"), fractions, seconds),
        st.tuples(st.just("wait"), seconds),
        st.tuples(st.just("finish"), st.sampled_from(["finished", "failed"])),
        st.tuples(st.just("lose"), st.sampled_from(ITEMS)),
        st.tuples(st.just("restart")),
        st.tuples(st.just("stream"), st.sampled_from(CONSUMERS), st.floats(0, 10)),
    ),
    max_size=70,
)


class World:
    """The store, the line and the files, with the rules applied the way a caller would."""

    def __init__(self) -> None:
        self.index: LibraryIndex = InMemoryLibrary().open(Path("library.db"))
        self.line = Line()
        self.files: set[str] = set()
        self.progress = 0.0
        self.orphans: set[tuple[str, str]] = set()  # waiting or running, but the work is gone
        self.events: list[Download] = []
        self.stop = False  # what the line said to the last withdrawal: stop the running song

    # --- helpers ----------------------------------------------------------------------------

    def all(self) -> dict[tuple[str, str], Download]:
        return {(d.consumer, d.item): d for c in CONSUMERS for d in self.index.downloads_of(c)}

    def song_work(self, item: str) -> Work | None:
        for entry in self.line.entries():
            if entry.song == item and entry.requests:
                running = self.line.running is entry
                return Work(running, self.progress if running else 0.0, 7.0)
        return None

    def carry_out(self, effects: tuple[Effect, ...], download: Download) -> list[Download]:
        """Do what the rules asked; return the events."""
        sent: list[Download] = []
        self.index.put_download(download)
        for effect in effects:
            match effect:
                case Enqueue(request, song):
                    self.line = enqueue(self.line, request, song)
                case Withdraw(request):
                    cancelled = cancel(self.line, request)
                    self.line, self.stop = cancelled.line, cancelled.stop
                case Emit(emitted):
                    to_event(emitted, ICON)  # a valid event, or it raises
                    sent.append(emitted)
                case CheckTrack():
                    raise AssertionError("the check is answered before the effects are carried")
        self.events.extend(sent)
        return sent

    # --- operations -------------------------------------------------------------------------

    def fetch(self, key: tuple[str, str], timestamp: float, meta: dict[str, Any] | None) -> None:
        consumer, item = key
        before = self.index.download(consumer, item)
        own = self.line.find(request_id(consumer, item)) is not None
        request = Fetch(
            consumer=consumer, item=item, title="T", artist="", timestamp=timestamp, meta=meta
        )
        work = self.song_work(item)
        facts = Facts(own_work=own, song_work=work)
        step = on_fetch(before, facts, request)
        if step.effects == (CheckTrack(),):
            assert before is not None
            assert before.status == "complete"
            assert step.download == before
            facts = Facts(own, work, track_in_place=item in self.files)
            step = on_fetch(before, facts, request)
        others = self.others(consumer)
        sent = self.carry_out(step.effects, step.download)
        assert sent, "an accepted fetch yields an event"
        assert {d.consumer for d in sent} == {consumer}
        assert self.others(consumer) == others
        new = step.download
        assert (new.timestamp, new.meta) == (timestamp, meta)  # always the fetch's own
        kept = not any(isinstance(e, Enqueue) for e in step.effects)
        if kept:
            assert before is not None
            assert (new.status, new.progress, new.path) == (
                before.status,
                before.progress,
                before.path,
            )
            assert before.status in ACTIVE or item in self.files
        else:
            # A new download: it joins running work in that work's state, else it is pending.
            assert new.status == ("downloading" if work is not None and work.running else "pending")
            assert before is None or not (before.status in ACTIVE and own)
        self.orphans.discard(key)

    def cancel(self, key: tuple[str, str]) -> None:
        consumer, item = key
        before = self.index.download(consumer, item)
        if before is None:
            return  # a cancel of nothing is not accepted (404): no event, no change
        rid = request_id(consumer, item)
        entry = self.line.find(rid)
        step = on_cancel(before)
        others = self.others(consumer)
        other_requests = self.requests_of_others(consumer)
        line = self.line
        running = line.running
        self.stop = False
        sent = self.carry_out(step.effects, step.download)
        assert sent, "an accepted cancel yields an event"
        assert {d.consumer for d in sent} == {consumer}
        assert self.others(consumer) == others
        assert self.requests_of_others(consumer) == other_requests  # nobody else's work goes
        if before.status in FINAL:
            assert step.download == before
            assert step.effects == (Emit(before),)
        else:
            assert step.download.status == "canceled"
            assert step.download.progress == before.progress
            assert step.download.timestamp == before.timestamp
            assert Withdraw(rid) in step.effects
            if entry is None:
                assert self.line == line  # its work was lost: nothing else changes
            if running is not None:
                # The line says stop exactly when this was the last request of the running song.
                assert self.stop == (running.requests == (rid,))
                stopping = self.line.running is not None and not self.line.running.requests
                assert stopping == (running.requests in {(), (rid,)})
        self.orphans.discard(key)

    def fetch_running(self, consumer: str, timestamp: float, meta: dict[str, Any] | None) -> None:
        if self.line.running is not None:
            self.fetch((consumer, self.line.running.song), timestamp, meta)

    def cancel_running(self, n: int) -> None:
        requests = self.line.running.requests if self.line.running is not None else ()
        if requests:
            self.cancel(self.key_of(requests[n % len(requests)]))

    def cancel_lost(self, n: int) -> None:
        lost = sorted(self.orphans)
        if lost:
            self.cancel(lost[n % len(lost)])

    def start(self) -> None:
        self.line, _ = start_next(self.line)
        self.progress = 0.0

    def running_keys(self) -> list[tuple[str, str]]:
        if self.line.running is None:
            return []
        return [self.key_of(r) for r in self.line.running.requests]

    def key_of(self, request: str) -> tuple[str, str]:
        for key in [(c, i) for c in CONSUMERS for i in ITEMS]:
            if request_id(*key) == request:
                return key
        raise AssertionError(request)

    def apply_to_work(
        self, rule: Callable[[Download], Step], entries: list[tuple[str, str]]
    ) -> None:
        for key in entries:
            before = self.index.download(*key)
            assert before is not None
            after, effects = rule(before)
            sent = self.carry_out(effects, after)
            # Every change is sent (no download moves on, or ends, unseen) and nothing else is.
            assert sent == ([after] if after != before else [])
            assert after.consumer == before.consumer  # a rule never moves a download
            self.check_step(before, after)

    def progress_now(self, fraction: float, left: float | None) -> None:
        if self.line.running is None:
            return
        self.progress = max(self.progress, clamp_progress(fraction))
        self.apply_to_work(
            partial(on_progress, fraction=fraction, seconds_left=left), self.running_keys()
        )

    def wait(self, left: float | None) -> None:
        waiting = [self.key_of(r) for e in self.line.waiting for r in e.requests]
        self.apply_to_work(partial(on_wait, seconds_left=left), waiting)

    def finish_now(self, kind: str) -> None:
        running = self.line.running
        if running is None:
            return
        if not running.requests:
            result = Stopped()
        elif kind == "finished":
            result = Finished("/library/song.mp4")
            self.files.add(running.song)
        else:
            result = Failed("x" * 1500)
        self.apply_to_work(partial(on_result, result=result), self.running_keys())
        self.line = finish(self.line)

    def lose(self, item: str) -> None:
        self.files.discard(item)

    def restart(self) -> None:
        self.line = Line()
        self.progress = 0.0
        self.orphans = {k for k, d in self.all().items() if d.status in ACTIVE}

    # --- checks -----------------------------------------------------------------------------

    def others(self, consumer: str) -> dict[tuple[str, str], Download]:
        return {k: d for k, d in self.all().items() if k[0] != consumer}

    def requests_of_others(self, consumer: str) -> list[str]:
        mine = {request_id(consumer, i) for i in ITEMS}
        return [r for e in self.line.entries() for r in e.requests if r not in mine]

    def check_step(self, before: Download, after: Download) -> None:
        """The change of one download by progress, wait, result or cancel."""
        assert after.status in NEXT_STATES[before.status]
        if before.status in FINAL:
            assert after == before  # terminal states are immutable
        if before.status == "downloading" and after.status == "downloading":
            assert after.progress >= before.progress
        if after.status in {"canceled", "error"}:
            assert after.progress == before.progress  # the last value is kept
        assert (after.timestamp, after.meta) == (before.timestamp, before.meta)

    def check(self) -> None:
        in_line = {r for e in self.line.entries() for r in e.requests}
        active = set()
        for key, download in self.all().items():
            to_event(download, ICON)
            assert download.progress == 0 or download.status != "pending"
            if download.status == "complete":
                assert download.progress == 1
                assert download.path is not None
            if download.status == "error":
                assert download.error is not None
                assert len(download.error.encode()) <= 1024
            if download.status in ACTIVE:
                active.add(request_id(*key))
                assert request_id(*key) in in_line or key in self.orphans
            else:
                assert request_id(*key) not in in_line  # nothing waits for a finished one
            if download.status == "downloading" and key not in self.orphans:
                # Only the running song's requests are downloading: the others get its progress.
                assert self.line.running is not None
                assert request_id(*key) in self.line.running.requests
        assert in_line <= active  # every request in the line has its unfinished download

    def check_streams(self, consumer: str, since: float) -> None:
        shown = [d for d in self.index.downloads_of(consumer) if in_stream(d, since)]
        assert all(d.consumer == consumer for d in shown)
        assert all(d.timestamp >= since for d in shown)
        hidden = [d for d in self.index.downloads_of(consumer) if not in_stream(d, since)]
        assert all(d.timestamp < since for d in hidden)
        assert len(shown) + len(hidden) == len(self.index.downloads_of(consumer))

    def drain(self) -> None:
        """Work through the line: every request that is left ends in a final state."""
        while self.line.waiting or self.line.running is not None:
            if self.line.running is None:
                self.start()
            self.finish_now("finished")
        for key, download in self.all().items():
            if key not in self.orphans:
                assert download.status in FINAL


BUSY = (
    # c1 and c2 lose their work in a restart; c3 and c2 then share x, which runs.
    ("fetch", ("c1", "x"), 1, None),
    ("fetch", ("c2", "y"), 1, None),
    ("start",),
    ("progress", 0.5, 30.0),
    ("restart",),
    ("fetch", ("c3", "x"), 2, None),
    ("fetch", ("c2", "x"), 2, {"n": 1}),
    ("fetch", ("c1", "y"), 2, None),
    ("start",),
    ("progress", 0.25, 60.0),
)
"""A start next to every hard case: lost work, a shared running song, a song that waits."""

STOPPING = (*BUSY, ("cancel running", 0), ("cancel running", 0))
"""As ``BUSY``, but both requests of the running song were withdrawn: it is being stopped."""


@pytest.mark.parametrize("start", [(), BUSY, STOPPING], ids=["empty", "busy", "stopping"])
@given(operations=OPERATIONS)
def test_any_sequence_of_requests_and_results_keeps_every_rule(
    start: tuple[tuple[Any, ...], ...], operations: list[tuple[Any, ...]]
) -> None:
    world = World()
    handlers: dict[str, Callable[..., None]] = {
        "fetch": world.fetch,
        "cancel": world.cancel,
        "fetch running": world.fetch_running,
        "cancel running": world.cancel_running,
        "cancel lost": world.cancel_lost,
        "start": world.start,
        "progress": world.progress_now,
        "wait": world.wait,
        "finish": world.finish_now,
        "lose": world.lose,
        "restart": world.restart,
        "stream": world.check_streams,
    }
    for name, *arguments in (*start, *operations):
        handlers[name](*arguments)
        world.check()
    world.drain()
    world.check()


@given(
    st.sampled_from(["pending", "downloading", "complete"]),
    st.floats(0, 100),
    st.floats(0, 100),
)
def test_a_stream_with_since_shows_exactly_the_downloads_from_that_timestamp_on(
    status: str, timestamp: float, since: float
) -> None:
    extra: dict[str, Any] = {"progress": 1, "path": "/a"} if status == "complete" else {}
    base: dict[str, Any] = {"consumer": "c", "item": "i", "status": status, "timestamp": timestamp}
    download = Download.model_validate(base | {"title": "T", "artist": ""} | extra)
    assert in_stream(download, since) == (timestamp >= since)
    assert in_stream(download, None)


@given(
    st.sampled_from(["pending", "downloading", "complete", "error", "canceled"]),
    st.sampled_from(["pending", "downloading", "complete", "error", "canceled"]),
    st.floats(0, 100),
    st.floats(0, 5),
)
def test_thinning_lets_a_change_of_status_pass_and_the_rest_once_a_second(
    old: Any, new: Any, at: float, later: float
) -> None:
    current = Download.model_construct(status=new)
    passed = thin(Sent(old, at), at + later, current)
    assert passed == (old != new or later >= 1.0)
