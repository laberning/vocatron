"""Stage 2: a demo song is fetched over HTTP from the real ``vocatron serve`` until it is complete.

The song is the first of ``tests/data/demo/demo.toml``, downloaded by ``make demo-songs`` into
``.corpus/demo/`` and copied with its lyrics file into a fresh folder. The server runs as a child
process with the real engines on the GPU (the workers cap PyTorch at 75 % of the memory and use
half precision); the test reads its status stream over a socket, fetches the song, and checks the
events and the file in the hand-over folder: the track is the only file there, the work folder is
gone, a repeat fetch answers at once without work, and a cancel of the finished download changes
nothing. It reports numbers, verdicts and file names only, never a line of the lyrics (AGENTS.md).
"""

import http.client
import json
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Generator
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from typing import Any

import pytest

from realworld import demo_folder
from vocatron.cli.app import clone_folder
from vocatron.core.library.track import item_id
from vocatron.core.provider.events import KEEPALIVE_SECONDS

pytestmark = [pytest.mark.gpu, pytest.mark.enable_socket, pytest.mark.timeout(1800)]

CLONE = clone_folder()
KEY = "stage-two-gpu-key"
HEADERS = {"Authorization": f"Bearer {KEY}"}
START_SECONDS = 120
STOP_SECONDS = 60
EVENT_SECONDS = 1500  # the whole song on the GPU: about eight minutes


def free_port() -> int:
    with closing(socket.socket()) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def call(port: int, path: str, method: str = "GET", body: object = None) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        payload = None if body is None else json.dumps(body).encode()
        connection.request(method, path, body=payload, headers=HEADERS)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


class Stream:
    """A status stream read by a thread: its ``data:`` events and comment lines, in order.

    It is ready once its first comment line has come: the headers are sent before the server
    subscribes the stream in a thread, and an event in between would land in the snapshot
    instead of coming live. The first keepalive comes from the subscription itself.
    """

    def __init__(self, port: int) -> None:
        self.connection = http.client.HTTPConnection("127.0.0.1", port, timeout=EVENT_SECONDS)
        self.connection.connect()
        self.socket = self.connection.sock  # kept: ``close`` ends the reader through it
        self.connection.request("GET", "/api/song/v0/status", headers=HEADERS)
        self.response = self.connection.getresponse()
        self.events: queue.Queue[dict[str, Any]] = queue.Queue()
        self.comments = 0
        self.opened = threading.Event()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()
        assert self.opened.wait(KEEPALIVE_SECONDS * 3), "the status stream sent no keepalive"
        assert self.events.empty(), "a fresh server showed downloads in the snapshot"

    def _read(self) -> None:
        try:
            while line := self.response.readline():
                text = line.decode("utf-8").rstrip("\n")
                if text.startswith("data: "):
                    self.events.put(json.loads(text.removeprefix("data: ")))
                elif text.startswith(":"):
                    self.comments += 1
                    self.opened.set()
        except OSError, http.client.HTTPException:
            pass  # the connection ended with the server

    def until(self, final: set[str]) -> list[dict[str, Any]]:
        """Return the events up to and with the first whose status is in ``final``."""
        seen: list[dict[str, Any]] = []
        while not seen or seen[-1]["status"] not in final:
            seen.append(self.events.get(timeout=EVENT_SECONDS))
        return seen

    def close(self) -> None:
        """End the stream: the reader sees the end and stops before the connection is closed.

        Closing the connection under a reader that waits in ``readline`` would leave it reading
        from a closed response (an exception in its thread).
        """
        with suppress(OSError):  # the server may have closed it already
            self.socket.shutdown(socket.SHUT_RDWR)
        self.thread.join(timeout=STOP_SECONDS)
        assert not self.thread.is_alive(), "the reader of the status stream did not stop"
        self.connection.close()


@contextmanager
def serving(
    folder: Path, config: Path, log: Path, state: Path
) -> Generator[tuple[subprocess.Popen[bytes], int]]:
    port = free_port()
    config.write_text(
        f"provider:\n  port: {port}\n  handover: {folder.parent / 'serve-handover'}\n"
        f"models:\n  folder: {CLONE / '.cache' / 'models'}\n",
        encoding="utf-8",
    )
    with log.open("wb") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "vocatron", "serve", str(folder), "--config", str(config)],
            cwd=folder.parent,
            env={
                **os.environ,
                "VOCATRON_PROVIDER_KEYS": KEY,
                "PYTHONUNBUFFERED": "1",
                "XDG_STATE_HOME": str(state),  # never the state folder of the real user
            },
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,  # one group: the workers and ffmpeg end with the server
        )
        try:
            yield process, port
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=STOP_SECONDS)
            os.fsync(output.fileno())


def wait_for_the_song(port: int, title: str) -> str:
    """Return the item id of the song once the background scan has indexed it."""
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        try:
            status, body = call(port, "/api/song/v0/search", "POST", {"query": title})
        except OSError:
            time.sleep(0.5)
            continue
        found = [item for line in body.splitlines() for item in json.loads(line)]
        if status == 200 and found:
            return str(found[0]["id"])
        time.sleep(0.5)
    pytest.fail(f"the song was not indexed within {START_SECONDS} s")


def test_a_fetched_demo_song_is_made_over_http_and_lands_in_the_handover_folder() -> None:
    demo = demo_folder("serve")
    folder, handover = demo.folder, demo.handover
    log = folder.parent / "serve-real.log"

    before = demo.listing()
    with serving(folder, folder.parent / "serve.yaml", log, demo.state) as (process, port):
        item = wait_for_the_song(port, demo.stem.split(" - ")[-1])
        assert item == item_id(demo.audio)
        stream = Stream(port)
        started = time.monotonic()
        status, _ = call(port, f"/api/song/v0/items/{item}/fetch", "POST", {"timestamp": 5})
        assert status == 202
        events = stream.until({"complete", "error", "canceled"})
        seconds = time.monotonic() - started

        statuses = [event["status"] for event in events]
        done = events[-1]
        assert done["status"] == "complete", done.get("error")
        assert statuses[0] == "pending" and "downloading" in statuses
        progress = [event["progress"] for event in events if event["status"] == "downloading"]
        assert progress == sorted(progress)
        assert done["progress"] == 1 and all(e["timestamp"] == 5 for e in events)
        assert all("eta" in e for e in events if e["status"] != "complete")
        print(
            f"fetch: {len(events)} events, {len(progress)} progress events, "
            f"{stream.comments} comment lines, {seconds:.0f} s"
        )
        track = Path(done["path"])
        assert track.parent == handover.resolve() or track.parent == handover
        assert track.is_file() and track.stat().st_size > 0
        assert [p.name for p in handover.iterdir()] == [track.name]
        (output,) = (demo.state / "vocatron").iterdir()  # the one state folder of the music folder
        assert all(p.suffix in {".db", ".db-wal", ".db-shm"} for p in output.iterdir())
        assert demo.listing() == before  # the music folder holds exactly what it held

        status, _ = call(port, f"/api/song/v0/items/{item}/fetch", "POST", {"timestamp": 6})
        assert status == 202  # a repeat fetch: the state again, at once, without work
        again = stream.events.get(timeout=30)
        assert (again["status"], again["timestamp"], again["path"]) == ("complete", 6, done["path"])
        status, _ = call(port, f"/api/song/v0/items/{item}/cancel", "POST")
        assert status == 202
        assert stream.events.get(timeout=30)["status"] == "complete"  # a finished one is unchanged

        stream.close()
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=STOP_SECONDS) == 0
