"""tools__contract, sections 2, 4, 7, 8 and 9: names of NN docs in new text become links, which names stay plain text, the kept list of titles, the short
form [[TITLE]] of such a link, in new text, in text to find and in a read, and link_doc_names, which links the names in the text that a doc already has.

In the expected text of these tests, <TITLE> stands for a link to the doc with that title.
"""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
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
    """Apply a change list to the doc, and check that every change was found in the doc afterwards."""

    def run(*changes: dict, **options) -> dict:
        out = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes), **options)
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
        ("edit-insert", ["--after", "old", "--text", f" {NEW}"], "Start old <tools__contract>, or <NN Glossary>. end.\n"),
        ("edit-append", ["--text", f" {NEW}"], "Start old end. <tools__contract>, or <NN Glossary>.\n"),
        ("edit-append", ["--text", f" {NEW}", "--suggest"], "Start old end. <tools__contract>, or <NN Glossary>.\n"),
    ],
    ids=["replace", "insert", "append", "append_suggest"],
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
@pytest.mark.parametrize("ops", [*([op] for op in CHANGES), list(CHANGES)], ids=[*CHANGES, "all"])
def test_names_in_a_change_list_become_links(google, titles, apply, ops, header) -> None:
    doc = google.add(google.text(header + "🎉 Start old end.\n"), google.table(["Name", "Meaning"], ["one", "first"]), google.text("End.\n"), title=OWN_TITLE)
    before = expected = doc.view()
    for op in ops if ops != list(CHANGES) else ["replace", "append", "table_row_insert", "table_cell_set"]:  # a second change of the same words overlaps
        _, old, new = CHANGES[op]
        expected = expected.replace(old, new)
    out = apply(*(CHANGES[op][0] for op in ops if len(ops) == 1 or op != "insert_after"))
    assert doc.view() == real(expected) and out["warnings"] == []
    assert doc.view(accepted=False) == (before if "#suggest" in header else doc.view())


def test_a_change_list_given_to_the_command_makes_links_too(google, titles, run_command, tmp_path) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps([{"op": "append", "text": f" {NEW}"}]))
    result = run_command("change-list-apply", google.doc_id, "--changes", str(changes))
    assert result.state == "applied" and result.out["warnings"] == [] and doc.view() == real("Text. <tools__contract>, or <NN Glossary>.\n"), result


@each_command
def test_a_dry_run_has_warnings_and_writes_nothing(google, titles, run_ok, name) -> None:
    doc = google.add(google.text("🎉 Start old end.\n"), title=OWN_TITLE)
    before = doc.snapshot()
    out = run_ok(name, *_argv(COMMANDS[name][0]), "--dry-run")
    assert doc.snapshot() == before and out["changed"] is True and out["warnings"] == []


def test_names_in_headings_bullets_and_several_lines_become_links(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", "\n# About tools__contract\n- 🙂 NN Glossary\nNN Glossary tools__contract tools__contract")
    assert doc.view() == real("Text.\nAbout <tools__contract>\n🙂 <NN Glossary>\n<NN Glossary> <tools__contract> <tools__contract>\n")
    kinds = [kind for kind, _ in doc.lines()]
    assert kinds == ["text", "h1", "bullet", "text"]


def test_a_name_in_a_later_tab_becomes_a_link_there(google, titles, run_ok) -> None:
    doc = google.add(google.text("A first tab with some words.\n"), title=OWN_TITLE)
    google.add_tab(doc, google.text("Text.\n"))
    first = doc.view()
    run_ok("edit-insert", "--after", "Text", "--text", " of tools__contract", "--tab", "Second")
    assert dataclasses.replace(doc, tabs=[doc.tabs[1]]).view() == real("Text of <tools__contract>.\n") and doc.view() == first


def test_an_append_that_tries_again_links_the_name_at_its_new_place(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)

    def someone_else_writes_once() -> None:
        google.before_write = None
        doc.someone_inserts("Text", "Some more words. ")

    google.before_write = someone_else_writes_once
    run_ok("edit-append", "--text", " See tools__contract.")
    assert doc.view() == real("Some more words. Text. See <tools__contract>.\n")


# Which names count, and which stay plain text.


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        ("NN Glossary Words", "<NN Glossary Words>"),
        ("NN Glossary, NN Glossary Words, NN Glossary", "<NN Glossary>, <NN Glossary Words>, <NN Glossary>"),
        ("Tools__contract, TOOLS__CONTRACT, nn Glossary, NN glossary", "Tools__contract, TOOLS__CONTRACT, nn Glossary, NN glossary"),
        ("Meeting notes, NNotes", "Meeting notes, NNotes"),
        ("NN rules (v1.2), NN rules (v1x2)", "<NN rules (v1.2)>, NN rules (v1x2)"),
    ],
    ids=["longer", "longer_and_shorter", "letter_case", "titles_that_do_not_count", "marks_in_a_title"],
)
def test_only_exact_titles_that_count_become_links(google, titles, run_ok, new, expected) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", f" {new} and {CONTROL}.")
    assert doc.view() == real(f"Text. {expected} and <{CONTROL}>.\n") and out["warnings"] == []


@pytest.mark.parametrize("own_title", ["NN Glossary Words", OWN_TITLE], ids=["own_title", "title_of_two_docs"])
def test_a_shorter_title_stays_plain_inside_a_longer_one_that_does(google, titles, run_ok, own_title) -> None:
    twins = {} if own_title != OWN_TITLE else {"IdLongTwin_0123456789-abcdefghijklmnopqrstuv": "NN Glossary Words"}
    keep_titles(google, {**TITLES, **twins, google.doc_id: own_title})
    doc = google.add(google.text("Text.\n"), title=own_title)
    run_ok("edit-append", "--text", f" NN Glossary Words and {CONTROL}.")
    assert doc.view() == real(f"Text. NN Glossary Words and <{CONTROL}>.\n")


def test_a_longer_title_that_may_not_stand_there_leaves_the_shorter_one_its_link(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", " NN Glossary Words.md")
    assert doc.view() == real("Text. <NN Glossary> Words.md\n")


@pytest.mark.parametrize(
    ("old", "after", "new", "expected"),
    [
        ("NN now.\n", "NN", f" Glossary, {CONTROL},", f"NN Glossary, <{CONTROL}>, now.\n"),
        ("Our Words now.\n", "Our", f" {CONTROL}, NN Glossary", f"Our <{CONTROL}>, NN Glossary Words now.\n"),
    ],
    ids=["a_name_that_starts_in_the_doc", "a_longer_name_that_ends_in_the_doc"],
)
def test_a_name_that_is_only_partly_in_the_new_text_stays_plain(google, titles, run_ok, old, after, new, expected) -> None:
    doc = google.add(google.text(old), title=OWN_TITLE)
    run_ok("edit-insert", "--after", after, "--text", new)
    assert doc.view() == real(expected)


@pytest.mark.parametrize("before", ["a", "é", "7", "_", "/", "\\", ".", "-", "#", "$", "@", "=", "~"])
def test_a_name_directly_after_such_a_character_stays_plain(google, titles, run_ok, before) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", f" See {before}tools__contract and {CONTROL}.")
    assert doc.view() == real(f"Text. See {before}tools__contract and <{CONTROL}>.\n")


@pytest.mark.parametrize("after", ["a", "é", "7", "_", "/", "\\", "-", "(", "=", ".md", ".7", "._", "](notes.md)"])
def test_a_name_directly_before_such_a_character_stays_plain(google, titles, run_ok, after) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    before = "[" if after.startswith("]") else ""
    run_ok("edit-append", "--text", f" See {before}tools__contract{after} and {CONTROL}.")
    assert doc.view() == real(f"Text. See {before}tools__contract{after} and <{CONTROL}>.\n")


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("(", ")"),
        ("[", "]"),
        ('"', '"'),
        ("“", "”"),
        ("**", "**"),
        ("🙂", "🙂"),
        (":", ":"),
        (",", ","),
        ("", "."),
        ("", "..."),
        ("", ".)"),
        ("", "?"),
        ("", "'s"),
    ],
    ids=["round", "square", "quotes", "curly_quotes", "stars", "emoji", "colon", "comma", "full_stop", "dots", "stop_and_bracket", "question", "apostrophe"],
)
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
        ("~~~\ntools__contract\n~~~", None),
        ("`a` tools__contract `b`", "`a` <tools__contract> `b`"),
        ("`a\ntools__contract\nb`", "`a\n<tools__contract>\nb`"),
        ("https://example.com/search?q=path:tools__contract", None),
        ("http://example.com/search?q=path:tools__contract&page:2", None),
        ("https://example.com/search?q=path: tools__contract", "https://example.com/search?q=path: <tools__contract>"),
    ],
    ids=[
        "linked_already",
        "backticks",
        "backtick_block",
        "tilde_block",
        "between_two_codes",
        "backticks_on_other_lines",
        "end_of_address",
        "middle_of_address",
        "after_address_and_space",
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
        ("Run src now.\n", "sr", f" {CONTROL} or tools__contract", f"Run sr <{CONTROL}> or tools__contractc now.\n"),
        ("Run .md now.\n", "Run ", f"{CONTROL} or tools__contract", f"Run <{CONTROL}> or tools__contract.md now.\n"),
        ("Run . Now.\n", "Run ", f"{CONTROL} or tools__contract", f"Run <{CONTROL}> or <tools__contract>. Now.\n"),
        ("`a` now.\n", "`a` ", "tools__contract, ", "`a` <tools__contract>, now.\n"),
        ("`a`  `b` now.\n", "`a` ", "tools__contract", "`a` <tools__contract> `b` now.\n"),
        ("`run it` now.\n", "run ", f"tools__contract`, {CONTROL}, `", f"`run tools__contract`, <{CONTROL}>, `it` now.\n"),
        (
            "Go to https://example.com/?q=path: now.\n",
            "path:",
            f"tools__contract or {CONTROL}",
            f"Go to https://example.com/?q=path:tools__contract or <{CONTROL}> now.\n",
        ),
    ],
    ids=["slash_before", "letter_after", "ending_after", "full_stop_after", "code_before", "between_two_codes", "backticks_around", "address_before"],
)
def test_text_already_in_the_paragraph_counts(google, titles, run_ok, old, after, new, expected) -> None:
    doc = google.add(google.text(old), title=OWN_TITLE)
    run_ok("edit-insert", "--after", after, "--text", new)
    assert doc.view() == real(expected)


@pytest.mark.parametrize("name", ["edit-replace", "suggest-replace"])
@pytest.mark.parametrize(("find", "expected"), [("old", "In src/tools__contract now.\n"), ("src/old", "In <tools__contract> now.\n")], ids=["kept", "replaced"])
def test_only_text_that_stays_beside_a_replacement_counts(google, titles, run_ok, name, find, expected) -> None:
    doc = google.add(google.text("In src/old now.\n"), title=OWN_TITLE)
    run_ok(name, "--find", find, "--replace", "tools__contract")
    run_ok("edit-append", "--text", f" {CONTROL}")
    assert doc.view() == real(f"{expected[:-1]} <{CONTROL}>\n")


def test_appends_in_one_list_count_as_one_text(google, titles, apply) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    apply({"op": "append", "text": " In src/"}, {"op": "append", "text": "tools__contract"}, {"op": "append", "text": f" or {CONTROL}"})
    assert doc.view() == real(f"Text. In src/tools__contract or <{CONTROL}>\n")


