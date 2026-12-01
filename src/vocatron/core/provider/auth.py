"""Keys and consumers of the song provider API, auth version 0 (ADR-0061).

A caller sends ``Authorization: Bearer <key>``. Every key is one consumer; the identity of the
consumer is the SHA-256 of its key, so the key itself is never stored or logged. Without any key
configured every caller is one anonymous consumer, which is only allowed on a loopback address.
"""

import hashlib
import hmac
import ipaddress
from collections.abc import Iterable, Mapping

KEYS_VARIABLE = "VOCATRON_PROVIDER_KEYS"
"""The environment variable that holds keys, separated by commas."""

SCHEME = "bearer"
"""The name of the auth scheme; it is matched without regard to case."""

ANONYMOUS_KEY = ""
"""The key that the one anonymous consumer of a server without keys stands for."""


KEY_FIRST = 0x21
KEY_LAST = 0x7E
KEY_RULE = (
    "a key may hold printable ASCII characters only (0x21 to 0x7E): "
    "no white space, control character or character outside ASCII"
)
"""The rule of a key's characters, as it is said when a key breaks it."""


def key_problem(key: str) -> str | None:
    """Say what is wrong with a key, or ``None`` when it can be used.

    A key must not be empty and may hold printable ASCII characters only (``!`` to ``~``, 0x21 to
    0x7E): it travels in a header after the scheme name, where a space would end it and a
    character outside ASCII has no one reading. The text never holds the key.
    """
    if not key:
        return "a key is empty"
    if any(not KEY_FIRST <= ord(char) <= KEY_LAST for char in key):
        return KEY_RULE
    return None


def keys_from(configured: Iterable[str], environ: Mapping[str, str]) -> tuple[str, ...]:
    """Return the keys of the configuration and of ``VOCATRON_PROVIDER_KEYS``, without repeats.

    The variable holds keys separated by commas; white space around a key and empty entries are
    dropped. The keys of the configuration are taken as they are, so a key with white space in
    the file is found by ``key_problem`` and refused at start.
    """
    from_environment = (part.strip() for part in environ.get(KEYS_VARIABLE, "").split(","))
    wanted = [*configured, *(part for part in from_environment if part)]
    return tuple(dict.fromkeys(wanted))


def consumer_id(key: str) -> str:
    """Return the identity of the consumer that holds ``key``: the SHA-256 as hex digits."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def bearer_key(header: str | None) -> str | None:
    """Return the key of an ``Authorization`` header, or ``None`` when it holds none.

    The scheme name is matched without regard to case and is followed by one or more spaces and
    then the key, which must pass ``key_problem`` (printable ASCII only).
    """
    if header is None:
        return None
    scheme, _, rest = header.strip().partition(" ")
    key = rest.strip()
    if scheme.lower() != SCHEME or key_problem(key) is not None:
        return None
    return key


def identify(header: str | None, keys: Iterable[str]) -> str | None:
    """Return the consumer a request belongs to, or ``None`` when it may not enter.

    Args:
        header: The value of the ``Authorization`` header, or ``None`` when there is none.
        keys: The valid keys. With none, every caller is the anonymous consumer.

    Returns:
        The identity of the consumer.
    """
    identities = [consumer_id(key) for key in keys]
    if not identities:
        return consumer_id(ANONYMOUS_KEY)
    presented = bearer_key(header)
    if presented is None:
        return None
    wanted = consumer_id(presented)
    # Compare with every identity, whatever the result, so the time does not tell which matched.
    matches = [hmac.compare_digest(wanted, known) for known in identities]
    return wanted if any(matches) else None


def is_loopback(host: str) -> bool:
    """Tell whether ``host`` is an address of this machine only (``localhost`` or loopback IP)."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def may_listen(host: str, keys: Iterable[str]) -> bool:
    """Tell whether a server may listen on ``host`` with ``keys`` (without a key: loopback only)."""
    return any(True for _ in keys) or is_loopback(host)
