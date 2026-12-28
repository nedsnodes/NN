"""tools__contract, sections 2, 4, 7, 8 and 9: names of NN docs in new text become links, which names stay plain text, the kept list of titles, the short
form [[TITLE]] of such a link, in new text, in text to find and in a read, and link_doc_names, which links the names in the text that a doc already has.

In the expected text of these tests, <TITLE> stands for a link to the doc with that title.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

OWN_TITLE = "NN own page"  # the title of the doc being changed
TWIN = "twin__page"
TITLES = {
    "IdContract_0123456789-abcdefghijklmnopqrstuv": "tools__contract",
    "IdGlossary_0123456789-abcdefghijklmnopqrstuv": "NN Glossary",
    "IdLonger_0123456789-abcdefghijklmnopqrstuvwx": "NN Glossary Words",
    "IdMarks_0123456789-abcdefghijklmnopqrstuvwxy": "NN rules (v1.2)",
    "IdSingle_0123456789-abcdefghijklmnopqrstuvwx": "Meeting notes",
    "IdNoSpace_0123456789-abcdefghijklmnopqrstuvw": "NNotes",
    "IdTwinOne_0123456789-abcdefghijklmnopqrstuvw": TWIN,
    "IdTwinTwo_0123456789-abcdefghijklmnopqrstuvw": TWIN,
}
OTHER = "https://example.com/old"
CONTROL = "NN Glossary"  # a name that must become a link beside one that must not


def address(doc_id: str) -> str:
    return f"https://docs.google.com/document/d/{doc_id}/edit"


def real(expected: str) -> str:
    """The expected text with each <TITLE> as doc.view() shows a link."""
    by_title = {title: doc_id for doc_id, title in TITLES.items()}
    return re.sub(r"<([^<>]+)>", lambda found: f"[{found[1]}]({address(by_title[found[1]])})", expected)


def keep_titles(google, titles: dict[str, str], *, age: timedelta = timedelta(minutes=10)) -> Path:
    """Write the kept list of titles, as section 9 describes it."""
    kept = Path.home() / ".local/state/nn-gdocs/doc-titles" / f"{google.nn_folder_id}.json"
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps({"saved_at": (datetime.now(UTC) - age).strftime("%Y-%m-%dT%H:%M:%SZ"), "docs": titles}))
    return kept


@pytest.fixture
def titles(google, monkeypatch) -> None:
    """The NN folder is set, and its titles are in the kept list."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    keep_titles(google, {**TITLES, google.doc_id: OWN_TITLE})


@pytest.fixture
def run_ok(google, run_command):
    """Run a command on the doc, and check that its state is ok."""

    def run(name: str, *argv: str) -> dict:
        result = run_command(name, google.doc_id, *argv)
        assert result.state == "ok", result
        return result.out

    return run


@pytest.fixture
def apply(google, run_mcp_tool):
    """Apply a doc_change_list to the doc, and check that every change was found in the doc afterwards."""

    def run(*changes: dict, **options) -> dict:
        out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes), **options)
        assert out.get("output_state") == "applied", out
        return out

    return run


def style_words(doc, words: str, **style) -> None:
    """Give the first such words in the doc this text style."""
    units = [token.get("unit", "") for token in doc.tokens]
    start = next(i for i in range(len(units)) if "".join(units[i : i + len(words)]) == words)
    for token in doc.tokens[start : start + len(words)]:
        token["text_style"] = token["text_style"] | style


# Every command that writes new text into a doc.

NEW = "tools__contract, or NN Glossary."
COMMANDS = {
    "edit-replace": ({"find": "old", "replace": NEW}, "🎉 Start <tools__contract>, or <NN Glossary>. end.\n"),
    "suggest-replace": ({"find": "old", "replace": NEW}, "🎉 Start <tools__contract>, or <NN Glossary>. end.\n"),
    "edit-insert": ({"after": "old", "text": f" {NEW}"}, "🎉 Start old <tools__contract>, or <NN Glossary>. end.\n"),
    "suggest-insert": ({"after": "old", "text": f" {NEW}"}, "🎉 Start old <tools__contract>, or <NN Glossary>. end.\n"),
    "edit-append": ({"text": f" {NEW}"}, "🎉 Start old end. <tools__contract>, or <NN Glossary>.\n"),
    "edit-replace-all": ({"text": NEW, "expected-revision-id": "rev-1"}, "<tools__contract>, or <NN Glossary>.\n"),
}
each_command = pytest.mark.parametrize("name", COMMANDS)


def _argv(options: dict[str, str]) -> list[str]:
    return [part for key, value in options.items() for part in (f"--{key}", value)]


@pytest.fixture(params=["command", "mcp"])
def write(request, google, run_command, run_mcp_tool):
    """Run one of COMMANDS on the doc, as the command or as the MCP tool."""

    def run(name: str, new: str = NEW) -> dict:
        options = {key: value.replace(NEW, new) for key, value in COMMANDS[name][0].items()}
        if request.param == "command":
            return run_command(name, google.doc_id, *_argv(options)).out
        tool = "gdocs_overwrite_body_below_rule" if name == "edit-replace-all" else f"gdocs_{name.replace('-', '_')}"
        return run_mcp_tool(tool, doc_id_or_url=google.doc_id, **{key.replace("-", "_"): value for key, value in options.items()})

    return run


@each_command
def test_names_in_new_text_become_links(google, titles, write, name) -> None:
    old = "🎉 Start old end.\n"
    doc = google.add(google.text(old), title=OWN_TITLE)
    out = write(name)
    assert out.get("output_state") == "ok" and doc.view() == real(COMMANDS[name][1]), out
    assert out["warnings"] == []
    if name.startswith("suggest"):
        assert out["write_mode"] == "SUGGEST" and doc.view(accepted=False) == old


@pytest.mark.parametrize(
    ("name", "argv", "expected"),
    [
        ("edit-replace", ["--find", "old", "--replace", NEW], "Start <tools__contract>, or <NN Glossary>. end.\n"),
        ("edit-append", ["--text", f" {NEW}", "--suggest"], "Start old end. <tools__contract>, or <NN Glossary>.\n"),
    ],
    ids=["replace", "append_suggest"],
)
def test_the_link_is_part_of_the_suggestion(google, titles, run_ok, name, argv, expected) -> None:
    header, old = "Owner: x · #suggest\n", "Start old end.\n"
    doc = google.add(google.text(header + old), title=OWN_TITLE)
    out = run_ok(name, *argv)
    assert out["write_mode"] == "SUGGEST"
    assert doc.view() == header + real(expected) and doc.view(accepted=False) == header + old


CHANGES = {
    "replace": ({"op": "replace", "find": "old", "text": NEW}, "old", "<tools__contract>, or <NN Glossary>."),
    "insert_after": ({"op": "insert_after", "find": "old", "text": f" {NEW}"}, "old", "old <tools__contract>, or <NN Glossary>."),
    "append": ({"op": "append", "text": f" {NEW}"}, "End.", "End. <tools__contract>, or <NN Glossary>."),
    "table_row_insert": ({"op": "table_row_insert", "find": "one", "cells": ["two", NEW]}, "first\n", "first\ntwo\n<tools__contract>, or <NN Glossary>.\n"),
    "table_cell_set": ({"op": "table_cell_set", "row_key": "one", "column": "Meaning", "text": NEW}, "first", "<tools__contract>, or <NN Glossary>."),
}


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", "Owner: x · #suggest\n"], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("ops", [["insert_after"], list(CHANGES)], ids=["insert_after", "all"])
def test_names_in_a_doc_change_list_become_links(google, titles, apply, ops, header) -> None:
    doc = google.add(google.text(header + "🎉 Start old end.\n"), google.table(["Name", "Meaning"], ["one", "first"]), google.text("End.\n"), title=OWN_TITLE)
    before = expected = doc.view()
    for op in ops if ops != list(CHANGES) else ["replace", "append", "table_row_insert", "table_cell_set"]:  # a second change of the same words overlaps
        _, old, new = CHANGES[op]
        expected = expected.replace(old, new)
    out = apply(*(CHANGES[op][0] for op in ops if len(ops) == 1 or op != "insert_after"))
    assert doc.view() == real(expected) and out["warnings"] == []
    assert doc.view(accepted=False) == (before if "#suggest" in header else doc.view())


def test_a_dry_run_has_warnings_and_writes_nothing(google, titles, run_ok) -> None:
    doc = google.add(google.text("🎉 Start old end.\n"), title=OWN_TITLE)
    before = doc.snapshot()
    out = run_ok("edit-append", *_argv(COMMANDS["edit-append"][0]), "--dry-run")
    assert doc.snapshot() == before and out["changed"] is True and out["warnings"] == []


def test_names_in_headings_bullets_and_several_lines_become_links(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", "\n# About tools__contract\n- 🙂 NN Glossary\nNN Glossary tools__contract tools__contract")
    assert doc.view() == real("Text.\nAbout <tools__contract>\n🙂 <NN Glossary>\n<NN Glossary> <tools__contract> <tools__contract>\n")
    kinds = [kind for kind, _ in doc.lines()]
    assert kinds == ["text", "h1", "bullet", "text"]


# The old lines, and the new ones. A line that stays the same isn't new text.
SEVERAL_LINES = {
    "as_many_lines": (
        "one\nHas tools__contract\nthree",
        "tools__contract 1\nHas tools__contract\n3 NN Glossary",
        "<tools__contract> 1\nHas tools__contract\n3 <NN Glossary>",
    ),
    "another_number_of_lines": (
        "one\ntwo\nthree",
        "tools__contract\nnew NN Glossary\nx\ny NN Glossary",
        "<tools__contract>\nnew <NN Glossary>\nx\ny <NN Glossary>",
    ),
}


@pytest.mark.parametrize("name", ["edit-replace", "suggest-replace"])
@pytest.mark.parametrize(("old", "new", "expected"), SEVERAL_LINES.values(), ids=SEVERAL_LINES)
def test_names_in_the_new_lines_of_a_replacement_over_several_paragraphs_become_links(google, titles, run_ok, name, old, new, expected) -> None:
    doc = google.add(google.text(f"Above.\n{old}\nEnd.\n"), title=OWN_TITLE)
    out = run_ok(name, "--find", old, "--replace", new)
    assert doc.view() == real(f"Above.\n{expected}\nEnd.\n") and out["warnings"] == [], out
    assert name == "edit-replace" or doc.view(accepted=False) == f"Above.\n{old}\nEnd.\n"


def test_a_name_in_a_later_tab_becomes_a_link_there(google, titles, run_ok) -> None:
    doc = google.add(google.text("A first tab with some words.\n"), title=OWN_TITLE)
    google.add_tab(doc, google.text("Text.\n"))
    first = doc.view()
    run_ok("edit-insert", "--after", "Text", "--text", " of tools__contract", "--tab", "Second")
    assert dataclasses.replace(doc, tabs=[doc.tabs[1]]).view() == real("Text of <tools__contract>.\n") and doc.view() == first


# Which names count, and which stay plain text.


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        ("NN Glossary, NN Glossary Words, NN Glossary", "<NN Glossary>, <NN Glossary Words>, <NN Glossary>"),
        ("Tools__contract, nn Glossary", "Tools__contract, nn Glossary"),
        ("Meeting notes, NNotes", "Meeting notes, NNotes"),
    ],
    ids=["longer_and_shorter", "letter_case", "titles_that_do_not_count"],
)
def test_only_exact_titles_that_count_become_links(google, titles, run_ok, new, expected) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", f" {new} and {CONTROL}.")
    assert doc.view() == real(f"Text. {expected} and <{CONTROL}>.\n") and out["warnings"] == []


def test_a_shorter_title_stays_plain_inside_a_longer_one_that_does(google, titles, run_ok) -> None:
    keep_titles(google, {**TITLES, google.doc_id: "NN Glossary Words"})
    doc = google.add(google.text("Text.\n"), title="NN Glossary Words")
    run_ok("edit-append", "--text", f" NN Glossary Words and {CONTROL}.")
    assert doc.view() == real(f"Text. NN Glossary Words and <{CONTROL}>.\n")


@pytest.mark.parametrize("before", ["a", "/", "."])
def test_a_name_directly_after_such_a_character_stays_plain(google, titles, run_ok, before) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", f" See {before}tools__contract and {CONTROL}.")
    assert doc.view() == real(f"Text. See {before}tools__contract and <{CONTROL}>.\n")


