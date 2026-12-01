"""Stage 1: the delivery of events from threads to the streams in the event loop (ADR-0061).

Every test runs its own event loop and ends within a timeout, so a lost wake-up fails the test
instead of hanging it.
"""

import asyncio
import threading
from collections.abc import Awaitable, Callable

import pytest

from vocatron.core.provider.downloads import Download
from vocatron.provider.hub import Hub, StreamClosed, Subscription

TIMEOUT = 5.0


def download(
    consumer: str = "c1", item: str = "x", timestamp: float = 100, **changes: object
) -> Download:
    values: dict[str, object] = {
        "consumer": consumer,
        "item": item,
        "status": "pending",
        "timestamp": timestamp,
        "title": "T",
        "artist": "A",
    }
    return Download.model_validate(values | changes)


async def take(stream: Subscription) -> Download:
    """Return the next event of ``stream``, which must have one."""
    event = await stream.next(TIMEOUT)
    assert event is not None
    return event


def run(test: Callable[[], Awaitable[None]]) -> None:
    async def guarded() -> None:
        async with asyncio.timeout(TIMEOUT):
            await test()

    asyncio.run(guarded())


def test_an_event_reaches_the_open_streams_of_its_consumer_only() -> None:
    async def test() -> None:
        hub = Hub()
        loop = asyncio.get_running_loop()
        mine, mine_too, other = (hub.subscribe(c, None, loop) for c in ("c1", "c1", "c2"))
        hub.publish(download("c1"))
        assert await mine.next(1) == download("c1")
        assert await mine_too.next(1) == download("c1")
        assert await other.next(0.01) is None  # nothing for another consumer

    run(test)


def test_events_come_in_the_order_they_were_published() -> None:
    async def test() -> None:
        hub = Hub()
        stream = hub.subscribe("c1", None, asyncio.get_running_loop())
        for number in range(20):
            hub.publish(download(timestamp=number))
        assert [(await take(stream)).timestamp for _ in range(20)] == list(range(20))

    run(test)


def test_a_stream_with_since_gets_only_the_downloads_from_that_timestamp_on() -> None:
    async def test() -> None:
        hub = Hub()
        stream = hub.subscribe("c1", 50, asyncio.get_running_loop())
        hub.publish(download(timestamp=49))
        hub.publish(download(timestamp=50, item="y"))
        first = await stream.next(1)
        assert first is not None and first.item == "y"
        assert await stream.next(0.01) is None

    run(test)


def test_a_wait_without_an_event_ends_after_its_timeout_with_none() -> None:
    async def test() -> None:
        stream = Hub().subscribe("c1", None, asyncio.get_running_loop())
        assert await stream.next(0.01) is None

    run(test)


def test_an_event_from_another_thread_wakes_a_reader_that_is_waiting() -> None:
    async def test() -> None:
        hub = Hub()
        stream = hub.subscribe("c1", None, asyncio.get_running_loop())
        reader = asyncio.ensure_future(stream.next(TIMEOUT))
        await asyncio.sleep(0)  # the reader waits now
        thread = threading.Thread(target=hub.publish, args=(download(),))
        thread.start()
        assert await reader == download()
        thread.join()

    run(test)


def test_events_published_by_many_threads_are_all_delivered_once() -> None:
    async def test() -> None:
        hub = Hub()
        stream = hub.subscribe("c1", None, asyncio.get_running_loop())

        def publish(offset: int) -> None:
            for number in range(50):
                hub.publish(download(timestamp=offset * 100 + number))

        threads = [threading.Thread(target=publish, args=(offset,)) for offset in range(4)]
        for thread in threads:
            thread.start()
        seen = [(await stream.next(TIMEOUT)) for _ in range(200)]
        for thread in threads:
            thread.join()
        stamps = sorted(d.timestamp for d in seen if d is not None)
        assert stamps == sorted(o * 100 + n for o in range(4) for n in range(50))
        assert await stream.next(0.01) is None  # no event was doubled

    run(test)


def test_a_stream_that_falls_too_far_behind_is_closed_and_forgotten_instead_of_growing() -> None:
    async def test() -> None:
        hub = Hub(limit=3)
        loop = asyncio.get_running_loop()
        slow, quick = hub.subscribe("c1", None, loop), hub.subscribe("c1", None, loop)
        for number in range(3):
            hub.publish(download(timestamp=number))
        assert await quick.next(1) == download(timestamp=0)  # the quick one takes its events
        hub.publish(download(timestamp=3))  # one more than the slow one can hold
        with pytest.raises(StreamClosed):
            await slow.next(1)
        assert len(hub) == 1  # forgotten: the reader has no memory held for it
        assert [(await take(quick)).timestamp for _ in range(3)] == [1, 2, 3]

    run(test)


def test_a_closed_hub_ends_every_stream_and_every_one_opened_later() -> None:
    async def test() -> None:
        hub = Hub()
        loop = asyncio.get_running_loop()
        waiting = hub.subscribe("c1", None, loop)
        reader = asyncio.ensure_future(waiting.next(TIMEOUT))
        await asyncio.sleep(0)
        hub.close()
        with pytest.raises(StreamClosed):
            await reader
        with pytest.raises(StreamClosed):
            await hub.subscribe("c2", None, loop).next(TIMEOUT)

    run(test)


def test_a_stream_that_leaves_is_forgotten_and_gets_nothing_more() -> None:
    async def test() -> None:
        hub = Hub()
        stream = hub.subscribe("c1", None, asyncio.get_running_loop())
        assert len(hub) == 1
        stream.close()
        assert len(hub) == 0
        hub.publish(download())  # nobody is listening: nothing breaks, nothing is kept

    run(test)


def test_the_hub_can_be_closed_from_a_signal_handler_while_it_is_busy() -> None:
    async def test() -> None:
        hub = Hub()
        stream = hub.subscribe("c1", None, asyncio.get_running_loop())
        with hub._lock:  # the thread of the handler holds the lock when the signal comes
            hub.close()  # must not wait for it
        with pytest.raises(StreamClosed):
            await stream.next(1)

    run(test)


def test_publishing_after_the_loop_is_gone_does_not_fail() -> None:
    hub = Hub()

    async def open_one() -> None:
        hub.subscribe("c1", None, asyncio.get_running_loop())

    asyncio.run(open_one())  # the loop is closed when the run ends
    hub.publish(download())
    hub.close()
