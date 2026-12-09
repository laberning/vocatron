"""The downloads of the provider server: fetch, cancel, the worker and the snapshot of a stream.

Everything that decides is a rule in ``vocatron.core.provider`` (``downloads``, ``facts``,
``line``, ``handover``); this module carries out their effects and keeps the numbers they need
(ADR-0060, ADR-0061). Every download is read, changed by a rule and written back under one lock,
for the worker and the endpoints alike, and the events of a change are given to the hub under the
same lock, so a stream that is opened (its snapshot is taken under the lock too) sees every change
once, either in the snapshot or as a live event.

The songs are made one at a time by a thread that calls ``work_next`` (see ``Worker`` in
``vocatron.provider.runtime``); progress events of a running song are thinned (``thin``), and one
that was held back is sent when its second is over, by a timer that is injected for the tests.
"""

import asyncio
import threading
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import override

from pydantic import ValidationError

from vocatron.core.library.track import Track
from vocatron.core.progress import Timings
from vocatron.core.provider.downloads import (
    CheckTrack,
    Download,
    Emit,
    Enqueue,
    Fetch,
    Finished,
    Result,
    Sent,
    Step,
    Withdraw,
    estimated,
    held_for,
    in_stream,
    needs_its_track,
    on_cancel,
    on_fetch,
    on_result,
    request_id,
    thin,
)
from vocatron.core.provider.downloads import Failed as WorkFailed
from vocatron.core.provider.downloads import Stopped as WorkStopped
from vocatron.core.provider.facts import Outlook, facts_of, on_line
from vocatron.core.provider.handover import HandedOver
from vocatron.core.provider.line import Line, finish, start_next
from vocatron.core.provider.line import cancel as cancel_request
from vocatron.core.provider.line import enqueue as enqueue_request
from vocatron.core.provider.song_log import (
    end_line,
    making_line,
    progress_due,
    progress_line,
)
from vocatron.core.provider.wire import FetchRequest
from vocatron.core.report import step_line
from vocatron.core.status import StageOutcome
from vocatron.engines.protocols import FileStore, LibraryIndex
from vocatron.provider.hub import Hub, Subscription
from vocatron.stages.batch import Hooks, StopFlag
from vocatron.stages.cdg import idle_stages
from vocatron.stages.library import library_file, refresh_track
from vocatron.stages.progress import NullSink, load_timings
from vocatron.stages.request import (
    Failed,
    Handed,
    Requested,
    SongProgress,
    handover_folder,
    make_requested,
    plan_requested,
    still_handed_over,
    track_there,
)
from vocatron.stages.serve import ServerSetup

Later = Callable[[float, Callable[[], None]], Callable[[], None]]
"""Runs a function after some seconds and returns the function that cancels it."""

type Key = tuple[str, str]
"""A download: the consumer and the item."""


def timer(seconds: float, action: Callable[[], None]) -> Callable[[], None]:
    """Run ``action`` in a thread after ``seconds``; return the function that cancels it."""
    thread = threading.Timer(seconds, action)
    thread.daemon = True  # a timer must never hold up the end of the server
    thread.start()
    return thread.cancel


def outcome(requested: Requested) -> Result:
    """Return what became of a requested song as the result a download takes."""
    match requested:
        case Handed(path=path):
            return Finished(path)
        case Failed(message=message):
            return WorkFailed(message)
        case _:
            return WorkStopped()