@pytest.mark.parametrize("after", ["a", "-", ".md", "](notes.md)"])
def test_a_name_directly_before_such_a_character_stays_plain(google, titles, run_ok, after) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    before = "[" if after.startswith("]") else ""
    run_ok("edit-append", "--text", f" See {before}tools__contract{after} and {CONTROL}.")
    assert doc.view() == real(f"Text. See {before}tools__contract{after} and <{CONTROL}>.\n")


@pytest.mark.parametrize(("before", "after"), [("(", ")"), ("**", "**"), ("🙂", "."), ("", "'s")], ids=["round", "stars", "emoji", "apostrophe"])
def test_a_name_beside_other_marks_becomes_a_link(google, titles, run_ok, before, after) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", f" See {before}tools__contract{after}")
    assert doc.view() == real(f"Text. See {before}<tools__contract>{after}\n")


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        (f"[all of tools__contract here]({OTHER})", None),
        ("`cat tools__contract`", None),
        ("```\ntools__contract\n```", None),
        ("`a` tools__contract `b`", "`a` <tools__contract> `b`"),
        ("https://example.com/search?q=path:tools__contract", None),
    ],
    ids=[
        "linked_already",
        "backticks",
        "backtick_block",
        "between_two_codes",
        "end_of_address",
    ],
)
def test_names_in_code_and_in_other_links_stay_plain(google, titles, run_ok, new, expected) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", f"\n{new}\nThen {CONTROL}.")
    assert doc.view() == real(f"Text.\n{expected or new}\nThen <{CONTROL}>.\n")


@pytest.mark.parametrize(
    ("old", "after", "new", "expected"),
    [
        ("Run src/ now.\n", "src/", f"tools__contract or {CONTROL}", f"Run src/tools__contract or <{CONTROL}> now.\n"),
        ("Run .md now.\n", "Run ", f"{CONTROL} or tools__contract", f"Run <{CONTROL}> or tools__contract.md now.\n"),
    ],
    ids=["slash_before", "ending_after"],
)
def test_text_already_in_the_paragraph_counts(google, titles, run_ok, old, after, new, expected) -> None:
    doc = google.add(google.text(old), title=OWN_TITLE)
    run_ok("edit-insert", "--after", after, "--text", new)
    assert doc.view() == real(expected)


@pytest.mark.parametrize(("code", "expected"), [("wo", "Use <tools__contract> now.\n"), ("rd", "Use tools__contract now.\n")], ids=["first_half", "last_half"])
def test_a_replacement_takes_the_font_of_the_old_texts_last_character(google, titles, replace, code, expected) -> None:
    doc = google.add(google.text("Use word now.\nEnd.\n"), title=OWN_TITLE)
    style_words(doc, code, weightedFontFamily={"fontFamily": "Courier New"})
    replace("word", "tools__contract")
    replace("End", CONTROL)
    assert doc.view() == real(f"{expected}<{CONTROL}>.\n")


def test_a_name_that_replaces_monospaced_text_stays_plain(google, titles, run_ok) -> None:
    doc = google.add(google.text("uv sync old now\n", font="Courier New"), google.text("End.\n"), title=OWN_TITLE)
    run_ok("edit-replace", "--find", "old", "--replace", "tools__contract")
    run_ok("edit-append", "--text", f" {CONTROL}")
    assert doc.view() == real(f"uv sync tools__contract now\nEnd. <{CONTROL}>\n")


# New text in place of code. "$ " marks a line in a monospaced font, in the old and in the wanted text. Each has: how the change is made, the old lines, the
# text to find in them, the new text, the lines after it, and what a warning says of the font: that it was kept or dropped, or None without one.
# "dropped in LINE" also checks that the warning names LINE. "unchecked" instead checks only the words and the kinds of the lines.
# Where a case is about the kinds of the lines, "* ", "  * ", "1* " and "# " mark each item, nested item, numbered item and heading in the lines after it.
IN_PLACE_OF_CODE = {
    "item": ("edit", "$ old", "old", "- tools__contract", "<tools__contract>", "dropped"),
    "heading": ("suggest", "$ old", "old", "# tools__contract", "<tools__contract>", "dropped"),
    "numbered_item": ("change_list", "$ old", "old", "1. tools__contract", "<tools__contract>", "dropped"),
    "plain_line_above_an_item": ("change_list", "$ old\n$ low", "old\nlow", "NN Glossary\n- tools__contract", "<NN Glossary>\n<tools__contract>", "dropped"),
    "same_line_above_an_item": ("suggest", "$ same\n$ old", "same\nold", "same\n- tools__contract", "$ same\n<tools__contract>", "dropped"),
    "plain_line": ("edit", "$ old", "old", "cat tools__contract", "$ cat tools__contract", None),
    "item_in_place_of_an_item": ("suggest", "- $ old", "old", "- tools__contract", "$ tools__contract", None),
    "heading_in_place_of_a_heading": ("change_list", "# $ old", "old", "## tools__contract", "$ tools__contract", None),
    "between_old_fences": ("edit", "$ ```\n$ old\n$ ```", "old", "- tools__contract", "$ ```\n$ - tools__contract\n$ ```", None),
    "between_new_fences": ("suggest", "$ old", "old", "```\n- tools__contract\n```", "$ ```\n$ - tools__contract\n$ ```", None),
    "more_plain_lines": ("change_list", "$ old", "old", "cat tools__contract\nls", "$ cat tools__contract\n$ ls", "kept"),
    "more_plain_lines_below_an_item": ("edit", "- first\n$ old", "old", "cat tools__contract\nls", "first\n$ cat tools__contract\n$ ls", "kept"),
    "lines_that_end_with_the_line_break": ("edit", "$ old\nplain", "old\n", "a\nb\n", "$ a\n$ b\nplain", "kept"),
    "new_fences_between_an_item_and_a_heading": ("edit", "$ old", "old", "- x\n```\n- code\n```\n# y", "x\n$ ```\n$ - code\n$ ```\ny", "dropped"),
    "headings_in_place_of_a_heading_and_code": (
        "edit",
        "# Usage\n$ run it",
        "Usage\nrun it",
        "# How to use it\n### Do tools__contract",
        "How to use it\nDo <tools__contract>",
        "dropped",
    ),
    "more_lines_in_place_of_an_item_and_code": (
        "edit",
        "- Run:\n$ run it",
        "Run:\nrun it",
        "- Run this:\ncat tools__contract\nls",
        "* Run this:\n$ cat tools__contract\n$ ls",
        "kept",
    ),
    "more_lines_in_place_of_the_first_item": (
        "edit",
        "- $ alpha\n- $ bravo",
        "- alpha\n- bravo",
        "One.\nTwo.\n- bravo",
        "* $ One.\n$ Two.\n* $ bravo",
        "kept",
    ),
    "line_break_included_in_place_of_an_item": ("edit", "- $ run a\nplain", "run a\n", "run b\nPlain\n", "* $ run b\nPlain\nplain", "dropped in Plain"),
    "same_linked_item_above_a_heading": (
        "edit",
        "1. $ uv <tools__contract>\n$ uv lock",
        "1. uv tools__contract\nuv lock",
        "1. uv tools__contract\n# Next\nSome text",
        "1* uv <tools__contract>\n# Next\nSome text",
        "dropped",
    ),
    "same_linked_item_above_plain_lines": (
        "edit",
        "1. $ uv <tools__contract>\n$ uv lock",
        "1. uv tools__contract\nuv lock",
        "1. uv tools__contract\nx\ny",
        "1* $ uv tools__contract\n$ x\n$ y",
        "kept",
    ),
    "item_in_place_of_a_whole_block": ("edit", "$ ```\n$ code\n$ ```", "```\ncode\n```", "- it tools__contract", "* it <tools__contract>", "dropped"),
    "item_in_place_of_a_line_and_an_empty_one": ("edit", "$ old\n$ ", "old\n", "- see tools__contract", "* see <tools__contract>", "dropped"),
    "line_and_item_in_place_of_a_line_and_an_empty_one": (
        "edit",
        "$ old\n$ ",
        "old\n",
        "new\n- see tools__contract",
        "new\n* see <tools__contract>",
        "dropped",
    ),
    "more_lines_in_place_of_a_heading_below_a_line_that_stays": (
        "edit",
        "plain\n# $ alpha",
        "plain\nalpha",
        "plain\nOne.\nTwo.",
        "plain\nOne.\n# Two.",
        "unchecked",
    ),
    "one_line_in_place_of_a_line_and_an_item": ("edit", "$ alpha\n- $ bravo\nplain", "alpha\n- bravo\n", "One.\n", "One.\nplain", "unchecked"),
    "more_lines_below_a_line_that_stays": ("change_list", "$ same\n$ old", "same\nold", "same\nOne.\nTwo.", "$ same\n$ One.\n$ Two.", "kept"),
    "line_added_between_an_item_that_stays_and_a_nested_one": (
        "edit",
        "- $ first cmd\n  - $ inner cmd",
        "first cmd\ninner cmd",
        "first cmd\nmiddle one\ninner two",
        "* $ first cmd\n* $ middle one\n  * $ inner two",
        "kept",
    ),
    "item_added_between_two_lines_that_stay": (
        "edit",
        "$ uv sync\n$ uv lock",
        "uv sync\nuv lock",
        "uv sync\n- Run it\nuv lock",
        "$ uv sync\n* $ Run it\n$ uv lock",
        "kept",
    ),
    "draft_item_with_the_old_words": ("draft", "$ old", "old", "- old tools__contract", "old <tools__contract>", "dropped"),
    "suggested_draft_item_with_the_old_words": ("suggested_draft", "$ old", "old", "- old tools__contract", "old <tools__contract>", "dropped"),
    "draft_item_below_a_changed_ordinary_line": (
        "draft",
        "$ run it\nN is how many calls.",
        "run it\nN is how many calls.",
        "run it tools__contract\nN is how many calls count.\n- see it",
        "$ run it tools__contract\nN is how many calls count.\n* see it",
        None,
    ),
    "draft_item_below_a_line_that_gets_a_mark": (
        "draft",
        "$ run it\nN is how many calls.",
        "run it\nN is how many calls.",
        "run it tools__contract\n- N is how many calls.\n- see it",
        "$ run it tools__contract\n* N is how many calls.\n* see it",
        None,
    ),
    "draft_neighbors": ("draft", "$ old\n$ low", "old\nlow", "- tools__contract\nlow NN Glossary", "<tools__contract>\nlow <NN Glossary>", "dropped"),
    "draft_same_line_between": (
        "draft",
        "$ old\n$ same\n$ low",
        "old\nsame\nlow",
        "- tools__contract\nsame\nlow NN Glossary",
        "<tools__contract>\n$ same\n$ low NN Glossary",
        "dropped",
    ),
    "draft_only_a_mark": ("draft", "$ old", "old", "- old", "$ old", None),
    "draft_only_a_heading_mark": ("draft", "$ old", "old", "# old", "$ old", None),
    "draft_only_a_mark_above": ("draft", "$ old\n$ low", "old\nlow", "- old\nlow NN Glossary", "$ old\n$ low NN Glossary", None),
    "draft_item_added": ("draft", "$ old", "old", "old\n- new", "$ old\n$ new", None),
    "draft_number_added": ("draft", "$ old", "old", "1. old", "$ 1. old", None),
    "draft_more_lines_with_items": (
        "draft",
        "$ old",
        "old",
        "Some words.\n- tools__contract\n- more",
        "Some words.\n<tools__contract>\nmore",
        "dropped",
    ),
    "draft_typed_mark": ("draft", "$ # old", "# old", "# new tools__contract", "$ # new tools__contract", None),
    "suggested_draft_item_above_a_typed_number": (
        "suggested_draft",
        "$ old\n$ low",
        "old\nlow",
        "- new\n1. tools__contract",
        "new\n1. <tools__contract>",
        "dropped",
    ),
    "suggested_draft_item_above_a_line_with_some_of_the_old_words": (
        "suggested_draft",
        "$ run it alpha now",
        "run it alpha now",
        "- step one\nrun it alpha later",
        "step one\nrun it alpha later",
        "dropped",
    ),
    "suggested_draft_item_below_a_line_that_gets_a_word": (
        "suggested_draft",
        "$ run it alpha now",
        "run it alpha now",
        "run it alpha now later\n- step one",
        "run it alpha now later\nstep one",
        "dropped",
    ),
    "draft_item_above_googles_code_block": (
        "draft",
        "$ uv sync\n$ \ue907run it\n$ cd x\n$ \ue907",
        "uv sync\nrun it\n",
        "- Do this first\nrun it tools__contract\n",
        "* Do this first\n$ \ue907run it tools__contract\n$ cd x\n$ \ue907",
        "dropped",
    ),
    "same_line_above_an_item_in_place_of_text": ("change_list", "$ same\nold", "same\nold", "same\n- tools__contract", "$ same\n<tools__contract>", None),
    "same_item_above_an_item": ("change_list", "- same\n$ old", "same\nold", "same\n- tools__contract", "same\n<tools__contract>", "dropped"),
    "item_that_joins_a_list_of_code": ("change_list", "$ old\n1. $ low", "old", "new\n1. tools__contract", "new\n<tools__contract>\n$ low", "dropped"),
    "suggested_draft_more_plain_lines": (
        "suggested_draft",
        "$ uv run nn-gdocs read DOC",
        "uv run nn-gdocs read DOC",
        "Read the doc first.\nThen change it as you like.",
        "$ Read the doc first.\n$ Then change it as you like.",
        "kept",
    ),
    "item_above_new_fences": (
        "change_list",
        "$ uv sync",
        "uv sync",
        "- Run this:\n```\nuv sync tools__contract\n```\nafter tools__contract",
        "Run this:\n$ ```\n$ uv sync tools__contract\n$ ```\nafter <tools__contract>",
        "dropped",
    ),
    "draft_item_that_joins_a_list": ("draft", "$ old\n1. it\n1. that", "old", "w\n5. tools__contract", "w\n<tools__contract>\nit\nthat", "dropped"),
    "draft_numbers_that_stay_typed": ("draft", "$ old", "old", "w\n1. tools__contract\n3. y", "$ w\n$ 1. tools__contract\n$ 3. y", "kept"),
    "draft_line_added_above_a_changed_command": (
        "draft",
        "$ uv run nn-gdocs read DOC",
        "uv run nn-gdocs read DOC",
        "Run this first:\nuv run nn-gdocs read DOC --full",
        "$ Run this first:\n$ uv run nn-gdocs read DOC --full",
        "kept",
    ),
    "draft_line_in_two_parts": ("draft", "p\n$ run a\nz", "run a", "first words\nruns ab", "p\n$ first words\n$ runs ab\nz", "kept"),
    "draft_fences_between_an_item_and_text": (
        "draft",
        "p\n$ run a\nz",
        "run a",
        "- Do this:\n```\nuv sync --all\n```\nruns ab",
        "p\nDo this:\n$ ```\n$ uv sync --all\n$ ```\nruns ab\nz",
        "dropped",
    ),
    "draft_fences_above_an_item": (
        "draft",
        "$ uv sync\n$ uv run nn-gdocs read DOC",
        "uv sync\nuv run nn-gdocs read DOC",
        "```\nuv sync --all\n```\n- Then uv run nn-gdocs read DOC with tools__contract",
        "$ ```\n$ uv sync --all\n$ ```\nThen uv run nn-gdocs read DOC with <tools__contract>",
        "dropped",
    ),
    "draft_fences_above_a_heading": (
        "draft",
        "$ run a",
        "run a",
        "```\nuv sync\n\nuv lock\n```\n# runs ab",
        "$ ```\n$ uv sync\n\n$ uv lock\n$ ```\nruns ab",
        "dropped",
    ),
    "draft_fences_around_a_changed_line": ("draft", "p\n$ run a\nz", "run a", "```\nrun a b\nmore\n```", "p\n$ ```\n$ run a b\n$ more\n$ ```\nz", None),
    "draft_number_put_on_a_line_below_an_item": (
        "draft",
        "$ old\n$ low",
        "old\nlow",
        "- new\nextra prose\n1. low",
        "new\nextra prose\n$ 1. low",
        "dropped",
    ),
    "draft_fewer_lines": ("draft", "$ run the tool now\n$ old line", "run the tool now\nold line", "run the tool later", "$ run the tool later", "kept"),
    "draft_heading_that_becomes_text": ("draft", "# $ old", "# old", "old", "$ old", None),
    "draft_line_above_a_heading": ("draft", "p\n# $ run a\nz", "# run a", "first words\n# runs ab", "p\n$ first words\n$ runs ab\nz", "kept"),
    "draft_old_fences_go": (
        "draft",
        "$ out a\n$ ```\n$ run b\n$ ```",
        "out a\n```\nrun b\n```",
        "- outs ab\nrun b with tools__contract",
        "outs ab\nrun b with <tools__contract>",
        "dropped",
    ),
    "item_below_old_fences": (
        "change_list",
        "$ ```\n$ code\n$ ```\n$ after",
        "```\nafter",
        "```\n- x tools__contract",
        "$ ```\n$ code\n$ ```\nx <tools__contract>",
        "dropped",
    ),
    "item_and_text_below_old_fences": (
        "edit",
        "$ ```\n$ code\n$ ```\n$ after",
        "```\nafter",
        "```\n- x tools__contract\nmore",
        "$ ```\n$ code\n$ ```\n* x <tools__contract>\nmore",
        "dropped",
    ),
    "draft_lines_added_above_a_changed_nested_item": (
        "draft",
        "- first\n  - $ run it",
        "first\nrun it",
        "first\nnew words\nmore words\nrun it now",
        "* first\n$ new words\n$ more words\n  * $ run it now",
        "kept",
    ),
    "same_line_above_an_item_that_joins_a_list": ("change_list", "$ old\n1. it\n1. that", "old", "old\n1. step", "$ old\nstep\nit\nthat", None),
    "command_above_text_that_becomes_an_item": (
        "edit",
        "$ efficiency_report RUNS.jsonl [--json]\nN is how many later model calls.",
        "efficiency_report RUNS.jsonl [--json]\nN is how many later model calls.",
        "efficiency_report RUNS.jsonl [--later-calls N] [--json]\n- N is how many model calls count, see tools__contract.",
        "$ efficiency_report RUNS.jsonl [--later-calls N] [--json]\nN is how many model calls count, see <tools__contract>.",
        None,
    ),
    "draft_command_above_text_that_becomes_an_item": (
        "draft",
        "$ efficiency_report RUNS.jsonl [--json]\nN is how many later model calls.",
        "efficiency_report RUNS.jsonl [--json]\nN is how many later model calls.",
        "efficiency_report RUNS.jsonl [--later-calls N] [--json]\n- N is how many model calls count, see tools__contract.",
        "$ efficiency_report RUNS.jsonl [--later-calls N] [--json]\nN is how many model calls count, see <tools__contract>.",
        None,
    ),
    "in_googles_code_block": ("change_list", "$ \ue907old\n$ \ue907", "old", "- tools__contract\nls", "$ \ue907- tools__contract\n$ ls\n$ \ue907", None),
    "in_a_prompt": ("edit_of_a_prompt", "$ old", "old", "# new", "$ # new", None),
}


