"""Stage 1: a server writes nothing into the music folder, whatever happens to a song (ADR-0060)."""

from collections.abc import Callable
from pathlib import Path

from fakes.lyrics import ENTCHEN
from fakes.provider import (
    ALPHA,
    HANDOVER,
    MUSIC,
    ROOT,
    SONG,
    SONG_ID,
    Party,
    fetch,
    work,
)
from fakes.songs import FakeWorld
from vocatron.core.library.track import item_id
from vocatron.core.lyrics.versions import Candidate
from vocatron.core.names import state_folder_name

STATE = ROOT / "state"
OWN = STATE / state_folder_name(MUSIC)
CANCELLED = "Cancelled - Song.mp3"
FAILED = "Failed - Song.mp3"


class ServedParty(Party):
    """A party whose output folder is in the state folder, as ``vocatron serve`` has it."""

    state = STATE


def cancelling(party: Party, item: str) -> Callable[[object], None]:
    """Return a hook for a fake engine that cancels the download of ``item`` while it works."""

    def cancel(_request: object) -> None:
        party.service.cancel(ALPHA, item)

    return cancel


def files_of(world: FakeWorld, folder: Path) -> dict[Path, bytes]:
    return {p: data for p, data in world.store.files.items() if p.is_relative_to(folder)}


def test_a_lookup_a_cancelled_song_and_a_failed_one_leave_the_music_folder_as_it_was(
    world: FakeWorld,
) -> None:
    world.add_song(MUSIC / SONG, lyrics=None)  # no lyrics file: the lookup is asked
    world.add_song(MUSIC / CANCELLED)
    world.add_song(MUSIC / FAILED, tags=None)  # its tags cannot be read: the song fails
    world.lyrics.records = [
        Candidate.model_validate(
            {
                "source_id": n,
                "artist": "Artist",
                "title": "Title",
                "duration": 180.0,
                "plain": ENTCHEN,
            }
        )
        for n in (1, 2)
    ]
    party = ServedParty(world, SONG, CANCELLED, FAILED)
    before = files_of(world, MUSIC)
    folders = set(world.store.folders)
    world.store.read_only.add(MUSIC)  # a collection that cannot be written (or a network drive)

    fetch(party, item=SONG_ID)
    fetch(party, item=item_id(CANCELLED))
    fetch(party, item=item_id(FAILED))
    assert work(party)
    world.separator.during = cancelling(party, item_id(CANCELLED))
    assert work(party)
    assert work(party)

    states = {d.item: d.status for d in party.hub.of(ALPHA)}
    assert states[SONG_ID] == "complete"
    assert states[item_id(CANCELLED)] == "canceled"
    assert states[item_id(FAILED)] == "error"
    assert world.lyrics.calls  # the lookup was used
    assert files_of(world, MUSIC) == before
    assert not [p for p in world.store.writes if p.is_relative_to(MUSIC)]
    assert not [p for p in world.store.folders if p.is_relative_to(MUSIC) and p not in folders]
    assert not [p for p in world.store.logs if p.is_relative_to(MUSIC)]
    assert not [p for p in world.library.files if p.is_relative_to(MUSIC)]  # the index too
    assert world.store.kind(HANDOVER / "Artist - Title.mp4") == "file"
    assert world.store.kind(OWN / "lyrics" / "Artist - Title.txt") == "file"
    assert party.config.output.folder == str(OWN)
