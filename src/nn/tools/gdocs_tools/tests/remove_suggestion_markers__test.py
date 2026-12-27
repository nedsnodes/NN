"""remove_suggestion_markers gives the text of nn-gdocs read as it stands without its pending suggestions."""

from __future__ import annotations

import pytest

from nn.tools.gdocs_tools.remove_suggestion_markers import remove_suggestion_markers


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Keep[+SUGGESTED_INS: new words] this.", "Keep this."),
        ("Keep [-SUGGESTED_DEL:these words] too.", "Keep these words too."),
        ("See [-SUGGESTED_LINK:the page].", "See the page."),
        ("See [+SUGGESTED_LINK:[the page](https://example.com/a)].", "See the page."),
        ("Is [-SUGGESTED_DEL:old][+SUGGESTED_INS:new] now.\nAnd [-SUGGESTED_DEL:more].", "Is old now.\nAnd more."),
        ("A [link](https://example.com/a) and [brackets] stay.", "A [link](https://example.com/a) and [brackets] stay."),
        ("1. one\n2. [+SUGGESTED_INS:two]\n3. three", "1. one\n\n3. three"),
        ("- a\n- [+SUGGESTED_INS:b][+SUGGESTED_INS: c]\n- d", "- a\n\n- d"),
        ("- a\n- [+SUGGESTED_INS:new ]old\n2. two[+SUGGESTED_INS: more]", "- a\n- old\n2. two"),
    ],
    ids=[
        *("insertion", "deletion", "link_taken_off", "new_link", "several", "no_marker"),
        *("whole_numbered_item", "whole_bullet_of_two_insertions", "items_with_other_words"),
    ],
)
def test_the_text_reads_as_before_the_suggestions(text, expected) -> None:
    assert remove_suggestion_markers(text) == f"{expected}\n"
    assert remove_suggestion_markers(f"{text}\n") == f"{expected}\n"


def test_brackets_inside_a_marker_do_not_end_it() -> None:
    text = "A[+SUGGESTED_INS: [[NN Glossary]] and [x]] b [-SUGGESTED_DEL:item [1] of [[tools__contract]]] c."
    assert remove_suggestion_markers(text) == "A b item [1] of [[tools__contract]] c.\n"