@pytest.mark.parametrize(
    "old", ["```\nuv sync\n```\nEnd.\n", "~~~\nuv sync\n~~~\nEnd.\n", "\ue907uv sync\n\ue907\nEnd.\n"], ids=["backticks", "tildes", "googles_own"]
)
def test_a_name_put_into_a_code_block_of_the_doc_stays_plain(google, titles, run_ok, old) -> None:
    doc = google.add(google.text(old), title=OWN_TITLE)
    run_ok("edit-insert", "--after", "uv sync", "--text", "\ntools__contract")
    run_ok("edit-append", "--text", f" {CONTROL}")
    assert doc.view() == real(old.replace("uv sync", "uv sync\ntools__contract").replace("End.", f"End. <{CONTROL}>"))


@pytest.mark.parametrize("font", ["Courier New", "Roboto Mono", "Consolas", "Menlo"])
def test_a_name_that_takes_a_monospaced_font_stays_plain(google, titles, run_ok, font) -> None:
    doc = google.add(google.text("Use "), google.text("uv sync", font=font), google.text(" now.\n"), title=OWN_TITLE)
    run_ok("edit-insert", "--after", "uv sync", "--text", " tools__contract")
    run_ok("edit-insert", "--after", "Use ", "--text", f"{CONTROL} and ")
    assert doc.view() == real(f"Use <{CONTROL}> and uv sync tools__contract now.\n")


def test_a_name_beside_text_in_another_font_becomes_a_link(google, titles, run_ok) -> None:
    doc = google.add(google.text("Use this now.\n", font="Georgia"), title=OWN_TITLE)
    run_ok("edit-insert", "--after", "this", "--text", " tools__contract")
    assert doc.view() == real("Use this <tools__contract> now.\n")


def test_a_name_at_the_start_of_a_paragraph_takes_the_font_of_the_text_after_it(google, titles, run_ok) -> None:
    doc = google.add(google.text("One.\n"), google.text("uv sync", font="Courier New"), google.text("\nThree.\n"), title=OWN_TITLE)
    run_ok("edit-insert", "--after", "One.\n", "--text", "tools__contract ")
    run_ok("edit-insert", "--after", "Three", "--text", f" {CONTROL}")
    assert doc.view() == real(f"One.\ntools__contract uv sync\nThree <{CONTROL}>.\n")


@pytest.mark.parametrize(("code", "expected"), [("wo", "Use <tools__contract> now.\n"), ("rd", "Use tools__contract now.\n")], ids=["first_half", "last_half"])
def test_a_replacement_takes_the_font_of_the_old_texts_last_character(google, titles, replace, code, expected) -> None:
    doc = google.add(google.text("Use word now.\nEnd.\n"), title=OWN_TITLE)
    style_words(doc, code, weightedFontFamily={"fontFamily": "Courier New"})
    replace("word", "tools__contract")
    replace("End", CONTROL)
    assert doc.view() == real(f"{expected}<{CONTROL}>.\n")


def test_a_new_table_row_takes_its_fonts_from_the_row_above_cell_by_cell(google, titles, apply) -> None:
    doc = google.add(google.table(["Name", "Meaning"], ["one", "first"], ["two", "second"]), google.text("End.\n"), title=OWN_TITLE)
    style_words(doc, "first\n", weightedFontFamily={"fontFamily": "Courier New"})
    style_words(doc, "two\n", weightedFontFamily={"fontFamily": "Courier New"})  # the row below, which doesn't count
    apply({"op": "table_row_insert", "find": "one", "cells": ["tools__contract", "NN Glossary"]})
    assert doc.view() == real("Name\nMeaning\none\nfirst\n<tools__contract>\nNN Glossary\ntwo\nsecond\nEnd.\n")


def test_a_name_that_replaces_monospaced_text_stays_plain(google, titles, run_ok) -> None:
    doc = google.add(google.text("uv sync old now\n", font="Courier New"), google.text("End.\n"), title=OWN_TITLE)
    run_ok("edit-replace", "--find", "old", "--replace", "tools__contract")
    run_ok("edit-append", "--text", f" {CONTROL}")
    assert doc.view() == real(f"uv sync tools__contract now\nEnd. <{CONTROL}>\n")


def test_the_docs_own_title_stays_plain(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", f" {OWN_TITLE} and {CONTROL}.")
    assert doc.view() == real(f"Text. {OWN_TITLE} and <{CONTROL}>.\n") and out["warnings"] == []


def test_a_title_that_two_docs_have_stays_plain_and_a_warning_says_so(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    out = run_ok("edit-append", "--text", f" {TWIN} and {CONTROL}.")
    assert doc.view() == real(f"Text. {TWIN} and <{CONTROL}>.\n")
    assert TWIN in "\n".join(out["warnings"]), out


def test_each_doc_of_a_list_has_its_own_title_and_warnings(google, titles, run_mcp_tool) -> None:
    contract_id = next(doc_id for doc_id, title in TITLES.items() if title == "tools__contract")
    own, contract = google.add(google.text("Text.\n"), title=OWN_TITLE), google.add(google.text("Text.\n"), doc_id=contract_id, title="tools__contract")
    changes = [{"op": "append", "text": f" tools__contract, {CONTROL}, {TWIN}"}, {"op": "append", "doc": contract_id, "text": f" tools__contract, {CONTROL}"}]
    out = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert out.get("output_state") == "applied", out
    assert own.view() == real(f"Text. <tools__contract>, <{CONTROL}>, {TWIN}\n") and contract.view() == real(f"Text. tools__contract, <{CONTROL}>\n")
    warnings = {result["document_id"]: result["warnings"] for result in out["docs"]}
    assert TWIN in "\n".join(warnings[google.doc_id]) and warnings[contract_id] == []


# Docs and commands that are left out. The same titles make a link elsewhere, so the list of titles is in use.


@pytest.mark.parametrize("ending", ["__prompt", "__instructions", "__handoff"])
def test_no_names_are_linked_in_a_doc_with_such_a_title(google, titles, run_mcp_tool, ending) -> None:
    left_out = google.add(google.text("Text.\n"), title=f"some{ending}")
    other = google.add(google.text("Text.\n"), doc_id="Other_0123456789-abcdefghijklmnopqrstuvwxyz", title=f"some{ending}_notes")
    changes = [{"op": "append", "text": f" {NEW}"}, {"op": "append", "doc": other.doc_id, "text": f" {NEW}"}]
    out = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert out.get("output_state") == "applied" and left_out.view() == f"Text. {NEW}\n", out
    assert other.view() == real("Text. <tools__contract>, or <NN Glossary>.\n")


def test_edit_replace_all_makes_headings_but_no_name_links_in_a_prompt_doc(google, titles, run_ok) -> None:
    doc = google.add(google.text("Old.\n"), title="some__prompt")
    run_ok("edit-replace-all", "--text", f"# Title\n{NEW}", "--expected-revision-id", "rev-1")
    assert doc.view() == f"Title\n{NEW}\n" and doc.lines()[0] == ("h1", "Title")
    doc.title = OWN_TITLE
    run_ok("edit-append", "--text", f" {CONTROL}")
    assert doc.view() == real(f"Title\n{NEW} <{CONTROL}>\n")


@pytest.mark.parametrize("way", ["command", "mcp", "change_list"])
def test_comments_and_replies_link_no_names(google, titles, run_ok, run_mcp_tool, apply, way) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    doc.add_thread("comment", "comment.a", "The user")
    if way == "command":
        run_ok("comment", "--quote", "Text", "--text", NEW)
        run_ok("reply", "--comment-id", "comment.a", "--text", NEW)
    elif way == "mcp":
        run_mcp_tool("gdocs_comment", doc_id_or_url=google.doc_id, quote="Text", text=NEW)
        run_mcp_tool("gdocs_reply", doc_id_or_url=google.doc_id, comment_id="comment.a", text=NEW)
    else:
        apply({"op": "comment", "find": "Text", "text": NEW}, {"op": "reply", "comment_id": "comment.a", "text": NEW})
    assert doc.comments[0]["replies"][0]["content"] == NEW and doc.comments[1]["headPost"]["content"] == NEW
    run_ok("edit-append", "--text", f" {CONTROL}")
    assert doc.view().endswith(real(f"Text. <{CONTROL}>\n"))


@pytest.mark.parametrize("way", ["command", "mcp"])
def test_entries_link_no_names(google, titles, run_ok, run_mcp_tool, way) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    if way == "command":
        run_ok("entry-post", "--to", "agy", NEW)
    else:
        run_mcp_tool("gdocs_entry_post", doc_id_or_url=google.doc_id, to=["agy"], text=NEW)
    entry = doc.view().splitlines()[-1]
    assert entry.endswith(f"→ agy] {NEW}"), entry
    run_ok("edit-append", "--text", f"\n{CONTROL}")
    assert doc.view().endswith(real(f"{entry}\n<{CONTROL}>\n"))


def test_archived_entries_link_no_names(google, titles, run_ok) -> None:
    entries = [f"[2026-01-0{day} 10:00 PST — claude → agy] {NEW}\n" for day in (1, 2)]
    doc = google.add(google.text("Intro.\n" + "".join(entries)), title=OWN_TITLE)
    run_ok("archive-entries", "--archive-title-prefix", "Archive", "--folder", google.nn_folder_id, "--apply")
    (archive,) = [other for other in google.docs.values() if other is not doc]
    assert entries[0].strip() in archive.view() and doc.view() == "Intro.\n" + entries[1]
    keep_titles(google, TITLES)  # archive-entries makes a doc, which may delete the kept list
    run_ok("edit-append", "--text", f" {CONTROL}")
    assert doc.view().endswith(real(f" <{CONTROL}>\n"))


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
        ("See [tools__contract][1] here", None),
        ("See src/tools__contract.md", None),
        ("See `cat tools__contract`", "See cat tools__contract"),
        ("```\ntools__contract\n```", "\ue907tools__contract\n\ue907"),
        ("~~~\ntools__contract\n~~~", None),
        (f"[all of tools__contract here]({OTHER})", None),
        ("New__page itself", None),
        ("See https://example.com/search?q=path:tools__contract", None),
        ("See https://example.com/search?q=path: tools__contract", "See https://example.com/search?q=path: <tools__contract>"),
    ],
    ids=[
        "names",
        "square_brackets",
        "reference",
        "path",
        "backticks",
        "backtick_block",
        "tilde_block",
        "linked_already",
        "own_title",
        "in_address",
        "after_address_and_space",
    ],
)
def test_create_links_names_by_the_same_rules_and_none_in_square_brackets(google, titles, create, line, expected) -> None:
    keep_titles(google, {**TITLES, "IdOldPage_0123456789-abcdefghijklmnopqrstuvw": "New__page"})
    doc, out = create(f"{line}\n\nThen {CONTROL}.\n", title="New__page")
    assert doc.view() == real(f"{expected or line}\n\nThen <{CONTROL}>.\n") and out["warnings"] == []


def test_create_warns_of_a_title_that_two_docs_have(google, titles, create) -> None:
    doc, out = create(f"See {TWIN} and {CONTROL}.\n")
    assert doc.view() == real(f"See {TWIN} and <{CONTROL}>.\n") and TWIN in "\n".join(out["warnings"]), out


@pytest.mark.parametrize("ending", ["__prompt", "__instructions", "__handoff"])
def test_create_links_no_names_in_a_doc_with_such_a_title(google, titles, create, ending) -> None:
    doc, _ = create(f"{NEW}\n", title=f"some{ending}")
    keep_titles(google, TITLES)  # the first create deleted the kept list
    other, _ = create(f"{NEW}\n", title=f"some{ending}_notes")
    assert doc.view() == f"{NEW}\n" and other.view() == real("<tools__contract>, or <NN Glossary>.\n")


# Section 4: the link of the replaced text, and a replacement with the same text.


@pytest.fixture(params=["edit-replace", "suggest-replace", "change_list"])
def replace(request, google, run_ok, apply):
    """Replace text in the doc, by each of the three ways."""

    def run(find: str, new: str, *, preserve_link: bool = True) -> dict:
        if request.param == "change_list":
            return apply({"op": "replace", "find": find, "text": new, "preserve_link": preserve_link})
        return run_ok(request.param, "--find", find, "--replace", new, *([] if preserve_link else ["--no-preserve-link"]))

    return run


