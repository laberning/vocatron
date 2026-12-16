"""Markers for the few stage 1 tests that cannot run on Windows, each with its reason (ADR-0062)."""

import sys

import pytest

WINDOWS = sys.platform == "win32"

POSIX_PATH_TEXT = pytest.mark.skipif(
    WINDOWS,
    reason="asserts the text of a POSIX path of a fake file system; Windows writes a drive "
    "and backslashes (the logic does not depend on it and runs on Linux)",
)
NEEDS_MAKE = pytest.mark.skipif(
    WINDOWS, reason="runs make, which is not ported to Windows (development stays on Linux)"
)
BYTES_IN_A_NAME = pytest.mark.skipif(
    WINDOWS, reason="a Windows file name is Unicode, it cannot hold bytes that are not UTF-8"
)
NEEDS_SH = pytest.mark.skipif(
    WINDOWS, reason="runs the POSIX install script, which is for Linux and WSL (ADR-0064)"
)
