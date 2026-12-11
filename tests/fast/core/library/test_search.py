"""Stage 1: the words of a search and the FTS5 expression (ADR-0059)."""

import sqlite3
import unicodedata
from contextlib import closing

from hypothesis import assume, given
from hypothesis import strategies as st

from vocatron.core.library.search import fold, match_expression, matches, search_words

TOKENIZE = "tokenize = 'unicode61 remove_diacritics 2'"  # as in vocatron.engines.library_db


def make_table(db: sqlite3.Connection, columns: str) -> None:
    """Make the FTS5 table ``t`` with the tokenizer of the library index."""
    db.execute(f"CREATE VIRTUAL TABLE t USING fts5({columns}, {TOKENIZE})")


def test_case_and_accents_are_folded() -> None:
    assert fold("ÀNGSTRÖM Café") == "angstrom cafe"
    assert fold("é") == "e"  # a letter and a separate accent


def test_words_are_runs_of_letters_and_digits_as_written() -> None:
    assert search_words('  Rock-n_Roll "99" (live)!  ') == ("Rock", "n", "Roll", "99", "live")
    assert search_words("") == ()
    assert search_words("-- ' \" * ( ) ^ : + ~") == ()


def test_marks_stay_with_the_letter_before_them() -> None:
    assert search_words("Cafe\u0301 noir") == ("Cafe\u0301", "noir")  # a separate accent
    assert search_words("\u0928\u092f\u093e \u0917\u093e\u0928\u093e") == (
        "\u0928\u092f\u093e",
        "\u0917\u093e\u0928\u093e",
    )  # Devanagari vowel signs
    assert search_words("\u0301 a") == ("a",)  # a mark without a letter only separates
    assert search_words("\ue000x \u00b2") == ("\ue000x", "\u00b2")  # private use, other digits


def test_the_expression_quotes_each_word_and_takes_a_prefix() -> None:
    assert match_expression("Boh  rhap") == '"Boh"* AND "rhap"*'
    assert match_expression("AND OR NOT") == '"AND"* AND "OR"* AND "NOT"*'


def test_a_query_without_a_letter_or_digit_has_no_expression() -> None:
    assert match_expression(" - ' \" ") is None
    assert match_expression("\u0301") is None


def test_matches_needs_every_word_to_begin_a_word_in_any_order() -> None:
    assert matches(("rhap", "boh"), "Queen", "Bohemian Rhapsody")
    assert matches(("QUE",), "Queen", "Bohemian Rhapsody")
    assert matches(("caf\u00e9",), None, "CAFE\u0301")
    assert matches(("rhap",), None, "Bohemian Rhapsody")
    assert not matches(("hemian",), "Queen", "Bohemian Rhapsody")  # inside a word
    assert not matches(("boh", "zzz"), "Queen", "Bohemian Rhapsody")
    assert not matches((), "Queen", "Bohemian Rhapsody")
    assert not matches(("xxxx",), None, "Wind Chime")


@given(st.text())
def test_only_letters_digits_and_their_marks_reach_the_expression(query: str) -> None:
    expression = match_expression(query)
    if expression is None:
        assert search_words(query) == ()
        return
    for word in search_words(query):
        assert unicodedata.category(word[0])[0] in "LN" or unicodedata.category(word[0]) == "Co"
        assert all(
            unicodedata.category(c)[0] in "LNM" or unicodedata.category(c) == "Co" for c in word
        )
    assert expression == " AND ".join(f'"{word}"*' for word in search_words(query))


@given(st.text())
def test_sqlite_accepts_every_expression(query: str) -> None:
    expression = match_expression(query)
    if expression is None:
        return
    with closing(sqlite3.connect(":memory:")) as db:
        make_table(db, "a")
        db.execute("SELECT rowid FROM t WHERE t MATCH ?", (expression,)).fetchall()


# ASCII and Latin-1 letters, digits, signs and spaces. Beyond them SQLite and Python differ (other
# Unicode versions, other lists of accents it strips), see docs/dev/library.md.
tags = st.text(
    alphabet=st.characters(categories=("Lu", "Ll", "Nd", "P", "S", "Zs"), max_codepoint=0xFF),
    max_size=12,
)


@given(tags, tags, tags)
def test_the_fake_and_sqlite_agree_on_what_matches(query: str, artist: str, title: str) -> None:
    expression = match_expression(query)
    with closing(sqlite3.connect(":memory:")) as db:
        make_table(db, "a, b")
        db.execute("INSERT INTO t (a, b) VALUES (?, ?)", (artist, title))
        found: list[tuple[int]] = []
        if expression is not None:
            found = db.execute("SELECT rowid FROM t WHERE t MATCH ?", (expression,)).fetchall()
    assert bool(found) == matches(search_words(query), artist, title)


# Letters, marks and digits of the common scripts (Latin, Greek, Cyrillic, Arabic, Devanagari,
# Thai, kana, CJK, Hangul) between spaces. Signs are left out: characters that Unicode added
# after SQLite's table are word characters to SQLite (see docs/dev/library.md).
SCRIPTS = ((0, 0x24F), (0x370, 0x52F), (0x600, 0x6FF), (0x900, 0x97F), (0xE00, 0xE7F))
SCRIPTS += ((0x3040, 0x30FF), (0x4E00, 0x9FFF), (0xAC00, 0xD7A3))
script_text = st.text(
    st.one_of(
        st.just(" "),
        *(
            st.characters(categories=("L", "M", "N"), min_codepoint=low, max_codepoint=high)
            for low, high in SCRIPTS
        ),
    ),
    max_size=15,
)


@given(script_text, st.data())
def test_the_words_of_a_tag_find_it_in_sqlite_in_the_common_scripts(
    title: str, data: st.DataObject
) -> None:
    words = search_words(title)
    assume(words)
    query = " ".join(data.draw(st.lists(st.sampled_from(words), min_size=1, max_size=3)))
    with closing(sqlite3.connect(":memory:")) as db:
        make_table(db, "a")
        db.execute("INSERT INTO t (a) VALUES (?)", (title,))
        found = db.execute("SELECT rowid FROM t WHERE t MATCH ?", (match_expression(query),))
        assert found.fetchall() == [(1,)]
    assert matches(search_words(query), None, title)
