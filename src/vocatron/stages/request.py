"""Make one requested song, hand it over and clean up (ADR-0060).

``make_requested`` is what a server does for one request: it builds the song from a row of the
library index, makes it with the stages, engines and settings of ``vocatron make``, moves its MP4
into the hand-over folder, records the hand-over in the library database and deletes the work of
the song. The order is move, record, delete, so a crash in between loses no track. A song that is
stopped or failed is not handed over and nothing of it is deleted. A song handed over before, with
its audio file unchanged and its track still there, is not made again.
"""

from collections.abc import Callable
from contextlib import closing, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import override

from vocatron.core.errors import UsageError
from vocatron.core.library.track import Track
from vocatron.core.progress import Plan, Timings, expected, fraction_done, song_left
from vocatron.core.provider.handover import (
    HandedOver,
    consumer_view,
    handover_name,
    handover_problem,
    made_before,
)
from vocatron.core.song import Identity, Tags
from vocatron.core.status import SongStatus, StageOutcome
from vocatron.engines.protocols import FileStore, LibraryError
from vocatron.stages.batch import Hooks, Options, make_song, plan_song
from vocatron.stages.config import Config
from vocatron.stages.library import library_file
from vocatron.stages.lyrics import LOOKUP_FOLDER
from vocatron.stages.progress import NullSink, ProgressSink, SongPlan
from vocatron.stages.registry import STAGES
from vocatron.stages.render import song_files
from vocatron.stages.report import read_model
from vocatron.stages.songs import output_folder
from vocatron.stages.stage import Engines, Song, StageContext


@dataclass(frozen=True)
class SongProgress:
    """How far a requested song is.

    Attributes:
        fraction: 0 to 1 over the whole song.
        left: The expected seconds the song still needs.
    """

    fraction: float
    left: float


@dataclass(frozen=True)
class Handed:
    """The song is in the hand-over folder.

    Attributes:
        file: The track in the hand-over folder.
        path: The path to report: ``file``, or the same file below ``provider.consumer_path``.
        status: ``ok`` or ``review``.
        reasons: Why the song needs review.
        reused: The song was made before; nothing was done.
    """

    file: Path
    path: str
    status: str
    reasons: tuple[str, ...]
    reused: bool


@dataclass(frozen=True)
class Failed:
    """The song could not be made or handed over; ``message`` says why."""

    message: str


@dataclass(frozen=True)
class Stopped:
    """The song was stopped after a stage; nothing was handed over or deleted."""


type Requested = Handed | Failed | Stopped


def song_of(track: Track, folder: Path, config: Config) -> Song:
    """Return the song of an indexed track, with the name the index gave it.

    Its lyrics from an online lookup are kept in the output folder (``LOOKUP_FOLDER``), never
    next to the audio file in the music folder.

    Args:
        track: The row of the library index.
        folder: The music folder the index belongs to.
        config: The configuration (for the output folder).
    """
    output = output_folder(folder, config)
    tags = None if track.tag_error is not None else Tags(track.artist, track.title, track.duration)
    return Song(
        source=folder / track.path,
        name=track.name,
        identity=Identity(artist=track.artist, title=track.title),
        tags=tags,
        tag_error=track.tag_error,
        output_dir=output,
        work_dir=output / track.name,
        lookup_dir=output / LOOKUP_FOLDER,
    )


def handover_folder(folder: Path, config: Config, store: FileStore) -> Path:
    """Return the checked hand-over folder for requests in the music folder ``folder``.

    The hand-over folder, the music folder and the output folder are compared as they really
    are (``FileStore.resolve``: symbolic links followed), so a link into the music folder is
    refused like the folder itself.

    Raises:
        UsageError: If ``provider.handover`` is not set, or the folder is the music folder or
            the output folder, lies inside one of them or contains one of them.
    """
    if config.provider.handover is None:
        raise UsageError("provider.handover is not set: songs on request need a hand-over folder")
    handover = Path(config.provider.handover)
    problem = handover_problem(
        store.resolve(handover),
        store.resolve(folder),
        store.resolve(output_folder(folder, config)),
    )
    if problem is not None:
        raise UsageError(problem)
    return handover


