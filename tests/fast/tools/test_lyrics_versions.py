"""Stage 1: ``tools/lyrics_versions.py`` counts on fakes and prints no lyric text."""

from pathlib import Path

import lyrics_versions
from fakes.lyrics import ENTCHEN, VOGEL, FakeLyricsSource, synced_of
from vocatron.core.lyrics.versions import Candidate
from vocatron.core.song import Tags


class FakeReader:
    """Reads the same tags for every file."""

    def __init__(self, duration: float | None) -> None:
        self.duration = duration

    def read(self, path: Path) -> Tags:
        return Tags("Volkslied", path.stem, self.duration)


def record(record_id: int, text: str, **more: object) -> Candidate:
    fields: dict[str, object] = {
        "source_id": record_id,
        "artist": "Volkslied",
        "title": "Song",
        "duration": 180.0,
        "plain": text,
    }
    return Candidate.model_validate(fields | more)


def music(folder: Path) -> Path:
    (folder / "Song.mp3").write_bytes(b"")
    return folder


def test_it_counts_a_song_whose_choice_changes(tmp_path: Path) -> None:
    source = FakeLyricsSource()
    source.records = [
        record(1, ENTCHEN, duration=100.0),
        record(2, ENTCHEN, duration=100.0),
        record(3, VOGEL, synced=synced_of(VOGEL)),
    ]
    counts = lyrics_versions.count(music(tmp_path), FakeReader(180.0), source)
    assert (counts.checked, counts.changed) == (1, 1)
    assert counts.old_gaps == [80.0]
    assert counts.new_gaps == [0.0]
    lines = lyrics_versions.report(counts)
    assert lines[2] == "choice changes under the current rule: 1"
    assert "within 2 s: 1 of 1" in lines[4]


def test_it_counts_songs_without_length_without_answer_or_without_lyrics(tmp_path: Path) -> None:
    folder = music(tmp_path)
    no_length = lyrics_versions.count(folder, FakeReader(None), FakeLyricsSource())
    assert no_length.no_length == 1
    broken = FakeLyricsSource()
    broken.error = "down"
    assert lyrics_versions.count(folder, FakeReader(180.0), broken).failed == 1
    assert lyrics_versions.count(folder, FakeReader(180.0), FakeLyricsSource()).no_lyrics == 1


def test_the_report_holds_no_text_of_the_lyrics_or_the_song(tmp_path: Path) -> None:
    source = FakeLyricsSource()
    source.records = [record(1, ENTCHEN), record(2, ENTCHEN)]
    counts = lyrics_versions.count(music(tmp_path), FakeReader(180.0), source)
    text = "\n".join(lyrics_versions.report(counts))
    assert "Entchen" not in text
    assert "Song" not in text
    assert "Volkslied" not in text


def test_the_description_of_unknown_record_lengths() -> None:
    assert "no length known" in lyrics_versions.describe([None])
