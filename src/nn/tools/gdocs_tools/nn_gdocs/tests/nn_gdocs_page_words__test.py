"""tools__contract, section 4: page_words and page_growth, which tell a caller how many words its change added to a page, and whether the page is long."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

HEADER, SUGGEST_HEADER = "Owner: x · #edit\n", "Owner: x · #suggest\n"
SECOND_ID = "SecondDoc_abcdefghijklmnopqrstuvwxyz"
FIELDS = {"page_words", "page_growth"}


@pytest.fixture
def words_of(google, run_command) -> Callable[..., int]:
    """The number of words in the text that read gives, with pending suggestions applied, or in the part of it from ``start`` on."""

    def count(doc_id: str = google.doc_id, start: str = "") -> int:
        text = run_command("read", doc_id, "--pending_suggestions", "apply").out["text"]
        return len(text[text.index(start) :].split())

    return count


# The numbers. Each case is the doc's header, the change, and the added and removed words of each doc that it changes.

TWO_LINES = ["--find", "Two three four.", "--replace", "- alpha beta\n# gamma"]  # each mark counts as a word
CHANGES = [
    {"op": "replace", "find": "Two three four.", "text": "Two three."},
    {"op": "replace", "find": "absent", "text": "not found, so not counted"},
    {"op": "comment", "find": "End of page.", "text": "Is this still so?"},
    {"op": "table_cell_set", "row_key": "one", "column": "State", "text": "new"},
    {"op": "table_row_insert", "find": "Name", "cells": ["three", "fresh words"]},
    {"op": "table_row_delete", "row_key": "two"},
]


def _run(*argv: str) -> Callable[[SimpleNamespace], dict[str, Any]]:
    return lambda use: use.command(argv[0], use.doc_id, *argv[1:]).out


def _change_list(use: SimpleNamespace) -> dict[str, Any]:
    """The change list, after a dry run that must give the same numbers."""
    dry, out = (use.tool("gdocs_doc_change_list_apply", doc_id_or_url=use.doc_id, changes=CHANGES, dry_run=is_dry) for is_dry in (True, False))
    assert dry["dry_run"] is True and dry["page_words"] == out["page_words"], (dry, out)
    return out


def _two_docs(use: SimpleNamespace) -> dict[str, Any]:
    more = [{"op": "append", "text": "\nshort"}, {"op": "append", "doc": SECOND_ID, "text": "\n" + "new " * 30}]
    return use.tool("gdocs_doc_change_list_apply", doc_id_or_url=use.doc_id, changes=more)


def _draft(use: SimpleNamespace) -> dict[str, Any]:
    file = Path(use.command("doc_draft_save", use.doc_id, "--dir", str(use.folder)).out["draft"])
    text = file.read_text(encoding="utf-8")
    for old, new in (("Two three four.", "Two three four and five."), ("This line goes away.\n", ""), ("End of page.", "End of page.\nOne more line is here.")):
        assert text.count(old) == 1, (old, text)
        text = text.replace(old, new)
    file.write_text(text, encoding="utf-8")
    return use.command("doc_draft_apply", str(file)).out


BELOW_THE_LINE = "First words."  # where the text below the horizontal line starts
NUMBERS = {
    "edit-replace": (HEADER, _run("edit-replace", *TWO_LINES), (5, 3)),
    "edit-replace_beside_a_suggestion": (SUGGEST_HEADER, _run("edit-replace", *TWO_LINES), (5, 3)),
    "suggest-replace": (HEADER, _run("suggest-replace", *TWO_LINES), (5, 3)),
    "edit-append": (HEADER, _run("edit-append", "--text", "\nfour more words here"), (4, 0)),
    "edit-insert": (HEADER, _run("edit-insert", "--after", "Two three four.", "--text", " Five six."), (2, 0)),
    "suggest-insert": (
        HEADER,
        lambda use: use.tool("gdocs_suggest_insert", doc_id_or_url=use.doc_id, after="Two three four.", text=" Five six seven."),
        (3, 0),
    ),
    "edit-replace-all": (HEADER, _run("edit-replace-all", "--text", "All of it is new.", "--expected-revision-id", "rev-1"), (5, BELOW_THE_LINE)),
    "change_list": (HEADER, _change_list, (2 + 1 + 3, 3 + 2 + 3)),
    "two_docs": (HEADER, _two_docs, (1, 0), (30, 0)),
    "draft": (HEADER, _draft, (2 - 4 + 5, None)),  # only what was added on balance is promised
}


@pytest.mark.parametrize("case", NUMBERS)
def test_page_words_counts_the_words_that_a_change_adds_and_removes(google, run_command, run_mcp_tool, words_of, tmp_path, case) -> None:
    header, change, *numbers = NUMBERS[case]
    doc = google.add(
        google.text(header),
        google.horizontal_line(),
        google.text("First words.\nTwo three four.\nThis line goes away.\n"),
        google.table(["Name", "State"], ["one", "old state"], ["two", "gone now"]),
        google.text("End of page.\n"),
    )
    if header == SUGGEST_HEADER:
        end = doc.find("End of page.")[1]
        doc.tokens[end:end] = google.text(" An older suggestion.", inserted_by="suggest.a")
        doc.add_thread("suggestion", "suggest.a", "The user")
        google.add_tab(doc, google.text("Words of another tab.\n"))
    google.add(google.text(HEADER + "word " * 1_600 + "\n"), doc_id=SECOND_ID)
    before = {doc_id: words_of(doc_id) for doc_id in (google.doc_id, SECOND_ID)}
    (added, removed), *more_numbers = numbers
    if removed == BELOW_THE_LINE:
        removed = words_of(start=BELOW_THE_LINE)

    out = change(SimpleNamespace(command=run_command, tool=run_mcp_tool, doc_id=google.doc_id, folder=tmp_path / "draft"))
    if more_numbers:
        assert not FIELDS & out.keys(), out
        entries = {entry["document_id"]: entry for entry in out["docs"]}
        ((more_added, more_removed),) = more_numbers
        now = before[SECOND_ID] + more_added - more_removed
        assert entries[SECOND_ID]["page_words"] == {"added": more_added, "removed": more_removed, "now": now} and entries[SECOND_ID]["page_growth"], out
        out = entries[google.doc_id]
    page_words = out["page_words"]
    if removed is None:
        assert page_words["added"] - page_words["removed"] == added, out
        added, removed = page_words["added"], page_words["removed"]
    assert page_words == {"added": added, "removed": removed, "now": before[google.doc_id] + added - removed} and "page_growth" not in out, out


# When the fields are there. Each case is the page, the words that a replacement adds and removes (or the arguments of another change), and the fields.

LINE = " ".join(f"old{number}" for number in range(40))  # a replacement takes its first words
SAME_TEXT = {"find": "old0 old1", "replace": "old0 old1"}
NO_WORDS = [{"op": "comment", "find": "old0 old1", "text": "Is this still so?"}, {"op": "paragraph_kind_set", "find": "old0 old1", "kind": "h2"}]
LONG = {"words": 2_000}
WHEN = {
    "now_1500": ({"words": 1_480}, (25, 5), {"page_words"}),
    "now_1501": ({"words": 1_481}, (25, 5), FIELDS),
    "20_more": (LONG, (25, 5), FIELDS),
    "19_more": (LONG, (24, 5), {"page_words"}),
    "fewer": (LONG, (1, 31), {"page_words"}),
    **{
        title: (LONG | {"title": title}, (31, 1), set())
        for title in ("NN_glossary", "some__list", "some__glossary", "some__contract", "some__test_plan", "some__messages")
    },
    "no_header": (LONG | {"header": "Some words.\n"}, (31, 1), set()),
    "header_without_a_tag": (LONG | {"header": "Parent: some_page\n"}, (31, 1), FIELDS),
    "same_text": (LONG, SAME_TEXT, set()),
    "no_words": (LONG, NO_WORDS, set()),
}


@pytest.mark.parametrize("case", WHEN)
def test_page_growth_is_there_when_a_long_page_grew_and_neither_field_without_changed_words_or_on_a_page_that_grows_by_nature(
    google, run_command, run_mcp_tool, words_of, case
) -> None:
    page, change, fields = WHEN[case]
    title, header = page.get("title", "some_page"), page.get("header", HEADER)
    google.add(google.text(f"{header}{LINE}\n"), title=title)
    filler = "word " * (page["words"] - words_of())
    google.add(google.text(f"{header}{LINE}\n{filler}\n"), title=title)
    assert words_of() == page["words"]

    if isinstance(change, list):
        out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=change)
        assert out["output_state"] == "applied" and not FIELDS & out.keys(), out
        return
    added, removed = change if isinstance(change, tuple) else (0, 0)
    words = {"find": " ".join(LINE.split()[:removed]), "replace": " ".join(["new"] * added)} if removed else change
    dry = run_mcp_tool("gdocs_edit_replace", doc_id_or_url=google.doc_id, **words, dry_run=True)
    result = run_command("edit-replace", google.doc_id, "--find", words["find"], "--replace", words["replace"])
    assert (result.state, result.exit_code) == ("ok", 0), result
    for out in (dry, result.out):
        assert FIELDS & out.keys() == fields, out
        now = page["words"] + added - removed
        if "page_words" in fields:
            assert out["page_words"] == {"added": added, "removed": removed, "now": now}, out
        if "page_growth" in fields:
            assert {str(added), str(removed), str(now)} <= set(re.findall(r"\d+", out["page_growth"])), out
