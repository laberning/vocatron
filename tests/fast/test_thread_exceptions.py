"""An exception that ends a thread fails the test it happened in (the project's pytest settings).

The inner runs are subprocesses: a run inside this process would inherit the warning filters of
the outer run, and the control below could not tell the setting from pytest's defaults.
"""

import tomllib
from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

PYPROJECT = Path(__file__).parents[2] / "pyproject.toml"

DYING_THREAD = """
import threading


def die():
    raise RuntimeError("the thread died")


def test_a():
    thread = threading.Thread(target=die)
    thread.start()
    thread.join()
"""


def project_filters() -> list[str]:
    """The warning filters of the project's pytest settings."""
    settings = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    return settings["tool"]["pytest"]["filterwarnings"]


def test_a_thread_that_dies_fails_the_test_under_the_project_filters(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyprojecttoml(f"[tool.pytest]\nfilterwarnings = {project_filters()!r}\n")
    pytester.makepyfile(test_a=DYING_THREAD)
    result = pytester.runpytest_subprocess("-p", "no:randomly")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*PytestUnhandledThreadExceptionWarning*"])


def test_without_the_filters_the_same_test_would_pass(pytester: pytest.Pytester) -> None:
    """The control: the failure above comes from the setting, not from pytest's defaults."""
    pytester.makepyprojecttoml('[tool.pytest]\nminversion = "9.0"\n')  # no settings from above
    pytester.makepyfile(test_a=DYING_THREAD)
    pytester.runpytest_subprocess("-p", "no:randomly").assert_outcomes(passed=1, warnings=1)
