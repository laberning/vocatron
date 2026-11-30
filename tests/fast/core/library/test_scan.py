"""Stage 1: comparing the files found with the index (ADR-0059)."""

from hypothesis import given
from hypothesis import strategies as st

from vocatron.core.library.scan import plan_scan
from vocatron.core.library.track import FoundFile, Stamp

paths = st.text(alphabet="abc/", min_size=1, max_size=4)
stamps = st.builds(Stamp, st.integers(0, 3), st.integers(0, 3))
founds = st.dictionaries(paths, stamps, max_size=8).map(
    lambda d: [FoundFile(p, s.size, s.mtime_ns) for p, s in d.items()]
)
indexes = st.dictionaries(paths, stamps, max_size=8)


def test_the_four_kinds() -> None:
    found = [FoundFile("b", 1, 1), FoundFile("a", 1, 1), FoundFile("c", 2, 2), FoundFile("d", 1, 1)]
    plan = plan_scan(found, {"a": Stamp(1, 1), "c": Stamp(2, 3), "e": Stamp(1, 1)})
    assert plan.new == (FoundFile("b", 1, 1), FoundFile("d", 1, 1))
    assert plan.changed == (FoundFile("c", 2, 2),)
    assert plan.gone == ("e",)
    assert plan.unchanged == (FoundFile("a", 1, 1),)


def test_a_change_of_the_size_alone_or_of_the_time_alone_is_a_change() -> None:
    plan = plan_scan(
        [FoundFile("a", 2, 1), FoundFile("b", 1, 2)], {"a": Stamp(1, 1), "b": Stamp(1, 1)}
    )
    assert [file.path for file in plan.changed] == ["a", "b"]


@given(founds, indexes)
def test_every_found_file_is_in_exactly_one_group_and_every_lost_path_is_gone(
    found: list[FoundFile], indexed: dict[str, Stamp]
) -> None:
    plan = plan_scan(found, indexed)
    groups = [*plan.new, *plan.changed, *plan.unchanged]
    assert sorted(groups) == sorted(found)
    assert set(plan.gone) == set(indexed) - {file.path for file in found}
    assert all(file.path not in indexed for file in plan.new)
    assert all(indexed[file.path] != file.stamp for file in plan.changed)
    assert all(indexed[file.path] == file.stamp for file in plan.unchanged)
    for group in (plan.new, plan.changed, plan.unchanged, plan.gone):
        assert list(group) == sorted(group)


@given(founds)
def test_an_index_made_from_the_files_has_nothing_to_do(found: list[FoundFile]) -> None:
    plan = plan_scan(found, {file.path: file.stamp for file in found})
    assert (plan.new, plan.changed, plan.gone) == ((), (), ())
