"""Stage 1: the waiting line of requested songs (ADR-0060)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from vocatron.core.provider.line import Entry, Line, cancel, enqueue, finish, start_next, waits


def line_of(*songs: tuple[str, ...]) -> Line:
    """Return a line whose waiting songs are the first words, each asked by the request ids."""
    return Line(tuple(Entry(song[0], song[1:]) for song in songs))


def requests(line: Line) -> list[str]:
    return [request for entry in line.entries() for request in entry.requests]


def test_requests_are_served_in_the_order_they_came() -> None:
    line = Line()
    for request, song in (("r1", "a"), ("r2", "b"), ("r3", "c")):
        line = enqueue(line, request, song)
    served = []
    while True:
        line, entry = start_next(line)
        if entry is None:
            break
        served.append(entry.song)
        line = finish(line)
    assert served == ["a", "b", "c"]


def test_a_request_for_a_song_in_the_line_joins_it() -> None:
    line = enqueue(enqueue(enqueue(Line(), "r1", "a"), "r2", "b"), "r3", "a")
    assert line.waiting == (Entry("a", ("r1", "r3")), Entry("b", ("r2",)))
    started, _ = start_next(line)
    joined = enqueue(started, "r4", "a")  # the song that runs takes it too
    assert joined.running == Entry("a", ("r1", "r3", "r4"))
    assert joined.waiting == (Entry("b", ("r2",)),)


def test_the_same_request_twice_changes_nothing() -> None:
    line = enqueue(Line(), "r1", "a")
    assert enqueue(line, "r1", "a") == line
    assert enqueue(line, "r1", "b") == line


def test_a_waiting_song_with_no_request_left_leaves_the_line() -> None:
    line = line_of(("a", "r1", "r2"), ("b", "r3"))
    after = cancel(line, "r1")
    assert after.line == line_of(("a", "r2"), ("b", "r3")) and after.stop is False
    after = cancel(after.line, "r2")
    assert after.line == line_of(("b", "r3")) and after.stop is False
    assert cancel(after.line, "unknown") == type(after)(after.line, stop=False)


def test_the_running_song_stops_only_when_its_last_request_is_withdrawn() -> None:
    line, _ = start_next(line_of(("a", "r1", "r2"), ("b", "r3")))
    first = cancel(line, "r1")
    assert not first.stop and first.line.running == Entry("a", ("r2",))
    last = cancel(first.line, "r2")
    assert last.stop and last.line.running == Entry("a", ())  # runs until it has stopped
    assert last.line.waiting == line.waiting
    assert finish(last.line) == Line(line.waiting)


def test_a_request_for_a_song_that_is_being_stopped_waits_for_its_turn() -> None:
    line, _ = start_next(line_of(("a", "r1"), ("b", "r2")))
    stopping = cancel(line, "r1")
    assert stopping.stop
    again = enqueue(stopping.line, "r3", "a")
    assert again.running == Entry("a", ())  # the stop cannot be taken back
    assert again.waiting == (Entry("b", ("r2",)), Entry("a", ("r3",)))
    assert enqueue(again, "r4", "a").waiting == (Entry("b", ("r2",)), Entry("a", ("r3", "r4")))
    after = finish(again)
    assert after.find("r3") == Entry("a", ("r3",))  # not lost with the stopped song


def test_a_song_is_started_only_when_none_runs() -> None:
    line = line_of(("a", "r1"), ("b", "r2"))
    running, entry = start_next(line)
    assert entry == Entry("a", ("r1",))
    assert start_next(running) == (running, None)
    assert start_next(Line()) == (Line(), None)


def test_finishing_with_nothing_running_is_a_mistake() -> None:
    with pytest.raises(ValueError, match="^no song is running$"):
        finish(Line())


def test_the_waits_add_up_along_the_line() -> None:
    line, _ = start_next(line_of(("a", "r1"), ("b", "r2", "r3"), ("c", "r4")))
    got = waits(line, {"b": 10.0, "c": 5.0}, 7.0)
    assert got == {"r1": 7.0, "r2": 17.0, "r3": 17.0, "r4": 22.0}


def test_nothing_running_means_the_first_waits_for_its_own_work_only() -> None:
    got = waits(line_of(("a", "r1"), ("b", "r2")), {"a": 3.0, "b": 4.0}, 99.0)
    assert got == {"r1": 3.0, "r2": 7.0}
    assert waits(Line(), {}, 5.0) == {}


def test_a_song_without_an_estimate_adds_nothing_and_a_negative_time_counts_zero() -> None:
    line, _ = start_next(line_of(("a", "r1"), ("b", "r2")))
    assert waits(line, {}, -4.0) == {"r1": 0.0, "r2": 0.0}
    assert waits(line, {"b": -1.0}, 2.0) == {"r1": 2.0, "r2": 2.0}


OPERATIONS = st.lists(
    st.one_of(
        st.tuples(st.just("enqueue"), st.sampled_from("pqrstu"), st.sampled_from("abcd")),
        st.tuples(st.just("cancel"), st.sampled_from("pqrstu"), st.just("")),
        st.tuples(st.just("start"), st.just(""), st.just("")),
        st.tuples(st.just("finish"), st.just(""), st.just("")),
    ),
    max_size=40,
)


@given(OPERATIONS, st.dictionaries(st.sampled_from("abcd"), st.floats(0, 100)), st.floats(-5, 100))
def test_any_sequence_keeps_the_line_consistent(
    operations: list[tuple[str, str, str]], seconds: dict[str, float], left: float
) -> None:
    line = Line()
    stopping = False  # a stop was asked for the running song; it cannot be taken back
    for kind, request, song in operations:
        before = line
        if kind == "enqueue":
            line = enqueue(line, request, song)
            known = set(requests(before))
            assert set(requests(line)) == known | {request}
        elif kind == "cancel":
            outcome = cancel(line, request)
            line = outcome.line
            ran = before.running is not None and request in before.running.requests
            assert outcome.stop == (ran and line.running is not None and not line.running.requests)
            stopping = stopping or outcome.stop
            assert set(requests(line)) == set(requests(before)) - {request}  # no other is lost
            assert [e.song for e in line.waiting] == [
                e.song for e in before.waiting if e.song in {x.song for x in line.waiting}
            ]  # the order of the others is kept
        elif kind == "start":
            line, _ = start_next(line)
        elif before.running is not None:
            line = finish(line)
            stopping = False
        if stopping:  # a request that joined the stopping song would end with it, unmade
            assert line.running is not None and not line.running.requests
        entries = line.entries()
        wanted = [e.song for e in entries if e.requests]
        assert len(set(wanted)) == len(wanted)  # a wanted song is in the line once
        assert len({e.song for e in line.waiting}) == len(line.waiting)
        assert len(requests(line)) == len(set(requests(line)))  # so is a request
        assert all(e.requests for e in line.waiting)  # a waiting song has a request
        if kind == "finish" and before.running is not None:
            assert set(requests(line)) == set(requests(before)) - set(before.running.requests)
        given_waits = list(waits(line, seconds, left).values())
        assert all(w >= 0 for w in given_waits)
        in_order = [waits(line, seconds, left)[e.requests[0]] for e in entries if e.requests]
        assert in_order == sorted(in_order)
    served: set[str] = set()  # nothing is stuck: working through the line serves every request
    waiting = set(requests(line))
    if line.running is not None:
        served |= set(line.running.requests)
        line = finish(line)
    while (started := start_next(line))[1] is not None:
        line, entry = started
        assert entry is not None and entry.requests
        served |= set(entry.requests)
        line = finish(line)
    assert served == waiting and line == Line()
