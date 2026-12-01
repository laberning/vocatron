"""The Starlette application of the song provider: discovery, the key check and the icon.

``create_app`` builds the application from its setup, so the tests build it with fakes and call
it without a socket. Every path under ``/api`` but discovery asks for a key (auth version 0);
every error is plain text (ADR-0061).
"""

from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from vocatron.core.logo import symbol_svg
from vocatron.core.provider.auth import identify
from vocatron.core.provider.serving import ICON_PATH, describe, icon_url, needs_key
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


def create_app(setup: ServerSetup) -> Starlette:
    """Build the application.

    Args:
        setup: What the server is given: the music folder, the configuration, the engines and
            the checked keys.

    Returns:
        The application; ``app.state.setup`` is the setup, and ``app.state.icon_url`` the address
        of the icon as the browsers of the singers load it.
    """
    provider = setup.config.provider
    app = Starlette(
        routes=[
            Route("/api", _discovery),
            Route("/api/", _discovery),
            Route("/api/auth/v0", _check_key),
            Route(ICON_PATH, _icon),
        ],
    )
    app.add_middleware(KeyMiddleware, keys=setup.keys)
    app.state.setup = setup
    app.state.icon_url = icon_url(provider.public_url, provider.host, provider.port)
    return app