@pytest.mark.parametrize(
    ("find", "new", "preserve_link", "expected"),
    [
        ("old words", "all of tools__contract", True, f"See [all of tools__contract]({OTHER}) now, stop."),
        ("old words", "tools__contract", True, "See <tools__contract> now, stop."),
        ("old words", TWIN, True, f"See [{TWIN}]({OTHER}) now, stop."),
        ("old words", OWN_TITLE, True, f"See [{OWN_TITLE}]({OTHER}) now, stop."),
        ("old words", f"[this]({OTHER}2) and tools__contract", True, f"See [this]({OTHER}2) and <tools__contract> now, stop."),
        ("old words", "all of tools__contract", False, "See all of <tools__contract> now, stop."),
        ("See old words", "See tools__contract", True, "See <tools__contract> now, stop."),
    ],
    ids=["more_than_a_name", "one_name", "one_name_of_two_docs", "own_title", "a_link_of_its_own", "link_dropped", "only_partly_a_link"],
)
def test_a_kept_link_and_a_name(google, titles, replace, find, new, preserve_link, expected) -> None:
    doc = google.add(google.text("See "), google.text("old words", link=OTHER), google.text(" now, stop.\n"), title=OWN_TITLE)
    replace(find, new, preserve_link=preserve_link)
    replace("stop", CONTROL)
    assert doc.view() == real(expected.replace("stop", f"<{CONTROL}>") + "\n")


@pytest.mark.parametrize("words", ["tools__contract", "all of tools__contract"], ids=["one_name", "more_than_a_name"])
def test_the_same_text_without_its_link_stays_plain(google, titles, replace, words) -> None:
    contract_id = next(doc_id for doc_id, title in TITLES.items() if title == "tools__contract")
    doc = google.add(google.text("See "), google.text(words, link=address(contract_id)), google.text(" now, stop.\n"), title=OWN_TITLE)
    assert replace(words, words, preserve_link=False)["changed"] is True
    replace("stop", CONTROL)
    assert doc.view() == real(f"See {words} now, <{CONTROL}>.\n")


def test_a_name_put_directly_after_a_link_gets_only_its_own_link(google, titles, run_ok) -> None:
    doc = google.add(google.text("See "), google.text("old words", link=OTHER), google.text(" now.\n"), title=OWN_TITLE)
    run_ok("edit-insert", "--after", "old words", "--text", ", all of tools__contract here")
    assert doc.view() == real(f"See [old words]({OTHER}), all of <tools__contract> here now.\n")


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


@pytest.mark.parametrize("link", [None, OTHER], ids=["no_link", "another_link"])
def test_a_cell_set_to_the_same_text_is_written_only_to_replace_another_link(google, titles, apply, link) -> None:
    doc = google.add(google.table(["Name", "Meaning"], ["one", "See tools__contract."]), google.text("End.\n"), title=OWN_TITLE)
    if link:
        style_words(doc, "tools__contract", link={"url": link})
    before = doc.snapshot()
    out = apply({"op": "table_cell_set", "row_key": "one", "column": "Meaning", "text": "See tools__contract."})
    assert out["changed"] is bool(link) and google.writes_received == bool(link)
    if link:
        assert doc.view() == real("Name\nMeaning\none\nSee <tools__contract>.\nEnd.\n")
    else:
        assert doc.snapshot() == before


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


@pytest.mark.parametrize("title", ["some__prompt", "some__instructions", "some__handoff"])
def test_the_list_is_not_read_for_a_doc_that_is_left_out(google, folder, run_ok, create, title) -> None:
    google.add(google.text("Text.\n"), title=title)
    run_ok("edit-append", "--text", f" {NEW}")
    create(f"{NEW}\n", title=title)
    assert google.lists_received == 0


def test_the_list_is_not_read_for_commands_that_are_left_out(google, folder, run_ok) -> None:
    entries = [f"[2026-01-0{day} 10:00 PST — claude → agy] {NEW}\n" for day in (1, 2)]
    google.add(google.text("Intro.\n" + "".join(entries)), title=OWN_TITLE)
    run_ok("comment", "--quote", "Intro", "--text", NEW)
    run_ok("reply", "--comment-id", google.docs[google.doc_id].comments[0]["commentId"], "--text", NEW)
    run_ok("entry-post", "--to", "agy", NEW)
    assert google.lists_received == 0


def test_the_list_is_not_read_for_a_replacement_with_the_same_text(google, folder, replace) -> None:
    google.add(google.text("See tools__contract now.\n"), title=OWN_TITLE)
    replace("tools__contract", "tools__contract")
    assert google.lists_received == 0


@pytest.mark.parametrize("old", ["```\nuv sync\n```\n", "~~~\nuv sync\n~~~\n", "\ue907uv sync\n\ue907\n", "Run `uv sync` now.\n", None])
def test_the_list_is_not_read_for_text_that_lands_in_code(google, folder, run_ok, old) -> None:
    google.add(google.text(old) if old else google.text("uv sync now\n", font="Courier New"), title=OWN_TITLE)
    run_ok("edit-insert", "--after", "uv sync", "--text", " tools__contract")
    assert google.lists_received == 0


@pytest.mark.parametrize("is_dry_run", [False, True], ids=["real_run", "dry_run"])
def test_a_change_list_has_warnings_also_when_changes_are_refused(google, titles, run_mcp_tool, is_dry_run) -> None:
    google.add(google.text("Text.\n"), title=OWN_TITLE)
    lost, found = {"op": "replace", "find": "lost", "text": NEW}, {"op": "append", "text": f" {TWIN}"}
    refused = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=[lost], dry_run=is_dry_run)
    assert (refused["output_state"], refused["warnings"]) == ("refused", []), refused
    partly = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=[lost, found], dry_run=is_dry_run)
    assert partly["output_state"] == "partly_applied" and TWIN in "".join(partly["warnings"]), partly


@pytest.mark.parametrize(
    "spoil",
    [
        lambda google, titles: keep_titles(google, titles, age=timedelta(minutes=70)),
        lambda google, titles: keep_titles(google, titles, age=-timedelta(days=1)),
        lambda google, titles: keep_titles(google, titles).write_text("{"),
        lambda google, titles: keep_titles(google, titles).write_text("[]"),
        lambda google, titles: keep_titles(google, titles).write_text(json.dumps({"docs": titles})),
        lambda google, titles: keep_titles(google, titles).write_text(json.dumps({"saved_at": "today", "docs": titles})),
        lambda google, titles: keep_titles(google, list(titles.values())),
        lambda google, titles: keep_titles(google, dict.fromkeys(titles, 7)),
        lambda google, titles: keep_titles(google, titles).write_bytes(b"\xff\xfe\x00"),
    ],
    ids=["too_old", "in_the_future", "broken_json", "a_list", "no_time", "a_bad_time", "docs_is_a_list", "titles_are_numbers", "not_text"],
)
def test_a_kept_list_that_cannot_be_used_is_ignored_and_written_again(google, folder, run_ok, spoil) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    spoil(google, {"IdWrong_0123456789-abcdefghijklmnopqrstuvwxy": "tools__contract"})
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


NO_LIST = [403, 503, httpx.ReadTimeout, httpx.ConnectError]


@pytest.mark.parametrize("failure", NO_LIST, ids=lambda failure: getattr(failure, "__name__", str(failure)))
@pytest.mark.parametrize("is_kept", [False, True], ids=["no_kept_list", "kept_too_long"])
def test_without_a_readable_list_the_text_goes_in_plain_with_a_warning(google, folder, run_ok, failure, is_kept) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    if is_kept:
        keep_titles(google, TITLES, age=timedelta(hours=2))
    google.list_failure = failure
    out = run_ok("edit-append", "--text", f" {NEW}")
    assert doc.view() == f"Text. {NEW}\n" and out["changed"] is True and len(out["warnings"]) >= 1, out
    google.list_failure = None
    assert run_ok("edit-append", "--text", f" {CONTROL}")["warnings"] == [] and doc.view() == real(f"Text. {NEW} <{CONTROL}>\n")


@each_command
def test_no_command_fails_without_a_readable_list(google, folder, write, name) -> None:
    doc = google.add(google.text("🎉 Start old end.\n"), title=OWN_TITLE)
    google.list_failure = 503
    out = write(name)
    assert out.get("output_state") == "ok" and out["warnings"], out
    assert doc.view() == re.sub(r"[<>]", "", COMMANDS[name][1])


def test_a_change_list_and_create_do_not_fail_without_a_readable_list(google, folder, apply, create) -> None:
    doc = google.add(google.text("🎉 Start old end.\n"), title=OWN_TITLE)
    google.list_failure = 503
    assert apply({"op": "append", "text": f" {NEW}"})["warnings"] and doc.view() == f"🎉 Start old end. {NEW}\n"
    new, out = create(f"{NEW}\n")
    assert out["warnings"] and new.view() == f"{NEW}\n"


def test_a_kept_link_stays_when_the_list_cannot_be_read(google, folder, run_ok) -> None:
    doc = google.add(google.text("See "), google.text("old words", link=OTHER), google.text(" now.\n"), title=OWN_TITLE)
    google.list_failure = 503
    assert run_ok("edit-replace", "--find", "old words", "--replace", "tools__contract")["warnings"]
    assert doc.view() == f"See [tools__contract]({OTHER}) now.\n"


@each_command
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


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", "Owner: x · #suggest\n"], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("op", CHANGES)
def test_short_links_in_a_change_list_become_links(google, titles, apply, op, header) -> None:
    doc = google.add(google.text(header + "🎉 Start old end.\n"), google.table(["Name", "Meaning"], ["one", "first"]), google.text("End.\n"), title=PROMPT)
    before = doc.view()
    change, old, new = CHANGES[op]
    out = apply(json.loads(json.dumps(change).replace(NEW, SHORT)))
    assert doc.view() == real(before.replace(old, new)) and out["warnings"] == []
    assert doc.view(accepted=False) == (before if "#suggest" in header else doc.view())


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


