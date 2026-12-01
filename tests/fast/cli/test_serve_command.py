"""Stage 1: ``vocatron serve`` checks the start and hands a setup to the server it is given."""

import sys
from pathlib import Path

import pytest

from fakes.songs import FakeWorld
from fakes.streams import CLONE, Streams
from vocatron.cli import app as cli_app
from vocatron.cli.commands import INSTALL_PROVIDER, run_serve
from vocatron.core.provider.auth import KEYS_VARIABLE
from vocatron.stages.progress import TIMINGS_FILE
from vocatron.stages.serve import ServerSetup

MUSIC = Path("/music")
CONFIG = Path("/work/vocatron.yaml")


class RecordingServer:
    """A server that is not one: it keeps the setup it was given and returns an exit code."""

    def __init__(self, code: int = 0) -> None:
        self.code = code
        self.setups: list[ServerSetup] = []

    def __call__(self, setup: ServerSetup) -> int:
        self.setups.append(setup)
        return self.code


def serve(
    streams: Streams,
    server: RecordingServer | None,
    environ: dict[str, str] | None = None,
    folder: Path = MUSIC,
) -> int:
    return run_serve(
        folder,
        output=None,
        config_file=None,
        environ=environ or {},
        server=server,
        edges=streams.edges,
    )


@pytest.fixture
def streams(world: FakeWorld) -> Streams:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(CONFIG, b"provider:\n  handover: /media/handover\n")
    return Streams(world)


def test_the_server_gets_a_checked_setup_and_the_command_says_where(streams: Streams) -> None:
    server = RecordingServer()
    assert serve(streams, server) == 0
    assert [(s.host, s.port) for s in server.setups] == [("127.0.0.1", 8377)]
    assert streams.out.getvalue().splitlines() == [
        "serving /music on http://127.0.0.1:8377 (Ctrl-C stops)",
        "no API key is set: every caller on this machine is accepted",
    ]


def test_the_exit_code_of_the_server_is_the_exit_code_of_the_command(streams: Streams) -> None:
    assert serve(streams, RecordingServer(1)) == 1


