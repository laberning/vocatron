"""Stage 1: ``vocatron serve`` checks the start and hands a setup to the server it is given."""

import sys
from dataclasses import replace
from pathlib import Path

import pytest

from fakes.songs import FakeWorld
from fakes.streams import CLONE, STATE, Streams, state
from fakes.windows import POSIX_PATH_TEXT
from vocatron.cli import app as cli_app
from vocatron.cli.commands import run_serve
from vocatron.core.errors import UsageError
from vocatron.core.names import state_folder_name
from vocatron.core.provider.auth import KEYS_VARIABLE
from vocatron.core.system import INSTALL_COMMAND, provider_missing_problem
from vocatron.stages.config import Config
from vocatron.stages.progress import TIMINGS_FILE
from vocatron.stages.serve import ServerSetup
from vocatron.stages.songs import with_state_folder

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


OWN = STATE / state_folder_name(MUSIC)  # the output folder when nothing sets it


def serve(
    streams: Streams,
    server: RecordingServer | None,
    environ: dict[str, str] | None = None,
    folder: Path = MUSIC,
    output: str | None = None,
) -> int:
    return run_serve(
        folder,
        output=output,
        config_file=None,
        environ=environ or {},
        server=server,
        edges=streams.edges,
    )


@pytest.fixture
def streams(world: FakeWorld) -> Streams:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(CONFIG, b"provider:\n  handover: /media/handover\n")
    return Streams(world, state)


@POSIX_PATH_TEXT
def test_the_server_gets_a_checked_setup_and_the_command_says_where(streams: Streams) -> None:
    server = RecordingServer()
    assert serve(streams, server) == 0
    assert [(s.host, s.port) for s in server.setups] == [("127.0.0.1", 8377)]
    assert streams.out.getvalue().splitlines() == [
        "serving /music on http://127.0.0.1:8377 (Ctrl-C stops)",
        f"keeping its index and its work in {OWN}",
        "no API key is set: every caller on this machine is accepted",
    ]


def test_the_exit_code_of_the_server_is_the_exit_code_of_the_command(streams: Streams) -> None:
    assert serve(streams, RecordingServer(1)) == 1


