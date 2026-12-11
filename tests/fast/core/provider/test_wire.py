"""Stage 1: the wire models of the song provider API: limits, strictness and the schemas."""

import json
from pathlib import Path
from typing import Annotated, Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel, Field, ValidationError, create_model

from vocatron.core.provider.wire import (
    MAX_ETA,
    MAX_LINE,
    MAX_META,
    MAX_TEXT,
    MAX_URL,
    WIRE_MODELS,
    ApiDescription,
    DownloadState,
    FetchRequest,
    SearchRequest,
    SearchResult,
    is_absolute_path,
    is_windows_path,
    meta_size,
    shape_text,
    wire_schema_files,
)
from vocatron.core.schemas import MANIFEST_NAME, parse_manifest

SCHEMAS = Path(__file__).resolve().parents[4] / "schemas"
ICON = "https://provider.example.com/icon.svg"


def result(**changes: Any) -> dict[str, Any]:
    return {
        "id": "a1",
        "title": "Song",
        "artist": "Band",
        "source": "Vocatron",
        "iconUrl": ICON,
    } | changes


def state(**changes: Any) -> dict[str, Any]:
    base = {
        "id": "a1",
        "status": "downloading",
        "progress": 0.5,
        "timestamp": 1700000000,
        "title": "Song",
        "artist": "Band",
        "source": "Vocatron",
        "iconUrl": ICON,
    }
    return base | changes


def refused(model: type[Any], data: dict[str, Any]) -> bool:
    try:
        model.model_validate(data)
    except ValidationError:
        return True
    return False


def why(model: type[Any], data: dict[str, Any]) -> str:
    """Return the reason the model refuses ``data`` (the message of the one error)."""
    with pytest.raises(ValidationError) as error:
        model.model_validate(data)
    (only,) = error.value.errors()
    return str(only["msg"]).removeprefix("Value error, ")


# ---- discovery


def test_the_description_reads_what_the_description_of_the_api_shows() -> None:
    parsed = ApiDescription.model_validate_json(
        '{"name":"P","auth":{"versions":[0]},"types":{"song":{"versions":[0,1]}}}'
    )
    assert parsed.types["song"].versions == [0, 1]


def test_auth_is_reserved_and_versions_are_non_negative_integers() -> None:
    base = {"name": "P", "auth": {"versions": [0]}, "types": {"song": {"versions": [0]}}}
    assert not refused(ApiDescription, base)
    assert refused(ApiDescription, base | {"types": {"auth": {"versions": [0]}}})
    assert refused(ApiDescription, base | {"auth": {"versions": [-1]}})
    assert refused(ApiDescription, base | {"auth": {"versions": [0.5]}})
    assert refused(ApiDescription, base | {"auth": {"versions": ["0"]}})


# ---- search


@pytest.mark.parametrize("query", ["", "   ", "\n\t"])
def test_a_blank_query_is_refused(query: str) -> None:
    assert refused(SearchRequest, {"query": query})


def test_a_query_must_be_a_string() -> None:
    assert refused(SearchRequest, {"query": 5})
    assert refused(SearchRequest, {})
    assert SearchRequest.model_validate({"query": " a "}).query == " a "


