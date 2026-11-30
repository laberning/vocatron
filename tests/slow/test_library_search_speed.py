"""Stage 2: a search in an index of 100,000 invented songs answers in under 100 ms (ADR-0059).

No GPU, no corpus: the songs, their words and their folders are made up.
"""

import random
import time
from pathlib import Path

from vocatron.core.library.track import Track, item_id
from vocatron.engines.library_db import SqliteLibrary

SONGS = 100_000
BATCH = 1000
LIMIT_SECONDS = 0.1
TRIES = 3  # each query counts with its fastest try, so a busy machine does not fail the test
SYLLABLES = ("ba", "do", "ki", "lu", "me", "no", "pa", "ra", "si", "tu", "va", "zo", "an", "el")


def invented_word(rng: random.Random) -> str:
    return "".join(rng.choice(SYLLABLES) for _ in range(rng.randint(2, 4)))


def invented_songs(rng: random.Random) -> list[Track]:
    songs = []
    for n in range(SONGS):
        artist = f"{invented_word(rng)} {invented_word(rng)}"
        title = " ".join(invented_word(rng) for _ in range(rng.randint(1, 4)))
        path = f"{n % 500}/{artist} - {title} {n}.mp3"
        songs.append(
            Track(
                id=item_id(path),
                path=path,
                size=n,
                mtime_ns=n,
                artist=artist,
                title=title,
                name=f"{artist} - {title} {n}",
                duration=200.0,
                tag_error=None,
            )
        )
    return songs


def test_a_search_in_100000_songs_answers_in_under_100_ms(tmp_path: Path) -> None:
    rng = random.Random(7)
    songs = invented_songs(rng)
    index = SqliteLibrary().open(tmp_path / "vocatron-library.db")
    for start in range(0, SONGS, BATCH):
        index.apply(songs[start : start + BATCH], [])
    assert index.count() == SONGS
    queries = ["b", "ba", "ba do", "kilu", "zo ra me", "an el si tu", "no"]
    queries += [songs[n].title.split()[0][:3] + " " + (songs[n].artist or "")[:2] for n in range(5)]
    worst = 0.0
    for query in queries:
        times = []
        for _ in range(TRIES):
            started = time.perf_counter()
            found = index.search(query, 50)
            times.append(time.perf_counter() - started)
            assert len(found) <= 50
        worst = max(worst, min(times))
    index.close()
    assert worst < LIMIT_SECONDS, (
        f"the slowest of {len(queries)} searches (best of {TRIES}) took {worst * 1000:.0f} ms"
    )