def still_handed_over(
    record: HandedOver | None, track: Track, handover: Path, store: FileStore
) -> bool:
    """Say whether ``track`` needs no work: ``made_before`` with its track looked up in place.

    Args:
        record: The hand-over of the song recorded in the library index, or ``None``.
        track: The row of the library index, as its audio file is now.
        handover: The hand-over folder.
        store: Looks whether the track is still there.
    """
    return made_before(record, track, track_exists=track_there(record, handover, store))


def track_there(record: HandedOver | None, handover: Path, store: FileStore) -> bool:
    """Say whether the track of a recorded hand-over is still in the hand-over folder.

    Args:
        record: The hand-over of the song recorded in the library index, or ``None`` (no track).
        handover: The hand-over folder.
        store: Looks whether the track is there.
    """
    return record is not None and store.kind(handover / record.file) == "file"


def plan_requested(
    track: Track, folder: Path, config: Config, engines: Engines, timings: Timings
) -> tuple[SongPlan, Plan]:
    """Return which stages a request would run and the expected seconds of each.

    The sum of the seconds is what a waiting request adds to the time of those behind it.
    """
    song = song_of(track, folder, config)
    plan = plan_song(song, config, engines, Options())
    return plan, expected(plan.stages, plan.length, timings)


class _Estimate(NullSink):
    """A progress sink that turns stage events into ``SongProgress`` and passes them on.

    The stage events go on to ``inner`` too, so the caller's own sink hears them. A single song
    has no batch and no song events.
    """

    def __init__(
        self,
        plan: Plan,
        inner: ProgressSink,
        report: Callable[[SongProgress], None] | None,
    ) -> None:
        self._plan = plan
        self._total = sum(plan.values())
        self._inner = inner
        self._report = report
        self._finished: list[str] = []
        self._stage: str | None = None
        self._fraction = 0.0

    def announce(self, *, done: bool = False) -> None:
        """Report the progress now (``done``: the song is finished)."""
        if self._report is None:
            return
        left = 0.0 if done else song_left(self._plan, self._finished, self._stage, self._fraction)
        fraction = 1.0 if done else fraction_done(left, self._total)
        self._report(SongProgress(fraction, left))

    @override
    def stage_started(self, stage: str) -> None:
        self._stage, self._fraction = stage, 0.0
        self._inner.stage_started(stage)
        self.announce()

    @override
    def stage_progress(self, fraction: float) -> None:
        self._fraction = fraction
        self._inner.stage_progress(fraction)
        self.announce()

    @override
    def stage_finished(
        self, stage: str, outcome: StageOutcome, seconds: float, device: str | None
    ) -> None:
        self._finished.append(stage)
        self._stage, self._fraction = None, 0.0
        self._inner.stage_finished(stage, outcome, seconds, device)
        self.announce()


