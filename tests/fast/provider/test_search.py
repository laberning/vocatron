"""Stage 1: ``POST /api/song/v0/search``, called without a socket (ADR-0061).

The requests and the answers are written by hand from the description of the API; the index is
the in-memory one, filled with invented songs.
"""

import json
from pathlib import Path

import httpx2
import pytest
from starlette.testclient import TestClient

from fakes.songs import FakeWorld
from vocatron.core.library.track import Track, item_id
from vocatron.core.provider.wire import MAX_LINE, MAX_TEXT
from vocatron.provider.app import create_app
from vocatron.stages.config import Config
from vocatron.stages.library import library_file
from vocatron.stages.serve import ServerSetup

MUSIC = Path("/music")
PATH = "/api/song/v0/search"
KEY = {"Authorization": "Bearer alpha-key"}


def make_track(index: int, title: str, artist: str | None = "Invented Band", **kw: object) -> Track:
    path = f"{index:04d}.mp3"
    fields: dict[str, object] = {
        "id": item_id(path),
        "path": path,
        "size": 1,
        "mtime_ns": 1,
        "artist": artist,
        "title": title,
        "name": f"n{index}",
        "duration": 123.4,
        "tag_error": None,
    }
    return Track.model_validate(fields | kw)


def client_with(tracks: list[Track], **provider: object) -> TestClient:
    world = FakeWorld()
    config = Config.model_validate({"provider": provider})
    world.library.files[library_file(MUSIC, config)] = {t.id: t for t in tracks}
    return TestClient(create_app(ServerSetup(MUSIC, config, world.engines, ("alpha-key",))))


def lines_of(response: httpx2.Response) -> list[list[dict[str, object]]]:
    return [json.loads(line) for line in response.content.splitlines()]


def test_a_search_with_a_key_streams_the_matching_songs_as_ndjson() -> None:
    client = client_with([make_track(1, "Moonlight Waltz"), make_track(2, "Other Tune")])
    response = client.post(PATH, json={"query": "moon"}, headers=KEY)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/x-ndjson"
    assert lines_of(response) == [
        [
            {
                "id": item_id("0001.mp3"),
                "title": "Moonlight Waltz",
                "artist": "Invented Band",
                "source": "Vocatron",
                "iconUrl": "http://127.0.0.1:8377/icon.svg",
                "duration": 123,
            }
        ]
    ]
    assert b'"duration":123}' in response.content  # whole seconds on the wire, not 123.0
    assert response.content.endswith(b"\n")


def test_the_answer_asks_proxies_not_to_buffer() -> None:
    response = client_with([]).post(PATH, json={"query": "x"}, headers=KEY)
    assert response.headers["X-Accel-Buffering"] == "no"


def test_nothing_found_is_an_empty_stream() -> None:
    response = client_with([make_track(1, "Moonlight")]).post(
        PATH, json={"query": "zebra"}, headers=KEY
    )
    assert response.status_code == 200
    assert response.content == b""


def test_a_song_without_artist_or_length_is_still_found() -> None:
    client = client_with([make_track(1, "Lonely Song", artist=None, duration=None)])
    (line,) = lines_of(client.post(PATH, json={"query": "lonely"}, headers=KEY))
    assert line[0]["artist"] == ""
    assert "duration" not in line[0]


def test_the_icon_address_follows_the_public_address_else_the_listening_address() -> None:
    tracks = [make_track(1, "Moonlight")]
    public = client_with(tracks, public_url="https://karaoke.example/v/")
    (line,) = lines_of(public.post(PATH, json={"query": "moon"}, headers=KEY))
    assert line[0]["iconUrl"] == "https://karaoke.example/v/icon.svg"
    listening = client_with(tracks, host="::1", port=9000)
    (line,) = lines_of(listening.post(PATH, json={"query": "moon"}, headers=KEY))
    assert line[0]["iconUrl"] == "http://[::1]:9000/icon.svg"


def test_at_most_50_results_are_sent() -> None:
    client = client_with([make_track(i, f"Common Song {i}") for i in range(80)])
    lines = lines_of(client.post(PATH, json={"query": "common"}, headers=KEY))
    assert [len(line) for line in lines] == [50]


def test_a_long_answer_is_split_into_lines_within_64_kib() -> None:
    long_title = "t" * 1000
    tracks = [make_track(i, f"common {i} {long_title}") for i in range(50)]
    # the icon address counts in every result: a long public address makes the line pass the limit
    client = client_with(tracks, public_url="https://karaoke.example/" + "p" * 1500)
    response = client.post(PATH, json={"query": "common"}, headers=KEY)
    raw = response.content.split(b"\n")[:-1]
    assert len(raw) > 1
    assert all(len(line) + 1 <= MAX_LINE for line in raw)
    assert sum(len(json.loads(line)) for line in raw) == 50


