"""Stage 1: ``install/install.sh`` installs, updates and removes against a mirror of fake files.

The script runs for real under ``sh`` in a fresh home folder; its downloads come from local files
(``VOCATRON_MIRROR``) and its programs are shell scripts, so no network, no root and no real
program is involved (ADR-0064).
"""

import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

from fakes.installer import FFMPEG_FILE, TEMPLATE, InstallKit
from fakes.windows import NEEDS_SH

pytestmark = NEEDS_SH


@pytest.fixture
def kit(tmp_path: Path) -> InstallKit:
    return InstallKit(tmp_path)


def run_command(kit: InstallKit, *args: str) -> str:
    done = subprocess.run(
        [str(kit.command), *args],
        env={"PATH": "/usr/bin:/bin", "HOME": str(kit.home)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return done.stdout.strip()


def test_a_first_install_puts_a_working_command_on_the_path_and_says_what_doctor_says(
    kit: InstallKit,
) -> None:
    result = kit.run(kit.release("0.1.0"))
    assert result.code == 0, result.err
    assert run_command(kit, "--version") == "0.1.0"
    assert kit.versions() == ["0.1.0-cpu"]
    assert "vocatron doctor says:" in result.out
    assert "doctor: ffmpeg=" in result.out
    assert "is not on your PATH" in result.out
    assert 'export PATH="' in result.out
    assert result.err == ""


def test_the_command_puts_the_downloaded_programs_first_for_vocatron_only(kit: InstallKit) -> None:
    kit.run(kit.release("0.1.0"))
    tools = kit.data / "tools"
    assert f"ffmpeg={tools}/ffmpeg-8.1.3-20261130/bin/ffmpeg" in run_command(kit, "doctor")
    assert f"fdkaac={tools}/fdkaac-1.0.6-0.1/bin/fdkaac" in run_command(kit, "doctor")
    # the wrapper finds the library next to the program, for that program only
    assert f"{tools}/fdkaac-1.0.6-0.1/lib" in run_command(kit, "fdkaac")
    assert (tools / "fdkaac-1.0.6-0.1" / "lib" / "libfdk-aac.so.2").is_file()
    assert (tools / "fdkaac-1.0.6-0.1" / "share" / "doc" / "libfdk-aac2" / "copyright").is_file()


def test_an_fdkaac_that_does_not_run_is_a_warning_not_a_failure(kit: InstallKit) -> None:
    kit.env_extra["FAKE_FDKAAC_BROKEN"] = "1"
    result = kit.run(kit.release("0.1.0"))
    assert result.code == 0
    assert "fdkaac does not run on this system" in result.err
    assert "ffmpeg-aac" in result.err
    assert run_command(kit, "--version") == "0.1.0"


def test_an_fdkaac_that_ends_its_help_with_a_failure_code_is_fine(kit: InstallKit) -> None:
    assert kit.run(kit.release("0.1.0")).err == ""


def test_the_environment_is_the_locked_one_without_the_development_tools(kit: InstallKit) -> None:
    kit.run(kit.release("0.1.0"))
    sync, prune = kit.uv_calls()
    assert sync == "sync --locked --no-dev --extra cpu --extra provider"
    assert prune == "cache prune"  # unused entries only: the wheels stay for the next update
    version = kit.data / "versions" / "0.1.0-cpu"
    assert (version / ".cache").resolve() == (kit.data / "cache").resolve()
    marker = (version / ".installed").read_text(encoding="utf-8")
    assert marker == "version=0.1.0\ntorch=cpu\n"


def test_torch_follows_the_gpu_and_the_override(kit: InstallKit) -> None:
    kit.stub("nvidia-smi", "echo GPU 0")
    kit.env_extra["VOCATRON_TORCH"] = ""
    assert kit.run(kit.release("0.1.0")).code == 0
    assert kit.uv_calls()[-2].endswith("--extra cuda --extra provider")
    assert kit.versions() == ["0.1.0-cuda"]


def test_without_a_gpu_the_cpu_build_is_chosen(kit: InstallKit) -> None:
    kit.stub("nvidia-smi", "exit 9")
    kit.env_extra["VOCATRON_TORCH"] = ""
    assert kit.run(kit.release("0.1.0")).code == 0
    assert kit.versions() == ["0.1.0-cpu"]


def test_a_wrong_torch_choice_is_refused_before_anything_is_made(kit: InstallKit) -> None:
    kit.env_extra["VOCATRON_TORCH"] = "rocm"
    result = kit.run(kit.release("0.1.0"))
    assert result.code == 1
    assert "VOCATRON_TORCH must be cuda, cpu or auto" in result.err
    assert not kit.data.exists()


def test_the_other_torch_build_of_the_same_version_replaces_the_first(kit: InstallKit) -> None:
    script = kit.release("0.1.0")
    kit.run(script)
    kit.env_extra["VOCATRON_TORCH"] = "cuda"
    result = kit.run(script)
    assert result.code == 0
    assert kit.versions() == ["0.1.0-cuda"]
    assert "Removed the old version 0.1.0-cpu" in result.out


def test_an_update_reuses_the_packages_of_the_cache_by_hard_links(kit: InstallKit) -> None:
    kit.run(kit.release("0.1.0"))
    kept = kit.data / "cache" / "uv" / "wheel"
    kept.write_bytes(b"a downloaded package")
    result = kit.run(kit.release("0.2.0"))
    assert result.code == 0
    assert kept.read_bytes() == b"a downloaded package"
    assert kit.link_modes() == ["hardlink", "hardlink"]
    assert not any("--ci" in call for call in kit.uv_calls())
    assert "different file systems" not in result.out


def test_packages_are_copied_with_a_note_when_cache_and_environment_differ(
    kit: InstallKit,
) -> None:
    kit.stub("stat", 'case "$*" in */cache/*) echo 1 ;; *) echo 2 ;; esac')
    result = kit.run(kit.release("0.1.0"))
    assert result.code == 0
    assert kit.link_modes() == ["copy"]
    assert "different file systems: copying the packages" in result.out


def test_a_forced_torch_build_is_remembered_by_later_updates(kit: InstallKit) -> None:
    kit.stub("nvidia-smi", "exit 9")  # automatic choice would be cpu
    kit.env_extra["VOCATRON_TORCH"] = "cuda"
    kit.run(kit.release("0.1.0"))
    assert (kit.data / "torch-choice").read_text(encoding="utf-8") == "cuda\n"
    kit.env_extra["VOCATRON_TORCH"] = ""  # not forced: what was remembered counts
    result = kit.run(kit.release("0.2.0"))
    assert result.code == 0
    assert kit.versions() == ["0.2.0-cuda"]
    assert kit.uv_calls()[-2].endswith("--extra cuda --extra provider")


def test_auto_forgets_a_remembered_torch_build(kit: InstallKit) -> None:
    kit.stub("nvidia-smi", "exit 9")
    kit.env_extra["VOCATRON_TORCH"] = "cuda"
    kit.run(kit.release("0.1.0"))
    kit.env_extra["VOCATRON_TORCH"] = "auto"
    assert kit.run(kit.release("0.2.0")).code == 0
    assert kit.versions() == ["0.2.0-cpu"]
    assert not (kit.data / "torch-choice").exists()
    kit.env_extra["VOCATRON_TORCH"] = ""  # not forced: what was remembered counts
    kit.run(kit.release("0.3.0"))
    assert kit.versions() == ["0.3.0-cpu"]


def test_a_forced_choice_is_not_remembered_when_the_install_fails(kit: InstallKit) -> None:
    kit.run(kit.release("0.1.0"))
    kit.env_extra["VOCATRON_TORCH"] = "cuda"
    kit.env_extra["FAKE_UV_FAIL"] = "1"
    assert kit.run(kit.release("0.2.0")).code != 0
    assert (kit.data / "torch-choice").read_text(encoding="utf-8") == "cpu\n"  # of the first run


def test_removal_forgets_the_remembered_choice(kit: InstallKit) -> None:
    kit.stub("nvidia-smi", "echo GPU 0")  # automatic choice would be cuda
    script = kit.release("0.1.0")
    kit.run(script)  # forced cpu (the kit's default), remembered
    kit.run(script, "--uninstall")
    assert not kit.data.exists()
    kit.env_extra["VOCATRON_TORCH"] = ""
    assert kit.run(script).code == 0
    assert kit.versions() == ["0.1.0-cuda"]


def test_a_remembered_choice_that_is_not_a_build_is_ignored(kit: InstallKit) -> None:
    kit.stub("nvidia-smi", "exit 9")
    kit.env_extra["VOCATRON_TORCH"] = "cuda"
    kit.run(kit.release("0.1.0"))
    (kit.data / "torch-choice").write_text("rocm\n", encoding="utf-8")
    kit.env_extra["VOCATRON_TORCH"] = ""
    assert kit.run(kit.release("0.2.0")).code == 0
    assert kit.versions() == ["0.2.0-cpu"]


def test_updating_installs_the_new_version_and_keeps_models_and_timings(kit: InstallKit) -> None:
    kit.run(kit.release("0.1.0"))
    models = kit.data / "cache" / "models"
    models.mkdir(parents=True)
    (models / "model.bin").write_bytes(b"weights")
    (kit.data / "cache" / "timings.json").write_text("{}", encoding="utf-8")
    (kit.data / "tools" / "ffmpeg-old").mkdir()
    result = kit.run(kit.release("0.2.0"))
    assert result.code == 0, result.err
    assert run_command(kit, "--version") == "0.2.0"
    assert kit.versions() == ["0.2.0-cpu"]
    assert "Removed the old version 0.1.0-cpu" in result.out
    assert (models / "model.bin").read_bytes() == b"weights"
    assert (kit.data / "cache" / "timings.json").is_file()
    assert not (kit.data / "tools" / "ffmpeg-old").exists()
    assert (kit.data / "versions" / "0.2.0-cpu" / ".cache" / "models" / "model.bin").is_file()


def test_the_same_version_again_changes_nothing(kit: InstallKit) -> None:
    script = kit.release("0.1.0")
    kit.run(script)
    before = kit.command.read_bytes()
    result = kit.run(script)
    assert result.code == 0
    assert "already installed" in result.out
    assert kit.command.read_bytes() == before
    assert len(kit.uv_calls()) == 2  # the sync and the prune of the first run only


def test_a_failed_update_leaves_the_old_version_in_use(kit: InstallKit) -> None:
    kit.run(kit.release("0.1.0"))
    before = kit.command.read_bytes()
    kit.env_extra["FAKE_UV_FAIL"] = "1"
    result = kit.run(kit.release("0.2.0"))
    assert result.code != 0
    assert "could not be installed" in result.err
    assert "nothing was changed" in result.err
    assert kit.command.read_bytes() == before
    assert run_command(kit, "--version") == "0.1.0"
    assert kit.versions() == ["0.1.0-cpu"]


def test_an_interrupted_update_leaves_the_old_version_in_use(
    kit: InstallKit, tmp_path: Path
) -> None:
    kit.run(kit.release("0.1.0"))
    before = kit.command.read_bytes()
    started = tmp_path / "uv-started"
    kit.env_extra["FAKE_UV_HANG"] = str(started)
    process = subprocess.Popen(
        ["sh", str(kit.release("0.2.0"))],
        env=kit.environment(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        start_new_session=True,  # as at a terminal: the signal reaches the whole group
    )
    try:
        deadline = time.monotonic() + 30
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert started.exists()
        os.killpg(process.pid, signal.SIGINT)
        _, err = process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
    assert process.returncode == 130
    assert "interrupted; nothing was changed, the installed version is still in use" in err
    assert kit.command.read_bytes() == before
    assert run_command(kit, "--version") == "0.1.0"
    assert kit.versions() == ["0.1.0-cpu"]
    assert list((kit.data / "cache" / "tmp").iterdir()) == []


def test_a_download_with_the_wrong_checksum_is_never_used(kit: InstallKit) -> None:
    kit.corrupt(FFMPEG_FILE)
    result = kit.run(kit.release("0.1.0"))
    assert result.code == 1
    assert "does not have the expected SHA-256" in result.err
    assert result.err.endswith("failed; nothing was changed\n")  # no version is in use yet
    assert not kit.data.exists()
    assert not kit.command.exists()


def test_a_release_archive_with_the_wrong_checksum_is_never_used(kit: InstallKit) -> None:
    script = kit.release("0.1.0")
    (kit.mirror / "vocatron-0.1.0.tar.gz").write_bytes(b"changed after the release")
    result = kit.run(script)
    assert result.code == 1
    assert "Vocatron 0.1.0 does not have the expected SHA-256" in result.err
    assert not kit.data.exists()
    assert not kit.command.exists()


def test_without_network_the_message_says_so_and_nothing_is_left(kit: InstallKit) -> None:
    script = kit.release("0.1.0")
    kit.env_extra["VOCATRON_MIRROR"] = str(kit.root / "nowhere")
    result = kit.run(script)
    assert result.code == 1
    assert "cannot download" in result.err
    assert "internet connection" in result.err
    assert not kit.data.exists()
    assert not kit.command.exists()


def test_without_network_an_update_leaves_the_old_version(kit: InstallKit) -> None:
    kit.run(kit.release("0.1.0"))
    script = kit.release("0.2.0")
    (kit.mirror / "vocatron-0.2.0.tar.gz").unlink()
    result = kit.run(script)
    assert result.code == 1
    assert "cannot download" in result.err
    assert run_command(kit, "--version") == "0.1.0"
    assert kit.versions() == ["0.1.0-cpu"]


def test_too_little_disk_space_is_said_before_anything_is_made(kit: InstallKit) -> None:
    kit.env_extra["VOCATRON_MIN_FREE_MB"] = "999999999"
    result = kit.run(kit.release("0.1.0"))
    assert result.code == 1
    assert "not enough disk space" in result.err
    assert "999999999 MB needed" in result.err
    assert not kit.data.exists()
    assert not kit.command.exists()


@pytest.mark.parametrize(
    ("stub", "body", "message"),
    [
        ("uname", 'case "$1" in -s) echo Darwin;; *) echo arm64;; esac', "Linux and WSL2"),
        ("uname", 'case "$1" in -s) echo Linux;; *) echo aarch64;; esac', "x86-64"),
        ("getconf", "echo glibc 2.31", "glibc 2.34 or newer"),
        ("getconf", "exit 1", "does not use glibc"),
    ],
)
def test_an_unsupported_system_is_said_clearly(
    kit: InstallKit, stub: str, body: str, message: str
) -> None:
    kit.stub(stub, body)
    result = kit.run(kit.release("0.1.0"))
    assert result.code == 1
    assert message in result.err
    assert not kit.data.exists()
    assert not kit.command.exists()


def test_a_missing_base_program_is_named(kit: InstallKit, tmp_path: Path) -> None:
    only = tmp_path / "only"
    only.mkdir()
    for name in (
        "sh",
        "uname",
        "getconf",
        "curl",
        "tar",
        "gzip",
        "sha256sum",
        "df",
        "awk",
        "sed",
        "head",
        "tail",
        "cut",
        "tr",
        "wc",
        "mktemp",
        "stat",
        "dirname",
        "cat",
        "rm",
        "mkdir",
    ):
        found = subprocess.run(
            ["which", name], capture_output=True, text=True, check=True
        ).stdout.strip()
        (only / name).symlink_to(found)
    script = kit.release("0.1.0")
    done = subprocess.run(
        ["sh", str(script)],
        env={**kit.environment(), "PATH": str(only)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert done.returncode == 1
    assert "missing: xz" in done.stderr
    assert "xz-utils" in done.stderr
    assert not kit.data.exists()


def test_a_command_that_is_not_ours_is_not_replaced(kit: InstallKit, tmp_path: Path) -> None:
    clone_command = tmp_path / "clone" / ".venv" / "bin" / "vocatron"
    clone_command.parent.mkdir(parents=True)
    clone_command.write_text("#!/bin/sh\n", encoding="utf-8")
    kit.bin.mkdir(parents=True)
    kit.command.symlink_to(clone_command)
    result = kit.run(kit.release("0.1.0"))
    assert result.code == 1
    assert "was not made by this installer" in result.err
    assert "make uninstall" in result.err
    assert kit.command.is_symlink()
    assert not kit.data.exists()


def test_a_command_taken_over_since_the_last_install_is_not_replaced(kit: InstallKit) -> None:
    script = kit.release("0.1.0")
    kit.run(script)
    kit.command.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")  # taken over by someone
    result = kit.run(kit.release("0.2.0"))
    assert result.code == 1
    assert kit.command.read_text(encoding="utf-8") == "#!/bin/sh\necho mine\n"


def test_the_path_hint_is_left_out_when_the_folder_is_on_the_path(kit: InstallKit) -> None:
    kit.env_extra["PATH"] = f"{kit.bin}:{kit.stub_bin}:{os.environ['PATH']}"
    result = kit.run(kit.release("0.1.0"))
    assert "is not on your PATH" not in result.out


def test_the_template_refuses_to_install(kit: InstallKit) -> None:
    result = kit.run(TEMPLATE)
    assert result.code == 1
    assert "this is the template" in result.err
    assert not kit.data.exists()


def test_removal_takes_away_the_command_and_the_folder_and_says_what_it_keeps(
    kit: InstallKit, tmp_path: Path
) -> None:
    script = kit.release("0.1.0")
    kit.run(script)
    song = tmp_path / "Music" / "Song.mp3"
    (song.parent / "karaoke").mkdir(parents=True)
    song.write_bytes(b"audio")
    (song.parent / "karaoke" / "Song.mp4").write_bytes(b"video")
    result = kit.run(script, "--uninstall")
    assert result.code == 0
    assert not kit.command.exists()
    assert not kit.data.exists()
    assert f"Removed {kit.command}" in result.out
    assert f"Removed {kit.data}" in result.out
    assert "Kept: your songs, the karaoke folders" in result.out
    assert song.read_bytes() == b"audio"
    assert (song.parent / "karaoke" / "Song.mp4").read_bytes() == b"video"


def test_removal_leaves_a_command_that_is_not_ours_and_a_folder_that_is_not_ours(
    kit: InstallKit,
) -> None:
    script = kit.release("0.1.0")
    kit.bin.mkdir(parents=True)
    kit.command.write_text("#!/bin/sh\necho developer\n", encoding="utf-8")
    kit.data.mkdir(parents=True)
    (kit.data / "precious").write_text("x", encoding="utf-8")
    result = kit.run(script, "--uninstall")
    assert result.code == 1
    assert "was not made by this installer" in result.err
    assert "Left" in result.out
    assert (kit.data / "precious").is_file()
    assert kit.command.is_file()


def test_removal_without_an_install_says_so(kit: InstallKit) -> None:
    result = kit.run(kit.release("0.1.0"), "--uninstall")
    assert result.code == 0
    assert "Nothing to remove." in result.out


def test_an_unknown_option_is_refused(kit: InstallKit) -> None:
    result = kit.run(kit.release("0.1.0"), "--frobnicate")
    assert result.code == 1
    assert "unknown option" in result.err


def test_the_script_is_plain_posix_shell() -> None:
    for shell in ("sh", "dash"):
        found = subprocess.run(["which", shell], capture_output=True, check=False)
        if found.returncode == 0:
            done = subprocess.run([shell, "-n", str(TEMPLATE)], capture_output=True, check=False)
            assert done.returncode == 0, (shell, done.stderr)


def test_a_data_folder_that_is_not_ours_is_never_taken_over(kit: InstallKit) -> None:
    kit.data.mkdir(parents=True)
    (kit.data / "precious").write_text("x", encoding="utf-8")
    result = kit.run(kit.release("0.1.0"))
    assert result.code == 1
    assert "was not made by this installer" in result.err
    assert sorted(path.name for path in kit.data.iterdir()) == ["precious"]  # no mark, no versions
    assert not kit.command.exists()


def test_an_empty_data_folder_is_taken(kit: InstallKit) -> None:
    kit.data.mkdir(parents=True)
    assert kit.run(kit.release("0.1.0")).code == 0
    assert run_command(kit, "--version") == "0.1.0"


def test_a_relative_xdg_data_home_is_ignored(kit: InstallKit) -> None:
    kit.env_extra["XDG_DATA_HOME"] = "relative/data"
    assert kit.run(kit.release("0.1.0")).code == 0, "the default folder is used instead"
    assert kit.versions() == ["0.1.0-cpu"]
    assert run_command(kit, "--version") == "0.1.0"


def test_a_relative_folder_for_the_command_is_refused(kit: InstallKit) -> None:
    kit.env_extra["VOCATRON_BIN_DIR"] = "bin"
    result = kit.run(kit.release("0.1.0"))
    assert result.code == 1
    assert "VOCATRON_BIN_DIR must be an absolute path" in result.err
    assert not kit.data.exists()


def test_a_start_script_that_could_not_be_put_in_place_leaves_nothing_in_the_folder(
    kit: InstallKit,
) -> None:
    kit.run(kit.release("0.1.0"))
    before = kit.command.read_bytes()
    kit.stub(
        "chmod",
        'for a in "$@"; do case "$a" in *vocatron.new.*) exit 1;; esac; done\nexec /bin/chmod "$@"',
    )
    result = kit.run(kit.release("0.2.0"))
    assert result.code != 0
    assert sorted(path.name for path in kit.bin.iterdir()) == ["vocatron"]
    assert kit.command.read_bytes() == before
    assert kit.versions() == ["0.1.0-cpu"]