def make_requested(  # noqa: PLR0913  # one request: the song, where it lives, and how it runs
    track: Track,
    folder: Path,
    config: Config,
    engines: Engines,
    hooks: Hooks | None = None,
    *,
    timings: Timings | None = None,
    on_progress: Callable[[SongProgress], None] | None = None,
) -> Requested:
    """Make the song of ``track`` unless it was made before, and hand it over.

    Args:
        track: The row of the library index.
        folder: The music folder the index belongs to.
        config: The configuration; ``provider.handover`` must be set.
        engines: The engines.
        hooks: The sink that hears the stage events, the stop flag and the log echo.
        timings: The learnt speeds for the estimate (the defaults when ``None``).
        on_progress: Called with the progress over the whole song and the expected seconds left.

    Returns:
        ``Handed`` when the track is in the hand-over folder (``ok`` or ``review``), ``Failed``
        with the message of the status or of the error that stopped the hand-over, ``Stopped``
        when the stop flag ended the song after a stage (also after the last one: the track
        then stays in the output folder, and the next request hands it over without work).

    Raises:
        UsageError: If ``provider.handover`` is not set or overlaps the music or output folder
            (``handover_folder``).
        LibraryError: If the library index cannot be opened.
    """
    hooks = hooks or Hooks()
    handover = handover_folder(folder, config, engines.store)
    store = engines.store
    index_file = library_file(folder, config)
    with closing(engines.library.open(index_file)) as index:
        record = index.handed_over(track.id)
    if record is not None and still_handed_over(record, track, handover, store):
        file = handover / record.file
        return Handed(
            file,
            consumer_view(file, handover, config.provider.consumer_path),
            record.status,
            record.reasons,
            reused=True,
        )

    song = song_of(track, folder, config)
    _, seconds = plan_requested(track, folder, config, engines, timings or Timings())
    estimate = _Estimate(seconds, hooks.sink, on_progress)
    estimate.announce()
    result = make_song(song, config, engines, Options(), Hooks(estimate, hooks.stop, hooks.echo))
    status = result.status
    if status.state == "running":  # stopped on request, in the stage that would have come next
        return Stopped()
    if status.state == "failed":
        return Failed(_message(status))
    if hooks.stop.requested:  # asked during the last stage: the song is made but not wanted now
        return Stopped()
    handed = _hand_over(
        track,
        song,
        status,
        handover=handover,
        config=config,
        engines=engines,
        index_file=index_file,
    )
    if isinstance(handed, Handed):
        estimate.announce(done=True)
    return handed


def _message(status: SongStatus) -> str:
    """Return why a failed song failed."""
    return status.error.message if status.error is not None else "the song failed"


def _hand_over(  # noqa: PLR0913  # the pieces of one hand-over, all needed
    track: Track,
    song: Song,
    status: SongStatus,
    *,
    handover: Path,
    config: Config,
    engines: Engines,
    index_file: Path,
) -> Handed | Failed:
    """Move the track, record the hand-over, then delete the work of the song, in this order."""
    store = engines.store
    made = song.output_dir / handover_name(song.name)
    target = handover / handover_name(song.name)
    if store.kind(made) != "file":
        return Failed(f"the track {made.name} was not made")
    extra = leftovers(song, config, engines)
    try:
        store.move_into_place(made, target)
        record = HandedOver(
            id=track.id,
            file=target.name,
            size=track.size,
            mtime_ns=track.mtime_ns,
            status=status.state,
            reasons=tuple(status.reasons),
        )
        with closing(engines.library.open(index_file)) as index:
            index.record_handover(record)
    except (OSError, LibraryError) as error:
        return Failed(f"cannot hand over {target.name}: {error}")
    for path in extra:
        with suppress(OSError):  # handed over and recorded; a leftover only costs disk space
            store.delete(path)
    with suppress(OSError):
        store.delete_folder(song.work_dir)
    return Handed(
        target,
        consumer_view(target, handover, config.provider.consumer_path),
        status.state,
        tuple(status.reasons),
        reused=False,
    )


def leftovers(song: Song, config: Config, engines: Engines) -> list[Path]:
    """Return the files the stages of ``song`` wrote outside its work folder, from their files.

    Only files directly in the output folder of the song are in the list, and never the song's
    own audio and lyrics files, whatever the stage files say: a stage file that names a path
    elsewhere (``..``, a folder, an absolute path) cannot make anything else be deleted.
    """
    ctx = StageContext(song, engines, lambda message: None, Path(config.models.folder))
    own = song_files(song)
    found: list[Path] = []
    for stage in STAGES:
        try:
            stored = read_model(engines.store, song.work_dir / stage.output, stage.output_model)
        except ValueError, OSError:
            continue  # no usable stage file: nothing is known to be Vocatron's
        if stored is not None:
            found.extend(
                path
                for path in stage.products(ctx, stored)
                if path.parent == song.output_dir and path.name != ".." and path not in own
            )
    return found