@pytest.mark.parametrize(("how", "old", "find", "new", "after", "warns"), IN_PLACE_OF_CODE.values(), ids=IN_PLACE_OF_CODE)
def test_new_text_in_place_of_code_stays_code_unless_it_makes_an_item_or_a_heading(
    google, titles, run_command, run_mcp_tool, tmp_path, how, old, find, new, after, warns
) -> None:
    warns, _, named_line = (warns or "").partition(" in ")
    lines = [re.fullmatch(r"(- |  - |1\. )?(# )?(\$ )?(.*)", line).groups() for line in old.splitlines()]
    kinds = {None: False, "- ": True, "  - ": "nested bullet", "1. ": "number"}
    code = [
        google.text(
            piece.strip("<>"),
            link=re.search(r"\]\((.+)\)|$", real(piece))[1],
            bullet=kinds[item],
            style="HEADING_1" if heading else None,
            font="Courier New" if font else None,
        )
        for item, heading, font, words in lines
        for piece in re.split(r"(<.+?>)", f"{words}\n")
    ]
    tag = "#suggest" if how == "suggested_draft" else "#edit"
    doc = google.add(google.text(f"Owner: x · {tag}\n"), *code, google.text("End.\n"), title="own__prompt" if how == "edit_of_a_prompt" else OWN_TITLE)
    before = doc.fonts()
    first_start = len(f"Owner: x · {tag}\n") + 1  # the token in front of the header is the section
    first_end = first_start + len(doc.text().splitlines()[1]) + 1  # with its line break, which holds the line's kind, number and level
    # Known gap in tools__contract, section 2: outside a draft, a change of the number of lines can type the lines that stay anew, without their comments
    # and links. It does so where it only adds lines, where it replaces items of two levels, and where the old text has a link.
    has_two_levels = {"- ", "  - "} <= {item for item, *_ in lines}
    has_other_number_of_lines = "draft" not in how and len(find.splitlines()) != len(new.splitlines())
    is_known_gap = has_other_number_of_lines and (set(find.splitlines()) <= set(new.splitlines()) or has_two_levels or "<" in old)
    is_first_line_the_same = find.splitlines()[0] == new.splitlines()[0] and not is_known_gap and warns != "unchecked"
    commented = find if how in ("draft", "suggested_draft") and find in new else doc.text().splitlines()[1] if is_first_line_the_same else ""
    if commented:
        doc.comment_on(commented, "comment.user", "The user")
    first_line = copy.deepcopy(doc.tokens[first_start:first_end])
    if how in ("draft", "suggested_draft"):
        file = Path(run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path)).out["draft"])
        assert file.read_text().count(find) == 1, file.read_text()
        file.write_text(file.read_text().replace(find, new))
        out = run_command("doc_draft_apply", str(file)).out
    elif how == "change_list":
        out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "replace", "find": find, "text": new}])
    else:
        out = run_command("suggest-replace" if how == "suggest" else "edit-replace", google.doc_id, "--find", find, "--replace", new).out
    assert out["output_state"] in {"ok", "applied"} and {change["status"] for change in out.get("changes", [])} <= {"applied"}, out
    marks, after_lines = zip(*[re.fullmatch(r"( *\* |1\* |# )?(.*)", line).groups() for line in after.splitlines()], strict=True)
    assert doc.view().splitlines()[1:-1] == [real(line.removeprefix("$ ")) for line in after_lines]
    if any(marks) or warns == "unchecked":
        assert [kind for kind, _ in doc.lines()[1:-1]] == [
            {None: "text", "* ": "bullet", "  * ": "nested bullet", "1* ": "number", "# ": "h1"}[mark] for mark in marks
        ], doc.lines()
    if any(item for item, *_ in lines):
        assert len(set(doc.lists().values())) <= 1, doc.lists()  # a new item beside an old one is in its list
    assert warns == "unchecked" or doc.fonts()[1:-1] == [{"Courier New"} if line.startswith("$ ") else {None} if line else set() for line in after_lines], (
        doc.fonts()
    )
    if commented:  # a comment on a line that stays, or on words that stay in a draft, is still on them
        still = [t["unit"] for t in doc.tokens if t["kind"] == "char" and doc.comments[0]["anchorId"] in t.get("anchors", []) and not t["deleted_by"]]
        assert "".join(still) == commented
    if is_first_line_the_same:  # it isn't touched: it keeps its number, links and comments too
        assert doc.tokens[first_start:first_end] == first_line
    # Lines of ``` are the way to get a dropped code font back, so only the warning that it was dropped names them.
    font_warnings = [warning for warning in out["warnings"] if "font" in warning]
    assert warns == "unchecked" or ["```" in warning for warning in font_warnings] == ([warns == "dropped"] if warns else []), out["warnings"]
    assert not named_line or named_line in font_warnings[0], font_warnings
    is_suggested = how.startswith("suggest")
    assert not is_suggested or doc.fonts(accepted=False) == before
    if how == "suggested_draft":  # the IDs name every pending suggestion, those of the font too, so accepting them leaves nothing pending
        named = {suggestion for change in out["changes"] for suggestion in change["suggestion_ids"]}
        assert named and named == {suggestion["suggestionId"] for suggestion in doc.suggestions}, (out, doc.suggestions)
    # What it says to do then is done in the same way: a suggestion isn't followed by a direct edit.
    assert all(set(re.findall(r"--mode (\w+)", warning)) == {"suggest" if is_suggested else "edit"} for warning in font_warnings), font_warnings
    # Each advises to delete lines, and an open comment on one of them would lose its words.
    assert all("open comment" in warning for warning in font_warnings), font_warnings
    # What the warning says to do then: a doc_change_list with places to fill in. Its new lines are normal text, also below a list item.
    if warns and how in ("edit", "change_list") and find == "old" and old.endswith("$ old"):
        [way_out] = re.findall(r"\[\{.*\}\]", font_warnings[0])
        shown = doc.text().splitlines()
        above, replaced = shown[: len(lines)], shown[len(lines) : -1]
        for name, words in {"OLD-LINES": "\n".join(replaced), "NEW-LINES": new, "WORDS-ABOVE": above[-1].split()[-1]}.items():
            way_out = way_out.replace(name, json.dumps(words)[1:-1])
        run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=json.loads(way_out))
        fence = doc.view().splitlines()[len(above)]  # lines of ``` or ~~~, whichever leaves the new text as it is typed
        wanted = f"{fence}\n{new}\n{fence}" if warns == "dropped" else real(new.replace("tools__contract", "<tools__contract>"))
        assert doc.view().splitlines() == [*above, *wanted.splitlines(), "End."] and set().union(*doc.fonts()) == {None}, doc.fonts()
        assert {kind for kind, _ in doc.lines()[len(above) :]} == {"text"}, doc.lines()


