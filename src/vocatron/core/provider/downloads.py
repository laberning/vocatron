"""The rules of a provider download (ADR-0061): what a fetch, a cancel and the work do to it.

A download is one consumer's request for one item. Every rule is a pure function: it takes the
download as it is and the facts it needs (is work running, is the file in place), and returns the
new download with the effects that the caller has to carry out (``Emit``, ``Enqueue``,
``Withdraw``, ``CheckTrack``). Nothing here looks anything up, reads a clock or does I/O; the
downloads of all consumers live in the library index, the work in the line of requested songs.

The states are ``pending``, ``downloading``, ``complete``, ``error`` and ``canceled``; the last
three are final (a new fetch starts a new download).
"""

import math
import re
from dataclasses import dataclass
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict, model_validator

from vocatron.core.provider.serving import PROVIDER_NAME
from vocatron.core.provider.wire import (
    MAX_ETA,
    MAX_TEXT,
    AbsolutePath,
    Artist,
    DownloadState,
    DownloadStatus,
    ErrorText,
    ItemId,
    Meta,
    Timestamp,
    Title,
)

EVENT_SECONDS = 1.0
"""At most one progress event of a download per this many seconds."""

FALLBACK_ERROR = "the song could not be made"
"""The message of a failure that came without one."""

ACTIVE: frozenset[DownloadStatus] = frozenset({"pending", "downloading"})
"""The states of a download that is not finished."""

_NUMBER = re.compile(r"\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*", re.ASCII)


class Download(BaseModel):
    """One consumer's download of one item.

    Attributes:
        consumer: The identity of the consumer (``vocatron.core.provider.auth.consumer_id``).
        item: The item id.
        status: The state.
        progress: From 0 to 1: 0 while pending, exactly 1 when complete, the last value when
            canceled or failed.
        eta: Expected seconds until complete (at most one day); only while pending or
            downloading.
        timestamp: The number of the consumer's latest fetch, echoed as it was.
        meta: The consumer's metadata of its latest fetch, echoed as it was.
        title: The title of the song when the download was started.
        artist: The artist of the song, empty when unknown.
        path: The path of the finished file as the consumer sees it; set exactly when complete.
        error: Why it failed; set exactly when the status is ``error``.
    """

    model_config = ConfigDict(frozen=True)

    consumer: str
    item: ItemId
    status: DownloadStatus
    progress: float = 0.0
    eta: float | None = None
    timestamp: Timestamp
    meta: Meta | None = None
    title: Title
    artist: Artist
    path: AbsolutePath | None = None
    error: ErrorText | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Download:
        """Check what the status promises about the other fields."""
        problem = None
        if not 0 <= self.progress <= 1:
            problem = "progress is from 0 to 1"
        elif self.eta is not None and (self.status not in ACTIVE or not 0 <= self.eta <= MAX_ETA):
            problem = "eta belongs to a pending or downloading download and is at most a day"
        elif self.status == "pending" and self.progress != 0:
            problem = "a pending download has progress 0"
        elif self.status == "complete" and self.progress != 1:
            problem = "a complete download has progress 1"
        elif (self.path is not None) != (self.status == "complete"):
            problem = "a path belongs to a complete download, and a complete one has it"
        elif (self.error is not None) != (self.status == "error"):
            problem = "an error text belongs to a failed download, and a failed one has it"
        if problem is not None:
            raise ValueError(problem)
        return self


class Fetch(BaseModel):
    """A fetch of an item, as the rules need it.

    Attributes:
        consumer: The consumer that asks.
        item: The item id.
        title: The title of the song, from the index.
        artist: Its artist, empty when unknown.
        timestamp: The consumer's number of this fetch.
        meta: The consumer's metadata, or ``None``.
    """

    model_config = ConfigDict(frozen=True)

    consumer: str
    item: ItemId
    title: Title
    artist: Artist
    timestamp: Timestamp
    meta: Meta | None = None


@dataclass(frozen=True)
class Work:
    """The work that runs, or waits, for a song.

    Attributes:
        running: The song is being made now; else it waits in the line.
        progress: How far the running song is, from 0 to 1.
        seconds_left: The expected seconds until it is done, if known.
    """

    running: bool
    progress: float = 0.0
    seconds_left: float | None = None


@dataclass(frozen=True)
class Facts:
    """What a fetch needs to know about the world; the caller looks it up.

    Attributes:
        own_work: This download's own request is in the line (waiting or running).
        song_work: The work for the song that other requests have started, or ``None``. A song
            that is being stopped has no work.
        track_in_place: Whether the file a complete download was handed over as is still in
            place; ``None`` when not looked up yet (only a complete download needs it: the rule
            then asks for the check with ``CheckTrack``).
    """

    own_work: bool = False
    song_work: Work | None = None
    track_in_place: bool | None = None


@dataclass(frozen=True)
class Emit:
    """Send the event of ``download`` to the consumer's open streams that its timestamp passes."""

    download: Download


