"""The messages of the song provider API as checked models (ADR-0061).

The shapes and limits are those of the description pinned in ADR-0061 (auth version 0, type
``song`` version 0): lengths are UTF-8 bytes, a number is a JSON number. The field names are the
names on the wire, so ``iconUrl`` is camel case. A model is frozen and strict: a string is not a
number, and a boolean is not a number either. Write a model to the wire with
``model.model_dump_json(exclude_none=True)`` (a missing optional field is left out, not ``null``).

The committed JSON schemas of these models, their shape without descriptions, are in
``schemas/`` (``wire_schema_files``).
"""

import json
import re
from collections.abc import Callable
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, JsonValue, model_validator

from vocatron.core.schemas import render_schema

API_VERSION = 0
"""The version of the auth API and of the ``song`` type that Vocatron speaks."""

SONG_TYPE = "song"
"""The one type of item Vocatron provides."""

MAX_TEXT = 1024
"""Most bytes of an id, a title, an artist, a source and an error text."""

MAX_URL = 2048
"""Most bytes of an icon address."""

MAX_PATH = 4096
"""Most bytes of the path of a finished file."""

MAX_META = 4096
"""Most bytes of the metadata of a download as JSON."""

MAX_ETA = 86400
"""The longest estimate of a download in seconds."""

MAX_LINE = 65536
"""Most bytes of one line of search results and of one status event."""


# A Windows root: a drive letter and a separator, or a UNC share (two backslashes, a server name,
# a separator, a share name, then a separator or the end).
_WINDOWS_ROOT = re.compile(r"[A-Za-z]:[\\/]|\\\\[^\\/]+[\\/][^\\/]+(?:[\\/]|\Z)")


def size_of(text: str) -> int:
    """Return the length of ``text`` in UTF-8 bytes."""
    return len(text.encode("utf-8"))


def meta_size(meta: dict[str, JsonValue]) -> int:
    """Return the size of ``meta`` as compact JSON in UTF-8 bytes.

    Raises:
        ValueError: If ``meta`` holds a number that is not finite.
    """
    return size_of(json.dumps(meta, separators=(",", ":"), ensure_ascii=False, allow_nan=False))


def _at_most(limit: int) -> Callable[[str], str]:
    """Return a validator that refuses a text of more than ``limit`` bytes."""

    def check(value: str) -> str:
        if size_of(value) > limit:
            message = f"must be at most {limit} bytes"
            raise ValueError(message)
        return value

    return check


def _item_id(value: str) -> str:
    """Refuse the names that a URL parser collapses (``.`` and ``..``)."""
    if value in {".", ".."}:
        message = "must not be . or .. (it is sent as a URL path segment)"
        raise ValueError(message)
    return value


def _icon_url(value: str) -> str:
    """Require an absolute ``http`` or ``https`` address without white space or controls."""
    if size_of(value) > MAX_URL:
        message = f"must be at most {MAX_URL} bytes"
        raise ValueError(message)
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        message = "must be an absolute http or https URL"
        raise ValueError(message)
    if any(char.isspace() or not char.isprintable() for char in value):
        message = "must not hold white space or control characters"
        raise ValueError(message)
    return value


def is_windows_path(value: str) -> bool:
    r"""Tell whether ``value`` is absolute in the Windows sense: on a drive or a UNC share.

    On a drive means a letter, a colon and a separator (``C:\Music``, ``d:/music``); a share
    means two backslashes, a server name, a separator and a share name, then a separator or the
    end (``\\nas\media``, ``\\nas\media\karaoke``). Either separator, ``\`` or ``/``,
    counts after the start. A drive-relative ``C:Music``, a bare ``\Music`` (rooted on the
    current drive) and a share without its server or share name (``\\nas``, ``\\\media``)
    are not.
    """
    return _WINDOWS_ROOT.match(value) is not None


