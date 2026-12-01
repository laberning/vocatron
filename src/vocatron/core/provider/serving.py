"""Where the provider server is and what it tells about itself (ADR-0058, ADR-0061)."""

from vocatron.core.provider.auth import key_problem, may_listen
from vocatron.core.provider.wire import (
    API_VERSION,
    SONG_TYPE,
    ApiDescription,
    VersionList,
)

PROVIDER_NAME = "Vocatron"
"""The display name of the provider and the one source of its search results."""

ICON_PATH = "/icon.svg"
"""Where the icon is served: outside ``/api``, so no key is asked."""

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8377


def needs_key(path: str) -> bool:
    """Tell whether a request for ``path`` must carry a valid key.

    Everything under ``/api`` does, but discovery (``/api`` and ``/api/``); paths outside
    ``/api`` are not part of the contract and need none.
    """
    return path.startswith("/api/") and path != "/api/"


def describe() -> ApiDescription:
    """Return what ``GET /api`` answers: the name, auth version 0 and type ``song`` version 0."""
    return ApiDescription(
        name=PROVIDER_NAME,
        auth=VersionList(versions=[API_VERSION]),
        types={SONG_TYPE: VersionList(versions=[API_VERSION])},
    )


def icon_url(public_url: str | None, host: str, port: int) -> str:
    """Return the address of the icon as a singer's browser should load it.

    Args:
        public_url: The address under which the server is reached from outside, or ``None``.
        host: The address the server listens on.
        port: The port it listens on.

    Returns:
        ``public_url`` plus the icon path when there is a public address, else the address built
        from where the server listens (an IPv6 address in brackets).
    """
    if public_url:
        return f"{public_url.rstrip('/')}{ICON_PATH}"
    shown = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"http://{shown}:{port}{ICON_PATH}"


def start_problem(host: str, keys: tuple[str, ...]) -> str | None:
    """Say why the server must not start with these keys on this address, or ``None``."""
    for key in keys:
        problem = key_problem(key)
        if problem is not None:
            return problem
    if not may_listen(host, keys):
        return (
            f"no key is set, and {host} is not a loopback address: "
            "set provider.keys or VOCATRON_PROVIDER_KEYS, or listen on 127.0.0.1"
        )
    return None


WILDCARD_HOSTS = frozenset({"0.0.0.0", "::", "[::]"})
"""The addresses that mean "every interface": no browser can open them."""


def icon_warning(host: str, public_url: str | None) -> str | None:
    """Say why the icon cannot be reached by a browser, or ``None`` when it can.

    The icon address is built from where the server listens unless ``provider.public_url`` is
    set; a wildcard address is not an address a singer's browser can open.
    """
    if public_url or host not in WILDCARD_HOSTS:
        return None
    return (
        f"the server listens on {host}, so the icon address built from it cannot be reached by "
        "a browser: set provider.public_url to the address the party server reaches it under"
    )
