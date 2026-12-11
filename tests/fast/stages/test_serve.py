"""Stage 1: the checks before the provider server starts."""

from pathlib import Path

import pytest

from fakes.songs import FakeWorld
from vocatron.core.errors import UsageError
from vocatron.core.provider.auth import KEYS_VARIABLE
from vocatron.stages.config import Config
from vocatron.stages.serve import prepare_server

MUSIC = Path("/music")


HANDOVER = "/media/handover"


def config(**provider: object) -> Config:
    return Config.model_validate({"provider": {"handover": HANDOVER, **provider}})


@pytest.fixture
def music(world: FakeWorld) -> FakeWorld:
    world.add_song(MUSIC / "a.mp3")
    return world


def test_the_defaults_start_on_the_loopback_address_without_a_key(music: FakeWorld) -> None:
    setup = prepare_server(MUSIC, config(), music.engines, {})
    assert (setup.host, setup.port, setup.keys) == ("127.0.0.1", 8377, ())
    assert setup.folder == MUSIC


def test_host_and_port_come_from_the_settings(music: FakeWorld) -> None:
    setup = prepare_server(MUSIC, config(host="::1", port=9001), music.engines, {})
    assert (setup.host, setup.port) == ("::1", 9001)


def test_keys_come_from_the_settings_and_the_environment(music: FakeWorld) -> None:
    setup = prepare_server(MUSIC, config(keys=["k1"]), music.engines, {KEYS_VARIABLE: "k2,k1"})
    assert setup.keys == ("k1", "k2")


def test_a_folder_that_is_not_one_is_a_usage_error(music: FakeWorld) -> None:
    with pytest.raises(UsageError, match="is not a folder"):
        prepare_server(MUSIC / "a.mp3", config(), music.engines, {})
    with pytest.raises(UsageError, match="is not a folder"):
        prepare_server(Path("/nowhere"), config(), music.engines, {})


def test_a_key_with_white_space_or_a_non_ascii_character_is_refused_and_not_shown(
    music: FakeWorld,
) -> None:
    with pytest.raises(UsageError, match="white space") as refused:
        prepare_server(MUSIC, config(keys=["top secret"]), music.engines, {})
    assert "secret" not in str(refused.value)
    with pytest.raises(UsageError, match="0x21 to 0x7E") as odd:
        prepare_server(MUSIC, config(keys=["sch\u00fcssel"]), music.engines, {})
    assert "ssel" not in str(odd.value)
    with pytest.raises(UsageError, match="white space"):
        prepare_server(MUSIC, config(), music.engines, {KEYS_VARIABLE: "a,b c"})


def test_a_consumer_path_that_is_not_absolute_stops_the_start(music: FakeWorld) -> None:
    with pytest.raises(UsageError, match=r"provider\.consumer_path must be an absolute path"):
        prepare_server(MUSIC, config(consumer_path="media/vocatron"), music.engines, {})
    for fine in ("/media/vocatron", "C:\\Music", "D:/Music"):
        setup = prepare_server(MUSIC, config(consumer_path=fine), music.engines, {})
        assert setup.config.provider.consumer_path == fine


def test_without_a_key_only_a_loopback_address_is_allowed(music: FakeWorld) -> None:
    with pytest.raises(UsageError, match="loopback"):
        prepare_server(MUSIC, config(host="0.0.0.0"), music.engines, {})
    setup = prepare_server(MUSIC, config(host="0.0.0.0", keys=["k"]), music.engines, {})
    assert setup.keys == ("k",)
    assert prepare_server(
        MUSIC, config(host="0.0.0.0"), music.engines, {KEYS_VARIABLE: "k"}
    ).keys == ("k",)


def test_the_provider_settings_are_checked() -> None:
    for bad in ({"port": 0}, {"port": 70000}, {"public_url": "ftp://x"}, {"host": ""}):
        with pytest.raises(ValueError, match="provider"):
            config(**bad)


def test_no_representation_of_the_setup_or_the_settings_shows_a_key(music: FakeWorld) -> None:
    setup = prepare_server(
        MUSIC, config(keys=["file-key"]), music.engines, {KEYS_VARIABLE: "e-key"}
    )
    assert setup.keys == ("file-key", "e-key")
    for shown in (repr(setup), str(setup), repr(setup.config), repr(setup.config.provider)):
        assert "file-key" not in shown
        assert "e-key" not in shown


def test_a_start_needs_a_handover_folder_and_the_one_the_rules_allow(music: FakeWorld) -> None:
    with pytest.raises(UsageError, match="provider.handover is not set"):
        prepare_server(MUSIC, Config(), music.engines, {})
    for forbidden in ("/music/shared", "/music", "/music/karaoke", "/"):
        with pytest.raises(UsageError, match="hand-over folder"):
            prepare_server(MUSIC, config(handover=forbidden), music.engines, {})


def test_a_link_into_the_music_folder_is_forbidden_like_the_folder(music: FakeWorld) -> None:
    music.store.links[Path("/media/link")] = MUSIC  # the folder check resolves links (FileStore)
    with pytest.raises(UsageError, match="hand-over folder"):
        prepare_server(MUSIC, config(handover="/media/link"), music.engines, {})
