"""Stage 1 tests for ``tools/release_files.py`` and the pins of ``install/install.sh``."""

import gzip
import hashlib
import re
import subprocess
import tarfile
import tomllib
from pathlib import Path

import pytest

import release_files
from fakes.installer import ROOT, TEMPLATE
from fakes.windows import NEEDS_SH
from vocatron.core.system import INSTALL_COMMAND, INSTALLED_MARKER, MIN_FFMPEG_MAJOR

SHA = "ab" * 32
SCRIPT = TEMPLATE.read_text(encoding="utf-8")


def pin(name: str) -> str:
    match = re.search(rf'^{name}="([^"]*)"', SCRIPT, flags=re.MULTILINE)
    assert match is not None, name
    return match.group(1)


def test_the_script_gets_the_version_and_the_checksum() -> None:
    text = release_files.render_script(SCRIPT, "1.2.3", SHA)
    assert pin("VERSION") == "@VERSION@"
    assert re.search(r'^VERSION="1\.2\.3"$', text, flags=re.MULTILINE)
    assert re.search(rf'^ARCHIVE_SHA256="{SHA}"$', text, flags=re.MULTILINE)
    assert "@VERSION@" not in text.replace('"@VERSION@"', "")  # only the template's own check


@pytest.mark.parametrize("sha", ["", "xyz", "AB" * 32, "ab" * 31])
def test_a_malformed_checksum_is_refused(sha: str) -> None:
    with pytest.raises(ValueError, match="not a SHA-256"):
        release_files.render_script(SCRIPT, "1.2.3", sha)


@pytest.mark.parametrize("version", ["", "1.2", "v1.2.3", "1.2.3-rc1"])
def test_a_malformed_version_is_refused(version: str) -> None:
    with pytest.raises(ValueError, match="not a version"):
        release_files.render_script(SCRIPT, version, SHA)


def test_a_template_without_its_placeholders_is_refused() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        release_files.render_script("echo hello\n", "1.2.3", SHA)
    with pytest.raises(ValueError, match="exactly one"):
        release_files.render_script(SCRIPT + SCRIPT, "1.2.3", SHA)


def test_packing_is_the_same_every_time_and_holds_no_time() -> None:
    first = release_files.pack(b"tar bytes")
    assert first == release_files.pack(b"tar bytes")
    assert gzip.decompress(first) == b"tar bytes"
    assert first[4:8] == b"\0\0\0\0"  # the gzip header's modification time


GIT = [
    "git",
    "-c",
    "user.name=t",
    "-c",
    "user.email=t@example.invalid",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "tag.gpgsign=false",
]


def commit(clone: Path, version: str, *, script: bool = True) -> None:
    """Write a project of ``version`` (with the install script or without) and commit it."""
    (clone / "install").mkdir(parents=True, exist_ok=True)
    (clone / "pyproject.toml").write_text(
        f'[project]\nname = "x"\nversion = "{version}"\n', encoding="utf-8"
    )
    if script:
        (clone / "install" / "install.sh").write_text(SCRIPT, encoding="utf-8")
    if not (clone / ".git").exists():
        subprocess.run([*GIT, "init", "-q"], cwd=clone, check=True)
    subprocess.run([*GIT, "add", "."], cwd=clone, check=True)
    subprocess.run([*GIT, "commit", "-q", "-m", version], cwd=clone, check=True)


@NEEDS_SH
def test_the_files_of_a_release_are_made_from_a_ref_and_fit_each_other(tmp_path: Path) -> None:
    clone = tmp_path / "clone"
    commit(clone, "1.2.3")
    archive, script = release_files.make_files(clone, tmp_path / "dist", "HEAD")
    assert archive.name == "vocatron-1.2.3.tar.gz"
    with tarfile.open(archive) as opened:
        assert "vocatron-1.2.3/pyproject.toml" in opened.getnames()
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert f'ARCHIVE_SHA256="{digest}"' in script.read_text(encoding="utf-8")
    assert script.stat().st_mode & 0o111
    again, _ = release_files.make_files(clone, tmp_path / "dist2", "HEAD")
    assert again.read_bytes() == archive.read_bytes()  # the checksum is stable


