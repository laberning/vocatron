"""Stage 1: the text of a status stream (ADR-0061): server-sent events and the keepalive."""

import json

from vocatron.core.provider.events import KEEPALIVE, KEEPALIVE_SECONDS, sse_event
from vocatron.core.provider.wire import DownloadState

EVENT = DownloadState(
    id="a1",
    status="downloading",
    progress=0.5,
    eta=12,
    timestamp=100,
    title="Silver\nRain",
    artist="Ada",
    source="Vocatron",
    iconUrl="http://localhost/icon.svg",
    meta={"user": 7},
)


def test_an_event_is_one_data_line_and_an_empty_line() -> None:
    text = sse_event(EVENT)
    assert text.startswith("data: ") and text.endswith("\n\n")
    assert text.count("\n") == 2  # a line break in a title is escaped, it cannot split the event
    assert json.loads(text.removeprefix("data: ")) == {
        "id": "a1",
        "status": "downloading",
        "progress": 0.5,
        "eta": 12,
        "timestamp": 100,
        "title": "Silver\nRain",
        "artist": "Ada",
        "source": "Vocatron",
        "iconUrl": "http://localhost/icon.svg",
        "meta": {"user": 7},
    }


def test_a_missing_field_is_left_out_not_sent_as_null() -> None:
    text = sse_event(EVENT.model_copy(update={"eta": None, "meta": None}))
    payload = json.loads(text.removeprefix("data: "))
    assert "eta" not in payload and "meta" not in payload and "path" not in payload


def test_the_keepalive_is_a_comment_line_that_a_consumer_ignores() -> None:
    assert KEEPALIVE.startswith(":") and KEEPALIVE.endswith("\n\n")
    assert "data" not in KEEPALIVE


def test_the_keepalive_comes_often_enough_for_proxies_and_the_consumers_silence_rule() -> None:
    assert KEEPALIVE_SECONDS == 15.0
    assert KEEPALIVE_SECONDS < 30  # the description asks for at least every 30 seconds
    assert KEEPALIVE_SECONDS < 60  # proxies drop idle connections after about a minute