def test_a_short_link_to_the_doc_itself_becomes_a_link(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", f" [[{OWN_TITLE}]]")
    assert doc.view() == f"Text. [{OWN_TITLE}]({address(google.doc_id)})\n"


@pytest.mark.parametrize("code", ["`cat {}`", "```\n{}\n```", "~~~\n{}\n~~~", "src/{}.md"], ids=["backticks", "backtick_block", "tilde_block", "path"])
def test_short_links_become_links_where_names_stay_plain(google, titles, run_ok, code) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", "\n" + code.format("[[tools__contract]]"))
    assert doc.view() == real("Text.\n" + code.format("<tools__contract>") + "\n")


def test_a_short_link_in_monospaced_text_becomes_a_link(google, titles, run_ok) -> None:
    doc = google.add(google.text("uv sync now\n", font="Courier New"), title=OWN_TITLE)
    run_ok("edit-insert", "--after", "uv sync", "--text", " [[tools__contract]]")
    assert doc.view() == real("uv sync <tools__contract> now\n")


def test_short_links_in_headings_and_bullets_become_links(google, titles, run_ok) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    run_ok("edit-append", "--text", "\n# About [[tools__contract]]\n- 🙂 [[NN Glossary]]\nEnd")
    assert doc.view() == real("Text.\nAbout <tools__contract>\n🙂 <NN Glossary>\nEnd\n")
    assert [kind for kind, _ in doc.lines()] == ["text", "h1", "bullet", "text"]


@pytest.mark.parametrize("way", ["command", "mcp", "change_list"])
def test_comments_and_replies_keep_a_short_link_as_typed(google, titles, run_ok, run_mcp_tool, apply, way) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    doc.add_thread("comment", "comment.a", "The user")
    if way == "command":
        run_ok("comment", "--quote", "Text", "--text", SHORT)
        run_ok("reply", "--comment-id", "comment.a", "--text", SHORT)
    elif way == "mcp":
        run_mcp_tool("gdocs_comment", doc_id_or_url=google.doc_id, quote="Text", text=SHORT)
        run_mcp_tool("gdocs_reply", doc_id_or_url=google.doc_id, comment_id="comment.a", text=SHORT)
    else:
        apply({"op": "comment", "find": "Text", "text": SHORT}, {"op": "reply", "comment_id": "comment.a", "text": SHORT})
    assert doc.comments[0]["replies"][0]["content"] == SHORT and doc.comments[1]["headPost"]["content"] == SHORT


# Double square brackets that aren't a short link.

NOT_SHORT = {
    "no_doc": ("[[no__page]]", "no__page"),
    "no_doc_after_nn": ("[[NN nothing]]", "NN nothing"),
    "other_letter_case": ("[[Tools__contract]]", "Tools__contract"),
    "two_docs": (f"[[{TWIN}]]", TWIN),
    "title_that_does_not_count": ("[[Meeting notes]]", None),
    "plain_words": ("[[plain words]]", None),
    "shell_test": ("if [[ -f a_b ]]; then", None),
    "spaces_around_a_title": ("[[ tools__contract ]]", None),
}


@pytest.mark.parametrize(("words", "warned_of"), NOT_SHORT.values(), ids=NOT_SHORT)
@pytest.mark.parametrize("way", ["append", "entry", "change_list"])
def test_other_words_in_double_brackets_stay_as_typed(google, titles, run_ok, post_entry, apply, way, words, warned_of) -> None:
    doc = google.add(google.text("Text.\n"), title=PROMPT)
    new = f"See {words} and [[{CONTROL}]]."
    if way == "append":
        out = run_ok("edit-append", "--text", f" {new}")
    else:
        out = post_entry(new) if way == "entry" else apply({"op": "append", "text": f" {new}"})
    assert doc.view().endswith(real(f" See {words} and <{CONTROL}>.\n"))
    assert out["warnings"] == [] if warned_of is None else warned_of in with_warnings(out), out


# Names inside double square brackets that aren't a short link, and whether a warning names the words.
NAME_INSIDE = {"NN Glossary draft": True, "see tools__contract": True, "see NN Glossary": False}
each_name_inside = pytest.mark.parametrize(("words", "is_warned"), NAME_INSIDE.items(), ids=NAME_INSIDE)


@each_name_inside
@each_command
def test_a_name_inside_other_words_in_double_brackets_stays_plain(google, titles, write, name, words, is_warned) -> None:
    doc = google.add(google.text("🎉 Start old end.\n"), title=OWN_TITLE)
    out = write(name, f"[[{words}]], or {CONTROL}.")
    assert out.get("output_state") == "ok" and doc.view() == real(COMMANDS[name][1].replace("<tools__contract>", f"[[{words}]]")), out
    assert words in with_warnings(out) if is_warned else out["warnings"] == [], out


@each_name_inside
@pytest.mark.parametrize("op", CHANGES)
def test_a_name_inside_other_words_in_double_brackets_stays_plain_in_a_change_list(google, titles, apply, op, words, is_warned) -> None:
    doc = google.add(google.text("🎉 Start old end.\n"), google.table(["Name", "Meaning"], ["one", "first"]), google.text("End.\n"), title=OWN_TITLE)
    change, old, new = CHANGES[op]
    expected = doc.view().replace(old, new.replace("<tools__contract>", f"[[{words}]]"))
    out = apply(json.loads(json.dumps(change).replace(NEW, f"[[{words}]], or {CONTROL}.")))
    assert doc.view() == real(expected)
    assert words in with_warnings(out) if is_warned else out["warnings"] == [], out


@each_name_inside
def test_a_name_inside_other_words_in_double_brackets_stays_plain_in_create(google, titles, create, words, is_warned) -> None:
    doc, out = create(f"See [[{words}]] and {CONTROL}.\n")
    assert doc.view() == real(f"See [[{words}]] and <{CONTROL}>.\n")
    assert words in with_warnings(out) if is_warned else out["warnings"] == [], out


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("See [[tools__contract]] here", "See <tools__contract> here"),
        ("See `cat [[tools__contract]]`", "See cat [[tools__contract]]"),
        ("```\n[[tools__contract]]\n```", "\ue907[[tools__contract]]\n\ue907"),
        ("~~~\n[[tools__contract]]\n~~~", None),
        ("See [[Meeting notes]]", None),
    ],
    ids=["link", "backticks", "backtick_block", "tilde_block", "no_title"],
)
@pytest.mark.parametrize("title", ["Fresh page", "fresh__prompt"])
def test_create_makes_short_links_outside_code(google, titles, create, title, line, expected) -> None:
    doc, out = create(f"{line}\n\nThen [[{CONTROL}]].\n", title=title)
    assert doc.view() == real(f"{expected or line}\n\nThen <{CONTROL}>.\n") and out["warnings"] == []


@pytest.mark.parametrize("words", ["no__page", TWIN])
def test_create_warns_of_a_short_link_without_one_doc(google, titles, create, words) -> None:
    doc, out = create(f"See [[{words}]] and [[{CONTROL}]].\n")
    assert doc.view() == real(f"See [[{words}]] and <{CONTROL}>.\n") and words in with_warnings(out), out


# A possible short link when the list of titles can't be read, or no folder is set.


def is_error(out: dict) -> bool:
    return "raised" in out or out.get("output_state") == "error"


@each_command
@pytest.mark.parametrize("title", [OWN_TITLE, PROMPT])
def test_a_short_link_is_not_written_without_a_readable_list(google, folder, write, title, name) -> None:
    doc = google.add(google.text("🎉 Start old end.\n"), title=title)
    before = doc.snapshot()
    google.list_failure = 503
    assert is_error(write(name, SHORT))
    assert doc.snapshot() == before and google.writes_received == 0
    google.list_failure = None
    assert write(name, SHORT)["output_state"] == "ok" and doc.view() == real(COMMANDS[name][1])


@pytest.mark.parametrize("failure", NO_LIST, ids=lambda failure: getattr(failure, "__name__", str(failure)))
def test_neither_a_dry_run_nor_an_entry_nor_an_old_list_hides_an_unreadable_list(google, folder, run_command, post_entry, failure) -> None:
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    before = doc.snapshot()
    keep_titles(google, TITLES, age=timedelta(hours=2))
    google.list_failure = failure
    assert run_command("edit-append", google.doc_id, "--text", SHORT, "--dry-run").state == "error"
    assert is_error(post_entry(SHORT))
    assert doc.snapshot() == before and google.writes_received == 0


def test_only_the_change_with_a_short_link_is_invalid_without_a_readable_list(google, folder, run_mcp_tool) -> None:
    doc = google.add(google.text("Start old end.\n"), google.table(["Name", "Meaning"], ["one", "first"]), google.text("End.\n"), title=PROMPT)
    google.list_failure = 503
    changes = [json.loads(json.dumps(CHANGES[op][0]).replace(NEW, SHORT)) for op in ("replace", "append", "table_row_insert", "table_cell_set")]
    changes += [{"op": "append", "text": " More."}, {"op": "comment", "find": "Start", "text": SHORT}]
    out = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert out.get("output_state") == "partly_applied", out
    assert [change["status"] for change in out["changes"]] == ["invalid"] * 4 + ["applied"] * 2, out
    assert doc.text() == "Start old end.\nName\nMeaning\none\nfirst\nEnd. More.\n" and doc.comments[0]["headPost"]["content"] == SHORT


def test_no_warning_of_an_unreadable_list_says_that_nothing_else_is_affected(google, folder, run_mcp_tool) -> None:
    google.add(google.text("Start old end.\n"), title=OWN_TITLE)
    google.list_failure = 503
    changes = [{"op": "replace", "find": "old", "text": SHORT}, {"op": "append", "text": f" {NEW}"}]
    out = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert [change["status"] for change in out["changes"]] == ["invalid", "applied"], out
    assert out["warnings"] and "nothing else" not in with_warnings(out).lower(), out


def test_create_makes_no_doc_for_a_short_link_without_a_readable_list(google, folder, run_command, run_mcp_tool, tmp_path) -> None:
    google.list_failure = 503
    docs = set(google.docs)
    page = tmp_path / "page.md"
    page.write_text(f"{SHORT}\n")
    assert run_command("create", "--title", "Fresh page", "--from-md", str(page)).state == "error"
    assert "raised" in run_mcp_tool("gdocs_create", title="Fresh page", markdown=f"{SHORT}\n")
    assert set(google.docs) == docs and google.writes_received == 0


@pytest.mark.parametrize("words", ["[[Meeting notes]]", "[[plain words]]", "if [[ -f a_b ]]; then", "[[ tools__contract ]]"])
def test_brackets_that_cannot_be_a_short_link_need_no_list(google, folder, run_ok, post_entry, words) -> None:
    doc = google.add(google.text("Text.\n"), title=PROMPT)
    google.list_failure = 503
    run_ok("edit-append", "--text", f" {words}")
    assert post_entry(words)["output_state"] == "ok"
    assert doc.view().startswith(f"Text. {words}\n") and doc.view().endswith(f"] {words}\n")


@each_command
def test_without_the_folder_variable_a_short_link_stays_as_typed_with_a_warning(google, folder, write, name, monkeypatch) -> None:
    keep_titles(google, TITLES)
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    doc = google.add(google.text("🎉 Start old end.\n"), title=OWN_TITLE)
    out = write(name, SHORT)
    assert out.get("output_state") == "ok" and "NN_GDOCS_DEFAULT_FOLDER" in with_warnings(out) and google.lists_received == 0, out
    assert doc.view() == re.sub(r"<([^<>]+)>", r"[[\1]]", COMMANDS[name][1])


FOR_THE_WARNING = {"[[no__page]]": True, "[[NN nothing]]": True, "[[Meeting notes]]": False, "if [[ -f a_b ]]; then": False}
each_for_the_warning = pytest.mark.parametrize(("words", "is_warned"), FOR_THE_WARNING.items(), ids=FOR_THE_WARNING)


def check_the_folder_warning(google, doc, out: dict, words: str, is_warned: bool) -> None:
    assert f"See {words}." in doc.view() and google.lists_received == 0
    assert "NN_GDOCS_DEFAULT_FOLDER" in with_warnings(out) if is_warned else out["warnings"] == [], out


@each_for_the_warning
@pytest.mark.parametrize("way", ["append", "change_list"])
def test_without_the_folder_variable_only_words_like_a_title_give_a_warning(google, folder, run_ok, apply, monkeypatch, way, words, is_warned) -> None:
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    new = f" See {words}."
    out = run_ok("edit-append", "--text", new) if way == "append" else apply({"op": "append", "text": new})
    check_the_folder_warning(google, doc, out, words, is_warned)


@each_for_the_warning
def test_without_the_folder_variable_an_entry_gives_the_same_warning(google, folder, post_entry, monkeypatch, words, is_warned) -> None:
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    doc = google.add(google.text("Text.\n"), title=OWN_TITLE)
    check_the_folder_warning(google, doc, post_entry(f"See {words}."), words, is_warned)


@each_for_the_warning
def test_without_the_folder_variable_create_gives_the_same_warning(google, folder, create, monkeypatch, words, is_warned) -> None:
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    doc, out = create(f"See {words}.\n")
    check_the_folder_warning(google, doc, out, words, is_warned)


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


