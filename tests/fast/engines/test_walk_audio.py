"""Stage 1: listing the audio files of a folder tree, on the real disk and in the fake."""

import os
import sys
from pathlib import Path

import pytest

from fakes.files import InMemoryFileStore
from fakes.windows import BYTES_IN_A_NAME
from vocatron.core.library.track import FoundFile
from vocatron.engines.files import LocalFileStore
from vocatron.engines.protocols import FileStore

NAMES = [
    "a.mp3",
    "Sub/b.FLAC",
    "Sub/Deep/c.ogg",
    "notes.txt",
    "Sub/cover.jpg",
    ".hidden.mp3",
    ".trash/d.mp3",
    "Sub/.secret/e.mp3",
    "karaoke/f.mp3",
    "karaoke/Song/stems/g.flac",
]
EXPECTED = ["Sub/Deep/c.ogg", "Sub/b.FLAC", "a.mp3"]


def check_walk(store: FileStore, root: Path) -> None:
    found = store.walk_audio(root, [root / "karaoke"])
    assert [file.path for file in found] == EXPECTED
    assert all(file.size > 0 for file in found)
    assert "karaoke/f.mp3" in [file.path for file in store.walk_audio(root)]  # nothing skipped


def test_the_disk_walk_finds_the_audio_below_the_folder(tmp_path: Path) -> None:
    for name in NAMES:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"audio")
    os.utime(tmp_path / "a.mp3", ns=(1, 123456700))
    store = LocalFileStore()
    check_walk(store, tmp_path)
    assert FoundFile("a.mp3", 5, 123456700) in store.walk_audio(tmp_path)


@pytest.mark.skipif(sys.platform == "win32", reason="no POSIX modes to lock a folder, no geteuid")
@pytest.mark.symlinks
def test_the_disk_walk_survives_a_folder_it_cannot_read_and_a_dead_link(tmp_path: Path) -> None:
    (tmp_path / "a.mp3").write_bytes(b"x")
    (tmp_path / "dead.mp3").symlink_to(tmp_path / "missing.mp3")
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "z.mp3").write_bytes(b"x")
    locked.chmod(0)
    try:
        found = LocalFileStore().walk_audio(tmp_path)
    finally:
        locked.chmod(0o755)
    expected = ["a.mp3", "locked/z.mp3"] if os.geteuid() == 0 else ["a.mp3"]  # root reads all
    assert [file.path for file in found] == expected


def test_the_fake_walk_does_what_the_disk_walk_does() -> None:
    store = InMemoryFileStore()
    root = Path("/music")
    for name in NAMES:
        store.add(root / name)
    check_walk(store, root)


@BYTES_IN_A_NAME
def test_the_disk_walk_leaves_out_a_file_whose_name_is_not_utf8(tmp_path: Path) -> None:
    (tmp_path / "a.mp3").write_bytes(b"x")
    bad = os.path.join(os.fsencode(tmp_path), b"caf\xe9.mp3")  # Latin-1, not UTF-8
    with open(bad, "wb") as file:
        file.write(b"x")
    assert [file.path for file in LocalFileStore().walk_audio(tmp_path)] == ["a.mp3"]