@NEEDS_SH
def test_the_version_and_the_template_come_from_the_ref_not_the_working_tree(
    tmp_path: Path,
) -> None:
    clone = tmp_path / "clone"
    commit(clone, "1.2.3")
    subprocess.run([*GIT, "tag", "v1.2.3"], cwd=clone, check=True)
    commit(clone, "1.3.0")
    (clone / "install" / "install.sh").write_text("# changed, not committed\n", encoding="utf-8")
    archive, script = release_files.make_files(clone, tmp_path / "dist", "v1.2.3")
    assert archive.name == "vocatron-1.2.3.tar.gz"
    text = script.read_text(encoding="utf-8")
    assert re.search(r'^VERSION="1\.2\.3"$', text, flags=re.MULTILINE)
    assert "changed, not committed" not in text


@NEEDS_SH
def test_a_ref_without_the_install_script_is_refused(tmp_path: Path) -> None:
    clone = tmp_path / "clone"
    commit(clone, "0.1.0", script=False)
    with pytest.raises(subprocess.CalledProcessError):
        release_files.make_files(clone, tmp_path / "dist", "HEAD")
    assert not (tmp_path / "dist").exists()


@NEEDS_SH
def test_a_ready_made_archive_is_used_as_it_is(tmp_path: Path) -> None:
    clone = tmp_path / "clone"
    commit(clone, "0.4.0")
    ready = tmp_path / "ready.tar.gz"
    ready.write_bytes(b"ready")
    archive, script = release_files.make_files(clone, tmp_path / "dist", "HEAD", ready)
    assert archive.read_bytes() == b"ready"
    assert hashlib.sha256(b"ready").hexdigest() in script.read_text(encoding="utf-8")


def test_a_ref_that_does_not_exist_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = release_files.main(["--out", str(tmp_path), "--ref", "no-such-ref-anywhere"])
    assert code == 1
    assert "release-files:" in capsys.readouterr().err


def test_the_project_version_is_read_from_the_pyproject() -> None:
    assert release_files.project_version('[project]\nversion = "2.0.1"\n') == "2.0.1"
    assert release_files.project_version("") == ""


def test_the_uv_of_the_script_is_the_uv_of_the_project() -> None:
    wanted = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["uv"][
        "required-version"
    ]
    assert wanted == f"=={pin('UV_VERSION')}"
    assert "/$UV_VERSION/" in pin("UV_URL")


@pytest.mark.parametrize("name", ["UV", "FFMPEG", "FDKAAC", "LIBFDK"])
def test_every_download_is_pinned_by_address_and_checksum(name: str) -> None:
    assert pin(f"{name}_URL").startswith("https://")
    assert re.fullmatch(r"[0-9a-f]{64}", pin(f"{name}_SHA256"))


def test_the_ffmpeg_of_the_script_is_new_enough_and_has_a_fixed_address() -> None:
    url = pin("FFMPEG_URL")
    assert "/autobuild-20" in url  # a month-end build: the daily builds are deleted
    match = re.search(r"linux64-gpl-(\d+)\.(\d+)\.tar\.xz$", url)
    assert match is not None
    assert int(match.group(1)) >= MIN_FFMPEG_MAJOR
    assert "latest" not in url


def test_the_debian_files_come_from_the_permanent_archive_by_content() -> None:
    for name in ("FDKAAC_URL", "LIBFDK_URL"):
        assert re.fullmatch(
            r"https://snapshot\.debian\.org/file/[0-9a-f]{40}/.+_amd64\.deb", pin(name)
        )


def test_the_marker_of_an_installed_copy_is_one_rule_for_script_and_program() -> None:
    assert pin("INSTALLED_MARK") == INSTALLED_MARKER


def test_the_install_command_is_one_rule_for_script_and_program() -> None:
    command = pin("INSTALL_COMMAND").replace("$REPOSITORY", pin("REPOSITORY"))
    assert command == INSTALL_COMMAND


def test_the_downloaded_programs_are_named_in_the_third_party_list() -> None:
    text = (ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8")
    for name in ("ffmpeg", "fdkaac", "libfdk-aac", "BtbN", "snapshot.debian.org"):
        assert name in text


def test_the_release_steps_name_the_make_target() -> None:
    steps = (ROOT / "docs" / "dev" / "releasing.md").read_text(encoding="utf-8")
    assert "make release-files" in steps
    assert "release-files:" in (ROOT / "Makefile").read_text(encoding="utf-8")
