"""The Starlette application of the song provider: discovery, key check, search, songs, icon.

``create_app`` builds the application from its setup, so the tests build it with fakes and call
it without a socket. Every path under ``/api`` but discovery asks for a key (auth version 0);
every error is plain text (ADR-0061). The search answers from the index as it is; a background
runtime (``vocatron.provider.runtime``) keeps the index up to date and a worker makes the songs
that are fetched. The endpoints decide nothing: fetch and cancel hand the request to the rules of
``vocatron.core.provider.downloads`` through the ``Service``, and the status stream writes what
the service and the hub give it.
"""

import asyncio
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from vocatron.core.logo import symbol_svg
from vocatron.core.provider.auth import identify
from vocatron.core.provider.copies import distinct
from vocatron.core.provider.downloads import Download, parse_since, to_event
from vocatron.core.provider.events import KEEPALIVE, KEEPALIVE_SECONDS, sse_event
from vocatron.core.provider.lines import MATCHES_READ, MAX_RESULTS, result_lines, to_result
from vocatron.core.provider.serving import ICON_PATH, describe, icon_url, needs_key
from vocatron.core.provider.wire import FetchRequest, SearchRequest
from vocatron.provider.hub import Feed, Hub, StreamClosed, Subscription
from vocatron.provider.runtime import Runtime, Worker
from vocatron.provider.service import Later, Service, timer
from vocatron.stages.library import scan, search_indexed
from vocatron.stages.serve import ServerSetup

UNAUTHORIZED = "A valid API key is required: send it as 'Authorization: Bearer <key>'."


