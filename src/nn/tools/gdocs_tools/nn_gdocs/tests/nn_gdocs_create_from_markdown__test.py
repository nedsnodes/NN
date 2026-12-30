"""tools__contract, section 7: a < in the Markdown that create gets is a < in the new doc, with a few exceptions."""

from __future__ import annotations

import pytest


def _words(doc) -> str:
    """The new doc as a reader sees it, without the edges of code blocks and the empty lines that Google adds, and without the - of an item, which the fake leaves."""
    return "\n".join(line.removeprefix("- ") for line in doc.view().replace("\ue907", "").split("\n") if line)


def _bold(doc) -> str:
    return "".join(token["unit"] if token["text_style"].get("bold") else "|" for token in doc.tokens if token["kind"] == "char")


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("Give <agent>/<task>, if a < b.", "Give <agent>/<task>, if a < b."),
        ("## About <name> here", "About <name> here"),
        ("- Ask <name> first", "Ask <name> first"),
        ("| <name> | b |\n| --- | --- |\n| A <name> | x |", "<name>\nb\nA <name>\nx"),
        ("A \\<name> here", "A <name> here"),
        ("See https://example.com/<id>/edit now", "See https://example.com/<id>/edit now"),
        ("See <https://example.com/a_b> now", "See [https://example.com/a_b](https://example.com/a_b) now"),
        ("See <http://example.com> now", "See [http://example.com](http://example.com) now"),
        ("Ask <mailto:me@example.com> now", "Ask [mailto:me@example.com](mailto:me@example.com) now"),
        ("Ask <me@example.com> now", "Ask [me@example.com](mailto:me@example.com) now"),
        ("Ask <me@host> now", "Ask <me@host> now"),
        ("See [words](<https://example.com/a>) now", "See [words](https://example.com/a) now"),
        ("one<br>two<br/>three<br />four", "one\ntwo\nthree\nfour"),
        ("Run `a <name> \\<b` now", "Run a <name> \\<b now"),
        ("Run `a <name>\nand \\<b` now", "Run a <name> and \\<b now"),
        ("```\na <name> \\<b\n```", "a <name> \\<b"),
    ],
    ids=[
        "words",
        "heading",
        "list_item",
        "table",
        "backslash",
        "bare_address",
        "https",
        "http",
        "mailto",
        "email",
        "email_without_a_dot",
        "address_of_a_link",
        "line_breaks",
        "backticks",
        "backticks_on_two_lines",
        "fence",
    ],
)
def test_create_keeps_each_angle_bracket_that_is_no_markdown(create, markdown, expected) -> None:
    doc, _ = create(f"{markdown}\n")
    words = _words(doc)
    # How the two lines of code are joined isn't promised.
    assert expected in (words, words.replace("\nand", " and")), words


def test_the_numbers_of_a_list_stay_when_create_gives_the_other_lists_its_bullets(google, create) -> None:
    kinds = {"one": "number of a second list", "two": "number of a second list", "dashed": "dash"}

    def make_the_lists() -> None:
        """What Google makes of a list in Markdown, which the fake leaves as text."""
        google.after_write = None
        (doc,) = google.docs.values()
        for words, kind in kinds.items():
            (*_, end) = google.text("x\n", bullet=kind)
            doc.tokens[doc.find(words)[1]].update(bullet=end["bullet"], paragraph_style=end["paragraph_style"])

    google.after_write = make_the_lists
    doc, _ = create("one\nBetween.\ntwo\ndashed\n")
    assert [line for line in doc.lines() if line[1]] == [("number", "one"), ("text", "Between."), ("number", "two"), ("bullet", "dashed")]
    assert doc.lists()["one"] == doc.lists()["two"] == "kix.second"


@pytest.mark.parametrize(
    ("markdown", "expected", "bold"),
    [
        ("See <b>**bold**</b> now", "See <b>bold</b> now", "bold"),
        ("See <!-- note **two** --> now", "See <!-- note two --> now", "two"),
    ],
    ids=["tag", "comment"],
)
def test_markdown_between_tags_and_in_a_comment_works_in_create(create, markdown, expected, bold) -> None:
    doc, _ = create(f"{markdown}\n")
    assert _words(doc) == expected and _bold(doc).strip("|") == bold, doc.view()