@dataclass(frozen=True)
class Enqueue:
    """Put request ``request`` for song ``song`` in the line (it joins work for the song)."""

    request: str
    song: str


@dataclass(frozen=True)
class Withdraw:
    """Take request ``request`` out of the line.

    The line decides whether the work stops (``vocatron.core.provider.line.cancel``): only when
    no request of another consumer is left for the running song. A request that is not in the
    line (its work was lost in a restart) changes nothing there.
    """

    request: str


@dataclass(frozen=True)
class CheckTrack:
    """Look whether the complete download's file is still in place, then ask again.

    The file is the one Vocatron handed over; ``path`` is where the consumer sees it, which may
    differ from where Vocatron put it.
    """


type Effect = Emit | Enqueue | Withdraw | CheckTrack


class Step(NamedTuple):
    """The outcome of a rule: the download after it and what has to be done."""

    download: Download
    effects: tuple[Effect, ...]


@dataclass(frozen=True)
class Finished:
    """The work made the file; ``path`` is where the consumer finds it."""

    path: str


@dataclass(frozen=True)
class Failed:
    """The work failed with ``message``."""

    message: str


@dataclass(frozen=True)
class Stopped:
    """The work was stopped before it was done; nothing is known about the song."""


type Result = Finished | Failed | Stopped


@dataclass(frozen=True)
class Sent:
    """The last event that was sent for a download, whatever rule made it (see ``thin``)."""

    status: DownloadStatus
    at: float


def request_id(consumer: str, item: str) -> str:
    """Return the id of the request in the line for the consumer's download of ``item``.

    The length of the consumer comes first, so two different pairs never give the same id.
    """
    return f"{len(consumer)}:{consumer}{item}"


def _replace(download: Download, **changes: object) -> Download:
    """Return ``download`` with ``changes``, checked again."""
    return Download.model_validate({**download.model_dump(), **changes})


def clamp_progress(fraction: float) -> float:
    """Return ``fraction`` limited to 0..1 (not a number counts as 0)."""
    return 0.0 if math.isnan(fraction) else min(max(fraction, 0.0), 1.0)


def clamp_eta(seconds: float | None) -> float | None:
    """Return ``seconds`` limited to 0..one day; unknown or not a number gives ``None``."""
    if seconds is None or math.isnan(seconds):
        return None
    return min(max(seconds, 0.0), float(MAX_ETA))


def cut_text(text: str, limit: int = MAX_TEXT) -> str:
    """Return ``text`` cut to at most ``limit`` UTF-8 bytes without breaking a character."""
    return text.encode("utf-8")[:limit].decode("utf-8", errors="ignore")


def _begin(fetch: Fetch, work: Work | None) -> Download:
    """Return the new download of ``fetch``: pending, or in the state of the work it joins."""
    status: DownloadStatus = "pending"
    progress = 0.0
    eta = None if work is None else clamp_eta(work.seconds_left)
    if work is not None and work.running:
        status = "downloading"
        progress = clamp_progress(work.progress)
    return Download(
        consumer=fetch.consumer,
        item=fetch.item,
        status=status,
        progress=progress,
        eta=eta,
        timestamp=fetch.timestamp,
        meta=fetch.meta,
        title=fetch.title,
        artist=fetch.artist,
    )


def on_fetch(download: Download | None, facts: Facts, fetch: Fetch) -> Step:
    """Apply a fetch to the consumer's download of the item (``None`` when it has none).

    A download that is pending or downloading with its own work behind it, or complete with its
    file in place, keeps its work: its ``timestamp`` and ``meta`` are replaced (no ``meta``
    removes it) and the current state is emitted again. Any other case starts a new download with
    the timestamp and meta of the fetch, in the state of the work for the song if there is some,
    else pending, and puts the request in the line. A complete download whose file was not
    looked at yet (``facts.track_in_place`` is ``None``) changes nothing and asks for
    ``CheckTrack``: look, then call again.

    Returns:
        The download and its effects; there is always an ``Emit`` unless the file has to be
        checked first.
    """
    keeps = False
    if download is not None:
        if download.status in ACTIVE:
            keeps = facts.own_work
        elif download.status == "complete":
            if facts.track_in_place is None:
                return Step(download, (CheckTrack(),))
            keeps = facts.track_in_place
    if download is not None and keeps:
        replaced = _replace(download, timestamp=fetch.timestamp, meta=fetch.meta)
        return Step(replaced, (Emit(replaced),))
    started = _begin(fetch, facts.song_work)
    enqueue = Enqueue(request_id(fetch.consumer, fetch.item), fetch.item)
    return Step(started, (enqueue, Emit(started)))


def on_cancel(download: Download) -> Step:
    """Apply a cancel to an existing download.

    A pending or downloading download becomes ``canceled`` (progress and timestamp as they are)
    and its request leaves the line; the line stops the work only when no other consumer's
    request is left for it. A finished download stays as it is and is emitted again.
    """
    if download.status not in ACTIVE:
        return Step(download, (Emit(download),))
    canceled = _replace(download, status="canceled", eta=None)
    withdraw = Withdraw(request_id(download.consumer, download.item))
    return Step(canceled, (withdraw, Emit(canceled)))


