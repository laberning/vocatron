"""Stage 1: making one requested song, handing it over and cleaning up, on fakes (ADR-0060)."""

from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from fakes.library import InMemoryIndex
from fakes.songs import FakeWorld
from fakes.windows import POSIX_PATH_TEXT
from vocatron.core.errors import UsageError
from vocatron.core.library.track import Track, item_id
from vocatron.core.progress import SpeedEntry, Timings
from vocatron.core.provider.handover import HandedOver
from vocatron.core.song import Tags
from vocatron.engines.protocols import RenderRequest, RenderResult
from vocatron.stages.batch import Hooks, StopFlag
from vocatron.stages.config import Config
from vocatron.stages.library import library_file, scan
from vocatron.stages.request import (
    Failed,
    Handed,
    Requested,
    SongProgress,
    Stopped,
    handover_folder,
    leftovers,
    make_requested,
    plan_requested,
    song_of,
)
from vocatron.stages.songs import discover

MUSIC = Path("/music")
HANDOVER = Path("/media/handover")
SONG = MUSIC / "Artist - Title.mp3"
WORK = MUSIC / "karaoke" / "Artist - Title"
TRACK_FILE = HANDOVER / "Artist - Title.mp4"
CONFIG = Config.model_validate({"provider": {"handover": str(HANDOVER)}})


@pytest.fixture
def world(one: FakeWorld) -> FakeWorld:
    scan(MUSIC, CONFIG, one.engines)
    return one


def track_of(world: FakeWorld, path: Path = SONG, config: Config = CONFIG) -> Track:
    """Return the row of the index for the song at ``path``."""
    with closing(world.library.open(library_file(MUSIC, config))) as index:
        found = index.get(item_id(path.relative_to(MUSIC).as_posix()))
    assert found is not None
    return found


def request(
    world: FakeWorld,
    config: Config = CONFIG,
    hooks: Hooks | None = None,
    *,
    timings: Timings | None = None,
    on_progress: Callable[[SongProgress], None] | None = None,
) -> Requested:
    track = track_of(world, config=config)
    return make_requested(
        track, MUSIC, config, world.engines, hooks, timings=timings, on_progress=on_progress
    )


def handed(result: Requested) -> Handed:
    assert isinstance(result, Handed), result
    return result


def test_the_song_is_made_with_the_stages_and_handed_over(world: FakeWorld) -> None:
    result = request(world)
    assert result == Handed(TRACK_FILE, str(TRACK_FILE), "ok", (), reused=False)
    assert world.store.kind(TRACK_FILE) == "file"
    assert b"video" in world.store.files[TRACK_FILE]  # what the renderer made
    assert len(world.renderer.requests) == 1
    assert world.renderer.requests[0].name == "Artist - Title"


def test_the_work_and_the_other_outputs_are_gone_but_the_lyrics_next_to_the_song_stay(
    world: FakeWorld,
) -> None:
    request(world)
    left = sorted(p for p in world.store.files if p.is_relative_to(MUSIC / "karaoke"))
    assert [p for p in left if p.suffix != ".db"] == []
    assert world.store.kind(WORK) is None
    assert world.store.kind(MUSIC / "karaoke" / "Artist - Title.lrc") is None
    assert world.store.kind(MUSIC / "Artist - Title.txt") == "file"
    assert world.store.kind(SONG) == "file"
    assert sorted(p.name for p in world.store.files if p.is_relative_to(HANDOVER)) == [
        "Artist - Title.mp4"
    ]


def test_the_audio_export_is_deleted_with_the_other_outputs(world: FakeWorld) -> None:
    config = Config.model_validate(
        {"provider": {"handover": str(HANDOVER)}, "audio": {"export": "m4a"}}
    )
    scan(MUSIC, config, world.engines)
    result = make_requested(track_of(world, config=config), MUSIC, config, world.engines)
    assert isinstance(result, Handed)
    assert not [p for p in world.store.files if p.suffix in {".m4a", ".lrc"}]


