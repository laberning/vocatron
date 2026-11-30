"""Stage 1: the item id (ADR-0059)."""

import hashlib

from hypothesis import given
from hypothesis import strategies as st

from vocatron.core.library.track import item_id


def test_the_id_is_the_first_32_hex_characters_of_the_sha256_of_the_path() -> None:
    path = "Queen/Radio Ga Ga.mp3"
    assert item_id(path) == hashlib.sha256(path.encode()).hexdigest()[:32]
    assert len(item_id(path)) == 32


def test_the_id_is_fixed() -> None:
    # Written down once: the party server remembers these ids, so they must never change.
    assert item_id("a.mp3") == "d5e42b11634fa8f63943a92a3a847b1c"


@given(st.sets(st.text(min_size=1, max_size=40), max_size=50))
def test_different_paths_have_different_ids_and_the_same_path_the_same_id(paths: set[str]) -> None:
    ids = {path: item_id(path) for path in paths}
    assert len(set(ids.values())) == len(paths)
    assert all(item_id(path) == found for path, found in ids.items())
