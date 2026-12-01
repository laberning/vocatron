"""The Starlette application of the song provider: discovery, the key check, search and the icon.

``create_app`` builds the application from its setup, so the tests build it with fakes and call
it without a socket. Every path under ``/api`` but discovery asks for a key (auth version 0);
every error is plain text (ADR-0061). The search answers from the index as it is; a background
runtime (``vocatron.provider.runtime``) keeps the index up to date.
"""

import logging
from collections.abc import AsyncIterator, Callable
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
from vocatron.core.provider.lines import MAX_RESULTS, result_lines, to_result
from vocatron.core.provider.serving import ICON_PATH, describe, icon_url, needs_key
from vocatron.core.provider.wire import SearchRequest
from vocatron.provider.runtime import Runtime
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
    """Answer ``POST /api/song/v0/search``: the matching songs as NDJSON, or ``400``."""
    try:
        query = SearchRequest.model_validate_json(await request.body()).query
    except ValidationError:
        return PlainTextResponse(BAD_SEARCH, status_code=400)
    setup: ServerSetup = request.app.state.setup
    tracks = await run_in_threadpool(
        search_indexed, setup.folder, setup.config, setup.engines, query, MAX_RESULTS
    )
    icon: str = request.app.state.icon_url
    found = [result for track in tracks if (result := to_result(track, icon)) is not None]
    return StreamingResponse(
        result_lines(found),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no"},
    )


def create_app(setup: ServerSetup, log: Callable[[str], None] | None = None) -> Starlette:
    """Build the application.

    Args:
        setup: What the server is given: the music folder, the configuration, the engines and
            the checked keys.
        log: Receives the lines of the background scan; by default the log of the server.

    Returns:
        The application; ``app.state.setup`` is the setup, and ``app.state.icon_url`` the address
        of the icon as the browsers of the singers load it.
    """
    provider = setup.config.provider
    minutes = provider.rescan_minutes
    runtime = Runtime(
        lambda progress: scan(setup.folder, setup.config, setup.engines, progress),
        minutes * 60 if minutes else None,
        log or logging.getLogger("uvicorn.error").info,  # the handler uvicorn has set up
    )

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        """Run the scan of the music folder while the server runs."""
        del app
        runtime.start()
        try:
            yield
        finally:
            await run_in_threadpool(runtime.stop)

    app = Starlette(
        lifespan=lifespan,
        routes=[
            Route("/api", _discovery),
            Route("/api/", _discovery),
            Route("/api/auth/v0", _check_key),
            Route("/api/song/v0/search", _search, methods=["POST"]),
            Route(ICON_PATH, _icon),
        ],
    )
    app.add_middleware(KeyMiddleware, keys=setup.keys)
    app.state.setup = setup
    app.state.icon_url = icon_url(provider.public_url, provider.host, provider.port)
    return app
