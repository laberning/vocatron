"""Stage 1: keys, the Authorization header and the identity of a consumer (auth version 0)."""

import hashlib

import pytest
from hypothesis import given
from hypothesis import strategies as st

from vocatron.core.provider.auth import (
    ANONYMOUS_KEY,
    KEY_RULE,
    KEYS_VARIABLE,
    bearer_key,
    consumer_id,
    identify,
    is_loopback,
    key_problem,
    keys_from,
    may_listen,
)

KEY = st.text(st.characters(min_codepoint=0x21, max_codepoint=0x7E), min_size=1, max_size=40)
OUTSIDE = st.characters(max_codepoint=0x20) | st.characters(min_codepoint=0x7F)


@given(KEY)
def test_a_key_of_printable_ascii_is_fine(key: str) -> None:
    assert key_problem(key) is None


@given(KEY, OUTSIDE, KEY)
def test_one_character_outside_printable_ascii_refuses_a_key_wherever_it_stands(
    before: str, odd: str, after: str
) -> None:
    assert key_problem(before + odd + after) == KEY_RULE


@pytest.mark.parametrize(
    "key",
    [
        "a b",
        " a",
        "a ",
        "a\tb",
        "a\nb",
        "a\u00a0b",
        "a\u3000b",
        "a\0",
        "a\x7f",
        "schl\u00fcssel",
        "k\u20ac",
        "a\u200bb",
    ],
)
def test_a_key_with_white_space_a_control_or_a_character_outside_ascii_is_refused(key: str) -> None:
    assert key_problem(key) == KEY_RULE


def test_the_edges_of_printable_ascii_are_in() -> None:
    assert key_problem("!") is None
    assert key_problem("~") is None
    assert key_problem(" ") == KEY_RULE
    assert key_problem("\x7f") == KEY_RULE


def test_an_empty_key_is_refused() -> None:
    assert key_problem("") == "a key is empty"


def test_the_problem_names_the_rule_and_never_holds_the_key() -> None:
    assert "0x21 to 0x7E" in KEY_RULE
    assert "white space" in KEY_RULE
    assert "sec" not in (key_problem("sec\u00e9ret") or "")


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER", "bEaReR"])
def test_the_scheme_name_is_matched_without_case(scheme: str) -> None:
    assert bearer_key(f"{scheme} abc") == "abc"


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        "Bearer  ",
        "Basic abc",
        "abc",
        "Bearer a b",
        "Bearerabc",
        "Token abc",
    ],
)
def test_a_header_without_a_bearer_key_has_none(header: str | None) -> None:
    assert bearer_key(header) is None


def test_more_than_one_space_may_separate_scheme_and_key() -> None:
    assert bearer_key("Bearer   abc") == "abc"
    assert bearer_key("  Bearer abc  ") == "abc"


@given(KEY, st.sampled_from(["Bearer", "bearer", "BEARER"]))
def test_the_key_of_a_header_is_what_was_put_in(key: str, scheme: str) -> None:
    assert bearer_key(f"{scheme} {key}") == key


def test_the_identity_is_the_sha256_of_the_key_and_not_the_key() -> None:
    assert consumer_id("abc") == hashlib.sha256(b"abc").hexdigest()
    assert "abc" not in consumer_id("abc")
    assert consumer_id("abc") != consumer_id("abd")
    assert len(consumer_id("ä")) == 64


@given(KEY, KEY)
def test_two_keys_are_two_consumers(a: str, b: str) -> None:
    assert (consumer_id(a) == consumer_id(b)) == (a == b)


def test_a_valid_key_is_its_consumer() -> None:
    assert identify("Bearer k2", ["k1", "k2"]) == consumer_id("k2")
    assert identify("bearer k1", ["k1", "k2"]) == consumer_id("k1")


@pytest.mark.parametrize(
    "header", [None, "", "Bearer", "Bearer wrong", "Basic k1", "Bearer k1 k2", "Bearer K1"]
)
def test_a_missing_or_wrong_key_does_not_enter(header: str | None) -> None:
    assert identify(header, ["k1", "k2"]) is None


def test_without_keys_everyone_is_the_anonymous_consumer() -> None:
    anonymous = consumer_id(ANONYMOUS_KEY)
    assert identify(None, []) == anonymous
    assert identify("Bearer whatever", ()) == anonymous
    assert identify("garbage", []) == anonymous


def test_the_anonymous_consumer_is_not_the_consumer_of_any_real_key() -> None:
    assert key_problem(ANONYMOUS_KEY) is not None


def test_keys_come_from_the_configuration_and_the_environment_without_repeats() -> None:
    environ = {KEYS_VARIABLE: " e1 ,e2,,k1, "}
    assert keys_from(["k1", "k2"], environ) == ("k1", "k2", "e1", "e2")
    assert keys_from([], {}) == ()
    assert keys_from([], {KEYS_VARIABLE: ""}) == ()
    assert keys_from([], {"OTHER": "x"}) == ()


def test_a_configured_key_with_white_space_is_kept_so_the_start_can_refuse_it() -> None:
    assert keys_from(["a b"], {}) == ("a b",)
    assert keys_from([], {KEYS_VARIABLE: "a b"}) == ("a b",)  # inside the key: refused later


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "127.9.9.9", "::1", "[::1]", "localhost", "LOCALHOST", "::ffff:127.0.0.1"]
)
def test_loopback_addresses(host: str) -> None:
    assert is_loopback(host)


@pytest.mark.parametrize(
    "host",
    ["0.0.0.0", "::", "192.168.1.5", "karaoke.example", "", "10.0.0.1", "X127.0.0.1", "::1X"],
)
def test_other_addresses_are_not_loopback(host: str) -> None:
    assert not is_loopback(host)


def test_without_a_key_a_server_listens_on_loopback_only() -> None:
    assert may_listen("127.0.0.1", [])
    assert not may_listen("0.0.0.0", [])
    assert not may_listen("192.168.1.5", ())
    assert may_listen("0.0.0.0", ["k"])
    assert may_listen("192.168.1.5", iter(["k"]))