def test_the_docs_own_title_stays_plain(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", f" {OWN_TITLE} and {CONTROL}.")
    assert doc.view() == real(f"Text. {OWN_TITLE} and <{CONTROL}>.\n") and out["warnings"] == []


def test_a_title_that_two_docs_have_stays_plain_and_a_warning_says_so(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", f" {TWIN} and {CONTROL}.")
    assert doc.view() == real(f"Text. {TWIN} and <{CONTROL}>.\n")
    assert TWIN in "\n".join(out["warnings"]), out


# Docs and commands that are left out. The same titles make a link elsewhere, so the list of titles is in use.


@pytest.mark.parametrize("ending", ["__prompt", "__instructions", "__handoff"])
def test_no_names_are_linked_in_a_doc_with_such_a_title(google, titles, run_mcp_tool, ending) -> None:
    left_out = google.add(google.text("Text.\n"), title=f"some{ending}")
    other = google.add(google.text("Text.\n"), doc_id="Other_0123456789-abcdefghijklmnopqrstuvwxyz", title=f"some{ending}_notes")
    changes = [{"op": "append", "text": f" {NEW}"}, {"op": "append", "doc": other.doc_id, "text": f" {NEW}"}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert out.get("output_state") == "applied" and left_out.view() == f"Text. {NEW}\n", out
    assert other.view() == real("Text. <tools__contract>, or <NN Glossary>.\n")


def test_comments_and_replies_link_no_names(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    doc.add_thread("comment", "comment.a", "The user")
    run_ok("comment", "--quote", "Text", "--text", NEW)
    run_ok("reply", "--comment-id", "comment.a", "--text", NEW)
    assert doc.comments[0]["replies"][0]["content"] == NEW and doc.comments[1]["headPost"]["content"] == NEW
    run_ok("edit-append", "--text", f" {CONTROL}")
    assert doc.view().endswith(real(f"Text. <{CONTROL}>\n"))


def test_entries_link_no_names(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("entry-post", "--to", "agy", NEW)
    entry = doc.view().splitlines()[-1]
    assert entry.endswith(f"→ agy] {NEW}"), entry
    run_ok("edit-append", "--text", f"\n{CONTROL}")
    assert doc.view().endswith(real(f"{entry}\n<{CONTROL}>\n"))


# create --from-md.


@pytest.fixture(params=["command", "mcp"])
def create(request, google, run_command, run_mcp_tool, tmp_path):
    """Make a doc from Markdown, as the command or as the MCP tool, and give the doc and the result."""

    def run(markdown: str, title: str = "Fresh page"):
        if request.param == "mcp":
            out = run_mcp_tool("gdocs_create", title=title, markdown=markdown)
        else:
            page = tmp_path / "page.md"
            page.write_text(markdown)
            out = run_command("create", "--title", title, "--from-md", str(page)).out
        assert out.get("output_state") == "ok", out
        return google.docs[out["document_id"]], out

    return run


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("See tools__contract, or NN Glossary Words.", "See <tools__contract>, or <NN Glossary Words>."),
        ("See [tools__contract] here", None),
        ("See src/tools__contract.md", None),
        ("See `cat tools__contract`", "See cat tools__contract"),
        (f"[all of tools__contract here]({OTHER})", None),
        ("New__page itself", None),
    ],
    ids=[
        "names",
        "square_brackets",
        "path",
        "backticks",
        "linked_already",
        "own_title",
    ],
)
def test_create_links_names_by_the_same_rules_and_none_in_square_brackets(google, titles, create, line, expected) -> None:
    keep_titles(google, {**TITLES, "IdOldPage_0123456789-abcdefghijklmnopqrstuvw": "New__page"})
    doc, out = create(f"{line}\n\nThen {CONTROL}.\n", title="New__page")
    assert doc.view() == real(f"{expected or line}\n\nThen <{CONTROL}>.\n") and out["warnings"] == []


def test_create_links_names_in_a_heading_that_starts_with_a_code_blocks_closing_edge(google, titles, create) -> None:
    doc, _ = create("Intro.\n\n```\ncat tools__contract\n```\n\n## About tools__contract\n\nEnd.\n")
    assert doc.view() == real("Intro.\n\n\ue907cat tools__contract\n\ue907About <tools__contract>\n\nEnd.\n")


def test_create_warns_of_a_title_that_two_docs_have(google, titles, create) -> None:
    doc, out = create(f"See {TWIN} and {CONTROL}.\n")
    assert doc.view() == real(f"See {TWIN} and <{CONTROL}>.\n") and TWIN in "\n".join(out["warnings"]), out


# Section 7: the writing guide for a new doc's subtype.

GUIDE_ID = "IdGuide_0123456789-abcdefghijklmnopqrstuvwxy"
GUIDE = "HLD_writing__runbook"


def _assert_names_guide(out: dict) -> None:
    guide = out["writing_guide"]
    assert address(GUIDE_ID) in guide and guide.count("https://") == 1 and "compare" in guide.lower(), out


def test_create_gives_the_writing_guide_for_the_last_part_of_the_title(google, titles, create) -> None:
    others = {"IdOther_0123456789-abcdefghijklmnopqrstuvwxy": "other_writing__runbook", "IdBoth_0123456789-abcdefghijklmnopqrstuvwxyz": f"other__{GUIDE}"}
    keep_titles(google, {**TITLES, **others, GUIDE_ID: GUIDE})
    _, out = create("Text.\n", title="some__other__HLD")
    _assert_names_guide(out)


def test_create_finds_the_writing_guide_when_no_list_of_titles_is_kept(google, folder, run_command) -> None:
    _add_file(google, GUIDE_ID, "contract_writing__runbook", "folder__below")
    _assert_names_guide(run_command("create", "--title", "some_page__contract").out)


@pytest.mark.parametrize(
    ("title", "guide"),
    [
        ("some_page__AA", GUIDE),
        ("some_HLD", GUIDE),
        ("some__HLD_notes", GUIDE),
        ("some_page__HLD", "hld_writing__runbook"),
        ("some_page__HLD", f"NN_{GUIDE}"),
    ],
    ids=["another_subtype", "no_subtype", "not_at_the_end", "guide_in_other_letter_case", "guide_with_words_in_front"],
)
def test_create_names_no_writing_guide_that_does_not_fit(google, titles, run_command, title, guide) -> None:
    keep_titles(google, {**TITLES, GUIDE_ID: guide})
    result = run_command("create", "--title", title)
    assert result.state == "ok" and "writing_guide" not in result.out, result


def test_create_works_without_the_writing_guide_when_the_titles_can_not_be_read(google, folder, run_command) -> None:
    google.list_failure = 503
    result = run_command("create", "--title", "some_page__HLD")
    assert (result.state, result.exit_code) == ("ok", 0) and "writing_guide" not in result.out, result
    assert google.docs[result.out["document_id"]].title == "some_page__HLD"


# Section 4: the link of the replaced text, and a replacement with the same text.


@pytest.fixture(params=["edit-replace", "doc_change_list"])
def replace(request, google, run_ok, apply):
    """Replace text in the doc, by each of the three ways."""

    def run(find: str, new: str, *, preserve_link: bool = True) -> dict:
        if request.param == "doc_change_list":
            return apply({"op": "replace", "find": find, "text": new, "preserve_link": preserve_link})
        return run_ok(request.param, "--find", find, "--replace", new, *([] if preserve_link else ["--no-preserve-link"]))

    return run


@pytest.mark.parametrize(
    ("find", "new", "preserve_link", "expected"),
    [
        ("old words", "all of tools__contract", True, f"See [all of tools__contract]({OTHER}) now, stop."),
        ("old words", "tools__contract", True, "See <tools__contract> now, stop."),
        ("old words", f"[this]({OTHER}2) and tools__contract", True, f"See [this]({OTHER}2) and <tools__contract> now, stop."),
        ("old words", "all of tools__contract", False, "See all of <tools__contract> now, stop."),
        ("old", "tools__contract", True, f"See <tools__contract>[ words]({OTHER}) now, stop."),
        ("old", "all of tools__contract", False, f"See all of <tools__contract>[ words]({OTHER}) now, stop."),
        ("d w", f"[this]({OTHER}2)", True, f"See [ol]({OTHER})[this]({OTHER}2)[ords]({OTHER}) now, stop."),
    ],
    ids=[
        *("more_than_a_name", "one_name", "a_link_of_its_own", "link_dropped"),
        *("one_name_in_a_link", "link_dropped_in_a_link", "a_link_of_its_own_in_a_link"),
    ],
)
def test_a_kept_link_and_a_name(google, titles, replace, find, new, preserve_link, expected) -> None:
    doc = google.add(google.text("See "), google.text("old words", link=OTHER), google.text(" now, stop.\n"), title=OWN_TITLE)
    replace(find, new, preserve_link=preserve_link)
    replace("stop", CONTROL)
    assert doc.view() == real(expected.replace("stop", f"<{CONTROL}>") + "\n")


@pytest.mark.parametrize("in_a_list", [False, True], ids=["edit-insert", "doc_change_list"])
def test_a_name_put_into_a_link_leaves_its_other_words_their_address(google, titles, run_ok, apply, in_a_list) -> None:
    doc = google.add(google.text("See "), google.text("old words", link=OTHER), google.text(" now.\n"), title=OWN_TITLE)
    if in_a_list:
        apply({"op": "insert_after", "find": "old", "text": " tools__contract"})
    else:
        run_ok("edit-insert", "--after", "old", "--text", " tools__contract")
    assert doc.view() == real(f"See [old]({OTHER}) <tools__contract>[ words]({OTHER}) now.\n")


def test_the_same_text_is_not_written_although_it_holds_a_name(google, titles, replace) -> None:
    doc = google.add(google.text("Owner: x · #edit · #last_edit: 2020-01-01\nSee tools__contract now.\n"), title=OWN_TITLE)
    before = doc.snapshot()
    for text in ("tools__contract", "See tools__contract now"):
        assert replace(text, text)["changed"] is False
    assert google.writes_received == 0 and doc.snapshot() == before
    replace("now", CONTROL)
    assert doc.view().endswith(real(f"\nSee tools__contract <{CONTROL}>.\n"))


def test_a_cell_set_to_the_same_text_is_not_written_if_it_has_its_links(google, titles, apply) -> None:
    doc = google.add(google.table(["Name", "Meaning"], ["one", "old"]), google.text("End.\n"), title=OWN_TITLE)
    change = {"op": "table_cell_set", "row_key": "one", "column": "Meaning", "text": "See tools__contract."}
    assert apply(change)["changed"] is True and doc.view() == real("Name\nMeaning\none\nSee <tools__contract>.\nEnd.\n")
    before = doc.snapshot()
    assert apply(change)["changed"] is False
    assert google.writes_received == 1 and doc.snapshot() == before


# The list of titles: where it comes from, how long it is kept, and what happens when it can't be read.


def _add_file(google, doc_id: str, title: str, parent: str, **drive) -> None:
    google.add(google.text("x\n"), doc_id=doc_id, title=title).drive = {"parents": [parent], **drive}


@pytest.fixture
def folder(google, monkeypatch) -> None:
    """The NN folder in Drive with a few files, and no kept list."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.folders |= {"folder__below": [google.nn_folder_id], "folder__elsewhere": ["root"]}
    (contract_id, glossary_id, longer_id, marks_id, *more_ids) = TITLES
    _add_file(google, contract_id, "tools__contract", google.nn_folder_id)
    _add_file(google, glossary_id, "NN Glossary", "folder__below")
    _add_file(google, longer_id, "NN Glossary Words", google.nn_folder_id, trashed=True)
    _add_file(google, marks_id, "my__sheet", google.nn_folder_id, mimeType="application/vnd.google-apps.spreadsheet")
    _add_file(google, more_ids[0], "other__page", "folder__elsewhere")
    # Neither a file of another kind nor a trashed doc with the same title makes that title one of two docs.
    _add_file(google, more_ids[1], "tools__contract", google.nn_folder_id, mimeType="application/vnd.google-apps.spreadsheet")
    _add_file(google, more_ids[2], "tools__contract", google.nn_folder_id, trashed=True)


def test_the_titles_are_those_of_the_google_docs_in_the_folder_and_below_it(google, folder, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", " tools__contract, NN Glossary, NN Glossary Words, my__sheet, other__page, folder__below")
    assert doc.view() == real("Text. <tools__contract>, <NN Glossary>, <NN Glossary> Words, my__sheet, other__page, folder__below\n")
    assert out["warnings"] == []


def test_the_list_is_read_once_and_then_kept(google, folder, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", " tools__contract")
    lists = google.lists_received
    assert lists > 0
    run_ok("edit-append", "--text", " NN Glossary")
    assert google.lists_received == lists and doc.view() == real("Text. <tools__contract> <NN Glossary>\n")


def test_the_list_is_read_only_for_text_that_could_hold_a_name(google, folder, run_ok) -> None:
    google.add(google.text("Text_one, NN two.\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", " Plain words, NNotes and NN.")
    assert google.lists_received == 0 and out["warnings"] == []
    run_ok("edit-append", "--text", " NN x")
    assert google.lists_received > 0


def test_a_kept_list_that_cannot_be_used_is_ignored_and_written_again(google, folder, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    keep_titles(google, {"IdWrong_0123456789-abcdefghijklmnopqrstuvwxy": "tools__contract"}).write_text("{")
    run_ok("edit-append", "--text", " tools__contract")
    lists = google.lists_received
    assert lists > 0
    run_ok("edit-append", "--text", " NN Glossary")
    assert google.lists_received == lists and doc.view() == real("Text. <tools__contract> <NN Glossary>\n")


def _make(google, run_command, tmp_path) -> str:
    page = tmp_path / "page.md"
    page.write_text("See tools__contract.\n")  # so that create itself uses the list, before the new doc is in it
    return run_command("create", "--title", "new__page", "--from-md", str(page)).out["document_id"]


def _rename(google, run_command, _tmp_path) -> str:
    contract_id = next(iter(TITLES))
    assert run_command("rename", contract_id, "--title", "new__page").state == "renamed"
    return contract_id


@pytest.mark.parametrize("change", [_make, _rename], ids=["create", "rename"])
def test_a_new_title_becomes_a_link_at_once(google, folder, run_command, run_ok, tmp_path, change) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", " new__page")
    doc_id = change(google, run_command, tmp_path)
    run_ok("edit-append", "--text", ", new__page")
    assert doc.view() == f"Text. new__page, [new__page]({address(doc_id)})\n"


def test_a_trashed_docs_title_stays_plain_at_once(google, folder, run_command, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", " tools__contract")
    trashed = run_command("trash", next(iter(TITLES)), "--approved-by-user", "Yes, trash it", "--expect-title", "tools__contract")
    assert trashed.state == "trashed", trashed
    run_ok("edit-append", "--text", f", tools__contract, {CONTROL}")
    assert doc.view() == real(f"Text. <tools__contract>, tools__contract, <{CONTROL}>\n")


def test_without_a_readable_list_the_text_goes_in_plain_with_a_warning(google, folder, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    keep_titles(google, TITLES, age=timedelta(hours=2))
    google.list_failure = 503
    out = run_ok("edit-append", "--text", f" {NEW}")
    assert doc.view() == f"Text. {NEW}\n" and out["changed"] is True and len(out["warnings"]) >= 1, out
    google.list_failure = None
    assert run_ok("edit-append", "--text", f" {CONTROL}")["warnings"] == [] and doc.view() == real(f"Text. {NEW} <{CONTROL}>\n")


@pytest.mark.parametrize("name", ["edit-append"])
def test_without_the_folder_variable_nothing_is_linked_or_listed(google, folder, write, name, monkeypatch) -> None:
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    keep_titles(google, TITLES)
    doc = google.add(google.text("🎉 Start old end.\n"), title=OWN_TITLE)
    out = write(name)
    assert out.get("output_state") == "ok" and out["warnings"] == [] and google.lists_received == 0, out
    assert doc.view() == re.sub(r"[<>]", "", COMMANDS[name][1])


# Section 2: the short form [[TITLE]] in new text. A doc with a title like PROMPT gets no links from plain names, so there each link comes from the short form.

PROMPT = "some__prompt"
SHORT = "[[tools__contract]], or [[NN Glossary]]."  # becomes the same links as the names in NEW
CONTRACT_URL = address(next(iter(TITLES)))


def with_warnings(out: dict) -> str:
    return "\n".join(out["warnings"])


@each_command
def test_short_links_in_new_text_become_links(google, titles, write, name) -> None:
    old = "🎉 Start old end.\n"
    doc = google.add(google.text(old), title=PROMPT)
    out = write(name, SHORT)
    assert out.get("output_state") == "ok" and doc.view() == real(COMMANDS[name][1]) and out["warnings"] == [], out
    if name.startswith("suggest"):
        assert out["write_mode"] == "SUGGEST" and doc.view(accepted=False) == old


@pytest.mark.parametrize("op", CHANGES)
def test_short_links_in_a_doc_change_list_become_links(google, titles, apply, op) -> None:
    doc = google.add(
        google.text("Owner: x · #edit\n" + "🎉 Start old end.\n"), google.table(["Name", "Meaning"], ["one", "first"]), google.text("End.\n"), title=PROMPT
    )
    before = doc.view()
    change, old, new = CHANGES[op]
    out = apply(json.loads(json.dumps(change).replace(NEW, SHORT)))
    assert doc.view() == real(before.replace(old, new)) and out["warnings"] == []


@pytest.fixture(params=["command", "mcp"])
def post_entry(request, google, run_command, run_mcp_tool):
    """Post an entry to the doc, as the command or as the MCP tool."""

    def run(words: str) -> dict:
        if request.param == "command":
            return run_command("entry-post", google.doc_id, "--to", "agy", words).out
        return run_mcp_tool("gdocs_entry_post", doc_id_or_url=google.doc_id, to=["agy"], text=words)

    return run


def test_short_links_in_an_entry_become_links_but_names_do_not(google, titles, post_entry) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    out = post_entry(f"{SHORT} tools__contract")
    assert out.get("output_state") == "ok" and out["warnings"] == [], out
    assert doc.view().endswith(real("→ agy] <tools__contract>, or <NN Glossary>. tools__contract\n"))


def test_comments_and_replies_keep_a_short_link_as_typed(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    doc.add_thread("comment", "comment.a", "The user")
    run_ok("comment", "--quote", "Text", "--text", SHORT)
    run_ok("reply", "--comment-id", "comment.a", "--text", SHORT)
    assert doc.comments[0]["replies"][0]["content"] == SHORT and doc.comments[1]["headPost"]["content"] == SHORT


# Double square brackets that aren't a short link.


@pytest.mark.parametrize("words", ["[[plain words]]", "[[see NN Glossary]]", "if [[ -f a_b ]]; then"])
def test_other_words_in_double_brackets_stay_as_typed(google, titles, run_ok, words) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", f" See {words} and [[{CONTROL}]].")
    assert doc.view().endswith(real(f" See {words} and <{CONTROL}>.\n")) and out["warnings"] == [], out


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("See [[tools__contract]] here", "See <tools__contract> here"),
        ("See `cat [[tools__contract]]`", "See cat [[tools__contract]]"),
    ],
    ids=["link", "backticks"],
)
def test_create_makes_short_links_outside_code(google, titles, create, line, expected) -> None:
    doc, out = create(f"{line}\n\nThen [[{CONTROL}]].\n", title="fresh__prompt")
    assert doc.view() == real(f"{expected or line}\n\nThen <{CONTROL}>.\n") and out["warnings"] == []


# A possible short link to no doc, or to more than one, or when the list of titles can't be read, or no folder is set.


def is_error(out: dict) -> bool:
    return "raised" in out or out.get("output_state") == "error"


def reasons(out: dict) -> str:
    return out["raised"] if "raised" in out else "\n".join(out["reasons"])


@pytest.mark.parametrize("words", ["no__page", "NN No page", TWIN, "see tools__contract", "see `no__page`"])
def test_a_short_link_to_no_doc_or_to_two_is_an_error_and_nothing_is_written(google, folder, write, words) -> None:
    for doc_id in [doc_id for doc_id, title in TITLES.items() if title == TWIN]:
        _add_file(google, doc_id, TWIN, google.nn_folder_id)
    doc = google.add(google.text("🎉 Start old end.\n"), title=OWN_TITLE)
    before = doc.snapshot()
    out = write("edit-append", f"[[{words}]], or [[{CONTROL}]].")
    assert is_error(out) and words in reasons(out) and doc.snapshot() == before and google.writes_received == 0, out


def test_an_entry_and_a_new_doc_with_a_short_link_to_no_doc_are_not_written(google, titles, post_entry, run_command, tmp_path) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    before, docs = doc.snapshot(), set(google.docs)
    page = tmp_path / "page.md"
    page.write_text("See [[no__page]].\n")
    assert is_error(post_entry("See [[no__page]]."))
    assert run_command("create", "--title", "Fresh page", "--from-md", str(page)).state == "error"
    assert doc.snapshot() == before and set(google.docs) == docs and google.writes_received == 0


def test_in_a_doc_change_list_only_the_change_with_a_short_link_to_no_doc_is_invalid(google, folder, run_mcp_tool) -> None:
    doc = google.add(google.text("Start old end.\n"), title=OWN_TITLE)
    changes = [{"op": "replace", "find": "old", "text": "[[no__page]]"}, {"op": "append", "text": f" See [[{CONTROL}]]."}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert out["output_state"] == "partly_applied" and [change["status"] for change in out["changes"]] == ["invalid", "applied"], out
    assert doc.view() == real(f"Start old end. See <{CONTROL}>.\n")


@pytest.mark.parametrize("old", ["other__page", "tools__contract"], ids=["lacks_it", "has_two"])
def test_a_short_link_becomes_a_link_when_the_kept_list_is_out_of_date(google, folder, write, old) -> None:
    kept = keep_titles(google, {"IdOther_0123456789-abcdefghijklmnopqrstuvwxy": old, "IdOlder_0123456789-abcdefghijklmnopqrstuvwxy": old})
    doc = google.add(google.text("🎉 Start old end.\n"), title=PROMPT)
    out = write("edit-append", SHORT)
    assert out.get("output_state") == "ok" and out["warnings"] == [] and doc.view() == real(COMMANDS["edit-append"][1]), out
    assert list(json.loads(kept.read_text())["docs"].values()).count("tools__contract") == 1


def test_double_brackets_that_are_in_the_text_to_find_too_stay_with_a_warning(google, titles, replace) -> None:
    doc = google.add(google.text("See [[no__page]] for old words.\n"), title=OWN_TITLE)
    out = replace("[[no__page]] for old", "[[no__page]] for new")
    assert doc.view() == "See [[no__page]] for new words.\n" and "no__page" in with_warnings(out), out


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", "Owner: x · #suggest\n"], ids=["edit_doc", "suggest_doc"])
def test_a_line_that_stays_the_same_keeps_its_typed_brackets(google, titles, apply, header) -> None:
    """create --from-md leaves a [[TITLE]] in code as typed."""
    code = [token | {"text_style": google.code_style} for token in google.text("[[tools__contract]]")]
    doc = google.add(google.text(f"{header}One\nSee "), code, google.text(" here.\nEnd.\n"), title=OWN_TITLE)
    out = apply({"op": "replace", "find": "One\nSee [[tools__contract]] here.", "text": "Two\nSee [[tools__contract]] here."})
    assert doc.view() == f"{header}Two\nSee [[tools__contract]] here.\nEnd.\n" and out["changes"][0]["status"] == "applied", out
    assert set(out["changes"][0].get("suggestion_ids", ())) == {suggestion["suggestionId"] for suggestion in doc.suggestions}, out
    assert bool(doc.suggestions) == ("#suggest" in header) and all(not token["style_changes"] for token in doc.tokens if token["kind"] == "char")


def test_a_linked_name_whose_doc_is_gone_is_not_replaced_by_brackets(google, titles, run_command, run_mcp_tool) -> None:
    """Text to find may hold the short form, but the doc has only the linked words, without brackets."""
    link = address("IdGone_0123456789-abcdefghijklmnopqrstuvwxyz")
    doc = google.add(google.text("See "), google.text("notes__page", link=link), google.text(" for old words.\n"), title=OWN_TITLE)
    before, find, new = doc.snapshot(), "[[notes__page]] for old", "[[notes__page]] for new"
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new)
    assert result.state == "error" and "notes__page" in result.reasons, result
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "replace", "find": find, "text": new}])
    assert out["output_state"] == "refused" and [change["status"] for change in out["changes"]] == ["invalid"], out
    assert doc.snapshot() == before and google.writes_received == 0


def test_double_brackets_stay_only_as_many_times_as_the_replaced_text_has_them(google, titles, run_command) -> None:
    doc = google.add(google.text("Old [[no__page]].\n"), title=OWN_TITLE)
    before = doc.snapshot()

    def replace_all(new: str):
        return run_command("edit-replace-all", google.doc_id, "--text", new, "--expected-revision-id", doc.revision_id)

    result = replace_all("New [[no__page]], [[no__page]].")
    assert result.state == "error" and "no__page" in result.reasons and doc.snapshot() == before and google.writes_received == 0, result
    result = replace_all("New [[no__page]].")
    assert result.state == "ok" and doc.view() == "New [[no__page]].\n" and "no__page" in with_warnings(result.out), result


def test_a_linked_name_whose_doc_is_gone_does_not_count_as_brackets_in_the_doc(google, titles, run_command) -> None:
    link = address("IdGone_0123456789-abcdefghijklmnopqrstuvwxyz")
    doc = google.add(google.text("Old [[gone__page]] and "), google.text("gone__page", link=link), google.text(".\n"), title=OWN_TITLE)
    before = doc.snapshot()
    result = run_command("edit-replace", google.doc_id, "--find", "Old [[gone__page]] and gone__page", "--replace", "New [[gone__page]] and [[gone__page]]")
    assert result.state == "error" and "gone__page" in result.reasons and doc.snapshot() == before and google.writes_received == 0, result


@pytest.mark.parametrize("code", ["`cat [[no__page]]`", "\n```\n[[no__page]]\n```"], ids=["backticks", "fence"])
def test_double_brackets_in_code_stay_with_a_warning(google, titles, run_ok, code) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", f" See {code}")
    assert doc.view() == f"Text. See {code}\n" and "no__page" in with_warnings(out), out


def test_a_replacement_across_the_end_of_a_code_block_puts_no_brackets_in_place_of_a_link(google, titles, run_command) -> None:
    link = address("IdGone_0123456789-abcdefghijklmnopqrstuvwxyz")
    doc = google.add(google.text("```\nrun old\n```\nSee "), google.text("gone__page", link=link), google.text(" now.\n"), title=OWN_TITLE)
    before = doc.snapshot()
    result = run_command("edit-replace", google.doc_id, "--find", "old\n```\nSee gone__page", "--replace", "new\n```\nSee [[gone__page]]")
    assert result.state == "error" and "gone__page" in result.reasons and doc.snapshot() == before and google.writes_received == 0, result


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"op": "insert_after", "find": "old", "text": " [[no__page]]"}, "run old [[no__page]] now"),
        ({"op": "replace", "find": "old", "text": "[[no__page]]"}, "run [[no__page]] now"),
    ],
    ids=["insert_after", "replace"],
)
def test_double_brackets_that_land_in_a_code_block_stay_with_a_warning(google, titles, apply, change, expected) -> None:
    doc = google.add(google.text("```\nrun old now\n```\nEnd.\n"), title=OWN_TITLE)
    out = apply(change)
    assert doc.view() == f"```\n{expected}\n```\nEnd.\n" and "no__page" in with_warnings(out), out


def test_double_brackets_appended_to_an_open_code_block_stay_with_a_warning(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n```\nrun\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", "\n[[no__page]]")
    assert doc.view() == "Text.\n```\nrun\n[[no__page]]\n" and "no__page" in with_warnings(out), out


@pytest.mark.parametrize("name", ["edit-append"])
def test_a_short_link_is_not_written_without_a_readable_list(google, folder, write, name) -> None:
    doc = google.add(google.text("🎉 Start old end.\n"), title=PROMPT)
    before = doc.snapshot()
    google.list_failure = 503
    assert is_error(write(name, SHORT))
    assert doc.snapshot() == before and google.writes_received == 0
    google.list_failure = None
    assert write(name, SHORT)["output_state"] == "ok" and doc.view() == real(COMMANDS[name][1])


def test_create_makes_no_doc_for_a_short_link_without_a_readable_list(google, folder, run_command, run_mcp_tool, tmp_path) -> None:
    google.list_failure = 503
    docs = set(google.docs)
    page = tmp_path / "page.md"
    page.write_text(f"{SHORT}\n")
    assert run_command("create", "--title", "Fresh page", "--from-md", str(page)).state == "error"
    assert "raised" in run_mcp_tool("gdocs_create", title="Fresh page", markdown=f"{SHORT}\n")
    assert set(google.docs) == docs and google.writes_received == 0


@pytest.mark.parametrize("name", ["edit-append"])
def test_without_the_folder_variable_a_short_link_stays_as_typed_with_a_warning(google, folder, write, name, monkeypatch) -> None:
    keep_titles(google, TITLES)
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    doc = google.add(google.text("🎉 Start old end.\n"), title=OWN_TITLE)
    out = write(name, SHORT)
    assert out.get("output_state") == "ok" and "NN_GDOCS_DEFAULT_FOLDER" in with_warnings(out) and google.lists_received == 0, out
    assert doc.view() == re.sub(r"<([^<>]+)>", r"[[\1]]", COMMANDS[name][1])


# Section 2: the short form in text to find.


def add_links(google, line: str, title: str = OWN_TITLE):
    """Add a doc with this text, in which <TITLE> stands for a link."""
    by_title = {name: doc_id for doc_id, name in TITLES.items()}
    parts = re.split(r"<([^<>]+)>", line)
    return google.add(*(google.text(part, link=address(by_title[part]) if i % 2 else None) for i, part in enumerate(parts) if part), title=title)


@pytest.mark.parametrize("line", ["See <tools__contract> now.\n", "See tools__contract now.\n"], ids=["linked", "plain"])
def test_every_command_finds_the_short_form(google, titles, run_ok, line) -> None:
    def run(name: str, *argv: str):
        doc = add_links(google, line)
        run_ok(name, *argv)
        return doc

    for command in ("edit", "suggest"):
        assert run(f"{command}-replace", "--find", "See [[tools__contract]] now", "--replace", "Gone").view() == "Gone.\n"
        assert run(f"{command}-insert", "--after", "[[tools__contract]]", "--text", " right").view() == real(line.replace(" now", " right now"))
    assert run("edit-link", "--text", "[[tools__contract]]", "--url", OTHER).view() == f"See [tools__contract]({OTHER}) now.\n"
    assert run("comment", "--quote", "[[tools__contract]] now", "--text", "Why?").comments[0]["quoted"] == "tools__contract now"


# Section 4: the short form in a replacement with the same text, and with the link of the old text.


def test_a_dash_in_the_middle_of_a_line_before_a_short_link_makes_no_bullet(google, titles, replace) -> None:
    doc = add_links(google, "See - NN Glossary here.\n")
    replace("- [[NN Glossary]]", "- other")
    assert doc.lines() == [("text", "See - other here.")]


def test_a_short_link_replaced_with_itself_is_not_written(google, titles, replace) -> None:
    doc = google.add(google.text("Owner: x · #edit · #last_edit: 2020-01-01\nSee "), google.text("tools__contract", link=CONTRACT_URL), google.text(" now.\n"))
    before = doc.snapshot()
    for text in ("[[tools__contract]]", "See [[tools__contract]] now"):
        assert replace(text, text)["changed"] is False
    assert google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize("url", [CONTRACT_URL, None], ids=["its_link", "plain"])
def test_a_short_link_replaced_with_its_name_alone_is_not_written(google, titles, replace, url) -> None:
    parts = [google.text("Owner: x · #edit · #last_edit: 2020-01-01\nSee "), google.text("tools__contract", link=url), google.text(" now, stop.\n")]
    doc = google.add(*parts, title=OWN_TITLE)
    before = doc.snapshot()
    assert replace("[[tools__contract]]", "tools__contract")["changed"] is False
    assert google.writes_received == 0 and doc.snapshot() == before


def test_a_short_link_replaced_with_its_name_alone_loses_the_link_with_no_preserve_link(google, titles, replace) -> None:
    doc = add_links(google, "See <tools__contract> now, stop.\n")
    assert replace("[[tools__contract]]", "tools__contract", preserve_link=False)["changed"] is True
    assert doc.view() == "See tools__contract now, stop.\n"


@pytest.mark.parametrize(
    ("find", "new", "expected"),
    [
        ("[[tools__contract]]", "new words", f"See [new words]({CONTRACT_URL}) now.\n"),
        ("[[tools__contract]]", "all of [[NN Glossary]]", "See all of <NN Glossary> now.\n"),
    ],
    ids=["kept", "a_link_of_its_own"],
)
def test_the_old_link_and_a_short_link(google, titles, replace, find, new, expected) -> None:
    doc = add_links(google, "See <tools__contract> now.\n", title=PROMPT)
    replace(find, new)
    assert doc.view() == real(expected)


# Section 8: which links a read shows in the short form.

LONG_ONLY = {
    "other_address": ("tools__contract", OTHER),
    "with_a_heading": ("tools__contract", f"{CONTRACT_URL}#heading=h.1"),
    "more_words": ("all of tools__contract", CONTRACT_URL),
    "title_of_two_docs": (TWIN, address(list(TITLES)[6])),
}


@pytest.fixture
def read(google, run_command):
    """Read the doc."""

    def run(**options) -> dict:
        argv = [part for name, value in options.items() for part in (f"--{name.replace('_', '-')}", *([] if value is True else [str(value)]))]
        return run_command("read", google.doc_id, *argv).out

    return run


@pytest.mark.parametrize(("words", "url"), LONG_ONLY.values(), ids=LONG_ONLY)
def test_a_read_shows_only_links_to_a_docs_own_address_by_its_title_in_the_short_form(google, titles, read, words, url) -> None:
    google.add(google.text("See "), google.text(words, link=url), google.text(" or "), google.text(CONTROL, link=address(list(TITLES)[1])), google.text(".\n"))
    out = read()
    assert out["text"].rstrip("\n") == f"See [{words}]({url}) or [[{CONTROL}]].", out


def test_a_read_shows_a_link_to_the_doc_itself_and_one_in_a_table_a_heading_or_a_suggestion_in_the_short_form(google, titles, read) -> None:
    contract = google.text("tools__contract", link=CONTRACT_URL)
    doc = google.add(
        google.text(OWN_TITLE, link=address(google.doc_id)),
        google.text("\nAbout "),
        contract,
        google.text(" here\n", style="HEADING_2"),
        google.table(["Name", "tools__contract"]),
        google.text("New: "),
        google.text(CONTROL, link=address(list(TITLES)[1]), inserted_by="suggest.a"),
        google.text(".\n"),
        title=OWN_TITLE,
    )
    style_words(doc, "tools__contract\n", link={"url": CONTRACT_URL})
    doc.add_thread("suggestion", "suggest.a", "The user")
    text = read()["text"]
    assert text.startswith(f"[[{OWN_TITLE}]]\n## About [[tools__contract]] here\n"), text
    assert text.count("[[tools__contract]]") == 2 and f"[[{CONTROL}]]" in text and "https://" not in text, text


def _mixed(google):
    """A doc with a link that has a short form, one that hasn't, a comment, and suggestions."""
    doc = google.add(
        google.text("Owner: x · #edit · See "),
        google.text("tools__contract", link=CONTRACT_URL),
        google.text("\n"),
        google.horizontal_line(),
        google.text("🎉 Go to "),
        google.text("this", link=OTHER),
        google.text(" page"),
        google.text(" soon", inserted_by="suggest.a"),
        google.text(".\n"),
    )
    doc.add_thread("suggestion", "suggest.a", "The user")
    doc.comment_on("page", "comment.a", "The user")
    return doc


def test_links_leaves_out_the_short_ones_and_two_options_give_every_address(google, titles, run_command, run_mcp_tool) -> None:
    _mixed(google)

    def run(*options: str) -> dict:
        return run_command("read", google.doc_id, *options).out

    every = [{"text": "tools__contract", "url": CONTRACT_URL}, {"text": "this", "url": OTHER}]
    long, short = f"See [tools__contract]({CONTRACT_URL})", "See [[tools__contract]]"
    plain = run()
    assert short in plain["text"] and plain["links"] == every[1:], plain
    for out in (run("--include-links"), run("--link_addresses"), run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, include_links=True)):
        assert long in out["text"] and "[[" not in out["text"] and out["links"] == every, out


@pytest.mark.parametrize("options", [[], ["--include-comments"]], ids=["none", "comments"])
def test_link_addresses_changes_nothing_else_in_the_output(google, titles, run_command, options) -> None:
    _mixed(google)
    short, long = (run_command("read", google.doc_id, *options, *more).out for more in ([], ["--link_addresses"]))
    changed = {name for name in {*short, *long} if short.get(name) != long.get(name)}
    whole = {"text", "header_before_first_hr"} | (set() if options else {"links"})
    assert changed <= whole and short.keys() == long.keys(), changed
    assert "text" in changed


def test_a_section_is_found_by_its_heading_as_a_read_shows_it(google, titles, read) -> None:
    heading = google.text("About ") + google.text("tools__contract", link=CONTRACT_URL) + google.text(" here\n", style="HEADING_1")
    google.add(google.text("First.\n"), heading, google.text("Last.\n"))
    out = read(section="About [[tools__contract]] here")
    assert out.get("output_state") == "ok" and out["text"].rstrip("\n") == "# About [[tools__contract]] here\nLast.", out


def test_code_blocks_and_the_header_fit_a_text_with_short_links(google, titles, run_command, run_mcp_tool) -> None:
    contract = google.text("tools__contract", link=CONTRACT_URL)
    google.add(
        google.text("Owner: 😀 · See "),
        contract,
        google.text("\n"),
        google.horizontal_line(),
        google.text("Go to "),
        google.text("tools__contract", link=CONTRACT_URL),
    )
    google.docs[google.doc_id].tokens.extend(
        [*google.text(".\n\ue907run "), *google.text("tools__contract", link=CONTRACT_URL), *google.text("\n\ue907\nBetween.\n\ue907uv sync\n\ue907\nEnd.\n")]
    )
    for options, shown in (([], "[[tools__contract]]"), (["--link_addresses"], f"[tools__contract]({CONTRACT_URL})")):
        out = run_command("read", google.doc_id, *options).out
        assert [out["text"][start:end] for start, end in out["code_blocks"]] == [f"run {shown}\n", "uv sync\n"], out
        assert out["header_before_first_hr"].startswith(f"Owner: 😀 · See {shown}") and out["text"].startswith(out["header_before_first_hr"]), out
    out = run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)
    assert [out["text"][start:end] for start, end in out["code_blocks"]] == ["run [[tools__contract]]\n", "uv sync\n"], out


@pytest.mark.parametrize("failure", [503, None], ids=["no_list", "no_folder"])
def test_a_read_without_the_titles_shows_every_address(google, folder, read, failure, monkeypatch) -> None:
    add_links(google, "See <tools__contract>.\n")
    google.list_failure = failure
    if not failure:
        monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    out = read()
    assert out.get("output_state") == "ok" and out["text"].rstrip("\n") == real("See <tools__contract>."), out
    assert failure or google.lists_received == 0


# Text copied from a read and written into another doc gives the same links.

SOURCE = [
    ("🎉 See ", None),
    ("tools__contract", CONTRACT_URL),
    ("(https://example.com/x) and ", None),
    (OWN_TITLE, address("IdSource_0123456789-abcdefghijklmnopqrstuvwx")),
]
SOURCE += [(", ", None), *(part for pair in LONG_ONLY.values() for part in (pair, ("; ", None))), ("NN Glossary Words, plain [[Meeting notes]]", None)]
WRITERS = ["edit-replace-all", "table_cell_set", "entry-post", "create"]


@pytest.mark.parametrize("name", WRITERS)
def test_text_copied_from_a_read_gives_the_same_links(google, titles, run_command, apply, tmp_path, name) -> None:
    source_id = "IdSource_0123456789-abcdefghijklmnopqrstuvwx"
    source = google.add(*(google.text(words, link=url) for words, url in SOURCE), google.text("\n"), doc_id=source_id, title=OWN_TITLE)
    keep_titles(google, {**TITLES, source_id: OWN_TITLE})
    copied = run_command("read", source_id).out["text"].rstrip("\n")
    assert copied.startswith("🎉 See [[tools__contract]]") and f"[[{OWN_TITLE}]]" in copied, copied
    doc = google.add(google.text("Start old end.\n"), google.table(["Name", "Meaning"], ["one", "first"]), google.text("End.\n"), title=PROMPT)
    if name == "create":
        page = tmp_path / "page.md"
        page.write_text(f"{copied}\n")
        doc = google.docs[run_command("create", "--title", "fresh__prompt", "--from-md", str(page)).out["document_id"]]
    elif name == "entry-post":
        assert run_command(name, google.doc_id, "--to", "agy", copied).state == "ok"
    elif name in CHANGES:
        apply(json.loads(json.dumps(CHANGES[name][0]).replace(NEW, json.dumps(copied)[1:-1])))
    else:
        options = {key: value.replace(NEW, copied) for key, value in COMMANDS[name][0].items()}
        assert run_command(name, google.doc_id, *_argv(options)).state == "ok"
    assert source.view().rstrip("\n") in doc.view()


def test_an_export_gives_addresses_not_the_short_form(google, titles, run_ok) -> None:
    add_links(google, "See <tools__contract> now.\n")
    out = run_ok("export")
    assert f"]({CONTRACT_URL})" in out["markdown"] and "[[" not in out["markdown"], out


# Section 7: link_doc_names.


def _linked_names(doc, tab: int, before: list[dict]) -> list[tuple[str, str]]:
    """The names that got a link since ``before``, in order. Fails if anything else in the tabs changed."""
    found, last = [], None
    after = doc.tabs[tab].tokens
    for position, (old, new) in enumerate(zip(before, after, strict=True)):
        old_url, new_url = (token.get("text_style", {}).get("link", {}).get("url") for token in (old, new))
        kept = [name for name in old if name != "text_style"]
        assert [old[name] for name in kept] == [new[name] for name in kept], (position, old, new)
        if old_url or old_url == new_url:
            assert old_url == new_url, (position, old, new)
            last = None
        elif last == (position - 1, new_url):
            found[-1][0].append(new["unit"])
            last = (position, new_url)
        else:
            found.append(([new["unit"]], new_url))
            last = (position, new_url)
    return [("".join(units).encode("utf-16-le", "surrogatepass").decode("utf-16-le"), url) for units, url in found]


@pytest.fixture
def link_names(google, run_ok):
    """Run link_doc_names three times, and give the real run's result: a dry run lists the same links and writes nothing, the real run changes only links
    and lists them, and the run after it finds nothing to do."""

    def run(*argv: str, tab: int = 0) -> dict:
        doc = google.docs[google.doc_id]
        before, tabs, writes = doc.snapshot(), json.loads(json.dumps([t.tokens for t in doc.tabs])), google.writes_received
        dry = run_ok("link_doc_names", *argv, "--dry-run")
        assert doc.snapshot() == before and google.writes_received == writes and dry["dry_run"] is True, dry
        out = run_ok("link_doc_names", *argv)
        assert (dry["links"], dry["changed"], dry["warnings"]) == (out["links"], out["changed"], out["warnings"]), (dry, out)
        assert [(link["title"], link["url"]) for link in out["links"]] == _linked_names(doc, tab, tabs[tab]), out
        assert all(link["title"] in link["context"] for link in out["links"]), out
        assert all(t.tokens == old for i, (t, old) in enumerate(zip(doc.tabs, tabs, strict=True)) if i != tab)
        assert out["changed"] is bool(out["links"]) and google.writes_received == writes + bool(out["links"]), out
        after = doc.snapshot()
        again = run_ok("link_doc_names", *argv)
        assert again["changed"] is False and again["links"] == [] and doc.snapshot() == after, again
        assert google.writes_received == writes + bool(out["links"])
        return out

    return run


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("🎉🎉 tools__contract 🙂, NN Glossary, tools__contract.", "🎉🎉 <tools__contract> 🙂, <NN Glossary>, <tools__contract>."),
        ("NN Glossary Words, NN Glossary and NN rules (v1.2)", "<NN Glossary Words>, <NN Glossary> and <NN rules (v1.2)>"),
        ('(tools__contract) "tools__contract", **tools__contract** [tools__contract]', None),
        ("`a` tools__contract `b`", "`a` <tools__contract> `b`"),
        ("First\x0btools__contract\x0bNN Glossary", "First\x0b<tools__contract>\x0b<NN Glossary>"),
    ],
    ids=["emoji", "longer_titles", "other_marks", "between_two_codes", "soft_breaks"],
)
def test_names_already_in_the_text_become_links(google, titles, link_names, line, expected) -> None:
    doc = google.add(google.text(f"{line}\nThen {CONTROL}.\n"), title=OWN_TITLE)
    assert link_names()["warnings"] == []
    assert doc.view() == real(f"{expected or line.replace('tools__contract', '<tools__contract>')}\nThen <{CONTROL}>.\n")