def test_the_track_is_moved_and_recorded_before_the_work_is_deleted(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    move, delete_folder = world.store.move_into_place, world.store.delete_folder
    record = InMemoryIndex.record_handover

    def moved(source: Path, target: Path) -> None:
        order.append("move")
        move(source, target)

    def deleted(path: Path) -> None:
        order.append("delete")
        delete_folder(path)

    def recorded(index: InMemoryIndex, entry: HandedOver) -> None:
        order.append("record")
        record(index, entry)

    monkeypatch.setattr(world.store, "move_into_place", moved)
    monkeypatch.setattr(world.store, "delete_folder", deleted)
    monkeypatch.setattr(InMemoryIndex, "record_handover", recorded)
    handed(request(world))
    assert order == ["move", "record", "delete"]


def test_the_hand_over_is_recorded_with_the_state_of_the_audio_file(world: FakeWorld) -> None:
    world.store.mtimes[SONG] = 1234
    scan(MUSIC, CONFIG, world.engines)
    request(world)
    with closing(world.library.open(library_file(MUSIC, CONFIG))) as index:
        record = index.handed_over(item_id("Artist - Title.mp3"))
    assert record == HandedOver(
        id=item_id("Artist - Title.mp3"),
        file="Artist - Title.mp4",
        size=len(b"Artist - Title.mp3"),
        mtime_ns=1234,
        status="ok",
    )


def test_a_review_song_is_handed_over_with_its_reasons(world: FakeWorld) -> None:
    world.add_song(MUSIC / "b.mp3", tags=Tags("B", "No length", None))
    scan(MUSIC, CONFIG, world.engines)
    track = track_of(world, MUSIC / "b.mp3")
    result = make_requested(track, MUSIC, CONFIG, world.engines)
    assert result == Handed(
        HANDOVER / "B - No length.mp4",
        str(HANDOVER / "B - No length.mp4"),
        "review",
        ("probe: duration unknown",),
        reused=False,
    )
    with closing(world.library.open(library_file(MUSIC, CONFIG))) as index:
        record = index.handed_over(track.id)
    assert record is not None and (record.status, record.reasons) == (
        "review",
        ("probe: duration unknown",),
    )


def test_a_failed_song_gives_its_message_hands_nothing_over_and_keeps_its_work(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / "b.mp3", tags=None)
    scan(MUSIC, CONFIG, world.engines)
    track = track_of(world, MUSIC / "b.mp3")
    result = make_requested(track, MUSIC, CONFIG, world.engines)
    assert isinstance(result, Failed) and "not audio" in result.message
    assert [p for p in world.store.files if p.is_relative_to(HANDOVER)] == []
    assert world.store.kind(MUSIC / "karaoke" / "b" / "status.json") == "file"
    with closing(world.library.open(library_file(MUSIC, CONFIG))) as index:
        assert index.handed_over(track.id) is None


def test_a_song_made_before_is_not_made_again(world: FakeWorld) -> None:
    request(world)
    reads = len(world.tags.reads)
    work = len(world.renderer.requests)
    again = request(world)
    assert again == Handed(TRACK_FILE, str(TRACK_FILE), "ok", (), reused=True)
    assert (len(world.renderer.requests), len(world.tags.reads)) == (work, reads)


def test_a_changed_audio_file_makes_the_song_again(world: FakeWorld) -> None:
    request(world)
    world.store.add(SONG, b"a different recording")
    scan(MUSIC, CONFIG, world.engines)
    result = request(world)
    assert isinstance(result, Handed) and not result.reused
    assert len(world.renderer.requests) == 2
    with closing(world.library.open(library_file(MUSIC, CONFIG))) as index:
        record = index.handed_over(item_id("Artist - Title.mp3"))
    assert record is not None and record.size == len(b"a different recording")


def test_a_changed_time_alone_makes_the_song_again(world: FakeWorld) -> None:
    request(world)
    world.store.mtimes[SONG] = 99
    scan(MUSIC, CONFIG, world.engines)
    assert not handed(request(world)).reused


def test_a_missing_track_makes_the_song_again(world: FakeWorld) -> None:
    request(world)
    world.store.delete(TRACK_FILE)
    result = request(world)
    assert isinstance(result, Handed) and not result.reused
    assert world.store.kind(TRACK_FILE) == "file"
    assert len(world.renderer.requests) == 2


def test_a_stop_request_ends_the_song_after_the_stage_and_deletes_nothing(
    world: FakeWorld,
) -> None:
    stop = StopFlag()
    world.separator.during = lambda _request: stop.request()
    result = request(world, hooks=Hooks(stop=stop))
    assert result == Stopped()
    assert [p for p in world.store.files if p.is_relative_to(HANDOVER)] == []
    assert world.store.kind(WORK / "separation.json") == "file"
    assert world.store.kind(WORK / "status.json") == "file"
    with closing(world.library.open(library_file(MUSIC, CONFIG))) as index:
        assert index.handed_over(item_id("Artist - Title.mp3")) is None


def test_the_next_request_goes_on_from_the_stages_that_finished(world: FakeWorld) -> None:
    stop = StopFlag()
    world.separator.during = lambda _request: stop.request()
    assert request(world, hooks=Hooks(stop=stop)) == Stopped()
    assert len(world.separator.requests) == 1
    result = request(world)
    assert isinstance(result, Handed)
    assert len(world.separator.requests) == 1  # not separated again
    assert len(world.renderer.requests) == 1


def test_a_stop_asked_during_the_last_stage_hands_nothing_over_until_the_next_request(
    world: FakeWorld,
) -> None:
    stop = StopFlag()
    world.renderer.during = lambda _request: stop.request()
    assert request(world, hooks=Hooks(stop=stop)) == Stopped()
    assert [p for p in world.store.files if p.is_relative_to(HANDOVER)] == []
    assert world.store.kind(MUSIC / "karaoke" / "Artist - Title.mp4") == "file"
    assert world.store.kind(WORK / "render.json") == "file"
    world.renderer.during = None
    result = request(world)
    assert result == Handed(TRACK_FILE, str(TRACK_FILE), "ok", (), reused=False)
    assert len(world.renderer.requests) == 1  # not rendered again


def test_a_stop_asked_during_the_very_last_stage_hands_nothing_over_either(
    world: FakeWorld,
) -> None:
    config = Config.model_validate(
        {
            "provider": {"handover": str(HANDOVER)},
            "outputs": ["mp4", "cdg"],
            "profile": "two-line-turns",
        }
    )
    scan(MUSIC, config, world.engines)
    stop = StopFlag()
    world.mp3.during = lambda _request: stop.request()  # in the CD+G stage, the last one
    track = track_of(world, config=config)
    assert make_requested(track, MUSIC, config, world.engines, Hooks(stop=stop)) == Stopped()
    assert [p for p in world.store.files if p.is_relative_to(HANDOVER)] == []
    assert world.store.kind(WORK / "cdg.json") == "file"
    world.mp3.during = None
    assert isinstance(make_requested(track, MUSIC, config, world.engines), Handed)


def test_the_progress_runs_from_nothing_to_done_with_the_expected_time(world: FakeWorld) -> None:
    seen: list[SongProgress] = []
    plan, seconds = plan_requested(track_of(world), MUSIC, CONFIG, world.engines, Timings())
    request(world, on_progress=seen.append)
    total = sum(seconds.values())
    assert total > 0 and plan.stages
    assert seen[0].fraction == 0.0
    assert seen[0].left == pytest.approx(total)
    assert seen[-1] == SongProgress(1.0, 0.0)
    assert [p.fraction for p in seen] == sorted(p.fraction for p in seen)
    assert all(a.left >= b.left - 1e-9 for a, b in zip(seen, seen[1:], strict=False))
    assert 0.0 < seen[len(seen) // 2].fraction < 1.0


def test_the_learnt_speeds_change_the_expected_time(world: FakeWorld) -> None:
    slow = Timings(
        speeds={"separation:cpu": SpeedEntry(speed=10.0, runs=3)}, devices={"separation": "cpu"}
    )
    default: list[SongProgress] = []
    learnt: list[SongProgress] = []
    request(world, on_progress=default.append)
    world.store.delete(TRACK_FILE)
    request(world, on_progress=learnt.append, timings=slow)
    assert learnt[0].left > default[0].left + 1000  # 10 s per second of a 180 s song


def test_a_song_that_is_skipped_everywhere_reports_done_at_once(world: FakeWorld) -> None:
    song = discover(MUSIC, CONFIG, world.engines)[0]
    world.run(SONG, CONFIG)  # everything is current, the track still lies in the output folder
    seen: list[SongProgress] = []
    result = request(world, on_progress=seen.append)
    assert isinstance(result, Handed)
    assert seen[-1] == SongProgress(1.0, 0.0)
    assert song.name == "Artist - Title"


def test_the_callers_sink_hears_the_stage_events(world: FakeWorld) -> None:
    class Recorder:
        def __init__(self) -> None:
            self.events: list[str] = []

        def batch_started(self, plans: object) -> None:
            self.events.append("batch")

        def song_started(self, index: int, song: object) -> None:
            self.events.append("song")

        def stage_started(self, stage: str) -> None:
            self.events.append(f"start {stage}")

        def stage_progress(self, fraction: float) -> None:
            self.events.append("progress")

        def stage_finished(
            self, stage: str, outcome: object, seconds: float, device: object
        ) -> None:
            self.events.append(f"done {stage}")

        def song_finished(self, index: int, result: object) -> None:
            self.events.append("finished")

    recorder = Recorder()
    request(world, hooks=Hooks(sink=recorder))
    assert recorder.events[0] == "start probe"
    assert "done render" in recorder.events and "progress" in recorder.events


def test_the_reported_path_is_below_the_consumer_path_when_one_is_set(world: FakeWorld) -> None:
    config = Config.model_validate(
        {"provider": {"handover": str(HANDOVER), "consumer_path": "/data/media"}}
    )
    scan(MUSIC, config, world.engines)
    track = track_of(world, config=config)
    first = make_requested(track, MUSIC, config, world.engines)
    assert first == Handed(TRACK_FILE, "/data/media/Artist - Title.mp4", "ok", (), reused=False)
    again = make_requested(track, MUSIC, config, world.engines)
    assert isinstance(again, Handed) and again.reused
    assert again.path == "/data/media/Artist - Title.mp4"


@POSIX_PATH_TEXT
def test_a_request_needs_a_hand_over_folder_outside_the_music_and_output_folders(
    world: FakeWorld,
) -> None:
    track = track_of(world)
    with pytest.raises(UsageError, match="provider.handover is not set"):
        make_requested(track, MUSIC, Config(), world.engines)
    for inside in ("/music/out", "/music/karaoke", "/music/karaoke/x", "/music/../music/x"):
        config = Config.model_validate({"provider": {"handover": inside}})
        with pytest.raises(UsageError, match="must not be inside"):
            handover_folder(MUSIC, config, world.store)
        with pytest.raises(UsageError, match="must not be inside"):
            make_requested(track, MUSIC, config, world.engines)
    for around in ("/", "/music/.."):
        config = Config.model_validate({"provider": {"handover": around}})
        with pytest.raises(UsageError, match="must not contain the music folder /music$"):
            make_requested(track, MUSIC, config, world.engines)
    assert world.renderer.requests == []


@POSIX_PATH_TEXT
def test_the_folders_are_compared_with_their_links_followed(world: FakeWorld) -> None:
    track = track_of(world)
    world.store.links[HANDOVER] = Path("/out/tracks")  # a link into the output folder
    apart = CONFIG.model_copy(
        update={"output": CONFIG.output.model_copy(update={"folder": "/out"})}
    )
    with pytest.raises(UsageError, match="must not be inside the output folder /out$"):
        make_requested(track, MUSIC, apart, world.engines)
    world.store.links[HANDOVER] = MUSIC / "karaoke" / "tracks"  # a link into the music folder
    with pytest.raises(UsageError, match="must not be inside the music folder /music$"):
        make_requested(track, MUSIC, CONFIG, world.engines)
    world.store.links = {MUSIC: HANDOVER / "music"}  # the music folder lies in the hand-over
    with pytest.raises(UsageError, match="must not contain the music folder /media/handover/mu"):
        make_requested(track, MUSIC, CONFIG, world.engines)
    world.store.links = {Path("/media"): Path("/elsewhere")}
    assert handover_folder(MUSIC, CONFIG, world.store) == HANDOVER  # as configured, not resolved
    assert world.renderer.requests == []


def test_a_song_that_cannot_be_moved_is_an_error_and_keeps_its_work(world: FakeWorld) -> None:
    world.store.full.add(HANDOVER)
    result = request(world)
    assert isinstance(result, Failed) and "cannot hand over Artist - Title.mp4" in result.message
    assert world.store.kind(WORK / "render.json") == "file"
    assert world.store.kind(MUSIC / "karaoke" / "Artist - Title.mp4") == "file"
    with closing(world.library.open(library_file(MUSIC, CONFIG))) as index:
        assert index.handed_over(item_id("Artist - Title.mp3")) is None


def test_a_song_whose_track_is_not_there_after_the_stages_is_an_error(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    render = world.renderer.render

    def forgetful(request: RenderRequest) -> RenderResult:
        result = render(request)
        world.store.delete(request.output_dir / f"{request.name}.mp4")
        return result

    monkeypatch.setattr(world.renderer, "render", forgetful)
    result = request(world)
    assert result == Failed("the track Artist - Title.mp4 was not made")
    assert world.store.kind(WORK / "render.json") == "file"


def test_the_song_of_a_track_has_the_name_the_index_gave_it(world: FakeWorld) -> None:
    world.add_song(MUSIC / "Sub" / "Artist - Title.flac")
    scan(MUSIC, CONFIG, world.engines)
    track = track_of(world, MUSIC / "Sub" / "Artist - Title.flac")
    assert track.name == "Artist - Title (2)"
    song = song_of(track, MUSIC, CONFIG)
    assert (song.name, song.source, song.work_dir) == (
        "Artist - Title (2)",
        MUSIC / "Sub" / "Artist - Title.flac",
        MUSIC / "karaoke" / "Artist - Title (2)",
    )
    assert (song.identity.artist, song.identity.title) == ("Artist", "Title")
    assert song.tags == Tags("Artist", "Title", 180.0)


def test_the_song_of_an_unreadable_file_has_no_tags_and_the_reason(world: FakeWorld) -> None:
    world.add_song(MUSIC / "b.mp3", tags=None)
    scan(MUSIC, CONFIG, world.engines)
    song = song_of(track_of(world, MUSIC / "b.mp3"), MUSIC, CONFIG)
    assert song.tags is None and song.tag_error is not None


def test_make_keeps_the_track_and_the_work_folder(world: FakeWorld) -> None:
    assert world.run(SONG, CONFIG).state == "ok"
    assert world.store.kind(MUSIC / "karaoke" / "Artist - Title.mp4") == "file"
    assert world.store.kind(WORK / "status.json") == "file"
    assert [p for p in world.store.files if p.is_relative_to(HANDOVER)] == []


def test_the_leftovers_are_the_files_the_stage_files_list_and_never_the_song_itself(
    world: FakeWorld,
) -> None:
    world.run(SONG, CONFIG)
    song = song_of(track_of(world), MUSIC, CONFIG)
    output = MUSIC / "karaoke"
    assert leftovers(song, CONFIG, world.engines) == [
        output / "Artist - Title.mp4",
        output / "Artist - Title.lrc",
    ]
    world.store.write_text(WORK / "cdg.json", "not json")  # a stage file that cannot be used
    world.store.write_text(WORK / "render.json", "{}")
    assert leftovers(song, CONFIG, world.engines) == []


def test_a_stage_file_that_names_files_elsewhere_cannot_make_them_be_deleted(
    world: FakeWorld,
) -> None:
    world.run(SONG, CONFIG)
    song = song_of(track_of(world), MUSIC, CONFIG)
    render = world.store.files[WORK / "render.json"].decode()
    for name in ("Artist - Title.lrc", "Artist - Title.mp4"):
        assert name in render
    elsewhere = render.replace(
        '"Artist - Title.lrc"', '"../Artist - Title.txt", "/music/other.mp3", "sub/x.mp4", ".."'
    )
    world.store.write_text(WORK / "render.json", elsewhere)
    assert leftovers(song, CONFIG, world.engines) == [MUSIC / "karaoke" / "Artist - Title.mp4"]


def test_a_leftover_that_cannot_be_deleted_does_not_keep_the_rest(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    delete = world.store.delete

    def stubborn(path: Path) -> None:
        if path.suffix == ".mp4":
            raise PermissionError(path)
        delete(path)

    monkeypatch.setattr(world.store, "delete", stubborn)
    handed(request(world))
    assert world.store.kind(MUSIC / "karaoke" / "Artist - Title.lrc") is None
    assert world.store.kind(WORK) is None
