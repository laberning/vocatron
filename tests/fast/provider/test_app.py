"""Stage 1: the HTTP application of the song provider, called without a socket.

The requests and the expected answers are written by hand from the description of the API
(ADR-0061): discovery, the key check of auth version 0, the icon and the rule for every other path.
"""

import socket
import sys
from pathlib import Path

import httpx2
import pytest
from pytest_socket import SocketBlockedError, SocketConnectBlockedError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route
from starlette.testclient import TestClient

from fakes.songs import FakeWorld
from vocatron.core.provider.auth import consumer_id
from vocatron.core.provider.serving import PROVIDER_NAME
from vocatron.provider.app import KeyMiddleware, create_app
from vocatron.stages.config import Config
from vocatron.stages.serve import ServerSetup

KEYS = ("alpha-key", "beta-key")


def app_for(keys: tuple[str, ...] = KEYS, **provider: object) -> Starlette:
    config = Config.model_validate({"provider": provider})
    return create_app(ServerSetup(Path("/music"), config, FakeWorld().engines, keys))


def client_for(keys: tuple[str, ...] = KEYS, **provider: object) -> TestClient:
    return TestClient(app_for(keys, **provider))


def bearer(key: str, scheme: str = "Bearer") -> dict[str, str]:
    return {"Authorization": f"{scheme} {key}"}


def is_plain_text_error(response: httpx2.Response) -> bool:
    return response.headers["content-type"].startswith("text/plain")


# ---- discovery


@pytest.mark.parametrize("path", ["/api", "/api/"])
def test_discovery_answers_without_a_key(path: str) -> None:
    response = client_for().get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "name": PROVIDER_NAME,
        "auth": {"versions": [0]},
        "types": {"song": {"versions": [0]}},
    }


def test_discovery_answers_with_a_wrong_key_too() -> None:
    assert client_for().get("/api", headers=bearer("wrong")).status_code == 200


def test_discovery_has_no_other_method() -> None:
    response = client_for().post("/api")
    assert response.status_code == 405
    assert is_plain_text_error(response)


# ---- the key check


def test_a_valid_key_gets_204_with_an_empty_body() -> None:
    for key in KEYS:
        response = client_for().get("/api/auth/v0", headers=bearer(key))
        assert response.status_code == 204
        assert response.content == b""


@pytest.mark.parametrize("scheme", ["bearer", "BEARER", "BeArEr"])
def test_the_scheme_name_is_matched_without_case(scheme: str) -> None:
    assert client_for().get("/api/auth/v0", headers=bearer("alpha-key", scheme)).status_code == 204


@pytest.mark.parametrize(
    "headers",
    [
        {},
        bearer("wrong"),
        bearer("ALPHA-KEY"),
        bearer("alpha-key beta-key"),
        {"Authorization": "Bearer"},
        {"Authorization": "Basic YWxwaGEta2V5"},
        {"Authorization": "alpha-key"},
        {"Authorization": ""},
    ],
)
def test_a_missing_or_wrong_key_gets_401_as_plain_text_with_the_challenge(
    headers: dict[str, str],
) -> None:
    response = client_for().get("/api/auth/v0", headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert is_plain_text_error(response)
    assert response.text
    assert "alpha-key" not in response.text


def test_the_401_does_not_repeat_what_the_caller_sent() -> None:
    response = client_for().get("/api/auth/v0", headers=bearer("secret-guess"))
    assert "secret-guess" not in response.text
    assert "secret-guess" not in str(response.headers)


# ---- every other path under /api


@pytest.mark.parametrize(
    "path",
    ["/api/song/v0/status", "/api/song/v0/items/a/fetch", "/api/nothing", "/api/auth", "/api//"],
)
def test_every_other_path_under_api_asks_for_a_key_first(path: str) -> None:
    response = client_for().get(path)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert is_plain_text_error(response)


def test_an_unknown_path_with_a_valid_key_is_a_plain_text_404() -> None:
    response = client_for().get("/api/nothing", headers=bearer("beta-key"))
    assert response.status_code == 404
    assert is_plain_text_error(response)


def test_a_wrong_method_with_a_valid_key_is_a_plain_text_405() -> None:
    response = client_for().post("/api/auth/v0", headers=bearer("beta-key"))
    assert response.status_code == 405
    assert is_plain_text_error(response)


def test_a_wrong_method_without_a_key_is_401_first() -> None:
    assert client_for().post("/api/auth/v0").status_code == 401


def test_the_key_is_asked_whatever_the_method() -> None:
    client = client_for()
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        assert client.request(method, "/api/song/v0/search").status_code == 401


def test_an_encoded_path_does_not_get_round_the_key() -> None:
    assert client_for().get("/%61pi/auth/v0").status_code == 401
    assert client_for().get("/api/auth/v0/").status_code == 401


# ---- consumers


def test_the_consumer_of_a_request_is_the_hash_of_its_key_and_the_key_is_not_kept() -> None:
    async def who(request: Request) -> Response:
        return PlainTextResponse(f"{request.state.consumer}|{dict(request.state._state)}")

    inner = Starlette(routes=[Route("/api/who", who)])
    inner.add_middleware(KeyMiddleware, keys=KEYS)
    answer = TestClient(inner).get("/api/who", headers=bearer("beta-key")).text
    assert answer.startswith(consumer_id("beta-key") + "|")
    assert "beta-key" not in answer


def test_without_keys_every_caller_enters_as_one_consumer() -> None:
    client = client_for(())
    assert client.get("/api/auth/v0").status_code == 204
    assert client.get("/api/auth/v0", headers=bearer("anything")).status_code == 204
    assert client.get("/api/nothing").status_code == 404  # let in, then unknown


# ---- the icon


def test_the_icon_is_served_without_a_key_outside_api() -> None:
    response = client_for().get("/icon.svg")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert response.text.lstrip().startswith("<svg")


def test_the_icon_address_follows_the_public_address_or_the_listening_address() -> None:
    assert app_for(host="127.0.0.1", port=9000).state.icon_url == "http://127.0.0.1:9000/icon.svg"
    assert (
        app_for(public_url="https://k.example/p/").state.icon_url == "https://k.example/p/icon.svg"
    )


# ---- the test client opens no port


def test_network_sockets_stay_blocked_for_these_tests() -> None:
    if (
        sys.platform == "win32"
    ):  # sockets exist there (the loop needs a pair); only loopback connects
        with (
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as plain,
            pytest.raises(SocketConnectBlockedError),
        ):
            plain.connect(("203.0.113.1", 80))  # a documentation address, never reached
    else:
        for family in (socket.AF_INET, socket.AF_INET6):
            with (
                pytest.warns(UserWarning, match="socket"),  # the plugin warns as it blocks
                pytest.raises(SocketBlockedError),
            ):
                socket.socket(family, socket.SOCK_STREAM)
    left, right = socket.socketpair()  # what the event loop of the test client needs
    left.close()
    right.close()