def test_with_a_key_no_warning_is_printed_and_the_key_is_never_printed(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(
        Path("/work/vocatron.yaml"), b"provider:\n  handover: /media/handover\n  keys: [file-key]\n"
    )
    streams = Streams(world, state)
    server = RecordingServer()
    assert serve(streams, server, {KEYS_VARIABLE: "env-key"}) == 0
    assert server.setups[0].keys == ("file-key", "env-key")
    shown = streams.out.getvalue() + streams.err.getvalue()
    assert "no API key" not in shown
    assert "file-key" not in shown
    assert "env-key" not in shown


def test_without_the_extra_the_command_says_how_to_install_it(streams: Streams) -> None:
    assert serve(streams, None) == 2
    assert provider_missing_problem("clone") in streams.err.getvalue()
    assert "vocatron[provider]" in streams.err.getvalue()
    assert "PROVIDER=1" not in streams.err.getvalue()


def test_an_installed_copy_without_the_extra_names_the_install_command(
    world: FakeWorld, streams: Streams
) -> None:
    world.probe.kind = "installed"
    assert serve(streams, None) == 2
    assert INSTALL_COMMAND in streams.err.getvalue()
    assert "make" not in streams.err.getvalue()
    assert streams.out.getvalue() == ""


@POSIX_PATH_TEXT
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
    streams = Streams(world, state)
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
    streams = Streams(world, state)
    server = RecordingServer()
    assert serve(streams, server) == 2
    assert "loopback" in streams.err.getvalue()
    assert server.setups == []


def test_a_wrong_configuration_ends_with_the_usage_code(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(
        Path("/work/vocatron.yaml"), b"provider:\n  handover: /media/handover\n  port: 0\n"
    )
    streams = Streams(world, state)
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
    streams = Streams(world, state)
    server = RecordingServer()
    assert serve(streams, server) == 0
    assert len(server.setups) == 1
    assert "warning" in streams.out.getvalue()
    assert "provider.public_url" in streams.out.getvalue()


def test_a_wildcard_address_with_a_public_url_is_not_warned_about(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    config = b"provider:\n  handover: /media/handover\n  host: '::'\n  keys: [k]\n  public_url: http://karaoke.example:8377\n"
    world.store.add(Path("/work/vocatron.yaml"), config)
    streams = Streams(world, state)
    assert serve(streams, RecordingServer()) == 0
    assert "warning" not in streams.out.getvalue()


def test_a_loopback_address_is_not_warned_about(streams: Streams) -> None:
    assert serve(streams, RecordingServer()) == 0
    assert "warning" not in streams.out.getvalue()


def test_a_start_without_a_handover_folder_is_refused_before_the_server_runs(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / "a.mp3")
    streams = Streams(world, state)
    server = RecordingServer()
    assert serve(streams, server) == 2
    assert "provider.handover is not set" in streams.err.getvalue()
    assert server.setups == []


def test_a_handover_folder_the_rules_forbid_is_refused_before_the_server_runs(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(CONFIG, b"provider:\n  handover: /music/shared\n")
    streams = Streams(world, state)
    server = RecordingServer()
    assert serve(streams, server) == 2
    assert "must not be inside the music folder" in streams.err.getvalue()
    assert server.setups == []


def test_the_server_estimates_with_the_learnt_speeds_of_make(streams: Streams) -> None:
    server = RecordingServer()
    assert serve(streams, server) == 0
    assert [s.timings for s in server.setups] == [CLONE / TIMINGS_FILE]


def test_without_a_setting_the_output_folder_is_the_state_folder_of_the_music_folder(
    streams: Streams,
) -> None:
    server = RecordingServer()
    assert serve(streams, server) == 0
    assert server.setups[0].config.output.folder == str(OWN)
    assert f"keeping its index and its work in {OWN}" in streams.out.getvalue()


@POSIX_PATH_TEXT
def test_a_folder_in_the_file_or_on_the_command_line_is_used_as_before(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(CONFIG, b"provider:\n  handover: /media/handover\noutput:\n  folder: made\n")
    streams = Streams(world, state)
    server = RecordingServer()
    assert serve(streams, server) == 0
    assert server.setups[0].config.output.folder == "/work/made"  # at the folder of the file
    assert "keeping its index and its work in /work/made" in streams.out.getvalue()
    assert serve(streams, server, output="elsewhere") == 0
    assert server.setups[1].config.output.folder == "/work/elsewhere"  # at the current folder


def test_the_handover_check_looks_at_the_folder_really_used(world: FakeWorld) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(CONFIG, f"provider:\n  handover: {OWN}/tracks\n".encode())
    streams = Streams(world, state)
    server = RecordingServer()
    assert serve(streams, server) == 2
    assert server.setups == []
    assert "output folder" in streams.err.getvalue()


def test_the_state_folder_of_a_music_folder_is_the_same_each_time_and_not_shared(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.add_song(Path("/other/Music/b.mp3"))
    world.store.add(CONFIG, b"provider:\n  handover: /media/handover\n")
    streams = Streams(world, state)
    server = RecordingServer()
    serve(streams, server)
    serve(streams, server)
    serve(streams, server, folder=Path("/other/Music"))
    first, again, other = (s.config.output.folder for s in server.setups)
    assert first == again != other


@POSIX_PATH_TEXT
def test_the_state_folder_is_asked_only_when_no_output_folder_is_set_and_may_be_unknown(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(CONFIG, b"provider:\n  handover: /media/handover\n")
    streams = Streams(world, state)

    def unknown() -> Path:
        raise UsageError("cannot find the state folder of this user")

    streams.edges = replace(streams.edges, state=unknown)
    server = RecordingServer()
    assert serve(streams, server) == 2
    assert "cannot find the state folder of this user" in streams.err.getvalue()
    assert serve(streams, server, output="/srv/karaoke") == 0  # not asked: nothing fails
    assert [s.config.output.folder for s in server.setups] == ["/srv/karaoke"]


def test_two_ways_to_name_one_music_folder_give_one_state_folder(world: FakeWorld) -> None:
    world.store.links[Path("/alias")] = MUSIC  # a symbolic link to the music folder
    folders = [
        with_state_folder(music, Config(), state, world.store).output.folder
        for music in (MUSIC, Path("/alias"), Path("/alias/../music"))
    ]
    assert folders == [str(OWN)] * 3


@pytest.mark.parametrize(
    ("section", "folder"),
    [("output: {}\n", str(OWN)), ("output:\n  folder: karaoke\n", "/work/karaoke")],
)
@POSIX_PATH_TEXT
def test_only_a_folder_that_the_file_names_counts_as_set(
    world: FakeWorld, section: str, folder: str
) -> None:
    world.add_song(MUSIC / "a.mp3")
    world.store.add(CONFIG, f"provider:\n  handover: /media/handover\n{section}".encode())
    streams = Streams(world, state)
    server = RecordingServer()
    assert serve(streams, server) == 0
    assert [s.config.output.folder for s in server.setups] == [folder]