class _SongLog(NullSink):
    """A progress sink that logs the song that is made: its start, its stages and how far it is.

    The start is logged with the first stage, so a song whose track is already in the hand-over
    folder (another consumer asked for it before) is answered without a line. Starts and ends of
    stages come from the stage loop on the worker thread. The progress may come from another
    thread (a stage reports it), so the stage and the time of the last line are kept, and every
    line is written, under a lock of the log's own (it guards nothing else and the log takes no
    other lock): the lines come out in the order of the events. A progress line is written when
    ``progress_due`` says so, counted from the start and from each progress line, and not for a
    stage that says it is through (its own line follows). The stages in ``silent`` get no line:
    they are part of every run but make nothing in this one.
    """

    def __init__(
        self,
        log: Callable[[str], None],
        name: str,
        expected: float,
        now: Callable[[], float],
        silent: frozenset[str] = frozenset(),
    ) -> None:
        self._log = log
        self._silent = silent
        self._start = making_line(name, expected)
        self._now = now
        self._lock = threading.Lock()
        self._stage: str | None = None
        self._ending = False  # the stage reported that it is through: its own line follows
        self._last = 0.0
        self.started = False

    @override
    def stage_started(self, stage: str) -> None:
        with self._lock:
            self._stage, self._ending = (None if stage in self._silent else stage), False
            if not self.started:
                self.started = True
                self._last = self._now()
                self._log(self._start)

    @override
    def stage_progress(self, fraction: float) -> None:
        with self._lock:
            self._ending = fraction >= 1.0

    @override
    def stage_finished(
        self, stage: str, outcome: StageOutcome, seconds: float, device: str | None
    ) -> None:
        with self._lock:
            self._stage = None
            if stage not in self._silent:
                self._log(step_line(stage, outcome.action, seconds))

    def progress(self, progress: SongProgress) -> None:
        """Log how far the song is when a line is due and a stage is working."""
        with self._lock:
            stage, now = self._stage, self._now()
            if stage is None or self._ending or not progress_due(self._last, now):
                return
            self._last = now
            self._log(progress_line(stage, progress.fraction, progress.left))


