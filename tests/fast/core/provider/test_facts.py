"""Stage 1: what the line says about a download, on examples and on random lines (ADR-0060)."""

from hypothesis import given
from hypothesis import strategies as st

from vocatron.core.provider.downloads import Download, Emit, Facts, Work, on_progress, on_wait
from vocatron.core.provider.facts import Outlook, facts_of, on_line, work_for
from vocatron.core.provider.line import Entry, Line, cancel, enqueue, start_next, waits

LINE = Line(waiting=(Entry("b", ("rb1", "rb2")), Entry("c", ("rc",))), running=Entry("a", ("ra",)))
OUTLOOK = Outlook(LINE, {"a": 100.0, "b": 40.0, "c": 10.0}, fraction=0.25, left=75.0)


def test_the_running_song_gives_work_that_runs_with_its_progress_and_time_left() -> None:
    assert work_for(OUTLOOK, "a") == Work(running=True, progress=0.25, seconds_left=75.0)


def test_a_waiting_song_gives_work_that_waits_with_the_wait_of_its_first_request() -> None:
    assert work_for(OUTLOOK, "b") == Work(running=False, seconds_left=75.0 + 40.0)
    assert work_for(OUTLOOK, "c") == Work(running=False, seconds_left=75.0 + 40.0 + 10.0)


def test_a_song_that_is_not_in_the_line_has_no_work() -> None:
    assert work_for(OUTLOOK, "zzz") is None
    assert work_for(Outlook(Line(), {}), "a") is None


def test_a_song_that_is_being_stopped_has_no_work_to_join() -> None:
    stopping = Outlook(Line(waiting=(), running=Entry("a", ())), {"a": 5.0}, left=3.0)
    assert work_for(stopping, "a") is None  # a new request waits at the end instead


def test_the_facts_say_whether_the_download_has_its_own_request_in_the_line() -> None:
    assert facts_of(OUTLOOK, "rc", "c").own_work is True
    assert facts_of(OUTLOOK, "other", "c").own_work is False
    assert facts_of(OUTLOOK, "rb2", "b").song_work == work_for(OUTLOOK, "b")


def test_the_file_check_is_passed_on_as_it_is() -> None:
    assert facts_of(OUTLOOK, "x", "y") == Facts(False, None, None)
    assert facts_of(OUTLOOK, "x", "y", track_in_place=True).track_in_place is True
    assert facts_of(OUTLOOK, "x", "y", track_in_place=False).track_in_place is False


def test_the_outlook_gives_the_waits_of_the_line() -> None:
    assert OUTLOOK.waits() == waits(LINE, {"a": 100.0, "b": 40.0, "c": 10.0}, 75.0)
    assert OUTLOOK.waits() == {"ra": 75.0, "rb1": 115.0, "rb2": 115.0, "rc": 125.0}


OPERATIONS = st.lists(
    st.one_of(
        st.tuples(st.just("enqueue"), st.integers(0, 5), st.sampled_from("abc")),
        st.tuples(st.just("cancel"), st.integers(0, 5)),
        st.tuples(st.just("start")),
    ),
    max_size=20,
)


@given(OPERATIONS, st.floats(0, 1000), st.floats(0, 1))
def test_work_for_agrees_with_the_line_on_any_line(
    operations: list[tuple[str, ...]], left: float, fraction: float
) -> None:
    line = Line()
    for operation in operations:
        if operation[0] == "enqueue":
            line = enqueue(line, f"r{operation[1]}", str(operation[2]))
        elif operation[0] == "cancel":
            line = cancel(line, f"r{operation[1]}").line
        else:
            line = start_next(line)[0]
    outlook = Outlook(line, dict.fromkeys("abc", 10.0), fraction, left)
    for song in "abc":
        work = work_for(outlook, song)
        entry = next((e for e in line.entries() if e.song == song and e.requests), None)
        assert (work is not None) == (entry is not None)
        if work is not None and entry is not None:
            assert work.running == (entry is line.running)
            assert work.seconds_left == outlook.waits()[entry.requests[0]]


def waiting_download(**changes: object) -> Download:
    values: dict[str, object] = {
        "consumer": "c",
        "item": "i",
        "status": "pending",
        "timestamp": 1,
        "title": "T",
        "artist": "A",
    }
    return Download.model_validate(values | changes)


def test_a_request_of_the_running_song_takes_its_progress_and_time_left() -> None:
    step = on_line(waiting_download(), OUTLOOK, "ra")
    assert step == on_progress(waiting_download(), 0.25, 75.0)
    assert (step.download.status, step.download.progress, step.download.eta) == (
        "downloading",
        0.25,
        75.0,
    )


def test_a_waiting_request_takes_the_time_until_it_is_done() -> None:
    step = on_line(waiting_download(), OUTLOOK, "rc")
    assert step == on_wait(waiting_download(), 75.0 + 40.0 + 10.0)
    assert step.effects == (Emit(step.download),)


def test_a_request_that_is_not_in_the_line_has_no_waiting_time() -> None:
    known = waiting_download(eta=30.0)
    assert on_line(known, OUTLOOK, "gone").download.eta is None
    assert on_line(waiting_download(), OUTLOOK, "gone").effects == ()  # nothing changed


def test_a_request_that_waits_for_a_song_that_runs_is_not_moved_by_its_progress() -> None:
    stopping = Outlook(
        Line(waiting=(Entry("a", ("rn",)),), running=Entry("a", ())), {"a": 5.0}, 0.5, 3.0
    )
    step = on_line(waiting_download(), stopping, "rn")
    assert (step.download.status, step.download.progress) == ("pending", 0)