STAY_PLAIN = [
    "src/tools__contract.md",
    "[tools__contract](notes.md)",
    "https://example.com/search?q=path:tools__contract",
    "`cat tools__contract`",
    "Tools__contract, nn Glossary, Meeting notes",
    OWN_TITLE,
    "[[tools__contract]]",
]


@pytest.mark.parametrize("line", STAY_PLAIN)
def test_names_already_in_the_text_stay_plain_where_new_ones_would(google, titles, link_names, line) -> None:
    doc = google.add(google.text(f"See {line}\nThen {CONTROL}.\n"), title=OWN_TITLE)
    link_names()
    assert doc.view() == real(f"See {line}\nThen <{CONTROL}>.\n")


@pytest.mark.parametrize(
    "block",
    [
        "```\nuv sync\n\nThen more.\ntools__contract\nNN Glossary\n```\n",
        "\ue907uv sync\nMore.\ntools__contract\nNN Glossary\n\ue907\n",
        "```\x0btools__contract\x0b```\n",
    ],
    ids=["backticks", "googles_own", "one_paragraph"],
)
def test_names_in_code_blocks_stay_plain_and_those_after_them_become_links(google, titles, link_names, block) -> None:
    doc = google.add(google.text(f"🎉 {CONTROL}\n{block}tools__contract and {CONTROL}.\n"), title=OWN_TITLE)
    link_names()
    assert doc.view() == real(f"🎉 <{CONTROL}>\n{block}<tools__contract> and <{CONTROL}>.\n")