class Service:
    """The fetch, cancel and status of the downloads, and the song that is being made."""

    def __init__(
        self,
        setup: ServerSetup,
        hub: Hub,
        log: Callable[[str], None],
        later: Later = timer,
    ) -> None:
        """Prepare the service; nothing runs until ``work_next`` is called.

        Args:
            setup: The music folder, the configuration and the engines.
            hub: Receives every event; the status streams read from it.
            log: Receives the lines of the song that is made (its start, its stages, its
                end) and a line for what went wrong in the worker.
            later: Runs a held-back event when its second is over; threads by default.
        """
        self._setup = setup
        self._hub = hub
        self._log = log
        self._later = later
        self._lock = threading.Lock()
        self._work = threading.Condition(self._lock)  # the worker waits here for a request
        self._handle: LibraryIndex | None = None
        self._line = Line()
        self._requests: dict[str, Key] = {}  # the requests in the line, by id
        self._expected: dict[str, float] = {}  # the seconds of the own work of the songs in it
        self._fraction = 0.0  # how far the running song is
        self._left = 0.0  # and the seconds it still needs
        self._stop: StopFlag | None = None
        self._sent: dict[Key, Sent] = {}
        self._held: dict[Key, Callable[[], None]] = {}  # the held-back events, and their timers
        self._closing = False

    # ---- what the endpoints call

    def fetch(self, consumer: str, item: str, body: FetchRequest) -> bool:
        """Apply a fetch of ``item`` by ``consumer``.

        The audio file is looked at as it is now first (``refresh_track``), so a file that
        changed is made again and one that is gone is unknown. What the rule needs from the
        files (is the handed-over track still there, how long will the song take) is looked up
        without the lock, which may wait for a slow disk, and the rule is applied again to the
        download as it is then.

        Returns:
            ``False`` when the item is unknown (``404``), else ``True``.
        """
        setup = self._setup
        track = refresh_track(setup.folder, setup.config, setup.engines, item)
        if track is None:
            return False
        try:
            fetch = Fetch(
                consumer=consumer,
                item=item,
                title=track.title,
                artist=track.artist or "",
                timestamp=body.timestamp,
                meta=body.meta,
            )
        except ValidationError:
            return False  # a field over its limit: the search never shows such a song either
        rid = request_id(consumer, item)
        place: bool | None = None  # the track of a complete download is in place
        seconds: float | None = None  # the expected seconds of the song's own work
        while True:  # at most three rounds: each lookup is made once
            with self._lock:
                index = self._index()
                if index is None:
                    return False
                stored = index.download(consumer, item)
                facts = facts_of(self._outlook(), rid, item, track_in_place=place)
                step = on_fetch(stored, facts, fetch)
                check = any(isinstance(effect, CheckTrack) for effect in step.effects)
                record = index.handed_over(track.id) if check else None
                enqueues = any(isinstance(effect, Enqueue) for effect in step.effects)
                plan = not check and seconds is None and item not in self._expected and enqueues
                if not check and not plan:
                    index.put_download(step.download)
                    if seconds is not None and enqueues:  # not for a song that is not in the line
                        self._expected.setdefault(item, seconds)
                    self._carry_out(step)
                    return True
            if check:
                place = self._track_in_place(track, record)
            else:
                seconds = self._seconds(track)

    def cancel(self, consumer: str, item: str) -> bool:
        """Apply a cancel of ``item`` by ``consumer``.

        Returns:
            ``False`` when the consumer has no download of the item (``404``), else ``True``.
        """
        with self._lock:
            index = self._index()
            stored = None if index is None else index.download(consumer, item)
            if index is None or stored is None:
                return False
            step = on_cancel(stored)
            if step.download != stored:
                index.put_download(step.download)
            self._carry_out(step)
            self._update_all()  # the songs behind a withdrawn one are nearer now
        return True

    def open_stream(
        self, consumer: str, since: float | None, loop: asyncio.AbstractEventLoop
    ) -> tuple[list[Download], Subscription]:
        """Open a status stream of ``consumer``: its snapshot and the feed of what follows.

        Both are made under the lock, so no event is lost or doubled between them. The caller
        closes the feed when the stream ends. A download that ``needs_its_track`` (a complete
        one) is left out of the snapshot when its track is no longer in the hand-over folder
        (deleted by hand). The record of the track is read under the lock and the folder is
        looked at after it: an event of a fetch that comes in between is on the feed, so the
        consumer still ends with the state of now.

        Returns:
            The downloads of the consumer with ``timestamp >= since``, each with an estimate made
            now, and the subscription.
        """
        with self._lock:
            feed = self._hub.subscribe(consumer, since, loop)
            index = self._index()
            if index is None:
                return [], feed
            stored = index.downloads_of(consumer)
            shown = [self._fresh(d) for d in stored if in_stream(d, since)]
            records = {d.item: index.handed_over(d.item) for d in shown if needs_its_track(d)}
        if not records:
            return shown, feed
        handover, store = self._handover()
        there = {item: track_there(record, handover, store) for item, record in records.items()}
        return [d for d in shown if there.get(d.item, True)], feed

    # ---- the worker

    def work_next(self, *, wait: bool = True) -> bool:
        """Make the next song of the line, if there is one.

        Args:
            wait: Wait until a request comes (or the service stops) instead of returning.

        Returns:
            Whether a song was taken; ``False`` for nothing to do (``wait`` off) or a stop.
        """
        with self._lock:
            while not self._closing and not self._line.waiting:
                if not wait:
                    return False
                self._work.wait()
            # The flag is in place before the last look at ``_closing``, so a ``begin_shutdown``
            # (it takes no lock) either finds the flag or is seen here.
            stop = self._stop = StopFlag()
            line, entry = start_next(self._line)
            if self._closing or entry is None:
                self._stop = None
                return False
            self._line = line
            self._fraction, self._left = 0.0, self._expected.get(entry.song, 0.0)
            found = self._song(entry.song)
            expected = self._left
        result = self._make_logged(found, stop, expected) if isinstance(found, Track) else found
        with self._lock:
            try:
                self._finish(result)
            except Exception as error:  # one failed record must not end the worker
                self._log(f"cannot record the end of a song: {error}")
        return True

    def begin_shutdown(self) -> None:
        """End the streams and ask the running song to stop, as the first Ctrl-C does.

        It takes no lock (a signal handler may call it while this thread holds one) and never
        waits.
        """
        self._closing = True
        stop = self._stop
        if stop is not None:
            stop.request()
        self._hub.close()

    def stop(self) -> None:
        """Shut down (``begin_shutdown``), wake the worker and cancel the timers."""
        self.begin_shutdown()
        with self._lock:
            self._work.notify_all()
            cancels = list(self._held.values())
            self._held.clear()
        for cancel in cancels:
            cancel()

    def close(self) -> None:
        """Close the index; call it when no thread works any more."""
        with self._lock:
            if self._handle is not None:
                self._handle.close()
                self._handle = None

    # ---- the rest: all called with the lock held

    def _index(self) -> LibraryIndex | None:
        """Return the open index, or ``None`` while the folder has not been scanned."""
        if self._handle is None:
            setup = self._setup
            file = library_file(setup.folder, setup.config)
            if not setup.engines.library.exists(file):
                return None
            self._handle = setup.engines.library.open(file)
        return self._handle

    def _now(self) -> float:
        """Return the seconds on the monotonic clock."""
        return self._setup.engines.clock.monotonic()

    def _outlook(self) -> Outlook:
        """Return the line with the numbers of the running song."""
        return Outlook(self._line, self._expected, self._fraction, self._left)

    def _carry_out(self, step: Step) -> None:
        """Do what the effects of a rule say, in their order."""
        download = step.download
        for effect in step.effects:
            match effect:
                case Enqueue(request, song):
                    self._enqueue(request, song, (download.consumer, download.item))
                case Withdraw(request):
                    self._withdraw(request)
                case Emit(emitted):
                    self._emit(emitted)
                case _:
                    pass  # CheckTrack is answered by the caller

    def _enqueue(self, request: str, song: str, key: Key) -> None:
        """Put a request in the line and wake the worker (its song's seconds are known)."""
        self._line = enqueue_request(self._line, request, song)
        self._requests[request] = key
        self._work.notify()

    def _withdraw(self, request: str) -> None:
        """Take a request out of the line; the line says whether the running song stops."""
        cancelled = cancel_request(self._line, request)
        self._line = cancelled.line
        self._requests.pop(request, None)
        if cancelled.stop and self._stop is not None:
            self._stop.request()
        self._forget_songs_out_of_line()

    def _forget_songs_out_of_line(self) -> None:
        """Drop the expected seconds of the songs that are no longer in the line.

        A song can be in the line twice over: running while it is stopped, and waiting for a
        request that came after its last one was withdrawn; its seconds stay for the waiting one.
        """
        songs = {entry.song for entry in self._line.entries()}
        self._expected = {song: s for song, s in self._expected.items() if song in songs}

    def _fresh(self, download: Download) -> Download:
        """Return ``download`` with the estimate of this moment (``None`` without work behind)."""
        left = self._outlook().waits().get(request_id(download.consumer, download.item))
        return estimated(download, left)

    def _emit(self, download: Download) -> None:
        """Send the event of ``download`` to the streams of its consumer."""
        self._sent[download.consumer, download.item] = Sent(download.status, self._now())
        self._hub.publish(self._fresh(download))

    def _update_all(self) -> None:
        """Bring the progress and the waiting time of every download in the line up to date."""
        for request in list(self._requests):
            self._update_logged(request)

    def _update_logged(self, request: str) -> None:
        """``_update`` one download; one that cannot be recorded is logged, not raised.

        Its progress is not final (the next report tries again), and it must neither hold up the
        downloads of other consumers nor fail the song, a cancel or a timer.
        """
        try:
            self._update(request)
        except Exception as error:  # a locked or broken index: see the docstring
            self._log(f"cannot record the progress of a song: {error}")

    def _update(self, request: str) -> None:
        """Apply the progress, or the waiting time, of ``request``'s download; thinned.

        Nothing is sent once the service stops: the streams are over, and no timer is started.
        """
        if self._closing:
            return
        index = self._index()
        key = self._requests.get(request)
        stored = None if index is None or key is None else index.download(*key)
        if index is None or key is None or stored is None:
            return
        step = on_line(stored, self._outlook(), request)
        if not any(isinstance(effect, Emit) for effect in step.effects):
            return
        now = self._now()
        previous = self._sent.get(key)
        if previous is not None and not thin(previous, now, step.download):
            if key not in self._held:  # one timer per download: it sends the latest state
                self._held[key] = self._later(held_for(previous, now), partial(self._flush, key))
            return
        index.put_download(step.download)
        self._emit(step.download)

    def _flush(self, key: Key) -> None:
        """Send the latest state of a download whose event was held back (its second is over)."""
        with self._lock:
            self._held.pop(key, None)
            request = request_id(*key)
            if request in self._requests:
                self._update_logged(request)

    # ---- the song that is made

    def _song(self, song: str) -> Track | Result:
        """Return the row of ``song``, or the failure of its work when there is none."""
        try:
            index = self._index()
            track = None if index is None else index.get(song)
        except Exception as error:  # the index cannot be read now: this song fails, not the worker
            self._log(f"cannot read a requested song from the index: {error}")
            return WorkFailed(f"the library index cannot be read: {error}")
        return WorkFailed("the song is no longer in the library") if track is None else track

    def _track_in_place(self, track: Track, record: HandedOver | None) -> bool:
        """Say whether the song was handed over as its file is now, and the track is still there.

        Called without the lock: it looks at the hand-over folder.
        """
        handover, store = self._handover()
        return still_handed_over(record, track, handover, store)

    def _handover(self) -> tuple[Path, FileStore]:
        """Return the hand-over folder and the store that looks into it."""
        setup = self._setup
        store = setup.engines.store
        return handover_folder(setup.folder, setup.config, store), store

    def _timings(self) -> Timings:
        """Return the learnt speeds of this machine as they are now (the defaults without any)."""
        path = self._setup.timings
        return Timings() if path is None else load_timings(self._setup.engines.store, path)

    def _seconds(self, track: Track) -> float:
        """Return the expected seconds of the song's own work; called without the lock."""
        setup = self._setup
        _, seconds = plan_requested(
            track, setup.folder, setup.config, setup.engines, self._timings()
        )
        return sum(seconds.values())

    def _make_logged(self, track: Track, stop: StopFlag, expected: float) -> Result:
        """``_make`` the song and log its start, its stages and its end; the lock is not held.

        A song that is complete without any stage (its track was already there) is not logged.
        """
        started = self._now()
        silent = idle_stages(self._setup.config)
        sink = _SongLog(self._log, track.name, expected, self._now, silent)
        result = self._make(track, stop, sink)
        if sink.started or not isinstance(result, Finished):
            self._log(end_line(track.name, result, self._now() - started))
        return result

    def _make(self, track: Track, stop: StopFlag, sink: _SongLog) -> Result:
        """Make the song and return what became of it; the lock is not held."""
        setup = self._setup

        def on_progress(progress: SongProgress) -> None:
            sink.progress(progress)
            self._progress(progress)

        try:
            requested = make_requested(
                track,
                setup.folder,
                setup.config,
                setup.engines,
                Hooks(sink=sink, stop=stop),
                timings=self._timings(),
                on_progress=on_progress,
            )
        except Exception as error:  # one song must never end the worker (as in a batch)
            return WorkFailed(str(error) or type(error).__name__)
        return outcome(requested)

    def _progress(self, progress: SongProgress) -> None:
        """Take the progress of the running song (called by the worker's thread)."""
        with self._lock:
            if self._closing:
                return
            self._fraction, self._left = progress.fraction, progress.left
            self._update_all()

    def _finish(self, result: Result) -> None:
        """Give the result to the downloads of the song's requests and end its run."""
        running = self._line.running
        requests = () if running is None else running.requests
        try:
            for request in requests:
                key = self._requests.pop(request, None)
                if key is None:
                    continue
                try:
                    self._complete(key, result)
                except Exception as error:  # one record that fails must not leave the others
                    self._log(f"cannot record the end of a song: {error}")
        finally:
            self._line = finish(self._line)
            self._stop = None
            self._forget_songs_out_of_line()
            self._fraction = self._left = 0.0
        self._update_all()

    def _complete(self, key: Key, result: Result) -> None:
        """Apply the result of the work to one download."""
        index = self._index()
        stored = None if index is None else index.download(*key)
        if index is None or stored is None:
            return
        try:
            step = on_result(stored, result)
        except ValidationError as error:  # a hand-over path the wire cannot carry
            step = on_result(stored, WorkFailed(f"the track cannot be reported: {error}"))
        if step.effects:
            index.put_download(step.download)
            self._carry_out(step)