def test_with_a_key_no_warning_is_printed_and_the_key_is_never_printed(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(
        Path("/work/vocatron.yaml"), b"provider:\n  handover: /media/handover\n  keys: [file-key]\n"
    )
    streams = Streams(world)
    server = RecordingServer()
    assert serve(streams, server, {KEYS_VARIABLE: "env-key"}) == 0
    assert server.setups[0].keys == ("file-key", "env-key")
    shown = streams.out.getvalue() + streams.err.getvalue()
    assert "no API key" not in shown
    assert "file-key" not in shown
    assert "env-key" not in shown


def test_without_the_extra_the_command_says_how_to_install_it(streams: Streams) -> None:
    assert serve(streams, None) == 2
    assert INSTALL_PROVIDER in streams.err.getvalue()
    assert "vocatron[provider]" in streams.err.getvalue()
    assert "PROVIDER=1" not in streams.err.getvalue()
    assert streams.out.getvalue() == ""


def test_a_folder_that_is_not_one_is_a_usage_error(streams: Streams) -> None:
    server = RecordingServer()
    assert serve(streams, server, folder=Path("/nowhere")) == 2
    assert "/nowhere is not a folder" in streams.err.getvalue()
    assert server.setups == []


def test_a_key_with_white_space_ends_with_the_usage_code_and_never_starts(
    streams: Streams,
) -> None:
    server = RecordingServer()
    assert serve(streams, server, {KEYS_VARIABLE: "a b"}) == 2
    assert "white space" in streams.err.getvalue()
    assert "a b" not in streams.err.getvalue()
    assert server.setups == []


def test_a_relative_consumer_path_ends_with_the_usage_code_and_never_starts(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(
        CONFIG, b"provider:\n  handover: /media/handover\n  consumer_path: media/vocatron\n"
    )
    streams = Streams(world)
    server = RecordingServer()
    assert serve(streams, server) == 2
    assert "provider.consumer_path must be an absolute path" in streams.err.getvalue()
    assert server.setups == []


def test_a_key_with_a_non_ascii_character_names_the_rule_and_not_the_key(streams: Streams) -> None:
    server = RecordingServer()
    assert serve(streams, server, {KEYS_VARIABLE: "sch\u00fcssel"}) == 2
    assert "0x21 to 0x7E" in streams.err.getvalue()
    assert "ssel" not in streams.err.getvalue()
    assert server.setups == []


def test_a_public_address_without_a_key_is_refused(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(
        Path("/work/vocatron.yaml"), b"provider:\n  handover: /media/handover\n  host: 0.0.0.0\n"
    )
    streams = Streams(world)
    server = RecordingServer()
    assert serve(streams, server) == 2
    assert "loopback" in streams.err.getvalue()
    assert server.setups == []


def test_a_wrong_configuration_ends_with_the_usage_code(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(
        Path("/work/vocatron.yaml"), b"provider:\n  handover: /media/handover\n  port: 0\n"
    )
    streams = Streams(world)
    assert serve(streams, RecordingServer()) == 2
    assert "port" in streams.err.getvalue()


def test_the_real_server_is_found_when_the_libraries_are_there() -> None:
    from vocatron.provider.serve import run  # noqa: PLC0415  # the extra is optional, see below

    assert cli_app.load_server() is run


def test_the_server_is_missing_when_its_libraries_are_not(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("vocatron.provider.serve", "vocatron.provider.app"):
        monkeypatch.delitem(sys.modules, name, raising=False)  # import them again
    monkeypatch.setitem(sys.modules, "uvicorn", None)  # an import of the library fails
    assert cli_app.load_server() is None


def test_another_missing_module_is_a_bug_and_is_not_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("vocatron.provider.serve", "vocatron.provider.app"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setitem(sys.modules, "vocatron.core.logo", None)
    with pytest.raises(ModuleNotFoundError):
        cli_app.load_server()


def test_a_wildcard_address_without_a_public_url_is_warned_about_and_the_server_starts(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(
        Path("/work/vocatron.yaml"),
        b"provider:\n  handover: /media/handover\n  host: 0.0.0.0\n  keys: [k]\n",
    )
    streams = Streams(world)
    server = RecordingServer()
    assert serve(streams, server) == 0
    assert len(server.setups) == 1
    assert "warning" in streams.out.getvalue()
    assert "provider.public_url" in streams.out.getvalue()


def test_a_wildcard_address_with_a_public_url_is_not_warned_about(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    config = b"provider:\n  handover: /media/handover\n  host: '::'\n  keys: [k]\n  public_url: http://karaoke.example:8377\n"
    world.store.add(Path("/work/vocatron.yaml"), config)
    streams = Streams(world)
    assert serve(streams, RecordingServer()) == 0
    assert "warning" not in streams.out.getvalue()


def test_a_loopback_address_is_not_warned_about(streams: Streams) -> None:
    assert serve(streams, RecordingServer()) == 0
    assert "warning" not in streams.out.getvalue()


def test_a_start_without_a_handover_folder_is_refused_before_the_server_runs(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / "a.mp3")
    streams = Streams(world)
    server = RecordingServer()
    assert serve(streams, server) == 2
    assert "provider.handover is not set" in streams.err.getvalue()
    assert server.setups == []


def test_a_handover_folder_the_rules_forbid_is_refused_before_the_server_runs(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(CONFIG, b"provider:\n  handover: /music/shared\n")
    streams = Streams(world)
    server = RecordingServer()
    assert serve(streams, server) == 2
    assert "must not be inside the music folder" in streams.err.getvalue()
    assert server.setups == []


def test_the_server_estimates_with_the_learnt_speeds_of_make(streams: Streams) -> None:
    server = RecordingServer()
    assert serve(streams, server) == 0
    assert [s.timings for s in server.setups] == [CLONE / TIMINGS_FILE]
