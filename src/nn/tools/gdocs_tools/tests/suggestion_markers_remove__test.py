"""remove_suggestion_markers gives the text of nn-gdocs read as it stands without its pending suggestions."""

from __future__ import annotations

import pytest

from nn.tools.gdocs_tools.suggestion_markers_remove import remove_suggestion_markers


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Keep[+SUGGESTED_INS: new words] this.", "Keep this."),
        ("Keep [-SUGGESTED_DEL:these words] too.", "Keep these words too."),
        ("See [-SUGGESTED_LINK:the page].", "See the page."),
        ("See [+SUGGESTED_LINK:[the page](https://example.com/a)].", "See the page."),
        ("Is [-SUGGESTED_DEL:old][+SUGGESTED_INS:new] now.\nAnd [-SUGGESTED_DEL:more].", "Is old now.\nAnd more."),
        ("A [link](https://example.com/a) and [brackets] stay.", "A [link](https://example.com/a) and [brackets] stay."),
    ],
    ids=["insertion", "deletion", "link_taken_off", "new_link", "several", "no_marker"],
)
def test_the_text_reads_as_before_the_suggestions(text, expected) -> None:
    assert remove_suggestion_markers(text) == f"{expected}\n"
    assert remove_suggestion_markers(f"{text}\n") == f"{expected}\n"


def test_brackets_inside_a_marker_do_not_end_it() -> None:
    text = "A[+SUGGESTED_INS: [[NN Glossary]] and [x]] b [-SUGGESTED_DEL:item [1] of [[tools__contract]]] c."
    assert remove_suggestion_markers(text) == "A b item [1] of [[tools__contract]] c.\n"