def is_absolute_path(value: str) -> bool:
    r"""Tell whether ``value`` starts at a root: ``/``, or a Windows drive or UNC share.

    The one rule of an absolute path of the API, for a path on the wire and for
    ``provider.consumer_path``: the consumer may run on Windows, so a path on a drive or a share
    counts (``is_windows_path``). It is narrower than Node's ``path.isAbsolute`` on Windows,
    which also takes ``\Music`` and an incomplete share.
    """
    return value.startswith("/") or is_windows_path(value)


def _absolute_path(value: str) -> str:
    """Require a path that starts at the root and holds no NUL, at most ``MAX_PATH`` bytes."""
    if not is_absolute_path(value):
        message = "must be an absolute path"
        raise ValueError(message)
    if "\0" in value:
        message = "must not hold a NUL character"
        raise ValueError(message)
    return _at_most(MAX_PATH)(value)


def _within_meta_limit(value: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Refuse metadata of more than ``MAX_META`` bytes as JSON."""
    if meta_size(value) > MAX_META:
        message = f"must be at most {MAX_META} bytes as JSON"
        raise ValueError(message)
    return value


def _not_blank(value: str) -> str:
    """Refuse a text that is empty or only white space."""
    if not value.strip():
        message = "must not be blank"
        raise ValueError(message)
    return value


ItemId = Annotated[
    str, Field(min_length=1), AfterValidator(_at_most(MAX_TEXT)), AfterValidator(_item_id)
]
Title = Annotated[str, Field(min_length=1), AfterValidator(_at_most(MAX_TEXT))]
Artist = Annotated[str, AfterValidator(_at_most(MAX_TEXT))]
IconUrl = Annotated[str, AfterValidator(_icon_url)]
Meta = Annotated[dict[str, JsonValue], AfterValidator(_within_meta_limit)]
ErrorText = Annotated[str, AfterValidator(_at_most(MAX_TEXT))]
"""Why a download failed: at most ``MAX_TEXT`` bytes."""
AbsolutePath = Annotated[str, AfterValidator(_absolute_path)]
"""The path of a finished file as the consumer sees it."""
Timestamp = Annotated[float, Field(ge=0, allow_inf_nan=False)]
"""The opaque number of a consumer's fetch: non-negative and finite."""

DownloadStatus = Literal["pending", "downloading", "complete", "error", "canceled"]


class _Wire(BaseModel):
    """A message of the API: frozen, strict, and read from JSON as the description says."""

    model_config = ConfigDict(frozen=True, strict=True)


class VersionList(_Wire):
    """The versions of an API that a provider implements.

    Attributes:
        versions: Non-negative integers.
    """

    versions: list[Annotated[int, Field(ge=0)]]


class ApiDescription(_Wire):
    """The answer of ``GET /api``: the name and what the provider speaks.

    Attributes:
        name: The display name of the provider.
        auth: Every auth version the provider accepts.
        types: Every type it supplies, keyed by type name, with its versions; ``auth`` is
            reserved and cannot be a type name.
    """

    name: str
    auth: VersionList
    types: dict[str, VersionList]

    @model_validator(mode="after")
    def _auth_is_reserved(self) -> ApiDescription:
        if "auth" in self.types:
            message = "auth is reserved and cannot be a type name"
            raise ValueError(message)
        return self


class SearchRequest(_Wire):
    """The body of ``POST /api/song/v0/search``.

    Attributes:
        query: The search term, not blank.
    """

    query: Annotated[str, AfterValidator(_not_blank)]


class SearchResult(_Wire):
    """One song in a line of search results.

    Attributes:
        id: What the consumer fetches and cancels by; at most 1024 bytes, not ``.`` or ``..``.
        title: The song title.
        artist: The artist; may be empty.
        source: The name of the source that returned it.
        iconUrl: An absolute ``http`` or ``https`` address of an icon for the source, loaded by
            the browsers of the singers.
        duration: Length in seconds when known, else ``None``.
    """

    id: ItemId
    title: Title
    artist: Artist
    source: Title
    iconUrl: IconUrl
    duration: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = None


class FetchRequest(_Wire):
    """The body of ``POST /api/song/v0/items/:itemId/fetch``.

    Attributes:
        timestamp: The consumer's own number, stored and echoed as it is.
        meta: Opaque metadata of the consumer, at most 4096 bytes as JSON; ``None`` when absent.
    """

    timestamp: Timestamp
    meta: Meta | None = None


class DownloadState(_Wire):
    """One status event: the state of one consumer's download of one item.

    Attributes:
        id: The item id.
        status: The state of the download.
        progress: From 0 to 1; 0 while pending and exactly 1 when complete.
        eta: Seconds until complete, at most 86400; only while pending or downloading.
        timestamp: The number of the consumer's latest fetch of it.
        title: Title stored from the search result.
        artist: Artist stored from the search result.
        source: Source stored from the search result.
        iconUrl: Icon address stored from the search result.
        error: Why it failed; required when the status is ``error``.
        path: Absolute path of the finished file as the consumer sees it; required when
            complete.
        meta: The consumer's metadata of its latest fetch, echoed as it was.
    """

    id: ItemId
    status: DownloadStatus
    progress: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
    eta: Annotated[float, Field(ge=0, le=MAX_ETA, allow_inf_nan=False)] | None = None
    timestamp: Timestamp
    title: Title
    artist: Artist
    source: Title
    iconUrl: IconUrl
    error: ErrorText | None = None
    path: AbsolutePath | None = None
    meta: Meta | None = None

    @model_validator(mode="after")
    def _consistent(self) -> DownloadState:
        """Check what the status promises about the other fields."""
        problem = None
        if self.eta is not None and self.status not in {"pending", "downloading"}:
            problem = "eta belongs to pending and downloading only"
        elif self.status == "pending" and self.progress != 0:
            problem = "a pending download has progress 0"
        elif self.status == "complete" and (self.progress != 1 or self.path is None):
            problem = "a complete download has progress 1 and a path"
        elif self.status == "error" and self.error is None:
            problem = "a failed download says why"
        if problem is not None:
            raise ValueError(problem)
        return self


WIRE_MODELS: dict[str, type[BaseModel]] = {
    "provider-api-description": ApiDescription,
    "provider-search-request": SearchRequest,
    "provider-search-result": SearchResult,
    "provider-fetch-request": FetchRequest,
    "provider-download-state": DownloadState,
}
"""The models with a committed schema, by the stem of the schema file."""


# Schema keywords whose value maps names (of fields or models) to schemas: their keys are names,
# never keywords, so a field called ``description`` keeps its place.
_NAMED_SCHEMAS = frozenset({"properties", "$defs", "patternProperties"})


def _shape_only(node: JsonValue) -> JsonValue:
    """Return a part of a JSON schema without its ``description`` keywords, at any depth."""
    if isinstance(node, list):
        return [_shape_only(item) for item in node]
    if isinstance(node, dict):
        return _without_descriptions(node)
    return node


def _without_descriptions(schema: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Return a JSON schema object without its ``description`` keywords, at any depth."""
    shaped: dict[str, JsonValue] = {}
    for key, value in schema.items():
        if key == "description":
            continue
        if key in _NAMED_SCHEMAS and isinstance(value, dict):
            shaped[key] = {name: _shape_only(part) for name, part in value.items()}
        else:
            shaped[key] = _shape_only(value)
    return shaped


def shape_text(model: type[BaseModel]) -> str:
    """Return the committed schema text of a wire model: its shape only, no descriptions.

    The docstrings of the models and fields are left out, so editing one never changes a
    pinned file.
    """
    return render_schema(_without_descriptions(model.model_json_schema()))


def wire_schema_files() -> dict[str, str]:
    """Return the committed schema files of the wire models (name to text).

    The file of a model is ``<stem>.v<API_VERSION>.json`` and holds its shape only
    (``shape_text``); a change of a shape is a change of the file, which the schema tests
    refuse until ``make schemas`` writes it deliberately.
    """
    return {f"{stem}.v{API_VERSION}.json": shape_text(model) for stem, model in WIRE_MODELS.items()}