@pytest.mark.parametrize("line", ["<tools__contract>", "tools__contract"], ids=["linked", "plain"])
def test_every_change_finds_the_short_form(google, titles, apply, line) -> None:
    def run(change: dict):
        named = "tools__contract"
        tokens = [google.text(f"See {named} now.\n"), google.table(["Name", named], [f"{named} row", f"{named} cell"]), google.text("End.\n")]
        doc = google.add(*tokens, title=PROMPT)
        if line.startswith("<"):
            for words in (f"{named} now", f"{named}\n", f"{named} row", f"{named} cell"):
                style_words(doc, words, link={"url": CONTRACT_URL})
        apply(change)
        return [words for _, words in doc.lines()], doc

    assert run({"op": "replace", "find": "See [[tools__contract]] now", "text": "Gone"})[0][0] == "Gone."
    assert run({"op": "insert_after", "find": "[[tools__contract]] now", "text": " and then"})[0][0] == "See tools__contract now and then."
    assert run({"op": "comment", "find": "See [[tools__contract]]", "text": "Why?"})[1].comments[0]["quoted"] == "See tools__contract"
    assert run({"op": "table_row_insert", "find": "[[tools__contract]] row", "cells": ["two", "three"]})[0][5:7] == ["two", "three"]
    cell = {"op": "table_cell_set", "row_key": "[[tools__contract]] row", "column": "[[tools__contract]]", "expect": "[[tools__contract]] cell", "text": "new"}
    assert run(cell)[0][4] == "new"


def test_any_words_in_double_brackets_are_found_as_typed_first(google, titles, replace) -> None:
    doc = google.add(google.text("Some words and [[some words]], then Some more.\n"), title=OWN_TITLE)
    replace("[[some words]]", "typed")
    assert doc.view() == "Some words and typed, then Some more.\n"
    doc = google.add(google.text("Some words and some words, then more.\n"), title=OWN_TITLE)
    replace("[[Some words]] and [[some words]]", "found")
    assert doc.view() == "found, then more.\n"


def test_words_found_without_their_brackets_can_still_be_missing_or_there_twice(google, titles, run_command, run_ok) -> None:
    doc = add_links(google, "One <tools__contract>, two tools__contract.\n")
    before = doc.snapshot()
    assert run_command("edit-replace", google.doc_id, "--find", "[[lost__page]]", "--replace", "x").state == "not_found"
    assert run_command("edit-replace", google.doc_id, "--find", "[[tools__contract]]", "--replace", "x").state == "refused"
    assert doc.snapshot() == before
    run_ok("edit-replace", "--find", "[[tools__contract]]", "--replace", "x", "--occurrence", "2")
    assert doc.view() == real("One <tools__contract>, two x.\n")


# Section 4: the short form in a replacement with the same text, and with the link of the old text.


def test_a_short_link_replaced_with_itself_is_not_written(google, titles, replace) -> None:
    doc = google.add(google.text("Owner: x · #edit · #last_edit: 2020-01-01\nSee "), google.text("tools__contract", link=CONTRACT_URL), google.text(" now.\n"))
    before = doc.snapshot()
    for text in ("[[tools__contract]]", "See [[tools__contract]] now"):
        assert replace(text, text)["changed"] is False
    assert google.writes_received == 0 and doc.snapshot() == before


def test_a_short_link_replaced_with_itself_needs_no_list(google, folder, replace) -> None:
    doc = add_links(google, "See <tools__contract> now.\n")
    before = doc.snapshot()
    google.list_failure = 503
    assert replace("[[tools__contract]]", "[[tools__contract]]")["changed"] is False
    assert google.writes_received == 0 and google.lists_received == 0 and doc.snapshot() == before


each_doc_title = pytest.mark.parametrize("title", [OWN_TITLE, "some__handoff"], ids=["ordinary_doc", "handoff_doc"])


@each_doc_title
@pytest.mark.parametrize("around", ["{}", "See {} now"], ids=["one_name", "more_than_a_name"])
@pytest.mark.parametrize("url", [CONTRACT_URL, OTHER, None], ids=["its_link", "another_link", "plain"])
def test_a_short_link_replaced_with_its_name_alone_is_not_written(google, titles, replace, title, around, url) -> None:
    parts = [google.text("Owner: x · #edit · #last_edit: 2020-01-01\nSee "), google.text("tools__contract", link=url), google.text(" now, stop.\n")]
    doc = google.add(*parts, title=title)
    before = doc.snapshot()
    assert replace(around.format("[[tools__contract]]"), around.format("tools__contract"))["changed"] is False
    assert google.writes_received == 0 and doc.snapshot() == before


@each_doc_title
@pytest.mark.parametrize("around", ["{}", "See {} now"], ids=["one_name", "more_than_a_name"])
def test_a_short_link_replaced_with_its_name_alone_loses_the_link_with_no_preserve_link(google, titles, replace, title, around) -> None:
    doc = add_links(google, "See <tools__contract> now, stop.\n", title=title)
    assert replace(around.format("[[tools__contract]]"), around.format("tools__contract"), preserve_link=False)["changed"] is True
    assert doc.view() == "See tools__contract now, stop.\n"


@pytest.mark.parametrize(("title", "expected"), [(OWN_TITLE, "See <tools__contract> now.\n"), ("some__handoff", "See tools__contract now.\n")])
@pytest.mark.parametrize("around", ["{}", "See {} now"], ids=["one_name", "more_than_a_name"])
def test_typed_double_brackets_replaced_with_the_name_alone_go_away(google, titles, replace, title, expected, around) -> None:
    doc = google.add(google.text("See [[tools__contract]] now.\n"), title=title)
    assert replace(around.format("[[tools__contract]]"), around.format("tools__contract"))["changed"] is True
    assert doc.view() == real(expected)


@pytest.mark.parametrize(
    ("find", "new", "expected"),
    [
        ("[[tools__contract]]", "new words", f"See [new words]({CONTRACT_URL}) now.\n"),
        ("[[tools__contract]]", "all of [[NN Glossary]]", "See all of <NN Glossary> now.\n"),
        ("[[tools__contract]] now", "[[NN Glossary]], [[tools__contract]]", "See <NN Glossary>, <tools__contract>.\n"),
    ],
    ids=["kept", "a_link_of_its_own", "partly_a_link"],
)
def test_the_old_link_and_a_short_link(google, titles, replace, find, new, expected) -> None:
    doc = add_links(google, "See <tools__contract> now.\n", title=PROMPT)
    replace(find, new)
    assert doc.view() == real(expected)


@pytest.mark.parametrize(("link", "changed"), [(CONTRACT_URL, False), (OTHER, True)], ids=["same_link", "another_link"])
def test_a_cell_set_to_a_short_link_it_already_has_is_not_written(google, titles, apply, link, changed) -> None:
    doc = google.add(google.table(["Name", "Meaning"], ["one", "See tools__contract."]), google.text("End.\n"), title=OWN_TITLE)
    style_words(doc, "tools__contract", link={"url": link})
    assert apply({"op": "table_cell_set", "row_key": "one", "column": "Meaning", "text": "See [[tools__contract]]."})["changed"] is changed
    assert google.writes_received == changed and doc.view() == real("Name\nMeaning\none\nSee <tools__contract>.\nEnd.\n")


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", "Owner: x · #suggest\n"], ids=["edit_doc", "suggest_doc"])
def test_an_empty_cell_gets_a_name_and_a_typed_link(google, titles, apply, header) -> None:
    doc = google.add(google.text(header), google.table(["Name", "Meaning"], ["one", ""]), google.text("End.\n"), title=OWN_TITLE)
    apply({"op": "table_cell_set", "row_key": "one", "column": "Meaning", "text": f"tools__contract and [this]({OTHER})"})
    assert doc.view() == header + real(f"Name\nMeaning\none\n<tools__contract> and [this]({OTHER})\nEnd.\n")


# Section 8: which links a read shows in the short form.

LONG_ONLY = {
    "other_address": ("tools__contract", OTHER),
    "with_a_tab": ("tools__contract", f"{CONTRACT_URL}?tab=t.1"),
    "with_a_heading": ("tools__contract", f"{CONTRACT_URL}#heading=h.1"),
    "without_edit": ("tools__contract", CONTRACT_URL.removesuffix("/edit")),
    "another_docs_address": ("tools__contract", address(list(TITLES)[1])),
    "more_words": ("all of tools__contract", CONTRACT_URL),
    "title_of_two_docs": (TWIN, address(list(TITLES)[6])),
    "title_that_does_not_count": ("Meeting notes", address(list(TITLES)[4])),
}


@pytest.fixture(params=["command", "mcp"])
def read(request, google, run_command, run_mcp_tool):
    """Read the doc, as the command or as the MCP tool. An option's name is the MCP tool's."""

    def run(**options) -> dict:
        if request.param == "mcp":
            return run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, **options)
        argv = [part for name, value in options.items() for part in (f"--{name.replace('_', '-')}", *([] if value is True else [str(value)]))]
        return run_command("read", google.doc_id, *argv).out

    return run


@pytest.mark.parametrize(("words", "url"), LONG_ONLY.values(), ids=LONG_ONLY)
def test_a_read_shows_only_links_to_a_docs_own_address_by_its_title_in_the_short_form(google, titles, read, words, url) -> None:
    google.add(google.text("See "), google.text(words, link=url), google.text(" or "), google.text(CONTROL, link=address(list(TITLES)[1])), google.text(".\n"))
    out = read()
    assert out["text"].rstrip("\n") == f"See [{words}]({url}) or [[{CONTROL}]].", out


@pytest.mark.parametrize("title", ["NN Plan [old]", "NN [old] Plan", "NN Plan [old", "NN Plan old]"])
def test_a_link_to_a_title_with_a_square_bracket_keeps_its_address(google, titles, run_command, run_mcp_tool, title) -> None:
    plan_id = "IdPlan_0123456789-abcdefghijklmnopqrstuvwxyz"
    keep_titles(google, {**TITLES, plan_id: title})
    google.add(
        google.text("See "),
        google.text(title, link=address(plan_id)),
        google.text(" or "),
        google.text(CONTROL, link=address(list(TITLES)[1])),
        google.text(".\n"),
    )
    out = run_command("read", google.doc_id).out
    assert out["links"] == [{"text": title, "url": address(plan_id)}], out
    for text in (out["text"], run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)["text"]):
        assert f"({address(plan_id)})" in text and f"[[{title}]]" not in text and f"[[{CONTROL}]]" in text, text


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