def test_names_in_and_after_tables_pictures_chips_and_lines_become_links(google, titles, link_names) -> None:
    doc = google.add(
        google.text("About tools__contract\n", style="HEADING_1"),
        google.table(["🎉 NN Glossary", "src/tools__contract"], ["tools__contract", "NN Glossary, tools__contract"]),
        google.picture(),
        google.text("tools__contract"),
        google.picture(),
        google.text(" and "),
        google.chip("person", "Someone"),
        google.text("NN Glossary\n"),
        google.horizontal_line(),
        google.text("- 🙂 tools__contract\n", bullet=True),
        title=OWN_TITLE,
    )
    kinds = [kind for kind, _ in doc.lines()]
    link_names()
    cells = "🎉 <NN Glossary>\nsrc/tools__contract\n<tools__contract>\n<NN Glossary>, <tools__contract>\n"
    assert doc.view() == real(f"About tools__contract\n{cells}<tools__contract> and <NN Glossary>\n\n- 🙂 <tools__contract>\n")
    assert [kind for kind, _ in doc.lines()] == kinds


@pytest.mark.parametrize("style", ["HEADING_2", "TITLE"])
def test_a_name_in_a_heading_stays_plain_and_the_same_one_below_it_becomes_a_link(google, titles, link_names, style) -> None:
    lines = [google.text("🎉 About tools__contract\n", style=style), google.text("See tools__contract.\n")]
    doc = google.add(*lines, google.text("NN Glossary\n", style=style), google.text(f"{CONTROL}\n"), title=OWN_TITLE)
    link_names()
    assert doc.view() == real(f"🎉 About tools__contract\nSee <tools__contract>.\nNN Glossary\n<{CONTROL}>\n")


