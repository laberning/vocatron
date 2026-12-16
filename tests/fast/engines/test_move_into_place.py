"""Stage 1: moving a file into place and deleting a folder, on the real disk and in the fake."""

import errno
import os
from pathlib import Path

import pytest

from fakes.files import InMemoryFileStore
from vocatron.engines import files
from vocatron.engines.files import LocalFileStore
from vocatron.engines.protocols import FileStore


def check_move(store: FileStore, root: Path) -> None:
    """The cases every file store must pass: the file is moved, a file at the target replaced."""
    source = root / "work" / "Artist - Title.mp4"
    store.write_bytes(source, b"video")
    target = root / "handover" / "Artist - Title.mp4"  # a folder that does not exist yet
    store.move_into_place(source, target)
    assert store.kind(source) is None
    assert store.size(target) == len(b"video")

    store.write_bytes(source, b"newer video")
    store.move_into_place(source, target)
    assert store.size(target) == len(b"newer video")
    assert store.kind(source) is None

    with pytest.raises(FileNotFoundError):
        store.move_into_place(root / "work" / "missing.mp4", root / "handover" / "x.mp4")
    assert store.kind(root / "handover" / "x.mp4") is None


def check_delete_folder(store: FileStore, root: Path) -> None:
    for name in ("a/one.txt", "a/b/two.txt", "keep/three.txt", "a2/four.txt"):
        store.write_text(root / name, "x")
    store.delete_folder(root / "a")
    assert store.kind(root / "a") is None
    assert store.kind(root / "a" / "b" / "two.txt") is None
    assert store.kind(root / "keep" / "three.txt") == "file"
    assert store.kind(root / "a2" / "four.txt") == "file"  # a folder with a similar name stays
    store.delete_folder(root / "a")  # twice: nothing happens
    store.delete_folder(root / "never-there")


def test_the_disk_moves_a_file_into_place(tmp_path: Path) -> None:
    check_move(LocalFileStore(), tmp_path)


def test_the_fake_moves_a_file_into_place() -> None:
    check_move(InMemoryFileStore(), Path("/x"))


def test_the_disk_deletes_a_folder_with_its_content(tmp_path: Path) -> None:
    check_delete_folder(LocalFileStore(), tmp_path)


def test_the_fake_deletes_a_folder_with_its_content() -> None:
    check_delete_folder(InMemoryFileStore(), Path("/x"))


def test_deleting_a_file_is_not_deleting_a_folder(tmp_path: Path) -> None:
    (tmp_path / "f.txt").write_text("x")
    LocalFileStore().delete_folder(tmp_path / "f.txt")
    assert (tmp_path / "f.txt").exists()


def across_file_systems(monkeypatch: pytest.MonkeyPatch, source: Path) -> list[tuple[Path, Path]]:
    """Make the rename of ``source`` fail as it does between two file systems; log the renames."""
    real = os.replace
    renames: list[tuple[Path, Path]] = []

    def replace(origin: Path, target: Path) -> None:
        renames.append((Path(origin), Path(target)))
        if Path(origin) == source:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real(origin, target)

    monkeypatch.setattr(files.os, "replace", replace)
    return renames


def test_between_file_systems_the_file_is_copied_under_a_name_without_a_media_suffix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "work" / "Artist - Title.mp4"
    source.parent.mkdir()
    source.write_bytes(b"video" * 1000)
    target = tmp_path / "handover" / "Artist - Title.mp4"
    renames = across_file_systems(monkeypatch, source)
    LocalFileStore().move_into_place(source, target)
    assert target.read_bytes() == b"video" * 1000
    assert not source.exists()
    temporary = renames[-1][0]
    assert renames[-1] == (temporary, target)
    assert temporary.parent == target.parent
    assert temporary.suffix not in {".mp4", ".mkv", ".m4a", ".mp3"}
    assert [p.name for p in target.parent.iterdir()] == [target.name]  # no temporary file left


def test_a_copy_that_fails_leaves_the_source_and_no_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "work" / "a.mp4"
    source.parent.mkdir()
    source.write_bytes(b"video")
    target = tmp_path / "handover" / "a.mp4"
    across_file_systems(monkeypatch, source)

    def full(*args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(files.shutil, "copyfileobj", full)
    with pytest.raises(OSError, match="No space"):
        LocalFileStore().move_into_place(source, target)
    assert source.read_bytes() == b"video"
    assert list(target.parent.iterdir()) == []


def test_a_copy_that_cannot_be_renamed_leaves_no_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "work" / "a.mp4"
    source.parent.mkdir()
    source.write_bytes(b"video")
    target = tmp_path / "handover" / "a.mp4"
    real = os.replace

    def replace(origin: Path, destination: Path) -> None:
        raise OSError(errno.EXDEV if Path(origin) == source else errno.EIO, "no")

    monkeypatch.setattr(files.os, "replace", replace)
    with pytest.raises(OSError, match="no"):
        LocalFileStore().move_into_place(source, target)
    monkeypatch.setattr(files.os, "replace", real)
    assert source.read_bytes() == b"video"
    assert list(target.parent.iterdir()) == []


@pytest.mark.symlinks
def test_deleting_a_folder_never_follows_a_link_out_of_it(tmp_path: Path) -> None:
    outside = tmp_path / "music"
    outside.mkdir()
    (outside / "song.mp3").write_bytes(b"audio")
    work = tmp_path / "work"
    work.mkdir()
    (work / "stems").symlink_to(outside, target_is_directory=True)
    (work / "song.mp3").symlink_to(outside / "song.mp3")
    LocalFileStore().delete_folder(work)
    assert not work.exists()
    assert (outside / "song.mp3").read_bytes() == b"audio"

    link = tmp_path / "linked-work"
    link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):  # a link is not followed
        LocalFileStore().delete_folder(link)
    assert (outside / "song.mp3").read_bytes() == b"audio"


@pytest.mark.symlinks
def test_the_disk_resolves_links_and_keeps_what_does_not_exist(tmp_path: Path) -> None:
    store = LocalFileStore()
    (tmp_path / "music").mkdir()
    (tmp_path / "handover").symlink_to(tmp_path / "music" / "tracks", target_is_directory=True)
    assert store.resolve(tmp_path / "handover") == (tmp_path / "music" / "tracks").resolve()
    assert (
        store.resolve(tmp_path / "handover" / "x")
        == (tmp_path / "music" / "tracks" / "x").resolve()
    )
    assert store.resolve(tmp_path / "a" / ".." / "b") == (tmp_path / "b").resolve()
    assert store.resolve(Path("relative")) == Path.cwd().resolve() / "relative"


def test_the_fake_resolves_its_links() -> None:
    store = InMemoryFileStore()
    assert store.resolve(Path("/a/./b/../c")) == Path("/a/c")
    assert store.resolve(Path("relative")) == Path("/relative")
    store.links[Path("/handover")] = Path("/music/tracks")
    store.links[Path("/music")] = Path("/data/music")
    assert store.resolve(Path("/handover/x")) == Path("/data/music/tracks/x")  # links in a row
    assert store.resolve(Path("/handover2")) == Path("/handover2")
    store.links[Path("/loop")] = Path("/loop/deeper")
    with pytest.raises(OSError, match="Too many levels"):
        store.resolve(Path("/loop"))