def on_progress(download: Download, fraction: float, seconds_left: float | None) -> Step:
    """Apply the progress of the work: the download is downloading, its progress never falls.

    A download that is not pending or downloading, or that would not change, gives no effect.
    The caller thins the events with ``thin``.
    """
    if download.status not in ACTIVE:
        return Step(download, ())
    moved = _replace(
        download,
        status="downloading",
        progress=max(download.progress, clamp_progress(fraction)),
        eta=clamp_eta(seconds_left),
    )
    return Step(moved, () if moved == download else (Emit(moved),))


def on_wait(download: Download, seconds_left: float | None) -> Step:
    """Apply a new expected waiting time to a pending download; other states are left alone."""
    if download.status != "pending":
        return Step(download, ())
    waiting = _replace(download, eta=clamp_eta(seconds_left))
    return Step(waiting, () if waiting == download else (Emit(waiting),))


def on_result(download: Download, result: Result) -> Step:
    """Apply what became of the work.

    A pending or downloading download becomes ``complete`` (progress 1, with the path) or
    ``error`` (the message cut to 1024 bytes, the last progress kept). A stopped work changes
    nothing (its requests were withdrawn; one that came after waits for a new run), and a
    finished download is never changed.
    """
    if download.status not in ACTIVE:
        return Step(download, ())
    match result:
        case Finished(path):
            done = _replace(download, status="complete", progress=1.0, eta=None, path=path)
        case Failed(message):
            failed = cut_text(message) or FALLBACK_ERROR
            done = _replace(download, status="error", eta=None, error=failed)
        case Stopped():
            return Step(download, ())
    return Step(done, (Emit(done),))


def estimated(download: Download, seconds_left: float | None) -> Download:
    """Return ``download`` with the estimate made now, for an event that is sent now.

    The description measures ``eta`` from when an event is sent, so the one a rule stored earlier
    is not sent: a snapshot, a re-sent event and a live event carry the estimate of the moment
    (``None`` when nothing is known, for instance for a download whose work a restart lost). Only
    a pending or downloading download has one.
    """
    if download.status not in ACTIVE:
        return download
    return _replace(download, eta=clamp_eta(seconds_left))


def to_event(download: Download, icon_url: str) -> DownloadState:
    """Return the status event of ``download``; the source is Vocatron."""
    return DownloadState(
        id=download.item,
        status=download.status,
        progress=download.progress,
        eta=download.eta,
        timestamp=download.timestamp,
        title=download.title,
        artist=download.artist,
        source=PROVIDER_NAME,
        iconUrl=icon_url,
        error=download.error,
        path=download.path,
        meta=download.meta,
    )


def parse_since(text: str | None) -> float | None:
    """Return the ``since`` of a status stream, or ``None`` for no filter.

    Only a decimal number counts (a sign, digits, a point, an exponent); missing, empty,
    non-numeric and not finite values (``nan``, ``inf``, an overflow) give no filter.
    """
    if text is None or _NUMBER.fullmatch(text) is None:
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def in_stream(download: Download, since: float | None) -> bool:
    """Say whether a stream with ``since`` shows ``download``, in its snapshot and live."""
    return since is None or download.timestamp >= since


def needs_its_track(download: Download) -> bool:
    """Say whether a snapshot shows ``download`` only while its track is in the hand-over folder.

    That is a complete download: its ``path`` names the track, and once the track is deleted by
    hand what it says is no longer true. The consumer asks again for a song it misses, and the
    fetch makes the song again. A download in any other state names no track and is always shown.
    """
    return download.status == "complete"


def thin(previous: Sent | None, now: float, download: Download) -> bool:
    """Say whether a progress event of ``download`` at ``now`` is sent.

    A change of status always passes; otherwise at most one event every ``EVENT_SECONDS`` (a
    clock that went back counts as time passed). Only the events of ``on_progress`` and
    ``on_wait`` are thinned; those of a fetch, a cancel and a result are always sent.
    ``previous`` is the last event sent of the download, whatever rule made it. An event that
    does not pass is not dropped for good: the caller sends the download's latest state once
    ``EVENT_SECONDS`` have passed, unless a newer event was sent meanwhile, so the last estimate
    always arrives.
    """
    if previous is None or previous.status != download.status:
        return True
    return not 0 <= now - previous.at < EVENT_SECONDS


def held_for(previous: Sent, now: float) -> float:
    """Return the seconds until a progress event held back by ``thin`` may be sent.

    The event of a download whose last event was sent at ``previous.at`` passes ``thin`` after
    this many seconds from ``now`` (none when it passes already, also for a clock that went back).
    """
    elapsed = now - previous.at
    return 0.0 if elapsed < 0 else max(EVENT_SECONDS - elapsed, 0.0)
