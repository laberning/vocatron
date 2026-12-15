"""Stage 1: fetch, cancel and status over the HTTP application, from the description (ADR-0061).

The contract tests use the test client for the answers of fetch and cancel. A status stream never
ends, so it is read chunk by chunk with ``fakes.asgi.Call`` in an event loop of the test, with a
timeout on every wait; the worker is driven by hand (``work_next``) in a thread, like the real one.
"""

import asyncio
import json
import threading
from collections.abc import AsyncIterator
from contextlib import closing

import httpx2
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from fakes.asgi import TIMEOUT, Call, post, run
from fakes.provider import (
    ALPHA,
    HANDOVER,
    MUSIC,
    OTHER,
    OTHER_ID,
    SONG_ID,
    Party,
    first_doing,
)
from fakes.songs import FakeWorld
from vocatron.core.provider.downloads import Download
from vocatron.core.provider.events import KEEPALIVE
from vocatron.provider.app import create_app, stream_events
from vocatron.provider.hub import StreamClosed
from vocatron.provider.service import Service
from vocatron.stages.library import library_file

FETCH = f"/api/song/v0/items/{SONG_ID}/fetch"
CANCEL = f"/api/song/v0/items/{SONG_ID}/cancel"
STATUS = "/api/song/v0/status"
ALPHA_KEY, BETA_KEY = "alpha-key", "beta-key"
KEY = {"Authorization": f"Bearer {ALPHA_KEY}"}
TRACK = str(HANDOVER / "Artist - Title.mp4")


def station(world: FakeWorld, *songs: str, **provider: object) -> tuple[Starlette, Service, Party]:
    """Return the application on a scanned folder, its service, and the party that built it."""
    party = Party(world, *songs, **provider)
    app = create_app(party.setup, party.log.append, keepalive=0.05, later=party.later)
    return app, app.state.service, party


def data(text: str) -> list[dict[str, object]]:
    """Return the JSON of the ``data:`` lines of some stream text."""
    return [
        json.loads(line.removeprefix("data: "))
        for line in text.splitlines()
        if line.startswith("data: ")
    ]


async def next_events(call: Call) -> list[dict[str, object]]:
    """Return the JSON of the next piece of a stream that holds events, past the keepalives.

    The keepalive of these tests is 50 ms, so a loaded machine may send one before an event. The
    keepalives never end, so the whole wait has its own timeout: a missing event fails the test.
    """
    async with asyncio.timeout(TIMEOUT):
        while True:
            text = await call.chunk()
            if text != KEEPALIVE:
                return data(text)


async def opened(call: Call) -> None:
    """Wait until a stream without a snapshot is open, so that it sees every later event live.

    The headers are sent before the stream subscribes in a thread; an event that comes in between
    lands in the snapshot instead. The first keepalive comes from the subscription itself.
    """
    await call.head()
    assert await call.chunk() == KEEPALIVE


def as_client(app: Starlette) -> TestClient:
    return TestClient(app)


def plain(response: httpx2.Response) -> bool:
    return response.headers["content-type"].startswith("text/plain")


# ---- fetch


def test_a_fetch_of_a_known_item_answers_202_without_a_body_and_starts_a_download(
    world: FakeWorld,
) -> None:
    app, service, _ = station(world)
    response = as_client(app).post(
        FETCH, json={"timestamp": 1700000000, "meta": {"u": 42}}, headers=KEY
    )
    assert (response.status_code, response.content) == (202, b"")
    stored = service.open_stream(ALPHA, None, asyncio.new_event_loop())[0]
    assert [(d.item, d.status, d.timestamp, d.meta) for d in stored] == [
        (SONG_ID, "pending", 1700000000, {"u": 42})
    ]


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[]",
        b"{}",
        b'{"timestamp": -1}',
        b'{"timestamp": "5"}',
        b'{"timestamp": true}',
        b'{"timestamp": NaN}',
        b'{"timestamp": Infinity}',
        b'{"timestamp": 1, "meta": []}',
        b'{"timestamp": 1, "meta": "x"}',
        b'{"timestamp": 1, "meta": {"k": "' + b"x" * 4100 + b'"}}',
    ],
)
def test_a_bad_timestamp_or_meta_is_a_400_as_plain_text_and_starts_nothing(
    world: FakeWorld, body: bytes
) -> None:
    app, service, _ = station(world)
    response = as_client(app).post(FETCH, content=body, headers=KEY)
    assert response.status_code == 400 and plain(response)
    assert service.open_stream(ALPHA, None, asyncio.new_event_loop())[0] == []