def test_a_suggested_new_link_has_the_short_form_or_its_address(google, titles, read, run_command) -> None:
    doc = google.add(google.text("See "), google.text("tools__contract", link=CONTRACT_URL, inserted_by="suggest.a"), google.text(" now.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    short, long = "[[tools__contract]]", f"[tools__contract]({CONTRACT_URL})"
    text = read()["text"]
    assert short in text and CONTRACT_URL not in text, text
    for out in (read(include_links=True), run_command("read", google.doc_id, "--link_addresses").out):
        assert long in out["text"] and short not in out["text"], out
        assert out["links"] == [{"text": "tools__contract", "url": CONTRACT_URL}], out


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


@pytest.mark.parametrize(
    "options",
    [[], ["--include-comments"], ["--include-suggestions"], ["--include-closed"], ["--outline-only"]],
    ids=lambda options: "".join(options) or "none",
)
def test_link_addresses_changes_nothing_else_in_the_output(google, titles, run_command, options) -> None:
    _mixed(google)
    short, long = (run_command("read", google.doc_id, *options, *more).out for more in ([], ["--link_addresses"]))
    changed = {name for name in {*short, *long} if short.get(name) != long.get(name)}
    whole = {"text", "header_before_first_hr"} | (set() if options and options != ["--include-closed"] else {"links"})
    assert changed <= whole and short.keys() == long.keys(), changed
    if "--outline-only" not in options:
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


def test_a_read_gets_the_list_only_for_a_link_that_could_be_short(google, folder, read) -> None:
    google.add(
        google.text("See tools__contract, "),
        google.text("this", link=OTHER),
        google.text(" and "),
        google.text("Meeting notes", link=CONTRACT_URL),
        google.text(".\n"),
    )
    assert f"[Meeting notes]({CONTRACT_URL})" in read()["text"] and google.lists_received == 0
    add_links(google, "See <tools__contract>.\n")
    assert read()["text"].rstrip("\n") == "See [[tools__contract]]." and google.lists_received > 0


@pytest.mark.parametrize("failure", [*NO_LIST, None], ids=lambda failure: getattr(failure, "__name__", str(failure)))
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
WRITERS = [*COMMANDS, *CHANGES, "entry-post", "create"]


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


@pytest.mark.parametrize("command", ["export", "gdocs_export_md"])
def test_an_export_gives_addresses_not_the_short_form(google, titles, run_ok, run_mcp_tool, command) -> None:
    add_links(google, "See <tools__contract> now.\n")
    out = run_ok("export") if command == "export" else run_mcp_tool(command, doc_id_or_url=google.doc_id)
    assert f"]({CONTRACT_URL})" in out["markdown"] and "[[" not in out["markdown"], out


def test_archived_entries_never_get_the_short_form(google, titles, run_ok) -> None:
    entries = [f"[2026-01-0{day} 10:00 PST — claude → agy] See <tools__contract> now.\n" for day in (1, 2)]
    doc = add_links(google, "Intro.\n" + "".join(entries))
    run_ok("archive-entries", "--archive-title-prefix", "Archive", "--folder", google.nn_folder_id, "--apply")
    (archive,) = [other for other in google.docs.values() if other is not doc]
    assert "tools__contract" in archive.text() and "[[" not in archive.text()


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
        ("tools__contract", "<tools__contract>"),
        ("🎉🎉 tools__contract 🙂, NN Glossary, tools__contract.", "🎉🎉 <tools__contract> 🙂, <NN Glossary>, <tools__contract>."),
        ("NN Glossary Words, NN Glossary and NN rules (v1.2)", "<NN Glossary Words>, <NN Glossary> and <NN rules (v1.2)>"),
        ('(tools__contract) "tools__contract", **tools__contract** [tools__contract]', None),
        ("NN Glossary Words.md", "<NN Glossary> Words.md"),
        ("```uv sync``` and tools__contract", "```uv sync``` and <tools__contract>"),
        ("`a` tools__contract `b`", "`a` <tools__contract> `b`"),
        ("https://example.com/search?q=path: tools__contract", "https://example.com/search?q=path: <tools__contract>"),
        ("First\x0btools__contract\x0bNN Glossary", "First\x0b<tools__contract>\x0b<NN Glossary>"),
    ],
    ids=["alone", "emoji", "longer_titles", "other_marks", "longer_one_in_a_path", "one_line_fence", "between_two_codes", "after_an_address", "soft_breaks"],
)
def test_names_already_in_the_text_become_links(google, titles, link_names, line, expected) -> None:
    doc = google.add(google.text(f"{line}\nThen {CONTROL}.\n"), title=OWN_TITLE)
    assert link_names()["warnings"] == []
    assert doc.view() == real(f"{expected or line.replace('tools__contract', '<tools__contract>')}\nThen <{CONTROL}>.\n")


STAY_PLAIN = [
    *(f"{before}tools__contract" for before in ("a", "é", "7", "_", "/", "\\", ".", "-", "#", "$", "@", "=", "~")),
    *(f"tools__contract{after}" for after in ("a", "é", "7", "_", "/", "\\", "-", "(", "=", ".md", ".7", "._")),
    "[tools__contract](notes.md)",
    "src/nn/tools/docs/tools__contract.md",
    "https://example.com/search?q=path:tools__contract",
    "`cat tools__contract`",
    "Tools__contract, nn Glossary, Meeting notes, NNotes",
    OWN_TITLE,
    "[[tools__contract]]",
    "[[all of tools__contract here]]",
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
        "~~~\nuv sync\n```\ntools__contract\n~~~\n",
        "```python\ntools__contract\n```\n",
        "\ue907uv sync\nMore.\ntools__contract\nNN Glossary\n\ue907\n",
        "```\x0btools__contract\x0b```\n",
        "~~~\x0buv sync\x0btools__contract\x0b~~~\x0b",
    ],
    ids=["backticks", "tildes_around_backticks", "with_a_language", "googles_own", "one_paragraph", "one_paragraph_with_the_text_after_it"],
)
def test_names_in_code_blocks_stay_plain_and_those_after_them_become_links(google, titles, link_names, block) -> None:
    doc = google.add(google.text(f"🎉 {CONTROL}\n{block}tools__contract and {CONTROL}.\n"), title=OWN_TITLE)
    link_names()
    assert doc.view() == real(f"🎉 <{CONTROL}>\n{block}<tools__contract> and <{CONTROL}>.\n")


def test_a_name_after_the_edge_of_googles_own_code_block_becomes_a_link(google, titles, link_names) -> None:
    doc = google.add(google.text("\ue907uv sync tools__contract\n\ue907 See tools__contract.\n"), title=OWN_TITLE)
    link_names()
    assert doc.view() == real("\ue907uv sync tools__contract\n\ue907 See <tools__contract>.\n")


@pytest.mark.parametrize("coded", ["tools__contract", "t", "__", "contract"])
@pytest.mark.parametrize("font", ["Courier New", "Roboto Mono", "Menlo"])
def test_one_monospaced_character_keeps_a_name_plain(google, titles, link_names, coded, font) -> None:
    doc = google.add(google.text(f"Then {CONTROL}, tools__contract.\n"), title=OWN_TITLE)
    style_words(doc, coded if coded != "t" else "tools", weightedFontFamily={"fontFamily": font})
    link_names()
    assert doc.view() == real(f"Then <{CONTROL}>, tools__contract.\n")


def test_a_name_beside_monospaced_text_or_in_another_font_becomes_a_link(google, titles, link_names) -> None:
    code = google.text("uv sync ", font="Courier New")
    doc = google.add(
        code, google.text("tools__contract"), google.text(" run", font="Courier New"), google.text(f" {CONTROL}\n", font="Georgia"), title=OWN_TITLE
    )
    link_names()
    assert doc.view() == real(f"uv sync <tools__contract> run <{CONTROL}>\n")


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


HEADING_STYLES = [*(f"HEADING_{level}" for level in range(1, 7)), "TITLE", "SUBTITLE"]


@pytest.mark.parametrize("style", HEADING_STYLES)
def test_a_name_in_a_heading_stays_plain_and_the_same_one_below_it_becomes_a_link(google, titles, link_names, style) -> None:
    lines = [google.text("🎉 About tools__contract\n", style=style), google.text("See tools__contract.\n")]
    doc = google.add(*lines, google.text("NN Glossary\n", style=style), google.text(f"{CONTROL}\n"), title=OWN_TITLE)
    link_names()
    assert doc.view() == real(f"🎉 About tools__contract\nSee <tools__contract>.\nNN Glossary\n<{CONTROL}>\n")


@pytest.mark.parametrize("between", ["picture", "chip", "line_break", "cell_edge"])
def test_words_that_something_parts_are_not_a_name(google, titles, link_names, between) -> None:
    middle = {"picture": google.picture(), "chip": google.chip("person", "Someone"), "line_break": google.text("\n"), "cell_edge": []}[between]
    parts = [google.table(["NN", "Glossary"])] if between == "cell_edge" else [google.text("See NN "), middle, google.text("Glossary\n")]
    doc = google.add(*parts, google.text("Then tools__contract.\n"), title=OWN_TITLE)
    assert [link["title"] for link in link_names()["links"]] == ["tools__contract"], doc.view()


@pytest.mark.parametrize("way", ["title", "id", "address"])
def test_only_the_tab_that_is_named_changes(google, titles, link_names, run_command, way) -> None:
    doc = google.add(google.text("🎉 First tools__contract.\n"), title=OWN_TITLE)
    google.add_tab(doc, google.text("Second: 🎉 tools__contract and NN Glossary.\n"))
    if way == "address":
        assert run_command("link_doc_names", f"https://docs.google.com/document/d/{google.doc_id}/edit?tab=t.second").state == "ok"
    else:
        link_names("--tab", {"title": "Second", "id": "t.second"}[way], tab=1)
    assert dataclasses.replace(doc, tabs=[doc.tabs[1]]).view() == real("Second: 🎉 <tools__contract> and <NN Glossary>.\n")
    assert doc.view() == "🎉 First tools__contract.\n"
    link_names()
    assert doc.view() == real("🎉 First <tools__contract>.\n")


# Existing links and pending suggestions.


@pytest.mark.parametrize(
    "parts",
    [
        [("tools__contract", OTHER)],
        [("tools__contract", CONTRACT_URL)],
        [("all of tools__contract here", OTHER)],
        [("tools__", OTHER), ("contract", None)],
        [("tools__", None), ("contract", OTHER)],
        [("tools", None), ("_", OTHER), ("_contract", None)],
        [("NN Glossary", OTHER), (" Words", None)],
        [("NN Glossary", None), (" Words", OTHER)],
    ],
    ids=["another_address", "its_own_address", "inside", "first_part", "last_part", "middle", "short_name_in_a_longer_one", "end_of_a_longer_one"],
)
def test_a_name_that_a_link_touches_stays_as_it_is(google, titles, link_names, parts) -> None:
    linked = [google.text(words, link=url) for words, url in parts]
    doc = google.add(google.text("🎉 See "), *linked, google.text(f" and {CONTROL}.\n"), title=OWN_TITLE)
    before = doc.view()
    link_names()  # it also checks that every old link keeps its address
    assert doc.view() == before.replace(f" and {CONTROL}.", real(f" and <{CONTROL}>."))


def test_a_name_beside_a_link_becomes_a_link_of_its_own(google, titles, link_names) -> None:
    doc = google.add(
        google.text("See "), google.text("this: ", link=OTHER), google.text("tools__contract"), google.text(", that", link=OTHER), google.text(".\n")
    )
    doc.title = OWN_TITLE
    link_names()
    assert doc.view() == real(f"See [this: ]({OTHER})<tools__contract>[, that]({OTHER}).\n")


PENDING = {
    "inserted": [("tools__contract", "inserted_by")],
    "partly_inserted": [("tools__", None), ("contract", "inserted_by")],
    "around_an_insertion": [("tools__", None), ("new", "inserted_by"), ("contract", None)],
    "deleted": [("tools__contract", "deleted_by")],
    "partly_deleted": [("tools__", "deleted_by"), ("contract", None)],
    "around_a_deletion": [("tools__", None), ("old", "deleted_by"), ("contract", None)],
}


@pytest.mark.parametrize("parts", PENDING.values(), ids=PENDING)
def test_a_name_with_a_pending_insertion_or_deletion_stays_plain(google, titles, link_names, parts) -> None:
    pieces = [google.text(words, **({kind: "suggest.a"} if kind else {})) for words, kind in parts]
    doc = google.add(google.text("🎉 See "), *pieces, google.text(f" and {CONTROL}.\n"), title=OWN_TITLE)
    doc.add_thread("suggestion", "suggest.a", "The user")
    assert [link["title"] for link in link_names()["links"]] == [CONTROL]


@pytest.mark.parametrize("words", ["tools__contract", "__"], ids=["all_of_it", "part_of_it"])
@pytest.mark.parametrize("style", [{"link": {"url": OTHER}}, {"bold": True}], ids=["link", "format"])
def test_a_name_with_a_pending_link_or_format_stays_plain(google, titles, link_names, words, style) -> None:
    doc = google.add(google.text(f"🎉 See {CONTROL} and tools__contract.\n"), title=OWN_TITLE)
    units = [token.get("unit", "") for token in doc.tokens]
    start = next(i for i in range(len(units)) if "".join(units[i : i + len(words)]) == words)
    for token in doc.tokens[start : start + len(words)]:
        token["style_changes"] = {"suggest.a": style}
    doc.add_thread("suggestion", "suggest.a", "The user")
    link_names()
    assert doc.view(accepted=False) == real(f"🎉 See <{CONTROL}> and tools__contract.\n")


