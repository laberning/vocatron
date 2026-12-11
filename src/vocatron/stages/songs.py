"""Find the songs of an input path and name them (ADR-0006).

The input is one audio file or a folder; only the audio files directly in the folder count, never
subfolders (so never Vocatron's own output folder). Names are made unique over *all* audio files
of the folder, so a song gets the same name whether it is run alone or with the others.
"""

from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from vocatron.core.errors import UsageError
from vocatron.core.names import resolve_collisions, state_folder_name
from vocatron.core.song import Identity, Tags, identify
from vocatron.engines.protocols import AUDIO_SUFFIXES, FileStore, TagReader, TagReadError
from vocatron.stages.config import Config
from vocatron.stages.stage import Engines, Song


class FileRead(NamedTuple):
    """What reading one audio file gave: the tags, or why not, and who the song is."""

    tags: Tags | None
    error: str | None
    identity: Identity


def read_file(reader: TagReader, path: Path) -> FileRead:
    """Read the tags of ``path`` and work out artist and title.

    This is the one rule of ``make`` and of the library scan.
    A file whose tags cannot be read is identified by its name; the reason is in ``error``.
    """
    try:
        tags, error = reader.read(path), None
    except TagReadError as failure:
        tags, error = None, str(failure)
    return FileRead(tags, error, identify(tags, path.stem))


def output_folder(songs_dir: Path, config: Config) -> Path:
    """Return the output folder of the songs in ``songs_dir`` (ADR-0006)."""
    return songs_dir / config.output.folder


def with_state_folder(
    folder: Path, config: Config, state: Callable[[], Path], store: FileStore
) -> Config:
    """Return ``config`` for a server or a library command: the output folder outside the music.

    Without ``output.folder`` from the configuration file or ``--output``, the output folder is
    ``<state>/<name>-<id>`` (``state_folder_name`` of the music folder as it really is), so
    nothing is written into the music folder. A configured output folder stays as it is. This is
    the one place that decides it for ``vocatron serve`` and ``vocatron library``.

    Args:
        folder: The music folder.
        config: The configuration, as the loader made it.
        state: Returns the state folder of Vocatron for this user (asked at the edge, and only
            when it is needed).
        store: Resolves the music folder (symbolic links followed).

    Raises:
        UsageError: From ``state``, when the system cannot name the state folder.
    """
    if "folder" in config.output.model_fields_set:
        return config
    own = state() / state_folder_name(store.resolve(folder))
    return config.model_copy(
        update={"output": config.output.model_copy(update={"folder": str(own)})}
    )


def discover(path: Path, config: Config, engines: Engines) -> list[Song]:
    """Find, identify and name the songs to process.

    Args:
        path: An audio file or a folder with audio files.
        config: The configuration (for the output folder).
        engines: The engines (file store and tag reader).

    Returns:
        The songs in sorted path order, each with its work folder.

    Raises:
        UsageError: If the path does not exist, is not an audio file or folder, or the folder has
            no audio files.
    """
    kind = engines.store.kind(path)
    if kind is None:
        raise UsageError(f"{path} does not exist")
    if kind == "file" and path.suffix.lower() not in AUDIO_SUFFIXES:
        raise UsageError(f"{path} is not an audio file ({', '.join(AUDIO_SUFFIXES)})")
    songs_dir = path if kind == "folder" else path.parent
    files = engines.store.list_audio(songs_dir)
    if not files:
        raise UsageError(f"no audio files in {songs_dir}")
    read = {file: read_file(engines.tags, file) for file in files}
    names = resolve_collisions({file: one.identity.name for file, one in read.items()})
    output_dir = output_folder(songs_dir, config)
    selected = files if kind == "folder" else [file for file in files if file == path]
    if not selected:
        raise UsageError(f"{path} was not found among the audio files of {songs_dir}")
    return [
        Song(
            source=file,
            name=names[file],
            identity=read[file].identity,
            tags=read[file].tags,
            tag_error=read[file].error,
            output_dir=output_dir,
            work_dir=output_dir / names[file],
        )
        for file in selected
    ]