def test_a_song_that_breaks_a_field_limit_is_left_out() -> None:
    tracks = [make_track(1, "common " + "t" * 1100), make_track(2, "common fine")]
    (line,) = lines_of(client_with(tracks).post(PATH, json={"query": "common"}, headers=KEY))
    assert [r["title"] for r in line] == ["common fine"]


def test_a_search_before_any_index_exists_finds_nothing_and_does_not_scan() -> None:
    world = FakeWorld()
    world.add_song(MUSIC / "a.mp3")
    config = Config()
    client = TestClient(create_app(ServerSetup(MUSIC, config, world.engines, ("alpha-key",))))
    response = client.post(PATH, json={"query": "title"}, headers=KEY)
    assert (response.status_code, response.content) == (200, b"")
    assert world.tags.reads == []


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[]",
        b'"query"',
        b"null",
        b"{}",
        b'{"query": 5}',
        b'{"query": null}',
        b'{"query": ["a"]}',
        b'{"query": ""}',
        b'{"query": "   "}',
        b'{"Query": "a"}',
    ],
)
def test_a_bad_body_gets_400_as_plain_text(body: bytes) -> None:
    response = client_with([make_track(1, "Moonlight")]).post(
        PATH, content=body, headers={**KEY, "Content-Type": "application/json"}
    )
    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/plain")
    assert "query" in response.text


def test_without_a_valid_key_the_answer_is_401_and_nothing_is_searched() -> None:
    client = client_with([make_track(1, "Moonlight")])
    none: dict[str, str] = {}
    wrong = {"Authorization": "Bearer wrong"}
    for headers in (none, wrong):
        response = client.post(PATH, json={"query": "moon"}, headers=headers)
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert response.headers["content-type"].startswith("text/plain")


def test_a_search_is_a_post_only() -> None:
    response = client_with([]).get(PATH, headers=KEY)
    assert response.status_code == 405
    assert response.headers["content-type"].startswith("text/plain")


def test_copies_of_one_recording_are_found_once_and_other_versions_by_their_folder() -> None:
    tracks = [
        make_track(1, "Moonlight Waltz", path="Hits/waltz.mp3", id=item_id("Hits/waltz.mp3")),
        make_track(2, "Moonlight Waltz", path="Best/waltz.mp3", id=item_id("Best/waltz.mp3")),
        make_track(
            3,
            "Moonlight Waltz",
            path="Live/waltz.mp3",
            id=item_id("Live/waltz.mp3"),
            duration=301.0,
        ),
    ]
    (line,) = lines_of(client_with(tracks).post(PATH, json={"query": "moon"}, headers=KEY))
    assert sorted((r["id"], r["title"]) for r in line) == sorted(
        [
            (item_id("Best/waltz.mp3"), "Moonlight Waltz (Best)"),
            (item_id("Live/waltz.mp3"), "Moonlight Waltz (Live)"),
        ]
    )


def test_a_marked_title_over_the_limit_falls_back_to_the_plain_title() -> None:
    title = "common " + "t" * (MAX_TEXT - 10)
    tracks = [
        make_track(1, title, path="A/s.mp3", id=item_id("A/s.mp3")),
        make_track(2, title, path="B/s.mp3", id=item_id("B/s.mp3"), duration=301.0),
    ]
    (line,) = lines_of(client_with(tracks).post(PATH, json={"query": "common"}, headers=KEY))
    assert [r["title"] for r in line] == [title, title]


def test_merged_copies_and_songs_over_a_field_limit_do_not_cut_the_answer_below_50() -> None:
    copies = [
        make_track(i, f"Common Song {i // 2}", path=f"{i:04d}.mp3", id=item_id(f"{i:04d}.mp3"))
        for i in range(60)
    ]  # 30 songs, each twice with the same length: 30 results
    broken = [make_track(100 + i, "common " + "t" * 1100) for i in range(10)]
    others = [make_track(200 + i, f"Common Tune {i}") for i in range(30)]
    client = client_with([*copies, *broken, *others])
    lines = lines_of(client.post(PATH, json={"query": "common"}, headers=KEY))
    songs = sorted(f"Common Song {n}" for n in range(30))
    tunes = sorted(f"Common Tune {n}" for n in range(30))
    # the best 50 that are left, in the order of the index (the fake orders by title)
    assert [r["title"] for line in lines for r in line] == [*songs, *tunes[:20]]