@pytest.mark.parametrize("kind", ["inserted_by", "deleted_by"])
def test_a_name_in_a_table_row_that_is_only_suggested_stays_plain(google, titles, link_names, kind) -> None:
    doc = google.add(google.table(["NN Glossary", "x"], ["tools__contract", "y"]), google.text(f"Then {CONTROL}.\n"), title=OWN_TITLE)
    row = [i for i, token in enumerate(doc.tokens) if token["kind"] == "row"][1]
    for token in doc.tokens[row:]:
        if token["kind"] == "table_end":
            break
        if token["kind"] in ("row", "cell"):
            token[kind] = ["suggest.a"]
    doc.add_thread("suggestion", "suggest.a", "The user")
    assert [link["title"] for link in link_names()["links"]] == ["NN Glossary", CONTROL]


# Warnings, docs that are left out, and results without a write.


def test_link_doc_names_warns_of_a_title_that_two_docs_have(google, titles, link_names) -> None:
    doc = google.add(google.text(f"See {TWIN} and {CONTROL}.\n"), title=OWN_TITLE)
    assert TWIN in "\n".join(link_names()["warnings"])
    assert doc.view() == real(f"See {TWIN} and <{CONTROL}>.\n")


def test_the_context_shows_the_text_around_each_name(google, titles, link_names) -> None:
    google.add(google.text("🎉 Before tools__contract between.\nLater NN Glossary after.\n"), title=OWN_TITLE)
    first, second = (link["context"] for link in link_names()["links"])
    assert "Before" in first and "between" in first and "Later" in second and "after" in second, (first, second)


@pytest.mark.parametrize("ending", ["__prompt", "__instructions", "__handoff"])
def test_link_doc_names_links_nothing_in_a_doc_with_such_a_title(google, titles, link_names, ending) -> None:
    doc = google.add(google.text(f"{NEW}\n"), title=f"some{ending}")
    assert link_names()["links"] == []
    doc.title = f"some{ending}_notes"
    link_names()
    assert doc.view() == real("<tools__contract>, or <NN Glossary>.\n")


SUGGEST = "Owner: x · #suggest\n"


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real", "dry_run"])
@pytest.mark.parametrize("words", [NEW, "Plain words."], ids=["names", "nothing_to_link"])
@pytest.mark.parametrize("tab", ["first", "second"])
def test_link_doc_names_is_refused_on_a_suggest_doc(google, titles, run_command, tab, words, options) -> None:
    doc = google.add(google.text(f"{SUGGEST}{words}\n"), title=OWN_TITLE)
    google.add_tab(doc, google.text(f"Owner: x · #edit\n{words}\n"))
    before = doc.snapshot()
    result = run_command("link_doc_names", google.doc_id, *(["--tab", "Second"] if tab == "second" else []), *options)
    assert (result.state, result.exit_code) == ("refused", 1) and google.writes_received == 0 and doc.snapshot() == before, result
    assert "edit-link" in result.reasons and google.doc_id in result.reasons, result


def test_link_doc_names_is_refused_when_only_its_own_tab_has_the_suggest_tag(google, titles, run_command) -> None:
    doc = google.add(google.text(f"Owner: x · #edit\n{NEW}\n"), title=OWN_TITLE)
    google.add_tab(doc, google.text(f"{SUGGEST}{NEW}\n"))
    before = doc.snapshot()
    assert run_command("link_doc_names", google.doc_id, "--tab", "Second").state == "refused" and doc.snapshot() == before


def test_link_doc_names_has_no_mode_option(google, titles, run_command) -> None:
    doc = google.add(google.text(f"{SUGGEST}{NEW}\n"), title=OWN_TITLE)
    before = doc.snapshot()
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("link_doc_names", google.doc_id, "--mode", "edit")
    assert wrong_usage.value.code == 2 and google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real", "dry_run"])
@pytest.mark.parametrize("why", ["no_folder", *NO_LIST], ids=lambda why: getattr(why, "__name__", str(why)))
def test_link_doc_names_without_a_folder_or_its_titles_is_an_error(google, folder, run_command, monkeypatch, why, options) -> None:
    doc = google.add(google.text(f"{NEW}\n"), title=OWN_TITLE)
    before = doc.snapshot()
    if why == "no_folder":
        monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    else:
        google.list_failure = why
    result = run_command("link_doc_names", google.doc_id, *options)
    assert (result.state, result.exit_code) == ("error", 2) and google.writes_received == 0 and doc.snapshot() == before, result


def test_link_doc_names_needs_no_list_for_text_that_can_hold_no_name(google, folder, link_names) -> None:
    google.list_failure = 503
    google.add(google.text("Plain words, NNotes and NN.\n"), title=OWN_TITLE)
    assert link_names()["links"] == [] and google.lists_received == 0


def test_link_doc_names_on_a_doc_or_tab_that_is_not_there_is_not_found(google, titles, run_command) -> None:
    assert run_command("link_doc_names", google.doc_id).state == "not_found"
    google.add(google.text(f"{NEW}\n"), title=OWN_TITLE)
    assert run_command("link_doc_names", google.doc_id, "--tab", "Nowhere").state == "not_found" and google.writes_received == 0


# The write, and #last_edit.


@pytest.mark.parametrize("change", ["words_above", "name_deleted", "words_below"])
def test_a_change_before_the_write_of_link_doc_names_is_a_conflict(google, titles, run_command, change) -> None:
    doc = google.add(google.text(f"First words.\nSee {NEW}\nEnd.\n"), title=OWN_TITLE)
    left = []

    def someone_else_writes() -> None:
        if change == "name_deleted":
            doc.someone_deletes("tools__contract")
        else:
            doc.someone_inserts("First" if change == "words_above" else "End", "More. ")
        left.append(doc.snapshot())

    google.before_write = someone_else_writes
    result = run_command("link_doc_names", google.doc_id)
    assert (result.state, result.exit_code) == ("conflict", 1) and [doc.snapshot()] == left, result


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, 503, 403], ids=lambda failure: getattr(failure, "__name__", str(failure)))
def test_a_failed_write_of_link_doc_names_says_whether_it_may_have_landed(google, titles, run_command, failure) -> None:
    doc = google.add(google.text(f"{NEW}\n"), title=OWN_TITLE)
    before = doc.snapshot()
    google.write_failure = failure
    result = run_command("link_doc_names", google.doc_id)
    assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result
    may_have_landed = re.search(r"\b(may|might|could) have\b", result.reasons, re.IGNORECASE)
    assert bool(may_have_landed) == (failure != 403) and google.writes_received == 1, result


OLD_TIME = "2020-01-02T03:04Z"


@pytest.mark.parametrize("field", ["nobody", "tools__contract"])
@pytest.mark.parametrize("body", ["Plain words.", f"See {CONTROL}."], ids=["plain_text", "name_in_the_text"])
def test_link_doc_names_never_sets_last_edit(google, titles, run_ok, field, body) -> None:
    doc = google.add(google.text(f"Parent: {field} · Owner: x · #edit · #last_edit: {OLD_TIME}\n{body}\n"), title=OWN_TITLE)
    before = doc.view()
    assert run_ok("link_doc_names", "--dry-run")["last_edit"] is None and run_ok("link_doc_names")["last_edit"] is None
    assert doc.view() == real(before.replace("tools__contract", "<tools__contract>").replace(CONTROL, f"<{CONTROL}>"))


# Section 8: links in pending suggestions, in a read.


def test_a_read_shows_only_the_words_of_a_linked_name_that_is_pending_deletion(google, titles, read) -> None:
    google.add(google.text("See "), google.text("tools__contract", link=CONTRACT_URL, deleted_by="suggest.a"), google.text(" now.\n"), title=OWN_TITLE)
    out = read(include_links=True)
    assert "tools__contract" in out["text"] and "[[" not in out["text"] and CONTRACT_URL not in out["text"], out
    assert CONTRACT_URL in json.dumps(out["links"])


def test_a_read_shows_a_link_that_is_only_suggested_on_text_that_was_there(google, titles, run_ok) -> None:
    doc = google.add(google.text("See this now.\n"), title=OWN_TITLE)
    for token in doc.tokens[5:9]:
        token["style_changes"] = {"suggest.a": {"link": {"url": OTHER}}}
    doc.add_thread("suggestion", "suggest.a", "The user")
    out = run_ok("read")
    assert out["text"].rstrip("\n") == f"See [+SUGGESTED_LINK:[this]({OTHER})] now.", out
    assert OTHER in json.dumps(out["links"]) and [suggestion["type"] for suggestion in out["suggestions"]] == ["style"], out


# Section 7: link_doc_names --unattended, and its record of the links that someone took off.

BEFORE, AFTER = "0123456789 before it ", " after it 0123456789"  # more than 20 characters on each side of a name
LINKED = f"{BEFORE}<tools__contract>{AFTER}\n"
PLAIN = LINKED.replace("<", "").replace(">", "")


def _configure(**settings) -> Path:
    config = Path.home() / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps(settings))
    return config


def _record(google) -> Path:
    return Path.home() / ".local/state/nn-gdocs/doc_links" / f"{google.doc_id}.json"


def _positions(doc, words: str) -> list[int]:
    units = [token.get("unit", "") for token in doc.tokens]
    return [i for i in range(len(units)) if "".join(units[i : i + len(words)]) == words]


def take_link_off(doc, name: str = "tools__contract", which: int = 0, **changes) -> None:
    """Someone takes the link off a name, and perhaps changes more of its characters' tokens."""
    start = _positions(doc, name)[which]
    for token in doc.tokens[start : start + len(name)]:
        assert token["text_style"].pop("link", None), "the name had no link"
        token |= changes
    doc.revision += 1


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
            assert result.out["last_edit"] is None, result
        return result.out

    return run


def test_unattended_links_names_once(google, unattended) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    unattended("linked", "--dry-run")
    assert not _record(google).exists()
    assert unattended("linked")["taken_off"] == []
    assert doc.view() == real(LINKED)
    unattended("nothing_to_link")


@pytest.mark.parametrize("title", ["some__prompt", "some__instructions", "some__handoff"])
def test_unattended_has_nothing_to_link_in_a_doc_with_such_a_title(google, unattended, title) -> None:
    google.add(google.text(PLAIN), title=title)
    unattended("nothing_to_link")


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real", "dry_run"])
@pytest.mark.parametrize("words", [PLAIN, "Plain words.\n"], ids=["names", "nothing_to_link"])
@pytest.mark.parametrize("why", ["suggest_doc", "website_doc", "outside_the_folder", "scratchpad", "scratchpad_archive"])
def test_unattended_leaves_such_docs_alone(google, unattended, folder, why, words, options) -> None:
    google.add(google.text((SUGGEST if why == "suggest_doc" else "") + words), title=OWN_TITLE)
    if why == "website_doc":
        _configure(website_docs=["another", google.doc_id])
    if why == "outside_the_folder":
        keep_titles(google, TITLES)
    if why == "scratchpad":
        _configure(website_docs=["another"], scratchpad_id=google.doc_id)
    if why == "scratchpad_archive":
        google.docs[google.doc_id].title = "NN Scratchpad Archive 2026-12"
        keep_titles(google, {**TITLES, google.doc_id: "NN Scratchpad Archive 2026-12"})
    unattended("left_alone", *options)
    assert not _record(google).exists()


