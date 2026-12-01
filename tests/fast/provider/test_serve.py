"""Stage 1: ``run`` ends the server cleanly on a signal; uvicorn is replaced by a stand-in."""

import os
import signal
from pathlib import Path

import pytest
import uvicorn

from fakes.songs import FakeWorld
from vocatron.provider import serve
from vocatron.stages.config import Config
from vocatron.stages.serve import ServerSetup


class StandIn:
    """What ``uvicorn.Server`` is here: it keeps its config and does what the test says."""

    action = "return"
    made: list[StandIn] = []  # shared by the tests on purpose, reset in the fixture

    def __init__(self, config: uvicorn.Config) -> None:
        self.config = config
        StandIn.made.append(self)

    def run(self) -> None:
        if StandIn.action == "interrupt":
            raise KeyboardInterrupt
        if StandIn.action == "terminate":
            os.kill(os.getpid(), signal.SIGTERM)
        if StandIn.action == "exit":
            raise SystemExit(1)


@pytest.fixture(autouse=True)
def stand_in(monkeypatch: pytest.MonkeyPatch) -> None:
    StandIn.made = []
    StandIn.action = "return"
    monkeypatch.setattr(uvicorn, "Server", StandIn)


def setup() -> ServerSetup:
    config = Config.model_validate({"provider": {"host": "127.0.0.1", "port": 9123}})
    return ServerSetup(Path("/music"), config, FakeWorld().engines, ("k",))


def test_the_server_listens_where_the_settings_say() -> None:
    assert serve.run(setup()) == 0
    config = StandIn.made[0].config
    assert (config.host, config.port) == ("127.0.0.1", 9123)
    assert config.access_log is False


def test_ctrl_c_is_a_clean_end() -> None:
    StandIn.action = "interrupt"
    assert serve.run(setup()) == 0


def test_sigterm_is_a_clean_end_and_the_old_handler_comes_back() -> None:
    before = signal.getsignal(signal.SIGTERM)
    StandIn.action = "terminate"
    assert serve.run(setup()) == 0
    assert signal.getsignal(signal.SIGTERM) is before


def test_a_server_that_cannot_start_ends_with_one() -> None:
    StandIn.action = "exit"
    assert serve.run(setup()) == 1
