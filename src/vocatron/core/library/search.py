"""The words of a search and what they match (ADR-0059).

A query is cut into its words: runs of letters and digits, with the marks that follow a letter
(accents, the vowel signs of Indic scripts). A song matches when every word of the query begins a
word of its artist or title, without regard to case and accents. The SQLite index asks this with
an FTS5 expression and folds itself, the same way for the query and the tags (accents on Latin
letters only); the fake and the tests use ``matches``, which folds every script in Python.
"""

import unicodedata


def _is_base(category: str) -> bool:
    """Say whether a character of this Unicode category begins or continues a word."""
    return category.startswith(("L", "N")) or category == "Co"


def search_words(text: str) -> tuple[str, ...]:
    """Return the words of ``text`` in order, as written (case and accents kept).

    A word is a run of letters and digits (Unicode categories ``L*``, ``N*`` and ``Co``, the
    characters SQLite's ``unicode61`` tokenizer keeps) together with the marks that follow them.
    Every other character (spaces, quotes, operators, signs, a mark without a letter before it)
    only separates words.
    """
    words: list[str] = []
    word: list[str] = []
    for char in text:
        category = unicodedata.category(char)
        if _is_base(category) or (word and category[0] == "M"):
            word.append(char)
        elif word:
            words.append("".join(word))
            word = []
    if word:
        words.append("".join(word))
    return tuple(words)


def fold(text: str) -> str:
    """Return ``text`` in lower case and without marks (``Ångström`` becomes ``angstrom``)."""
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if unicodedata.category(c)[0] != "M").lower()


def match_expression(query: str) -> str | None:
    """Return the FTS5 expression for ``query``, or ``None`` when no word is left.

    Each word of ``search_words`` is quoted and takes a prefix star; the words are joined by
    ``AND``, so every word must begin a word of the indexed text. Only letters, digits and their
    marks reach the expression, so no text can act as an FTS5 operator or break its syntax. The
    words are not folded here: SQLite folds them with the same tokenizer as the tags, so a word
    of any script finds the tag it was copied from.
    """
    words = search_words(query)
    if not words:
        return None
    return " AND ".join(f'"{word}"*' for word in words)


def matches(query_words: tuple[str, ...], artist: str | None, title: str) -> bool:
    """Say whether every word of ``query_words`` begins a word of ``artist`` or ``title``.

    Both sides are compared folded (``fold``). A query without words matches nothing.
    """
    if not query_words:
        return False
    words = [fold(word) for word in (*search_words(artist or ""), *search_words(title))]
    return all(any(word.startswith(fold(query)) for word in words) for query in query_words)
