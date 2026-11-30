"""Compare the files a walk found with the index (ADR-0059)."""

from collections.abc import Iterable, Mapping
from typing import NamedTuple

from vocatron.core.library.track import FoundFile, Stamp


class ScanPlan(NamedTuple):
    """What a scan has to do.

    Attributes:
        new: Files that are not in the index, in path order.
        changed: Files whose size or modification time differ from the index, in path order.
        gone: Paths in the index that were not found, in path order.
        unchanged: Files that are as the index says, in path order.
    """

    new: tuple[FoundFile, ...]
    changed: tuple[FoundFile, ...]
    gone: tuple[str, ...]
    unchanged: tuple[FoundFile, ...]


def plan_scan(found: Iterable[FoundFile], indexed: Mapping[str, Stamp]) -> ScanPlan:
    """Sort the files found and the files indexed into new, changed, gone and unchanged.

    Every found file is in exactly one of ``new``, ``changed`` and ``unchanged``; every indexed
    path that was not found is in ``gone``.

    Args:
        found: The audio files of the folder.
        indexed: Path to the size and modification time the index holds.
    """
    ordered = sorted(found)
    new: list[FoundFile] = []
    changed: list[FoundFile] = []
    unchanged: list[FoundFile] = []
    for file in ordered:
        stamp = indexed.get(file.path)
        if stamp is None:
            new.append(file)
        elif stamp != file.stamp:
            changed.append(file)
        else:
            unchanged.append(file)
    seen = {file.path for file in ordered}
    gone = sorted(path for path in indexed if path not in seen)
    return ScanPlan(tuple(new), tuple(changed), tuple(gone), tuple(unchanged))