class KeyMiddleware:
    """Ask every request under ``/api`` but discovery for a valid key (auth version 0).

    A request that may enter gets the identity of its consumer in ``request.state.consumer``.
    One without a valid key gets ``401`` as plain text with ``WWW-Authenticate: Bearer``.
    """

    def __init__(self, app: ASGIApp, keys: tuple[str, ...]) -> None:
        """Wrap ``app``.

        Args:
            app: The application behind the middleware.
            keys: The valid keys; none lets every caller in as the anonymous consumer.
        """
        self.app = app
        self.keys = keys

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Let a request in, or answer ``401``."""
        if scope["type"] == "http" and needs_key(scope["path"]):
            consumer = identify(Headers(scope=scope).get("authorization"), self.keys)
            if consumer is None:
                response = PlainTextResponse(
                    UNAUTHORIZED, status_code=401, headers={"WWW-Authenticate": "Bearer"}
                )
                await response(scope, receive, send)
                return
            scope.setdefault("state", {})["consumer"] = consumer
        await self.app(scope, receive, send)


async def _discovery(request: Request) -> Response:
    """Answer ``GET /api``: who this is and which versions it speaks, without a key."""
    del request
    return Response(describe().model_dump_json(), media_type="application/json")


async def _check_key(request: Request) -> Response:
    """Answer ``GET /api/auth/v0``: the middleware has let the caller in, so the key is valid."""
    del request
    return Response(status_code=204)


async def _icon(request: Request) -> Response:
    """Answer ``GET /icon.svg``: the mark of Vocatron, without a key."""
    del request
    return Response(
        symbol_svg(), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"}
    )


BAD_SEARCH = 'The body must be a JSON object with a "query" that is a string with a word in it.'


async def _search(request: Request) -> Response:
    """Answer ``POST /api/song/v0/search``: the matching songs as NDJSON, or ``400``.

    Copies of one recording are shown once, other copies with the same artist and title are told
    apart by a marker in the title (``distinct``); a marked title that would break the limit of
    the wire falls back to the plain one. ``MATCHES_READ`` matches are read, and the first
    ``MAX_RESULTS`` results that are left are sent.
    """
    try:
        query = SearchRequest.model_validate_json(await request.body()).query
    except ValidationError:
        return PlainTextResponse(BAD_SEARCH, status_code=400)
    setup: ServerSetup = request.app.state.setup
    tracks = await run_in_threadpool(
        search_indexed, setup.folder, setup.config, setup.engines, query, MATCHES_READ
    )
    icon: str = request.app.state.icon_url
    found = [
        result
        for track, title in distinct(tracks)
        if (result := to_result(track, icon, title) or to_result(track, icon)) is not None
    ][:MAX_RESULTS]
    return StreamingResponse(
        result_lines(found),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no"},
    )


BAD_FETCH = (
    'The body must be a JSON object with a "timestamp" that is a non-negative number and, '
    'if given, a "meta" object of at most 4096 bytes as JSON.'
)
UNKNOWN_ITEM = "This server does not know that item: search again."
NO_DOWNLOAD = "There is no download of that item for this key."


def _consumer(request: Request) -> str:
    """Return the consumer the key middleware let in."""
    consumer: str = request.state.consumer
    return consumer


async def _fetch(request: Request) -> Response:
    """Answer ``POST /api/song/v0/items/:itemId/fetch``: ``202``, ``400`` or ``404``."""
    try:
        body = FetchRequest.model_validate_json(await request.body())
    except ValidationError:
        return PlainTextResponse(BAD_FETCH, status_code=400)
    service: Service = request.app.state.service
    known = await run_in_threadpool(
        service.fetch, _consumer(request), request.path_params["item_id"], body
    )
    return Response(status_code=202) if known else PlainTextResponse(UNKNOWN_ITEM, status_code=404)


async def _cancel(request: Request) -> Response:
    """Answer ``POST /api/song/v0/items/:itemId/cancel``: ``202``, or ``404`` without a download."""
    service: Service = request.app.state.service
    found = await run_in_threadpool(
        service.cancel, _consumer(request), request.path_params["item_id"]
    )
    return Response(status_code=202) if found else PlainTextResponse(NO_DOWNLOAD, status_code=404)


async def stream_events(
    snapshot: list[Download], feed: Feed, icon: str, keepalive: float
) -> AsyncIterator[str]:
    """Yield the text of a status stream: the snapshot, then live events, a comment when idle.

    Args:
        snapshot: The consumer's downloads to show first.
        feed: Where the live events come from.
        icon: The icon address of every event.
        keepalive: The seconds without an event after which a comment line is sent.
    """
    for download in snapshot:
        yield sse_event(to_event(download, icon))
    while True:
        try:
            download = await feed.next(keepalive)
        except StreamClosed:
            return
        yield KEEPALIVE if download is None else sse_event(to_event(download, icon))


def _close_late(opening: asyncio.Future[tuple[list[Download], Subscription]]) -> None:
    """Close the stream that a request opened after it was gone."""
    if not opening.cancelled() and opening.exception() is None:
        opening.result()[1].close()


async def _status(request: Request) -> Response:
    """Answer ``GET /api/song/v0/status``: the server-sent events of the consumer's downloads."""
    service: Service = request.app.state.service
    consumer = _consumer(request)
    since = parse_since(request.query_params.get("since"))
    icon: str = request.app.state.icon_url
    keepalive: float = request.app.state.keepalive

    async def body() -> AsyncIterator[str]:
        """Open the stream after the headers are sent, and always leave the hub."""
        opening = asyncio.ensure_future(
            run_in_threadpool(service.open_stream, consumer, since, asyncio.get_running_loop())
        )
        try:
            snapshot, feed = await asyncio.shield(opening)
        except asyncio.CancelledError:  # disconnected while opening: close what the thread opens
            opening.add_done_callback(_close_late)
            raise
        try:
            async for text in stream_events(snapshot, feed, icon, keepalive):
                yield text
        finally:
            feed.close()

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def create_app(
    setup: ServerSetup,
    log: Callable[[str], None] | None = None,
    *,
    keepalive: float = KEEPALIVE_SECONDS,
    later: Later = timer,
) -> Starlette:
    """Build the application.

    Args:
        setup: What the server is given: the music folder, the configuration, the engines and
            the checked keys.
        log: Receives the lines of the background scan and worker; by default the log of the
            server.
        keepalive: Seconds of silence after which a status stream sends a comment line.
        later: Runs a held-back status event when its second is over (the tests give a fake).

    Returns:
        The application; ``app.state.setup`` is the setup, ``app.state.icon_url`` the address
        of the icon as the browsers of the singers load it, ``app.state.service`` the downloads
        and ``app.state.hub`` the open streams.
    """
    provider = setup.config.provider
    minutes = provider.rescan_minutes
    write = log or logging.getLogger("uvicorn.error").info  # the handler uvicorn has set up
    runtime = Runtime(
        lambda progress: scan(setup.folder, setup.config, setup.engines, progress),
        minutes * 60 if minutes else None,
        write,
    )
    hub = Hub()
    service = Service(setup, hub, write, later)
    worker = Worker(service, write)

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncGenerator[None]:
        """Run the scan and the worker while the server runs; stop both within a bounded time."""
        del app
        runtime.start()
        worker.start()
        try:
            yield
        finally:
            service.begin_shutdown()  # the streams end and the song stops after its stage
            _, ended = await asyncio.gather(
                run_in_threadpool(runtime.stop), run_in_threadpool(worker.stop)
            )
            if ended:
                await run_in_threadpool(service.close)

    app = Starlette(
        lifespan=lifespan,
        routes=[
            Route("/api", _discovery),
            Route("/api/", _discovery),
            Route("/api/auth/v0", _check_key),
            Route("/api/song/v0/search", _search, methods=["POST"]),
            Route("/api/song/v0/items/{item_id}/fetch", _fetch, methods=["POST"]),
            Route("/api/song/v0/items/{item_id}/cancel", _cancel, methods=["POST"]),
            Route("/api/song/v0/status", _status, methods=["GET"]),
            Route(ICON_PATH, _icon),
        ],
    )
    app.add_middleware(KeyMiddleware, keys=setup.keys)
    app.state.setup = setup
    app.state.icon_url = icon_url(provider.public_url, provider.host, provider.port)
    app.state.keepalive = keepalive
    app.state.service = service
    app.state.hub = hub
    return app
