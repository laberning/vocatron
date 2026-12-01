"""Stage 2: one demo song requested with the real engines lands in a hand-over folder (ADR-0060).

The song is the first of ``tests/data/demo/demo.toml``, downloaded by ``make demo-songs`` into
``.corpus/demo/`` and copied with its lyrics file into a fresh folder. The request runs the whole
pipeline on the GPU, like the demo test; the track must then be the only file in the hand-over
folder, the work folder and the other outputs must be gone, and a second request must do no work.
The tests report numbers and verdicts only, never a line of the lyrics (AGENTS.md). GPU safety as
in AGENTS.md: a timeout, and the 75 % cap and half precision inside the workers."""

import time
from pathlib import Path

import pytest

from realworld import demo_folder
from vocatron.cli.app import clone_folder, real_engines
from vocatron.core.library.track import item_id
from vocatron.stages.config import Config
from vocatron.stages.library import library_file, scan
from vocatron.stages.request import Handed, make_requested

CLONE = clone_folder()
TIMEOUT = 1800  # seconds for the whole run

pytestmark = [pytest.mark.gpu, pytest.mark.timeout(TIMEOUT)]


def test_a_requested_song_is_handed_over_and_leaves_no_work_folder() -> None:
    demo = demo_folder("request")
    folder, handover = demo.folder, demo.handover
    config = Config.model_validate(
        {
            "models": {"folder": str(CLONE / ".cache" / "models")},
            "provider": {"handover": str(handover)},
        }
    )
    engines = real_engines()
    scan(folder, config, engines)
    index = engines.library.open(library_file(folder, config))
    track = index.get(item_id(demo.audio))
    index.close()
    assert track is not None

    started = time.monotonic()
    result = make_requested(track, folder, config, engines)
    seconds = time.monotonic() - started
    assert isinstance(result, Handed), result
    assert result.status in {"ok", "review"}
    print(f"request: {result.status}, {seconds:.0f} s, {result.file.stat().st_size} bytes")
    assert [p.name for p in handover.iterdir()] == [f"{track.name}.mp4"]
    assert result.file.stat().st_size > 0
    output = folder / config.output.folder
    assert sorted(p.name for p in output.iterdir()) == ["vocatron-library.db"] or all(
        p.suffix in {".db", ".db-wal", ".db-shm"} for p in output.iterdir()
    )
    assert (folder / f"{demo.stem}.txt").is_file()  # the lyrics file stays

    again = make_requested(track, folder, config, engines)
    assert isinstance(again, Handed) and again.reused
    assert Path(again.path) == result.path