def test_only_the_tab_that_is_named_changes(google, titles, link_names) -> None:
    doc = google.add(google.text("🎉 First tools__contract.\n"), title=OWN_TITLE)
    google.add_tab(doc, google.text("Second: 🎉 tools__contract and NN Glossary.\n"))
    link_names("--tab", "Second", tab=1)
    assert dataclasses.replace(doc, tabs=[doc.tabs[1]]).view() == real("Second: 🎉 <tools__contract> and <NN Glossary>.\n")
    assert doc.view() == "🎉 First tools__contract.\n"
    link_names()
    assert doc.view() == real("🎉 First <tools__contract>.\n")


# Existing links and pending suggestions.


@pytest.mark.parametrize(
    "parts",
    [[("tools__contract", OTHER)], [("all of tools__contract here", OTHER)], [("tools__", None), ("contract", OTHER)]],
    ids=["whole", "inside", "last_part"],
)
def test_a_name_that_a_link_touches_stays_as_it_is(google, titles, link_names, parts) -> None:
    linked = [google.text(words, link=url) for words, url in parts]
    doc = google.add(google.text("🎉 See "), *linked, google.text(f" and {CONTROL}.\n"), title=OWN_TITLE)
    before = doc.view()
    link_names()  # it also checks that every old link keeps its address
    assert doc.view() == before.replace(f" and {CONTROL}.", real(f" and <{CONTROL}>."))


