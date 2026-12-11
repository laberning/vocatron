"""Stage 2: the real ``vocatron serve`` answers discovery, the key check and the song endpoints.

The command runs as a child process on a free port with a key from the environment; no GPU, no
corpus, no songs (the music folder is empty). The requests are made over a real socket: the
answers of fetch and cancel, a status stream that opens with its headers at once, and a stop on a
signal that must not wait for a stream that nobody closes.
"""

import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

pytestmark = pytest.mark.enable_socket

START_SECONDS = 60  # the first start imports Starlette, uvicorn and the layers above them
STOP_SECONDS = 20
KEY = "stage-two-key"


def free_port() -> int:
    with closing(socket.socket()) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def get(
    port: int,
    path: str,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


@contextmanager
def server(
    tmp_path: Path, port: int, environ: dict[str, str]
) -> Generator[subprocess.Popen[bytes]]:
    music = tmp_path / "music"
    music.mkdir()
    (tmp_path / "vocatron.yaml").write_text(
        f"provider:\n  port: {port}\n  handover: {tmp_path / 'handover'}\n"
        f"output:\n  folder: {tmp_path / 'out'}\n",
        encoding="utf-8",
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "vocatron", "serve", str(music)],
        cwd=tmp_path,
        env={**os.environ, **environ},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=STOP_SECONDS)


def wait_until_it_answers(process: subprocess.Popen[bytes], port: int) -> None:
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        assert process.poll() is None, "the server ended before it answered"
        try:
            get(port, "/api")
            return
        except OSError:
            time.sleep(0.2)
    pytest.fail(f"the server did not answer within {START_SECONDS} s")


def test_the_server_answers_discovery_and_the_key_check_and_stops_on_ctrl_c(tmp_path: Path) -> None:
    port = free_port()
    with server(tmp_path, port, {"VOCATRON_PROVIDER_KEYS": KEY}) as process:
        wait_until_it_answers(process, port)

        status, headers, body = get(port, "/api")
        assert status == 200
        assert json.loads(body) == {
            "name": "Vocatron",
            "auth": {"versions": [0]},
            "types": {"song": {"versions": [0]}},
        }

        assert get(port, "/api/auth/v0", {"Authorization": f"bearer {KEY}"})[0] == 204
        status, headers, _ = get(port, "/api/auth/v0")
        assert (status, headers["www-authenticate"]) == (401, "Bearer")
        assert get(port, "/icon.svg")[0] == 200

        process.send_signal(signal.SIGINT)
        output, _ = process.communicate(timeout=STOP_SECONDS)
        assert process.returncode == 0
        assert KEY.encode() not in output  # a key is never logged


def test_the_server_stops_on_sigterm_too(tmp_path: Path) -> None:
    port = free_port()
    with server(tmp_path, port, {"VOCATRON_PROVIDER_KEYS": KEY}) as process:
        wait_until_it_answers(process, port)
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=STOP_SECONDS)
        assert process.returncode == 0


def test_a_port_that_is_taken_ends_the_command_with_a_failure(tmp_path: Path) -> None:
    with closing(socket.socket()) as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = int(taken.getsockname()[1])
        with server(tmp_path, port, {"VOCATRON_PROVIDER_KEYS": KEY}) as process:
            process.communicate(timeout=START_SECONDS)
            assert process.returncode == 1


def test_fetch_and_cancel_answer_over_a_socket_and_a_stream_opens_with_its_headers(
    tmp_path: Path,
) -> None:
    port = free_port()
    key = {"Authorization": f"Bearer {KEY}"}
    with server(tmp_path, port, {"VOCATRON_PROVIDER_KEYS": KEY}) as process:
        wait_until_it_answers(process, port)
        fetch = "/api/song/v0/items/nothing/fetch"
        assert get(port, fetch, key, "POST", b'{"timestamp": 1}')[0] == 404
        assert get(port, fetch, key, "POST", b'{"timestamp": -1}')[0] == 400
        assert get(port, fetch, None, "POST", b'{"timestamp": 1}')[0] == 401
        assert get(port, "/api/song/v0/items/nothing/cancel", key, "POST")[0] == 404

        stream = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        stream.request("GET", "/api/song/v0/status?since=1", headers=key)
        response = stream.getresponse()  # returns when the headers are there, before any event
        assert response.status == 200
        assert response.getheader("Content-Type", "").startswith("text/event-stream")
        assert response.getheader("X-Accel-Buffering") == "no"

        process.send_signal(signal.SIGINT)  # the open stream must not hold up the stop
        output, _ = process.communicate(timeout=STOP_SECONDS)
        assert process.returncode == 0
        assert KEY.encode() not in output
        assert response.read() == b""  # the stream ended with the server (nothing was sent yet)
        stream.close()


def test_a_start_without_a_handover_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "music").mkdir()
    (tmp_path / "vocatron.yaml").write_text("provider:\n  port: 9\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "vocatron", "serve", str(tmp_path / "music")],
        cwd=tmp_path,
        env={**os.environ, "VOCATRON_PROVIDER_KEYS": KEY},
        capture_output=True,
        timeout=START_SECONDS,
        check=False,
    )
    assert result.returncode == 2
    assert b"provider.handover" in result.stderr + result.stdout