def test_the_limits_of_a_result_are_in_utf8_bytes() -> None:
    assert not refused(SearchResult, result(id="x" * MAX_TEXT))
    assert refused(SearchResult, result(id="x" * (MAX_TEXT + 1)))
    assert not refused(SearchResult, result(title="ä" * (MAX_TEXT // 2)))
    assert refused(SearchResult, result(title="ä" * (MAX_TEXT // 2 + 1)))  # 2 bytes each
    assert refused(SearchResult, result(source="s" * (MAX_TEXT + 1)))
    assert refused(SearchResult, result(artist="a" * (MAX_TEXT + 1)))


@pytest.mark.parametrize("field", ["id", "title", "source"])
def test_id_title_and_source_are_not_empty(field: str) -> None:
    assert refused(SearchResult, result(**{field: ""}))


def test_the_artist_may_be_empty() -> None:
    assert not refused(SearchResult, result(artist=""))


@pytest.mark.parametrize("name", [".", ".."])
def test_an_id_is_not_a_dot_segment(name: str) -> None:
    assert refused(SearchResult, result(id=name))
    assert not refused(SearchResult, result(id="..."))
    assert not refused(SearchResult, result(id="a.b"))


@pytest.mark.parametrize(
    "url",
    [
        "",
        "icon.svg",
        "/icon.svg",
        "ftp://host/i.svg",
        "https://",
        "http:/x",
        "https://a b/i",
        "https://a/\n",
    ],
)
def test_an_icon_address_is_absolute_http_or_https_without_spaces(url: str) -> None:
    assert refused(SearchResult, result(iconUrl=url))


def test_an_icon_address_has_a_length_limit() -> None:
    base = "http://h/"
    assert not refused(SearchResult, result(iconUrl=base + "a" * (MAX_URL - len(base))))
    assert refused(SearchResult, result(iconUrl=base + "a" * (MAX_URL - len(base) + 1)))
    assert not refused(SearchResult, result(iconUrl="http://[::1]:8377/icon.svg"))


def test_a_duration_is_a_positive_whole_number_or_absent() -> None:
    assert not refused(SearchResult, result(duration=225))
    assert not refused(SearchResult, result(duration=1))
    assert SearchResult.model_validate(result()).duration is None
    for bad in (0, -1, 0.5, 225.5, "3", True, float("inf"), float("nan")):
        assert refused(SearchResult, result(duration=bad)), bad


def test_an_absent_optional_field_is_left_out_of_the_json() -> None:
    line = SearchResult.model_validate(result()).model_dump_json(exclude_none=True)
    assert "duration" not in json.loads(line)
    assert json.loads(line)["iconUrl"] == ICON


# ---- fetch


def test_a_timestamp_is_a_non_negative_finite_number() -> None:
    for good in (0, 1700000000, 12.5):
        assert not refused(FetchRequest, {"timestamp": good})
    for bad in (-1, "1", True, None, float("inf"), float("nan")):
        assert refused(FetchRequest, {"timestamp": bad}), bad
    assert refused(FetchRequest, {})


def test_the_timestamp_comes_back_as_it_was_sent() -> None:
    assert FetchRequest.model_validate_json('{"timestamp": 1700000000.5}').timestamp == 1700000000.5
    assert FetchRequest.model_validate_json('{"timestamp": 7}').model_dump_json() == (
        '{"timestamp":7.0,"meta":null}'
    )


def test_meta_is_an_object_of_at_most_4096_bytes_as_json() -> None:
    padding = MAX_META - meta_size({"k": ""})
    assert not refused(FetchRequest, {"timestamp": 1, "meta": {"k": "x" * padding}})
    assert refused(FetchRequest, {"timestamp": 1, "meta": {"k": "x" * (padding + 1)}})
    assert refused(FetchRequest, {"timestamp": 1, "meta": [1]})
    assert refused(FetchRequest, {"timestamp": 1, "meta": "x"})
    assert not refused(FetchRequest, {"timestamp": 1, "meta": {}})
    assert FetchRequest.model_validate({"timestamp": 1}).meta is None


def test_meta_counts_utf8_bytes_and_compact_json() -> None:
    assert meta_size({"a": 1, "b": [1, 2]}) == len('{"a":1,"b":[1,2]}')
    assert meta_size({"ä": "ß"}) == len('{"ä":"ß"}'.encode())
    with pytest.raises(ValueError, match="nan|Out of range"):
        meta_size({"a": float("nan")})


@given(st.dictionaries(st.text(max_size=20), st.integers() | st.text(max_size=60), max_size=40))
def test_meta_is_accepted_exactly_when_it_fits(meta: dict[str, Any]) -> None:
    assert (not refused(FetchRequest, {"timestamp": 1, "meta": meta})) == (
        meta_size(meta) <= MAX_META
    )


def test_meta_is_echoed_as_it_was_with_nulls_inside() -> None:
    request = FetchRequest.model_validate(
        {"timestamp": 1, "meta": {"a": None, "b": {"c": [1, None]}}}
    )
    assert request.model_dump(mode="json")["meta"] == {"a": None, "b": {"c": [1, None]}}


# ---- status events


def test_a_status_event_reads_what_the_description_shows() -> None:
    event = DownloadState.model_validate_json(
        '{"id":"a1b2c3","status":"downloading","progress":0.3,"eta":49,"timestamp":1700000000,'
        '"title":"T","artist":"A","source":"S","iconUrl":"https://p.example/i.svg","meta":{"u":42}}'
    )
    assert (event.status, event.eta, event.meta) == ("downloading", 49, {"u": 42})


@pytest.mark.parametrize("status", ["pending", "downloading", "complete", "error", "canceled"])
def test_every_status_of_the_description_exists(status: str) -> None:
    extra = {"complete": {"path": "/m/a.mp4", "progress": 1}, "error": {"error": "x"}}
    progress = {"progress": 0} if status == "pending" else {}
    assert not refused(DownloadState, state(status=status, **progress, **extra.get(status, {})))


def test_an_unknown_status_is_refused() -> None:
    assert refused(DownloadState, state(status="done"))


def test_progress_is_between_zero_and_one() -> None:
    for bad in (-0.1, 1.1, float("nan"), "0.5"):
        assert refused(DownloadState, state(progress=bad)), bad
    assert not refused(DownloadState, state(progress=0))
    assert not refused(DownloadState, state(progress=1))


def test_the_status_decides_progress_path_and_error() -> None:
    assert refused(DownloadState, state(status="pending", progress=0.2))
    assert refused(DownloadState, state(status="complete", progress=0.9, path="/m/a.mp4"))
    assert refused(DownloadState, state(status="complete", progress=1))  # no path
    assert refused(DownloadState, state(status="error"))  # no reason
    assert not refused(DownloadState, state(status="canceled", progress=0.4))


def test_eta_belongs_to_pending_and_downloading_and_is_at_most_a_day() -> None:
    assert not refused(DownloadState, state(eta=0))
    assert not refused(DownloadState, state(eta=MAX_ETA))
    assert refused(DownloadState, state(eta=MAX_ETA + 1))
    assert refused(DownloadState, state(eta=-1))
    assert not refused(DownloadState, state(status="pending", progress=0, eta=5))
    assert refused(DownloadState, state(status="canceled", eta=5))
    assert refused(DownloadState, state(status="complete", progress=1, path="/a", eta=5))


@pytest.mark.parametrize(
    "path", ["a.mp4", "rel/a.mp4", "", "./a", "/a\0b", "\\a.mp4", "C:a.mp4", "\\\\nas"]
)
def test_a_path_is_absolute_without_nul(path: str) -> None:
    assert refused(DownloadState, state(status="complete", progress=1, path=path))


def test_an_absolute_path_may_be_posix_or_windows_and_has_a_length_limit() -> None:
    complete = {"status": "complete", "progress": 1}
    assert not refused(DownloadState, state(**complete, path="/srv/k/A - B.mp4"))
    assert not refused(DownloadState, state(**complete, path="C:\\Music\\A - B.mp4"))
    assert not refused(DownloadState, state(**complete, path="D:/Music/a.mp4"))
    assert not refused(DownloadState, state(**complete, path="\\\\nas\\music\\a.mp4"))
    assert not refused(DownloadState, state(**complete, path="/" + "p" * 4095))
    assert refused(DownloadState, state(**complete, path="/" + "p" * 4096))


SEPARATOR = st.sampled_from(["\\", "/"])
PART = st.text(st.characters(exclude_characters="\\/"), min_size=1)


@given(st.text())
def test_a_path_from_the_root_is_absolute_and_never_a_windows_path(rest: str) -> None:
    assert is_absolute_path("/" + rest)
    assert not is_windows_path("/" + rest)


@given(st.sampled_from("aZcz"), SEPARATOR, st.text())
def test_a_path_on_a_drive_is_an_absolute_windows_path(
    drive: str, separator: str, rest: str
) -> None:
    path = f"{drive}:{separator}{rest}"
    assert is_windows_path(path) and is_absolute_path(path)
    assert not is_absolute_path(f"{drive}:{rest.lstrip('\\/')}")  # drive-relative


@given(PART, SEPARATOR, PART, st.sampled_from(["", "\\", "/"]), st.text())
def test_a_path_on_a_share_needs_a_server_and_a_share_name(
    server: str, separator: str, share: str, end: str, rest: str
) -> None:
    path = f"\\\\{server}{separator}{share}{end}{rest if end else ''}"
    assert is_windows_path(path) and is_absolute_path(path)
    assert not is_absolute_path(f"\\\\{server}")
    assert not is_absolute_path(f"\\\\{server}{separator}")
    assert not is_absolute_path(f"\\\\{separator}{share}")
    assert not is_absolute_path(f"\\{server}{separator}{share}")  # rooted on the current drive


@given(st.text())
def test_a_path_that_starts_with_no_root_is_not_absolute(path: str) -> None:
    starts = path[:1] in {"/", "\\"} or path[1:2] == ":"
    assert is_absolute_path(path) <= starts


def test_an_error_text_has_a_length_limit() -> None:
    assert not refused(DownloadState, state(status="error", error="e" * MAX_TEXT))
    assert refused(DownloadState, state(status="error", error="e" * (MAX_TEXT + 1)))


def test_the_worst_event_stays_below_the_line_limit() -> None:
    nasty = "\u0001" * (MAX_TEXT // 1)  # one byte, six bytes as JSON (\u0001)
    event = DownloadState.model_validate(
        state(
            id=nasty,
            title=nasty,
            artist=nasty,
            source=nasty,
            iconUrl="http://h/" + "a" * (MAX_URL - 9),
            status="error",
            error=nasty,
            path="/" + "\u0001" * 4095,
            meta={"k": "\u0001" * ((MAX_META - 8) // 6)},
        )
    )
    assert len(event.model_dump_json(exclude_none=True).encode()) < MAX_LINE


@pytest.mark.parametrize("body", ["[]", '"query"', "5", "null", "", "{"])
def test_a_body_that_is_not_a_json_object_fails_validation(body: str) -> None:
    with pytest.raises(ValidationError):
        SearchRequest.model_validate_json(body)
    with pytest.raises(ValidationError):
        FetchRequest.model_validate_json(body)


def test_unknown_fields_are_ignored() -> None:
    assert SearchRequest.model_validate({"query": "a", "more": 1}).query == "a"


# ---- the committed schemas


def test_every_wire_model_has_a_committed_schema_that_matches() -> None:
    files = wire_schema_files()
    assert len(files) == len(WIRE_MODELS) == 5
    for name, text in files.items():
        assert (SCHEMAS / name).read_text(encoding="utf-8") == text, (
            f"{name} changed: a shape of the provider API moved (then run `make schemas-provider`)"
        )


def descriptions(node: object) -> int:
    """Count the ``description`` keys of a JSON value at any depth."""
    if isinstance(node, list):
        return sum(descriptions(item) for item in node)
    if isinstance(node, dict):
        return ("description" in node) + sum(descriptions(value) for value in node.values())
    return 0


def test_a_wire_schema_holds_the_shape_without_descriptions() -> None:
    for name, text in wire_schema_files().items():
        assert descriptions(json.loads(text)) == 0, name
    # The models do have docstrings; the files leave them out.
    assert descriptions(DownloadState.model_json_schema()) > 0


def sample(doc: str, field_doc: str) -> type[BaseModel]:
    """Build the same small wire shape with the given docstrings (a nested model as well)."""
    inner = create_model("Inner", __doc__=doc, n=(int, Field(ge=0, description=field_doc)))
    return create_model(
        "Outer",
        __doc__=doc,
        inner=(inner, Field(description=field_doc)),
        counts=(list[Annotated[int, Field(description=field_doc)]], []),
        # A field may be called description: it is a name, not a keyword, and stays.
        description=(str | None, Field(default=None, description=field_doc)),
    )


@given(st.text(min_size=1), st.text(min_size=1))
def test_a_changed_docstring_does_not_change_a_wire_schema(doc: str, field_doc: str) -> None:
    text = shape_text(sample(doc, field_doc))
    assert text == shape_text(sample("The first words.", "A field."))
    assert '"description": {' in text


def test_the_schemas_are_pinned_in_the_manifest() -> None:
    manifest = parse_manifest((SCHEMAS / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert set(wire_schema_files()) <= set(manifest)


def test_the_schema_files_are_named_after_the_api_version() -> None:
    assert sorted(wire_schema_files()) == [
        "provider-api-description.v0.json",
        "provider-download-state.v0.json",
        "provider-fetch-request.v0.json",
        "provider-search-request.v0.json",
        "provider-search-result.v0.json",
    ]


# ---- the reasons are part of the answer a person reads


def test_a_refusal_says_which_limit_was_broken() -> None:
    assert why(SearchResult, result(id="x" * 1025)) == "must be at most 1024 bytes"
    assert why(SearchResult, result(id="..")) == (
        "must not be . or .. (it is sent as a URL path segment)"
    )
    assert why(SearchResult, result(iconUrl="ftp://h/i")) == "must be an absolute http or https URL"
    assert why(SearchResult, result(iconUrl="http://h/a b")) == (
        "must not hold white space or control characters"
    )
    assert why(SearchResult, result(iconUrl="http://h/" + "a" * MAX_URL)) == (
        "must be at most 2048 bytes"
    )
    assert why(SearchRequest, {"query": " "}) == "must not be blank"
    assert why(FetchRequest, {"timestamp": 1, "meta": {"k": "x" * 5000}}) == (
        "must be at most 4096 bytes as JSON"
    )
    complete = {"status": "complete", "progress": 1}
    assert why(DownloadState, state(**complete, path="rel")) == "must be an absolute path"
    assert why(DownloadState, state(**complete, path="/a\0")) == "must not hold a NUL character"
    assert why(DownloadState, state(**complete, path="/" + "p" * 4096)) == (
        "must be at most 4096 bytes"
    )


def test_a_refusal_of_a_status_says_which_promise_was_broken() -> None:
    assert why(DownloadState, state(status="canceled", eta=1)) == (
        "eta belongs to pending and downloading only"
    )
    assert why(DownloadState, state(status="pending", progress=0.5)) == (
        "a pending download has progress 0"
    )
    assert why(DownloadState, state(status="complete", progress=1)) == (
        "a complete download has progress 1 and a path"
    )
    assert why(DownloadState, state(status="error")) == "a failed download says why"
    base = {"name": "P", "auth": {"versions": [0]}}
    assert why(ApiDescription, base | {"types": {"auth": {"versions": [0]}}}) == (
        "auth is reserved and cannot be a type name"
    )
