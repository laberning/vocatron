"""Stage 1: the size and modification time of one file, on the real disk and in the fake."""

import os
from pathlib import Path

import pytest

from fakes.files import InMemoryFileStore
from vocatron.core.library.track import Stamp
from vocatron.engines.files import LocalFileStore
from vocatron.engines.protocols import FileStore


def check_stamp(store: FileStore, root: Path) -> None:
    assert store.stamp(root / "a.mp3") == Stamp(5, 123456700)
    assert store.stamp(root / "missing.mp3") is None
    assert store.stamp(root / "Sub") is None  # a folder has no stamp


def test_the_disk_stamp_is_size_and_time_of_a_file_and_none_for_the_rest(tmp_path: Path) -> None:
    (tmp_path / "a.mp3").write_bytes(b"audio")
    os.utime(tmp_path / "a.mp3", ns=(1, 123456700))
    (tmp_path / "Sub").mkdir()
    check_stamp(LocalFileStore(), tmp_path)


@pytest.mark.symlinks
def test_the_disk_stamp_follows_a_link_to_a_file_and_not_a_dead_one(tmp_path: Path) -> None:
    (tmp_path / "a.mp3").write_bytes(b"audio")
    (tmp_path / "link.mp3").symlink_to(tmp_path / "a.mp3")
    (tmp_path / "dead.mp3").symlink_to(tmp_path / "gone.mp3")
    store = LocalFileStore()
    assert store.stamp(tmp_path / "link.mp3") == store.stamp(tmp_path / "a.mp3")
    assert store.stamp(tmp_path / "dead.mp3") is None


def test_the_fake_stamp_does_what_the_disk_stamp_does() -> None:
    store = InMemoryFileStore()
    root = Path("/music")
    store.add(root / "a.mp3")
    store.add(root / "Sub" / "b.mp3")
    store.mtimes[root / "a.mp3"] = 123456700
    check_stamp(store, root)
