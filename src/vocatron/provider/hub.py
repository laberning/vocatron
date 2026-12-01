"""Delivery of the events of the downloads to the open status streams (ADR-0061).

The worker and the endpoints make events in threads; every status stream is read by an async
generator in the event loop. A ``Hub`` holds the open streams by consumer. ``publish`` may be
called from any thread and never waits for a stream: each stream has a bounded buffer and is woken
through the loop. A stream whose reader falls so far behind that its buffer is full is closed
instead of growing: the consumer reconnects and gets the snapshot of its downloads (the way the
description recovers from any lost connection), so nothing is lost for good and a dead or slow
client costs a fixed amount of memory.
"""

import asyncio
import threading
from collections import deque
from contextlib import suppress
from typing import Protocol

from vocatron.core.provider.downloads import Download, in_stream

STREAM_BUFFER = 1000
"""Most events a stream holds that its reader has not taken; one more closes the stream."""


class StreamClosed(Exception):
    """Raised by ``Feed.next`` when the stream ended: closed, overflowed, or the server stops."""


class Feed(Protocol):
    """What the generator of a status stream reads from; the tests give it a fake."""

    async def next(self, timeout: float) -> Download | None:
        """Return the next event, or ``None`` when ``timeout`` seconds pass without one.

        Raises:
            StreamClosed: If the stream is over.
        """
        ...

    def close(self) -> None:
        """Leave the hub; the stream is over."""
        ...


class Subscription:
    """One open status stream of one consumer: its buffer of events that its ``since`` passes."""

    def __init__(
        self,
        consumer: str,
        since: float | None,
        loop: asyncio.AbstractEventLoop,
        hub: Hub,
        limit: int = STREAM_BUFFER,
    ) -> None:
        """Make a stream that is read in ``loop`` and is dropped from ``hub`` when closed."""
        self.consumer = consumer
        self._since = since
        self._loop = loop
        self._hub = hub
        self._limit = limit
        self._lock = threading.Lock()
        self._buffer: deque[Download] = deque()
        self._closed = False
        self._ready = asyncio.Event()

    def push(self, download: Download) -> bool:
        """Add an event, from any thread; one that ``since`` does not pass is not added.

        A full buffer closes the stream (see the module).

        Returns:
            Whether the stream is still open.
        """
        if not in_stream(download, self._since):
            return not self._closed
        with self._lock:
            if self._closed:
                return False
            if len(self._buffer) >= self._limit:
                self._buffer.clear()
                self._closed = True
            else:
                self._buffer.append(download)
            open_ = not self._closed
        self._wake()
        return open_

    def shut(self) -> None:
        """End the stream from any thread, also from a signal handler: it takes no lock.

        A stream that ends takes no more events; the ones it holds are dropped by the reader.
        """
        self._closed = True
        self._wake()

    def close(self) -> None:
        """Leave the hub; the stream is over (the reader's cleanup)."""
        self._closed = True
        self._hub.leave(self)

    async def next(self, timeout: float) -> Download | None:
        """Return the next event; see ``Feed.next``."""
        while True:
            with self._lock:
                if self._closed:
                    raise StreamClosed
                if self._buffer:
                    return self._buffer.popleft()
                self._ready.clear()
            try:
                await asyncio.wait_for(self._ready.wait(), timeout)
            except TimeoutError:
                return None

    def _wake(self) -> None:
        """Wake the reader through the loop; a loop that is gone has no reader to wake."""
        with suppress(RuntimeError):  # the loop is closed: the server is over
            self._loop.call_soon_threadsafe(self._ready.set)


class Hub:
    """The open status streams, by consumer."""

    def __init__(self, limit: int = STREAM_BUFFER) -> None:
        """Start without streams; ``limit`` is the buffer of each."""
        self._limit = limit
        self._lock = threading.Lock()
        self._streams: dict[str, set[Subscription]] = {}
        self._closed = False

    def subscribe(
        self, consumer: str, since: float | None, loop: asyncio.AbstractEventLoop
    ) -> Subscription:
        """Open a stream of ``consumer`` that the event loop ``loop`` reads; any thread.

        After ``close`` the stream is born over: its reader sees ``StreamClosed`` at once.
        """
        stream = Subscription(consumer, since, loop, self, self._limit)
        with self._lock:
            self._streams.setdefault(consumer, set()).add(stream)
            closed = self._closed
        if closed:
            stream.shut()
        return stream

    def publish(self, download: Download) -> None:
        """Give the event of ``download`` to the open streams of its consumer; any thread."""
        with self._lock:
            streams = list(self._streams.get(download.consumer, ()))
        for stream in streams:
            if not stream.push(download):
                self.leave(stream)

    def leave(self, stream: Subscription) -> None:
        """Forget ``stream``."""
        with self._lock:
            streams = self._streams.get(stream.consumer)
            if streams is not None:
                streams.discard(stream)
                if not streams:
                    del self._streams[stream.consumer]

    def close(self) -> None:
        """End every open stream and every one opened later; any thread, also a signal handler.

        It takes no lock (a signal handler may run while this thread holds one): the streams of
        the moment are copied in one step and each is shut.
        """
        self._closed = True
        for streams in list(self._streams.values()):
            for stream in list(streams):
                stream.shut()

    @property
    def closed(self) -> bool:
        """Whether ``close`` was called."""
        return self._closed

    def __len__(self) -> int:
        """Return the number of open streams."""
        with self._lock:
            return sum(len(streams) for streams in self._streams.values())