def test_a_timestamp_of_zero_and_a_meta_of_exactly_4_kib_are_accepted(world: FakeWorld) -> None:
    app, _, _ = station(world)
    meta = {"k": "x" * (4096 - len('{"k":""}'))}
    response = as_client(app).post(FETCH, json={"timestamp": 0, "meta": meta}, headers=KEY)
    assert response.status_code == 202


def test_an_unknown_item_is_a_404_as_plain_text_even_when_a_download_exists(
    world: FakeWorld,
) -> None:
    app, _, party = station(world)
    client = as_client(app)
    assert client.post(FETCH, json={"timestamp": 1}, headers=KEY).status_code == 202
    unknown = client.post("/api/song/v0/items/nothing/fetch", json={"timestamp": 1}, headers=KEY)
    assert unknown.status_code == 404 and plain(unknown)
    world.store.delete(MUSIC / "Artist - Title.mp3")  # the item is gone, its download remains
    gone = client.post(FETCH, json={"timestamp": 2}, headers=KEY)
    assert gone.status_code == 404 and plain(gone)
    assert party.troubles == []


def test_the_item_id_is_decoded_from_the_path_as_one_segment(world: FakeWorld) -> None:
    app, _, party = station(world)
    odd = "song with space&é%"
    with closing(world.library.open(library_file(MUSIC, party.config))) as index:
        row = index.get(SONG_ID)
        assert row is not None
        index.apply([row.model_copy(update={"id": odd})], [row.path])
    encoded = "song%20with%20space%26%C3%A9%25"
    client = as_client(app)
    assert (
        client.post(
            f"/api/song/v0/items/{encoded}/fetch", json={"timestamp": 1}, headers=KEY
        ).status_code
        == 202
    )
    assert client.post(f"/api/song/v0/items/{encoded}/cancel", headers=KEY).status_code == 202
    assert (
        client.post(
            "/api/song/v0/items/a%2Fb/fetch", json={"timestamp": 1}, headers=KEY
        ).status_code
        == 404
    )


def test_fetch_and_cancel_take_post_only_and_need_a_key(world: FakeWorld) -> None:
    app, _, _ = station(world)
    client = as_client(app)
    for path in (FETCH, CANCEL, STATUS):
        response = client.get(path) if path != STATUS else client.post(path)
        assert response.status_code == 401  # the key is asked first, whatever the method
    assert client.get(FETCH, headers=KEY).status_code == 405
    assert client.get(CANCEL, headers=KEY).status_code == 405
    assert client.post(STATUS, headers=KEY).status_code == 405
    assert (
        client.post(
            FETCH, json={"timestamp": 1}, headers={"Authorization": "Bearer nope"}
        ).status_code
        == 401
    )


# ---- cancel


def test_a_cancel_of_a_download_answers_202_and_makes_it_canceled(world: FakeWorld) -> None:
    app, service, _ = station(world)
    client = as_client(app)
    client.post(FETCH, json={"timestamp": 5}, headers=KEY)
    response = client.post(CANCEL, headers=KEY)
    assert (response.status_code, response.content) == (202, b"")
    (download,) = service.open_stream(ALPHA, None, asyncio.new_event_loop())[0]
    assert (download.status, download.timestamp) == ("canceled", 5)
    assert client.post(CANCEL, headers=KEY).status_code == 202  # a finished one is sent again


def test_a_cancel_without_a_download_of_the_consumer_is_a_404_even_for_an_unknown_item(
    world: FakeWorld,
) -> None:
    app, _, _ = station(world)
    client = as_client(app)
    for path in (CANCEL, "/api/song/v0/items/nothing/cancel"):
        response = client.post(path, headers=KEY)
        assert response.status_code == 404 and plain(response)
    client.post(FETCH, json={"timestamp": 1}, headers={"Authorization": f"Bearer {BETA_KEY}"})
    assert client.post(CANCEL, headers=KEY).status_code == 404  # the download is the other's


def test_a_download_of_an_item_that_is_gone_can_still_be_canceled(world: FakeWorld) -> None:
    app, _, _ = station(world)
    client = as_client(app)
    client.post(FETCH, json={"timestamp": 1}, headers=KEY)
    world.store.delete(MUSIC / "Artist - Title.mp3")
    assert client.post(CANCEL, headers=KEY).status_code == 202


# ---- status: the stream


