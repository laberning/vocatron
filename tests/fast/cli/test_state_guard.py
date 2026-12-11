"""Stage 1: a test that would use the state folder of the real user fails (conftest guard)."""

import os
from pathlib import Path

import pytest

from vocatron.cli import app


def test_a_test_that_asks_for_the_real_state_folder_fails() -> None:
    edges = app.real_edges()  # the wiring alone does not ask: only serve and library do
    with pytest.raises(AssertionError, match="real state folder"):
        edges.state()


def test_a_process_a_test_starts_gets_a_state_home_of_its_own(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    home = Path(os.environ["XDG_STATE_HOME"])
    assert home.is_relative_to(tmp_path_factory.getbasetemp())
