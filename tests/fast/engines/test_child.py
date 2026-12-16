"""Stage 1: watched child processes leave nothing behind (real, short-lived Python children).

Runs on Linux and Windows (ADR-0062); what only one system has is marked where it is.
"""

import _thread
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import cast

import pytest

from vocatron.engines import child as child_module
from vocatron.engines.child import communicate, kill, popen, run_child

WINDOWS = sys.platform == "win32"
POSIX_ONLY = pytest.mark.skipif(WINDOWS, reason="needs sessions and /proc, which Windows lacks")
SLEEPER = "import os, time; print(os.getpid(), flush=True); time.sleep(30)"


def exists(pid: int) -> bool:
    """Tell whether process ``pid`` is running; a zombie that nobody reaped is not."""
    if WINDOWS:  # os.kill(pid, 0) would end the process there
        listed = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
            capture_output=True,
            check=True,
        )
        return f'"{pid}"'.encode() in listed.stdout
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except FileNotFoundError, ProcessLookupError:  # gone, or going while we look
        return False
    return not stat.split(") ", 1)[1].startswith("Z")


def gone_soon(pid: int) -> bool:
    """Tell whether ``pid`` (not our child, so reaped by someone else) is gone within seconds."""
    for _ in range(100):
        if not exists(pid):
            return True
        time.sleep(0.05)
    return False


def test_a_child_reports_its_lines_its_code_and_its_errors() -> None:
    lines: list[str] = []
    script = "import sys; print('one'); print('two'); sys.stderr.write('oops\\n'); sys.exit(3)"
    ended = run_child([sys.executable, "-c", script], 30, lines.append)
    assert lines == ["one", "two"]
    assert (ended.code, ended.errors) == (3, "oops")


class Announced:
    """Runs the sleeper; the wait for it raises ``error`` once the child said who it is."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
        self.lines: list[str] = []
        self.started = threading.Event()
        real_wait = subprocess.Popen.wait
        monkeypatch.setattr(child_module, "WAIT_SLICE", 1e9)  # one wait, that raises at once

        def wait(process: subprocess.Popen[bytes], timeout: float | None = None) -> int:
            if timeout is not None:  # the wait for the child, not the one that reaps it
                self.started.wait(10)
                raise error
            return real_wait(process, timeout)

        monkeypatch.setattr(subprocess.Popen, "wait", wait)

    def heard(self, line: str) -> None:
        self.lines.append(line)
        self.started.set()

    def run(self) -> None:
        run_child([sys.executable, "-c", SLEEPER], 30, self.heard)


def test_a_child_that_overruns_is_killed_and_reaped(monkeypatch: pytest.MonkeyPatch) -> None:
    child = Announced(monkeypatch, subprocess.TimeoutExpired("sleeper", 30))
    with pytest.raises(subprocess.TimeoutExpired):
        child.run()
    assert not exists(int(child.lines[0]))  # no process is left holding the GPU


@POSIX_ONLY
def test_a_child_runs_in_a_session_of_its_own() -> None:
    script = "import os; print(os.getpid(), os.getsid(0))"
    lines: list[str] = []
    run_child([sys.executable, "-c", script], 30, lines.append)
    pid, session = (int(part) for part in lines[0].split())
    assert pid == session  # the Ctrl-C of the terminal does not reach it


class FakeStarted:
    """A ``Popen`` stand-in that keeps the arguments it was started with."""

    def __init__(self, command: list[str], **options: object) -> None:
        self.command = command
        self.options = options
        self.pid = 4242
        self.args = command


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("linux", {"start_new_session": True}),
        ("win32", {"creationflags": 512}),  # CREATE_NEW_PROCESS_GROUP
    ],
)
def test_a_child_is_started_apart_from_the_ctrl_c_of_the_terminal(
    monkeypatch: pytest.MonkeyPatch, platform: str, expected: dict[str, object]
) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
    monkeypatch.setattr(subprocess, "Popen", FakeStarted)
    started = popen(["program", "arg"])
    assert isinstance(started, FakeStarted)
    assert started.command == ["program", "arg"]
    options = {key: value for key, value in started.options.items() if key in expected}
    assert options == expected


def test_windows_ends_the_whole_tree_of_a_child(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []
    ended: list[str] = []

    class Fake:
        pid = 4242

        def kill(self) -> None:
            ended.append("kill")

        def wait(self, timeout: float) -> int:
            return -9

    def run(command: list[str], **_: object) -> None:
        ran.append(command)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(child_module.subprocess, "run", run)
    child_module.kill(cast("subprocess.Popen[bytes]", Fake()))  # only pid, kill and wait are used
    assert ran == [["taskkill", "/F", "/T", "/PID", "4242"]]
    assert ended == ["kill"]  # and the child itself, should the tree be gone already


def test_a_second_ctrl_c_while_waiting_kills_and_reaps_the_child() -> None:
    lines: list[str] = []
    announced = threading.Event()

    def heard(line: str) -> None:
        lines.append(line)
        announced.set()

    def press_ctrl_c() -> None:
        if announced.wait(10):
            _thread.interrupt_main()  # what the signal handler of a real Ctrl-C does

    threading.Thread(target=press_ctrl_c, daemon=True).start()
    with pytest.raises(KeyboardInterrupt):
        run_child([sys.executable, "-c", SLEEPER], 30, heard)
    assert not exists(int(lines[0]))  # no zombie either: Python leaves that to us


def test_a_killed_child_takes_what_it_started_along(monkeypatch: pytest.MonkeyPatch) -> None:
    child = Announced(monkeypatch, subprocess.TimeoutExpired("parent", 30))
    starter = (
        "import subprocess, sys, time; "
        f"helper = subprocess.Popen([sys.executable, '-c', {SLEEPER!r}], stdout=sys.stdout); "
        "time.sleep(30)"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        run_child([sys.executable, "-c", starter], 30, child.heard)
    assert gone_soon(int(child.lines[0]))  # nothing keeps the pipe or the GPU


def test_a_missing_program_cannot_be_started(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        run_child([str(tmp_path / "nothing")], 1, lambda line: None)


def test_a_child_that_runs_past_its_limit_is_killed_after_that_limit() -> None:
    lines: list[str] = []
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as error:
        run_child([sys.executable, "-c", SLEEPER], 1.2, lines.append)
    assert error.value.timeout == 1.2
    assert time.monotonic() - started < 20  # not the 30 seconds of the child
    assert not exists(int(lines[0]))


def test_the_output_of_a_child_is_read_in_slices_until_it_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(child_module, "WAIT_SLICE", 0.05)  # several slices before it ends
    script = "import sys, time; time.sleep(0.3); print('out'); print('err', file=sys.stderr)"
    with popen([sys.executable, "-c", script]) as process:
        out, err = communicate(process, 10)
    assert (out.strip(), err.strip()) == (b"out", b"err")
    with popen([sys.executable, "-c", "pass"], stdout=None, stderr=None) as process:
        assert communicate(process, 10) == (b"", b"")  # nothing piped, nothing read


def test_reading_the_output_of_a_child_stops_at_its_limit() -> None:
    with popen([sys.executable, "-c", SLEEPER]) as process:
        try:
            with pytest.raises(subprocess.TimeoutExpired) as error:
                communicate(process, 0.6)
            assert error.value.timeout == 0.6
        finally:
            kill(process)
