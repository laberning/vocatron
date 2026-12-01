"""Stage 1: what the server says about itself and the rules of its start."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from vocatron.core.provider.serving import (
    ICON_PATH,
    PROVIDER_NAME,
    describe,
    icon_url,
    needs_key,
    start_problem,
)


def test_the_description_names_auth_version_0_and_the_song_type_version_0() -> None:
    assert describe().model_dump(mode="json") == {
        "name": PROVIDER_NAME,
        "auth": {"versions": [0]},
        "types": {"song": {"versions": [0]}},
    }


@pytest.mark.parametrize(
    "path", ["/api", "/api/", "/", "/icon.svg", "/apix", "/api2/x", "/other", "/API/x"]
)
def test_discovery_and_paths_outside_api_need_no_key(path: str) -> None:
    assert not needs_key(path)


@pytest.mark.parametrize(
    "path",
    [
        "/api/auth/v0",
        "/api/song/v0/search",
        "/api/song/v0/items/a/fetch",
        "/api/x",
        "/api//",
        "/api/a/",
    ],
)
def test_every_other_path_under_api_needs_a_key(path: str) -> None:
    assert needs_key(path)


@given(st.text(max_size=30))
def test_only_the_two_discovery_paths_under_api_are_free(tail: str) -> None:
    assert needs_key("/api/" + tail) == (tail != "")


def test_the_icon_address_is_built_from_the_public_address() -> None:
    assert (
        icon_url("https://karaoke.example/p", "0.0.0.0", 1) == "https://karaoke.example/p/icon.svg"
    )
    assert icon_url("https://karaoke.example/X/", "h", 1) == "https://karaoke.example/X/icon.svg"
    assert icon_url("https://karaoke.example/p/", "h", 1) == "https://karaoke.example/p/icon.svg"


def test_without_a_public_address_it_is_built_from_where_the_server_listens() -> None:
    assert icon_url(None, "127.0.0.1", 8377) == "http://127.0.0.1:8377" + ICON_PATH
    assert icon_url(None, "::1", 8377) == "http://[::1]:8377/icon.svg"
    assert icon_url(None, "[::1]", 8377) == "http://[::1]:8377/icon.svg"
    assert icon_url(None, "karaoke.example", 80) == "http://karaoke.example:80/icon.svg"


def test_a_good_start_has_no_problem() -> None:
    assert start_problem("127.0.0.1", ()) is None
    assert start_problem("0.0.0.0", ("k",)) is None


def test_no_key_on_another_address_is_refused_and_says_what_to_do() -> None:
    problem = start_problem("0.0.0.0", ())
    assert problem is not None
    assert "0.0.0.0" in problem
    assert problem == (
        "no key is set, and 0.0.0.0 is not a loopback address: "
        "set provider.keys or VOCATRON_PROVIDER_KEYS, or listen on 127.0.0.1"
    )


def test_a_bad_key_is_refused_without_naming_it() -> None:
    problem = start_problem("127.0.0.1", ("good", "has space"))
    assert problem is not None
    assert "has space" not in problem
    assert start_problem("127.0.0.1", ("",)) is not None