def test_the_headers_come_at_once_before_the_snapshot_is_read(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, service, _ = station(world)
    release = threading.Event()
    # the snapshot is not ready until the release
    slow = first_doing(lambda _args, _kwargs: release.wait(5), service.open_stream)
    monkeypatch.setattr(service, "open_stream", slow)  # a slow store, for this test

    async def test() -> None:
        async with Call(app, STATUS, key=ALPHA_KEY) as call:
            assert await call.head() == 200
            assert call.headers["content-type"].startswith("text/event-stream")
            assert call.headers["x-accel-buffering"] == "no"
            assert call.headers["cache-control"] == "no-cache"
            release.set()

    run(test)


def test_the_snapshot_comes_first_then_the_live_events_in_order(world: FakeWorld) -> None:
    app, service, _ = station(world)

    async def test() -> None:
        assert (await post(app, FETCH, ALPHA_KEY, {"timestamp": 10, "meta": {"n": 1}}))[0] == 202
        async with Call(app, STATUS, key=ALPHA_KEY) as call:
            await call.head()
            (first,) = await next_events(call)
            assert (first["id"], first["status"], first["timestamp"]) == (SONG_ID, "pending", 10)
            assert first["source"] == "Vocatron" and first["meta"] == {"n": 1}
            assert str(first["iconUrl"]).endswith("/icon.svg") and first["title"] == "Title"
            await asyncio.to_thread(service.work_next, wait=False)
            states: list[object] = []
            while not states or states[-1] != "complete":
                states += [e["status"] for e in await next_events(call)]
            assert states[0] == "downloading" and set(states) <= {"downloading", "complete"}

    run(test)


def test_every_accepted_fetch_and_cancel_makes_an_event_on_the_open_stream(
    world: FakeWorld,
) -> None:
    app, _, _ = station(world)

    async def test() -> None:
        async with Call(app, STATUS, key=ALPHA_KEY) as call:
            await opened(call)
            for path, body, status in (
                (FETCH, {"timestamp": 1}, "pending"),
                (FETCH, {"timestamp": 2}, "pending"),  # a repeat fetch sends the state again
                (CANCEL, None, "canceled"),
                (CANCEL, None, "canceled"),  # a cancel of a finished download too
                (FETCH, {"timestamp": 3}, "pending"),
            ):
                assert (await post(app, path, ALPHA_KEY, body))[0] == 202
                (event,) = await next_events(call)
                assert event["status"] == status

    run(test)


def test_a_stream_with_since_shows_only_downloads_from_that_timestamp_on_live_and_in_the_snapshot(
    world: FakeWorld,
) -> None:
    app, _, _ = station(world, "Artist - Title.mp3", OTHER)

    async def test() -> None:
        await post(app, FETCH, ALPHA_KEY, {"timestamp": 10})
        await post(app, f"/api/song/v0/items/{OTHER_ID}/fetch", ALPHA_KEY, {"timestamp": 50})
        async with Call(app, STATUS, key=ALPHA_KEY, query="since=50") as call:
            await call.head()
            (snapshot,) = await next_events(call)
            assert snapshot["id"] == OTHER_ID
            await post(app, FETCH, ALPHA_KEY, {"timestamp": 20})  # older than since: not shown
            await post(app, CANCEL, ALPHA_KEY)  # a cancel keeps the timestamp 20: not shown
            await post(app, f"/api/song/v0/items/{OTHER_ID}/cancel", ALPHA_KEY)
            (live,) = await next_events(call)
            assert (live["id"], live["status"]) == (OTHER_ID, "canceled")

    run(test)


@pytest.mark.parametrize("since", ["", "abc", "nan", "inf"])
def test_a_since_that_is_not_a_finite_number_is_no_filter(world: FakeWorld, since: str) -> None:
    app, _, _ = station(world)

    async def test() -> None:
        await post(app, FETCH, ALPHA_KEY, {"timestamp": 1})
        async with Call(app, STATUS, key=ALPHA_KEY, query=f"since={since}") as call:
            await call.head()
            assert len(await next_events(call)) == 1

    run(test)


def test_a_consumer_never_sees_or_changes_the_downloads_of_another(world: FakeWorld) -> None:
    app, _, _ = station(world)

    async def test() -> None:
        async with (
            Call(app, STATUS, key=ALPHA_KEY) as alpha,
            Call(app, STATUS, key=BETA_KEY) as beta,
        ):
            await opened(alpha)
            await opened(beta)
            await post(app, FETCH, ALPHA_KEY, {"timestamp": 1, "meta": {"who": "alpha"}})
            await post(app, FETCH, BETA_KEY, {"timestamp": 9, "meta": {"who": "beta"}})
            assert (await post(app, CANCEL, BETA_KEY))[0] == 202  # only beta's own
            (a,) = await next_events(alpha)
            assert a["meta"] == {"who": "alpha"} and a["status"] == "pending"
            got: list[tuple[object, object]] = []
            while len(got) < 2:
                got += [(e["meta"], e["status"]) for e in await next_events(beta)]
            assert got == [({"who": "beta"}, "pending"), ({"who": "beta"}, "canceled")]

    run(test)


def test_the_events_after_a_disconnect_are_recovered_from_the_snapshot_of_the_next_stream(
    world: FakeWorld,
) -> None:
    app, service, _ = station(world)

    async def test() -> None:
        await post(app, FETCH, ALPHA_KEY, {"timestamp": 1})
        async with Call(app, STATUS, key=ALPHA_KEY) as call:
            await call.head()
            await call.chunk()
        await asyncio.to_thread(service.work_next, wait=False)  # nobody listens
        async with Call(app, STATUS, key=ALPHA_KEY) as again:
            await again.head()
            (event,) = await next_events(again)
            assert (event["status"], event["progress"], event["path"]) == ("complete", 1, TRACK)

    run(test)


def test_a_comment_line_is_sent_while_nothing_else_is(world: FakeWorld) -> None:
    app, _, _ = station(world)  # a keepalive of 50 ms

    async def test() -> None:
        async with Call(app, STATUS, key=ALPHA_KEY) as call:
            await call.head()
            assert await call.chunk() == KEEPALIVE
            assert await call.chunk() == KEEPALIVE

    run(test)


def test_a_stream_that_disconnects_is_removed_from_the_hub(world: FakeWorld) -> None:
    app, _, _ = station(world)
    hub = app.state.hub

    async def test() -> None:
        async with Call(app, STATUS, key=ALPHA_KEY) as call:
            await opened(call)
            assert len(hub) == 1
        assert len(hub) == 0

    run(test)


def test_a_stream_that_disconnects_before_it_was_opened_is_removed_too(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, service, _ = station(world)
    release = threading.Event()
    slow = first_doing(lambda _args, _kwargs: release.wait(5), service.open_stream)
    monkeypatch.setattr(service, "open_stream", slow)  # a slow store, for this test
    hub = app.state.hub

    async def test() -> None:
        async with Call(app, STATUS, key=ALPHA_KEY) as call:
            await call.head()
        release.set()  # the thread opens the stream after the request is gone
        for _ in range(500):
            if len(hub) == 0:
                break
            await asyncio.sleep(0.01)
        assert len(hub) == 0

    run(test)


def test_a_shutdown_ends_the_open_streams(world: FakeWorld) -> None:
    app, service, _ = station(world)

    async def test() -> None:
        async with Call(app, STATUS, key=ALPHA_KEY) as call:
            await opened(call)
            service.begin_shutdown()
            rest = await call.text()  # a keepalive may have gone out just before
            assert rest.replace(KEEPALIVE, "") == ""  # the response ended
            assert call.ended

    run(test)


# ---- the generator of a stream, with a fake feed


class ScriptedFeed:
    """A feed that answers from a script: a download, ``None`` for a silence, or a closing."""

    def __init__(self, *script: Download | None | type[StreamClosed]) -> None:
        self.script = list(script)
        self.waits: list[float] = []
        self.closed = False

    async def next(self, timeout: float) -> Download | None:
        self.waits.append(timeout)
        step = self.script.pop(0)
        if step is StreamClosed:
            raise StreamClosed
        assert not isinstance(step, type)
        return step

    def close(self) -> None:
        self.closed = True


def download(**changes: object) -> Download:
    values: dict[str, object] = {
        "consumer": "c",
        "item": "x",
        "status": "pending",
        "timestamp": 1,
        "title": "T",
        "artist": "A",
    }
    return Download.model_validate(values | changes)


async def collect(stream: AsyncIterator[str]) -> list[str]:
    return [text async for text in stream]


def test_the_generator_sends_the_snapshot_then_each_event_and_a_comment_for_every_silence() -> None:
    feed = ScriptedFeed(None, download(item="y", timestamp=2), None, None, StreamClosed)

    async def test() -> None:
        texts = await collect(stream_events([download()], feed, "http://i/icon.svg", 15.0))
        assert [t == KEEPALIVE for t in texts] == [False, True, False, True, True]
        assert [e["id"] for t in texts for e in data(t)] == ["x", "y"]
        assert feed.waits == [15.0] * 5  # the silence it waits for is the keepalive time

    run(test)


def test_the_generator_ends_without_a_word_when_the_feed_is_closed_at_once() -> None:
    async def test() -> None:
        assert (
            await collect(stream_events([], ScriptedFeed(StreamClosed), "http://i/x", 15.0)) == []
        )

    run(test)
