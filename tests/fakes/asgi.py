"""Call an ASGI application and read its answer piece by piece, which the test client cannot do.

The test client of Starlette returns when the response has ended, and a status stream never ends.
``Call`` starts the request as a task, hands out the status line and each chunk of the body as it
is sent, and ends the request by a disconnect like a client that closes the connection. Every wait
has a timeout, so a stream that does not send what it should fails the test instead of hanging it.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable, MutableMapping
from types import TracebackType
from typing import Any

from starlette.types import ASGIApp

TIMEOUT = 5.0
Message = MutableMapping[str, Any]


class Call:
    """One request to an application, running as a task while the test reads from it."""

    def __init__(
        self,
        app: ASGIApp,
        path: str,
        *,
        method: str = "GET",
        key: str | None = None,
        query: str = "",
        body: object = None,
    ) -> None:
        headers = [(b"host", b"testserver")]
        if key is not None:
            headers.append((b"authorization", f"Bearer {key}".encode()))
        self._body = b"" if body is None else json.dumps(body).encode()
        self._scope: Message = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query.encode(),
            "headers": headers,
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 50000),
            "root_path": "",
        }
        self._app = app
        self._sent: asyncio.Queue[Message] = asyncio.Queue()
        self._gone = asyncio.Event()
        self._asked = False
        self._task: asyncio.Task[None] | None = None
        self.status = 0
        self.headers: dict[str, str] = {}
        self.ended = False

    async def _receive(self) -> Message:
        if not self._asked:
            self._asked = True
            return {"type": "http.request", "body": self._body, "more_body": False}
        await self._gone.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message: Message) -> None:
        await self._sent.put(message)

    async def __aenter__(self) -> Call:
        self._task = asyncio.ensure_future(self._app(self._scope, self._receive, self._send))
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        await self.disconnect()

    async def _next(self) -> Message:
        async with asyncio.timeout(TIMEOUT):
            return await self._sent.get()

    async def head(self) -> int:
        """Wait for the status line and the headers; return the status."""
        message = await self._next()
        assert message["type"] == "http.response.start", message
        self.status = message["status"]
        self.headers = {k.decode().lower(): v.decode() for k, v in message["headers"]}
        return self.status

    async def chunk(self) -> str:
        """Return the next piece of the body; an empty string when the response has ended."""
        while True:
            message = await self._next()
            assert message["type"] == "http.response.body", message
            if not message.get("more_body", False):
                self.ended = True
            if message.get("body") or self.ended:
                return bytes(message["body"]).decode()

    async def text(self) -> str:
        """Return the whole body of a response that ends."""
        parts: list[str] = []
        while not self.ended:
            parts.append(await self.chunk())
        return "".join(parts)

    async def disconnect(self) -> None:
        """Close the connection and wait for the application to end the request."""
        self._gone.set()
        if self._task is not None:
            async with asyncio.timeout(TIMEOUT):
                await asyncio.gather(self._task, return_exceptions=True)


async def post(app: ASGIApp, path: str, key: str, body: object = None) -> tuple[int, str]:
    """Send a ``POST`` and return the status and the text of the answer."""
    async with Call(app, path, method="POST", key=key, body=body) as call:
        await call.head()
        return call.status, await call.text()


def run(test: Callable[[], Awaitable[None]]) -> None:
    """Run an async test in its own loop, within a timeout."""

    async def guarded() -> None:
        async with asyncio.timeout(TIMEOUT * 4):
            await test()

    asyncio.run(guarded())