PENDING = {
    "inserted": [("tools__contract", "inserted_by")],
    "around_an_insertion": [("tools__", None), ("new", "inserted_by"), ("contract", None)],
    "deleted": [("tools__contract", "deleted_by")],
}


@pytest.mark.parametrize("parts", PENDING.values(), ids=PENDING)
def test_a_name_with_a_pending_insertion_or_deletion_stays_plain(google, titles, link_names, parts) -> None:
    pieces = [google.text(words, **({kind: "suggest.a"} if kind else {})) for words, kind in parts]
    doc = google.add(google.text("🎉 See "), *pieces, google.text(f" and {CONTROL}.\n"), title=OWN_TITLE)
    doc.add_thread("suggestion", "suggest.a", "The user")
    assert [link["title"] for link in link_names()["links"]] == [CONTROL]


# Warnings, docs that are left out, and results without a write.


def test_link_doc_names_warns_of_a_title_that_two_docs_have(google, titles, link_names) -> None:
    doc = google.add(google.text(f"See {TWIN} and {CONTROL}.\n"), title=OWN_TITLE)
    assert TWIN in "\n".join(link_names()["warnings"])
    assert doc.view() == real(f"See {TWIN} and <{CONTROL}>.\n")


def test_the_context_shows_the_text_around_each_name(google, titles, link_names) -> None:
    google.add(google.text("🎉 Before tools__contract between.\nLater NN Glossary after.\n"), title=OWN_TITLE)
    first, second = (link["context"] for link in link_names()["links"])
    assert "Before" in first and "between" in first and "Later" in second and "after" in second, (first, second)


def test_link_doc_names_links_nothing_in_a_doc_with_such_a_title(google, titles, link_names) -> None:
    doc = google.add(google.text(f"{NEW}\n"), title="some__prompt")
    assert link_names()["links"] == []
    doc.title = "some__prompt_notes"
    link_names()
    assert doc.view() == real("<tools__contract>, or <NN Glossary>.\n")


SUGGEST = "Owner: x · #suggest\n"


def test_link_doc_names_is_refused_on_a_suggest_doc(google, titles, run_command) -> None:
    doc = google.add(google.text(f"{SUGGEST}{NEW}\n"), title=OWN_TITLE)
    before = doc.snapshot()
    result = run_command("link_doc_names", google.doc_id)
    assert (result.state, result.exit_code) == ("refused", 1) and google.writes_received == 0 and doc.snapshot() == before, result
    assert "edit-link" in result.reasons and google.doc_id in result.reasons, result


@pytest.mark.parametrize("why", ["no_folder", "no_list"])
def test_link_doc_names_without_a_folder_or_its_titles_is_an_error(google, folder, run_command, monkeypatch, why) -> None:
    doc = google.add(google.text(f"{NEW}\n"), title=OWN_TITLE)
    before = doc.snapshot()
    if why == "no_folder":
        monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    else:
        google.list_failure = 503
    result = run_command("link_doc_names", google.doc_id)
    assert (result.state, result.exit_code) == ("error", 2) and google.writes_received == 0 and doc.snapshot() == before, result


def test_link_doc_names_on_a_doc_or_tab_that_is_not_there_is_not_found(google, titles, run_command) -> None:
    assert run_command("link_doc_names", google.doc_id).state == "not_found"
    google.add(google.text(f"{NEW}\n"), title=OWN_TITLE)
    assert run_command("link_doc_names", google.doc_id, "--tab", "Nowhere").state == "not_found" and google.writes_received == 0


# The write.


def test_a_change_before_the_write_of_link_doc_names_is_a_conflict(google, titles, run_command) -> None:
    doc = google.add(google.text(f"First words.\nSee {NEW}\n"), title=OWN_TITLE)
    google.before_write = lambda: doc.someone_inserts("First", "More. ")
    result = run_command("link_doc_names", google.doc_id)
    assert (result.state, result.exit_code) == ("conflict", 1) and doc.view() == f"More. First words.\nSee {NEW}\n", result


@pytest.mark.parametrize("failure", [503, 403])
def test_a_failed_write_of_link_doc_names_says_whether_it_may_have_landed(google, titles, run_command, failure) -> None:
    doc = google.add(google.text(f"{NEW}\n"), title=OWN_TITLE)
    before = doc.snapshot()
    google.write_failure = failure
    result = run_command("link_doc_names", google.doc_id)
    assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result
    may_have_landed = re.search(r"\b(may|might|could) have\b", result.reasons, re.IGNORECASE)
    assert bool(may_have_landed) == (failure != 403) and google.writes_received == 1, result


# Section 8: links in pending suggestions, in a read.


def test_a_read_shows_only_the_words_of_a_linked_name_that_is_pending_deletion(google, titles, read) -> None:
    google.add(google.text("See "), google.text("tools__contract", link=CONTRACT_URL, deleted_by="suggest.a"), google.text(" now.\n"), title=OWN_TITLE)
    out = read(include_links=True)
    assert "tools__contract" in out["text"] and "[[" not in out["text"] and CONTRACT_URL not in out["text"], out
    assert CONTRACT_URL in json.dumps(out["links"])


def test_a_read_shows_a_link_that_is_only_suggested_on_text_that_was_there(google, titles, run_ok, run_mcp_tool) -> None:
    doc = google.add(google.text("See this now.\n"), title=OWN_TITLE)
    for token in doc.tokens[5:9]:
        token["style_changes"] = {"suggest.a": {"link": {"url": OTHER}}}
    doc.add_thread("suggestion", "suggest.a", "The user")
    out = run_ok("read")
    assert out["text"].rstrip("\n") == f"See [+SUGGESTED_LINK:[this]({OTHER})] now.", out
    assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)["text"] == out["text"]
    assert OTHER in json.dumps(out["links"]) and [suggestion["type"] for suggestion in out["suggestions"]] == ["style"], out


# Section 7: link_doc_names --unattended.

LINKED = "Words before <tools__contract> and after it.\n"
PLAIN = LINKED.replace("<", "").replace(">", "")


def _configure(**settings) -> Path:
    config = Path.home() / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps(settings))
    return config


@pytest.fixture
def unattended(google, titles, run_command):
    """Run link_doc_names --unattended, and check its link_state, its exit code and that it writes to the doc only to add links."""
    _configure(website_docs=["another"])

    def run(link_state: str, *argv: str) -> dict:
        doc = google.docs[google.doc_id]
        before = doc.snapshot()
        result = run_command("link_doc_names", google.doc_id, "--unattended", *argv)
        expected = ("refused", 1) if link_state == "left_alone" else ("ok", 0)
        assert (result.out.get("link_state"), result.state, result.exit_code) == (link_state, *expected), result
        assert (doc.snapshot() != before) == (link_state == "linked" and "--dry-run" not in argv), result
        if link_state != "left_alone":
            assert bool(result.out["links"]) == result.out["changed"] == (link_state == "linked"), result
        return result.out

    return run


def test_unattended_links_names_once(google, unattended) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    unattended("linked", "--dry-run")
    unattended("linked")
    assert doc.view() == real(LINKED)
    unattended("nothing_to_link")


def test_unattended_has_nothing_to_link_in_a_doc_with_such_a_title(google, unattended) -> None:
    google.add(google.text(PLAIN), title="some__prompt")
    unattended("nothing_to_link")


@pytest.mark.parametrize("why", ["suggest_doc", "website_doc", "outside_the_folder", "scratchpad", "scratchpad_archive"])
def test_unattended_leaves_such_docs_alone(google, unattended, folder, why) -> None:
    google.add(google.text((SUGGEST if why == "suggest_doc" else "") + PLAIN), title=OWN_TITLE)
    if why == "website_doc":
        _configure(website_docs=["another", google.doc_id])
    if why == "outside_the_folder":
        keep_titles(google, TITLES)
    if why == "scratchpad":
        _configure(website_docs=["another"], scratchpad_id=google.doc_id)
    if why == "scratchpad_archive":
        google.docs[google.doc_id].title = "NN Scratchpad Archive 2026-12"
        keep_titles(google, {**TITLES, google.doc_id: "NN Scratchpad Archive 2026-12"})
    unattended("left_alone")


def test_unattended_without_a_usable_list_of_website_docs_is_an_error(google, titles, run_command) -> None:
    _configure()
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    before = doc.snapshot()
    assert run_command("link_doc_names", google.doc_id, "--unattended").state == "error" and doc.snapshot() == before


def test_unattended_reads_the_list_anew_once_when_it_lacks_the_doc(google, unattended, folder, run_command) -> None:
    google.add(google.text(PLAIN), title=OWN_TITLE).drive = {"parents": ["folder__elsewhere"]}
    run_command("list-folder")
    reads_for_a_list = google.lists_received
    keep_titles(google, TITLES)
    unattended("left_alone")
    assert google.lists_received == 2 * reads_for_a_list
    google.docs[google.doc_id].drive = {"parents": ["folder__below"]}
    keep_titles(google, TITLES)
    unattended("linked")
    assert google.lists_received == 3 * reads_for_a_list
    unattended("nothing_to_link")
    assert google.lists_received == 3 * reads_for_a_list


def test_unattended_works_on_the_first_tab_only(google, unattended, run_command) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    google.add_tab(doc, google.text(PLAIN))
    second = json.dumps(doc.tabs[1].tokens)
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("link_doc_names", google.doc_id, "--unattended", "--tab", "Second")
    assert wrong_usage.value.code == 2 and google.writes_received == 0
    unattended("linked")
    assert doc.view() == real(LINKED) and json.dumps(doc.tabs[1].tokens) == second


def test_unattended_links_a_name_again_when_someone_took_its_link_off(google, unattended) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    unattended("linked")
    for token in doc.tokens:
        token.get("text_style", {}).pop("link", None)
    doc.revision += 1
    unattended("linked")
    assert doc.view() == real(LINKED)


def test_a_change_before_the_write_of_unattended_is_a_conflict(google, unattended, run_command) -> None:
    doc = google.add(google.text(f"{PLAIN}End.\n"), title=OWN_TITLE)
    google.before_write = lambda: doc.someone_inserts("End.", "More. ")
    result = run_command("link_doc_names", google.doc_id, "--unattended")
    assert (result.state, result.exit_code) == ("conflict", 1) and doc.view() == f"{PLAIN}More. End.\n", result
    google.before_write = None
    unattended("linked")