def test_unattended_links_names_in_a_doc_that_is_not_the_scratchpad_or_an_archive_of_it(google, unattended) -> None:
    _configure(website_docs=["another"], scratchpad_id="PAD")
    title = "Notes on NN Scratchpad Archive"
    google.add(google.text(PLAIN), title=title)
    keep_titles(google, {**TITLES, google.doc_id: title})
    unattended("linked")


@pytest.mark.parametrize("content", [None, "{", "[]", "{}", *(f'{{"website_docs": {value}}}' for value in ('"x"', "{}", "null", "[7]", '["x", null]'))])
def test_unattended_without_a_usable_list_of_website_docs_is_an_error(google, titles, run_command, content) -> None:
    config = _configure()
    config.unlink() if content is None else config.write_text(content)
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    before = doc.snapshot()
    assert run_command("link_doc_names", google.doc_id, "--unattended").state == "error" and doc.snapshot() == before
    assert not _record(google).exists()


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


@pytest.mark.parametrize("failure", NO_LIST, ids=lambda failure: getattr(failure, "__name__", str(failure)))
def test_unattended_is_an_error_when_the_list_that_lacks_the_doc_cannot_be_read_anew(google, unattended, run_command, failure) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    before = doc.snapshot()
    keep_titles(google, TITLES)
    google.list_failure = failure
    assert run_command("link_doc_names", google.doc_id, "--unattended").state == "error" and doc.snapshot() == before


def test_unattended_works_on_the_first_tab_only(google, unattended, run_command) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    google.add_tab(doc, google.text(PLAIN))
    second = json.dumps(doc.tabs[1].tokens)
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("link_doc_names", google.doc_id, "--unattended", "--tab", "Second")
    assert wrong_usage.value.code == 2 and google.writes_received == 0
    unattended("linked")
    assert doc.view() == real(LINKED) and json.dumps(doc.tabs[1].tokens) == second


def test_a_link_that_was_taken_off_stays_off_wherever_its_title_stands(google, unattended) -> None:
    doc = google.add(google.text(f"{PLAIN}End.\n"), title=OWN_TITLE)
    unattended("linked")
    take_link_off(doc)
    assert unattended("nothing_to_link", "--dry-run")["taken_off"] == ["tools__contract"]
    for _ in range(2):
        assert unattended("nothing_to_link")["taken_off"] == ["tools__contract"]
    doc.someone_inserts("End.", "New tools__contract and NN Glossary. ")
    assert unattended("linked")["taken_off"] == ["tools__contract"]
    assert doc.view() == real(f"{PLAIN}New tools__contract and <NN Glossary>. End.\n")


@pytest.mark.parametrize("title", ["tools__contract", "NN [old] Plan [v2]"])
@pytest.mark.parametrize("ending", ["", "?usp=sharing", "?tab=t.0#heading=h.abc"])
def test_a_link_that_someone_made_counts_when_it_is_taken_off(google, unattended, title, ending) -> None:
    contract_id = next(iter(TITLES))
    keep_titles(google, {**TITLES, contract_id: title, google.doc_id: OWN_TITLE})
    doc = google.add(google.text(BEFORE), google.text(title, link=CONTRACT_URL + ending), google.text(f"{AFTER}\n"), title=OWN_TITLE)
    for _ in range(3):  # runs that change nothing keep the link in the record
        assert unattended("nothing_to_link")["taken_off"] == []
    take_link_off(doc, title)
    for _ in range(2):
        assert unattended("nothing_to_link")["taken_off"] == [title]


@pytest.mark.parametrize(
    ("url", "style"),
    [(OTHER, None), (address(list(TITLES)[1]), None), (CONTRACT_URL, "HEADING_2")],
    ids=["another_address", "another_doc", "in_a_heading"],
)
def test_links_that_are_not_recorded_do_not_count_as_taken_off(google, unattended, url, style) -> None:
    doc = google.add(google.text(BEFORE), google.text("tools__contract", link=url), google.text(f"{AFTER}\n", style=style), title=OWN_TITLE)
    unattended("nothing_to_link")
    take_link_off(doc)
    doc.tokens[-1]["paragraph_style"] = {"namedStyleType": "NORMAL_TEXT"}
    assert unattended("linked")["taken_off"] == []


def test_without_a_record_nothing_counts_as_taken_off(google, unattended) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    unattended("linked")
    take_link_off(doc)
    _record(google).unlink()
    assert unattended("linked")["taken_off"] == []


def test_other_links_to_a_title_that_was_taken_off_stay(google, unattended) -> None:
    doc = google.add(google.text(f"{PLAIN}Then tools__contract.\n"), title=OWN_TITLE)
    unattended("linked")
    take_link_off(doc)
    unattended("nothing_to_link")
    assert doc.view() == real(f"{PLAIN}Then <tools__contract>.\n")


def test_changes_more_than_20_characters_away_do_not_hide_that_a_link_was_taken_off(google, unattended) -> None:
    near, far = "x" * 20, "🎉 Far"
    doc = google.add(google.text(f"First.\n{far} {near[1:]} tools__contract {near[1:]} {far}\n"), title=OWN_TITLE)
    unattended("linked")
    take_link_off(doc)
    doc.someone_deletes(far)
    doc.someone_inserts(far, "Changed ")
    doc.someone_inserts("First.", "A new paragraph.\nMore. ")
    assert unattended("nothing_to_link")["taken_off"] == ["tools__contract"]


def test_a_name_beside_the_edges_of_its_paragraph_counts_when_its_link_is_taken_off(google, unattended) -> None:
    doc = google.add(google.text("First.\ntools__contract\nLast.\n"), title=OWN_TITLE)
    unattended("linked")
    take_link_off(doc)
    doc.someone_deletes("First.")
    doc.someone_deletes("Last.")
    assert unattended("nothing_to_link")["taken_off"] == ["tools__contract"]


def test_of_equal_lines_only_fewer_links_than_before_count_as_taken_off(google, unattended) -> None:
    line = "Use tools__contract.\n"
    doc = google.add(google.text(f"{line * 2}End.\n"), title=OWN_TITLE)
    unattended("linked")
    doc.someone_inserts("End.", line)
    assert unattended("linked")["taken_off"] == []
    assert doc.view() == real("Use <tools__contract>.\n" * 3 + "End.\n")
    take_link_off(doc, which=1)
    assert unattended("nothing_to_link")["taken_off"] == ["tools__contract"]


def test_a_name_that_was_deleted_and_typed_again_becomes_a_link(google, unattended) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    unattended("linked")
    doc.someone_deletes("tools__contract")
    assert unattended("nothing_to_link")["taken_off"] == []
    doc.someone_inserts(AFTER, "tools__contract")
    unattended("linked")


MONOSPACED = {"weightedFontFamily": {"fontFamily": "Roboto Mono", "weight": 400}}


@pytest.mark.parametrize("why", ["pending_deletion", "monospaced", "backticks", "heading"])
def test_a_name_that_is_plain_for_another_reason_was_not_taken_off(google, unattended, why) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    unattended("linked")
    take_link_off(doc, **({"deleted_by": ["suggest.a"]} if why == "pending_deletion" else {}))
    if why == "pending_deletion":
        doc.add_thread("suggestion", "suggest.a", "The user")
    elif why == "monospaced":
        style_words(doc, "tools__contract", **MONOSPACED)
    elif why == "backticks":
        doc.someone_inserts("tools__contract", "`")
        doc.someone_inserts(AFTER, "`")
    else:
        doc.tokens[-1]["paragraph_style"] = {"namedStyleType": "HEADING_2"}
    assert unattended("nothing_to_link")["taken_off"] == []
    if why == "pending_deletion":
        doc._settle("suggest.a", accept=False)
    elif why == "monospaced":
        for token in doc.tokens:
            token.get("text_style", {}).pop("weightedFontFamily", None)
    elif why == "backticks":
        doc.someone_deletes("`")
        doc.someone_deletes("`")
    else:
        doc.tokens[-1]["paragraph_style"] = {"namedStyleType": "NORMAL_TEXT"}
    assert unattended("linked")["taken_off"] == []


def test_a_title_taken_out_of_the_record_may_be_linked_again(google, unattended) -> None:
    doc = google.add(google.text(f"{PLAIN}Then NN Glossary.\n"), title=OWN_TITLE)
    unattended("linked")
    take_link_off(doc)
    take_link_off(doc, "NN Glossary")
    assert sorted(unattended("nothing_to_link")["taken_off"]) == ["NN Glossary", "tools__contract"]
    record = json.loads(_record(google).read_text())
    record["taken_off"].remove("tools__contract")
    _record(google).write_text(json.dumps(record))
    assert unattended("linked")["taken_off"] == ["NN Glossary"]
    assert doc.view() == real(f"{LINKED}Then NN Glossary.\n")


@pytest.mark.parametrize("how", ["dry_run", "conflict", "failed_write"])
def test_such_a_run_leaves_the_record_as_it_was(google, unattended, run_command, how) -> None:
    doc = google.add(google.text(f"{PLAIN}End.\n"), title=OWN_TITLE)
    unattended("linked")
    take_link_off(doc)
    doc.someone_inserts("End.", "See NN Glossary. ")
    before = _record(google).read_bytes()
    if how == "conflict":
        google.before_write = lambda: doc.someone_inserts("End.", "More. ")
    elif how == "failed_write":
        google.write_failure = 403
    result = run_command("link_doc_names", google.doc_id, "--unattended", *(["--dry-run"] if how == "dry_run" else []))
    assert (result.state, result.exit_code) == {"dry_run": ("ok", 0), "conflict": ("conflict", 1), "failed_write": ("error", 2)}[how], result
    assert _record(google).read_bytes() == before
    google.before_write = google.write_failure = None
    assert unattended("linked")["taken_off"] == ["tools__contract"]


def test_a_record_that_cannot_be_used_is_an_error_that_names_the_file(google, unattended, run_command) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    _record(google).parent.mkdir(parents=True)
    _record(google).write_text("{ not JSON")
    before = doc.snapshot()
    result = run_command("link_doc_names", google.doc_id, "--unattended")
    assert result.state == "error" and _record(google).name in result.reasons and doc.snapshot() == before, result
    assert _record(google).read_text() == "{ not JSON"


@pytest.mark.parametrize("words", [PLAIN, "Plain words.\n"], ids=["links_to_add", "nothing_to_link"])
def test_a_record_that_cannot_be_written_is_an_error_that_says_whether_links_were_added(google, unattended, run_command, words) -> None:
    doc = google.add(google.text(words), title=OWN_TITLE)
    before = doc.snapshot()
    _record(google).parent.mkdir(parents=True)
    _record(google).parent.chmod(0o555)
    try:
        result = run_command("link_doc_names", google.doc_id, "--unattended")
    finally:
        _record(google).parent.chmod(0o755)
    assert result.state == "error" and _record(google).name in result.reasons, result
    says_none = re.search(r"\b(no|not|nothing|without)\b[^.]*\b(links?|added)\b|\blinks?\b[^.]*\bnot\b", result.reasons, re.IGNORECASE)
    assert "link" in result.reasons.replace("doc_links", "") and bool(says_none) == (doc.snapshot() == before), result


def test_link_doc_names_alone_neither_reads_nor_writes_the_record(google, unattended, run_ok) -> None:
    doc = google.add(google.text(PLAIN), title=OWN_TITLE)
    run_ok("link_doc_names")
    assert not _record(google).exists()
    unattended("nothing_to_link")
    take_link_off(doc)
    unattended("nothing_to_link")
    before = _record(google).read_bytes()
    assert run_ok("link_doc_names")["changed"] is True and doc.view() == real(LINKED)
    assert _record(google).read_bytes() == before
    _record(google).write_text("{ not JSON")
    assert run_ok("link_doc_names")["changed"] is False
