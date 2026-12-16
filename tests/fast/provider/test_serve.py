"""Stage 1: ``run`` ends the server cleanly on a signal; the loop of uvicorn is replaced."""

import signal
from pathlib import Path

import pytest
import uvicorn
from starlette.applications import Starlette

from fakes.songs import FakeWorld
from vocatron.provider import serve
from vocatron.stages.config import Config
from vocatron.stages.serve import ServerSetup


class Runs:
    """What ``uvicorn.Server.run`` does here: the servers that ran, and what the test says to do."""

    action = "return"
    made: list[uvicorn.Server] = []  # shared by the tests on purpose, reset in the fixture


def fake_run(server: uvicorn.Server) -> None:
    Runs.made.append(server)
    if Runs.action == "interrupt":
        raise KeyboardInterrupt
    if Runs.action == "terminate":
        signal.raise_signal(signal.SIGTERM)  # os.kill would end a Windows process
    if Runs.action == "signal":
        server.handle_exit(signal.SIGINT, None)
    if Runs.action == "exit":
        raise SystemExit(1)


@pytest.fixture(autouse=True)
def stand_in(monkeypatch: pytest.MonkeyPatch) -> None:
    Runs.made = []
    Runs.action = "return"
    monkeypatch.setattr(uvicorn.Server, "run", fake_run)  # no socket, no loop: only what we add


def setup() -> ServerSetup:
    config = Config.model_validate({"provider": {"host": "127.0.0.1", "port": 9123}})
    return ServerSetup(Path("/music"), config, FakeWorld().engines, ("k",))


def test_the_server_listens_where_the_settings_say() -> None:
    assert serve.run(setup()) == 0
    config = Runs.made[0].config
    assert (config.host, config.port) == ("127.0.0.1", 9123)
    assert config.access_log is False


def test_ctrl_c_is_a_clean_end() -> None:
    Runs.action = "interrupt"
    assert serve.run(setup()) == 0


def test_sigterm_is_a_clean_end_and_the_old_handler_comes_back() -> None:
    before = signal.getsignal(signal.SIGTERM)
    Runs.action = "terminate"
    assert serve.run(setup()) == 0
    assert signal.getsignal(signal.SIGTERM) is before


def test_a_server_that_cannot_start_ends_with_one() -> None:
    Runs.action = "exit"
    assert serve.run(setup()) == 1


def test_the_first_signal_ends_the_streams_and_goes_on_to_uvicorn() -> None:
    Runs.action = "signal"
    assert serve.run(setup()) == 0
    server = Runs.made[0]
    app = server.config.app
    assert isinstance(app, Starlette)
    assert app.state.hub.closed  # the open status streams end, or uvicorn would wait for them
    assert server.should_exit  # and uvicorn's own handler ran


def test_open_requests_are_cut_off_after_a_grace_time() -> None:
    serve.run(setup())
    assert Runs.made[0].config.timeout_graceful_shutdown == serve.GRACE_SECONDS
