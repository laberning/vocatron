"""The captured consoles of one command run."""

from collections.abc import Callable
from io import StringIO
from pathlib import Path

from rich.console import Console

from fakes.songs import FakeWorld
from vocatron.cli.commands import Edges

CLONE = Path("/clone")
STATE = Path("/state")  # a place in the fake store; no test names a folder of the real user


def state() -> Path:
    """Stand for the state folder of the user, for ``vocatron serve`` and ``vocatron library``."""
    return STATE


def no_state_folder() -> Path:
    """Stand for the state folder of the user in ``Edges`` of a command that must never ask."""
    raise AssertionError("a command other than serve and library asked for the state folder")


def console(stream: StringIO) -> Console:
    """A console that writes plain text of fixed width into ``stream``."""
    return Console(file=stream, width=100, color_system=None)


class Streams:
    """The captured console and error console of one command run."""

    def __init__(self, world: FakeWorld, state: Callable[[], Path] = no_state_folder) -> None:
        """Capture the consoles; ``state`` answers ``Edges.state`` (default: must not be asked)."""
        self.out = StringIO()
        self.err = StringIO()
        self.edges = Edges(
            world.engines,
            console(self.out),
            console(self.err),
            Path("/work"),
            world.probe,
            CLONE,
            state,
        )
