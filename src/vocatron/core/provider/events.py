"""The text of a status stream: server-sent events (ADR-0061).

An event is one line ``data: <json>`` and an empty line; a comment line (it starts with a colon) is
the keepalive that proxies and consumers need while no event flows.
"""

from vocatron.core.provider.wire import DownloadState

KEEPALIVE_SECONDS = 15.0
"""At most this long a stream sends nothing: reverse proxies drop an idle connection after 60 s
and a consumer treats 90 s of silence as a dead stream (the description asks for 30 s at most)."""

KEEPALIVE = ": keepalive\n\n"
"""The comment line sent while nothing else is."""


def sse_event(event: DownloadState) -> str:
    """Return ``event`` as one server-sent event (the JSON has no line break in it)."""
    return f"data: {event.model_dump_json(exclude_none=True)}\n\n"
