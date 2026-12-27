"""tools__contract, section 2, "Numbered lines and numbered lists": the numbers that read, text to find and export give the items of a real list.

What drafts do with them is tested in nn_gdocs_drafts__test.py."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

HEADER = "Owner: x · #edit\n"
URL = "https://example.com/"


@pytest.fixture
def add(google):
    """Make the test doc of a header and these paragraphs, each given as its words, or as its words and the kind of list item that it is."""

    def make(*paragraphs: str | tuple[str, str]):
        parts = [(part, None) if isinstance(part, str) else part for part in paragraphs]
        return google.add(google.text(HEADER), *(google.text(f"{words}\n", bullet=item) for words, item in parts))

    return make


@pytest.fixture
def read(google, run_command, run_mcp_tool):
    """The lines below the header, as the command and the MCP tool give them."""

    def run() -> list[str]:
        text = run_command("read", google.doc_id).out["text"]
        assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)["text"] == text
        assert text.startswith(HEADER), text
        return text.removeprefix(HEADER).split("\n")

    return run


# read.

LISTS = {
    "goes_on_below_a_paragraph": (
        [("one", "number"), ("two", "number"), "Between.", ("three", "number"), "End."],
        ["1. one", "2. two", "Between.", "3. three", "End."],
    ),
    "each_list_has_its_own_count": (
        [("one", "number"), ("other one", "number of a second list"), ("two", "number"), ("other two", "number of a second list"), "End."],
        ["1. one", "1. other one", "2. two", "2. other two", "End."],
    ),
    "starts_at_5": ([("five", "number from 5"), ("six", "number from 5"), "End."], ["5. five", "6. six", "End."]),
    "bracket_in_the_doc": ([("one", "number with a bracket"), ("two", "number with a bracket"), "End."], ["1. one", "2. two", "End."]),
    "indented_items": (
        [("one", "number of a second list"), ("in one", "nested number of a second list"), ("two", "number of a second list"), "End."],
        ["1. one", "in one", "2. two", "End."],
    ),
    "letters": ([("one", "letter"), ("two", "letter"), "End."], ["one", "two", "End."]),
    "roman_numerals": ([("one", "roman number"), ("two", "roman number"), "End."], ["one", "two", "End."]),
    "empty_item": ([("one", "number"), ("", "number"), ("three", "number"), "End."], ["1. one", "", "3. three", "End."]),
}


@pytest.mark.parametrize(("paragraphs", "lines"), LISTS.values(), ids=LISTS)
def test_read_shows_the_number_that_the_doc_shows(add, read, paragraphs, lines) -> None:
    add(*paragraphs)
    assert read() == lines


def test_an_item_that_is_also_a_heading_shows_no_number_and_counts(google, read) -> None:
    parts = [google.text(f"{words}\n", bullet="number", style=style) for words, style in (("one", None), ("Part", "HEADING_2"), ("three", None))]
    google.add(google.text(HEADER), *parts, google.text("End.\n"))
    assert read() == ["1. one", "## Part", "3. three", "End."]


def test_an_item_in_a_table_shows_no_number(google, read) -> None:
    table = [token | {"bullet": {"listId": "kix.second"}} if token.get("unit") == "\n" else token for token in google.table(["one", "two"])]
    google.add(google.text(HEADER), table, google.text("End.\n"))
    assert "| one | two |" in read()


@pytest.mark.parametrize(
    ("pending", "mark"), [("inserted_by", "[+SUGGESTED_INS:two]"), ("deleted_by", "[-SUGGESTED_DEL:two]")], ids=["suggested", "pending deletion"]
)
def test_an_item_that_is_suggested_or_pending_deletion_counts(google, read, pending, mark) -> None:
    items = [google.text(f"{words}\n", bullet="number", **more) for words, more in (("one", {}), ("two", {pending: "suggest.a"}), ("three", {}))]
    google.add(google.text(HEADER), *items, google.text("End.\n")).add_thread("suggestion", "suggest.a", "The user")
    assert read() == ["1. one", f"2. {mark}", "3. three", "End."]


def test_text_that_is_only_suggested_to_become_an_item_counts_and_shows_no_number(google, read, find, run_command, tmp_path) -> None:
    maybe, three = google.text("maybe\n"), google.text("three\n", bullet="number")
    maybe[-1]["paragraph_changes"] = {"suggest.a": {name: three[-1][name] for name in ("paragraph_style", "bullet")}}
    doc = google.add(google.text(HEADER), google.text("one\n", bullet="number"), maybe, three, google.text("End.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    assert read() == ["1. one", "maybe", "3. three", "End."]
    draft = run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / "draft")).out["draft"]
    assert Path(draft).read_text(encoding="utf-8") == HEADER + "1. one\nmaybe\n3. three\nEnd.\n"
    assert [find("comment", words) for words in ("2. three", "2. maybe", "3. three")] == ["not_found", "not_found", "ok"]


def test_a_part_of_the_text_has_the_numbers_of_the_whole_doc(google, run_command, run_mcp_tool) -> None:
    google.add(
        google.text(HEADER),
        google.text("one\ntwo\n", bullet="number"),
        google.text("Part\n", style="HEADING_1"),
        google.text("three\n", bullet="number"),
        google.text("End.\n"),
    )
    for option, argument, value, shown in (("--section", "section", "Part", "# Part\n3. three\nEnd."), ("--tail-chars", "tail_chars", 13, "3. three\nEnd.")):
        assert run_command("read", google.doc_id, option, str(value)).out["text"] == shown
        assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, **{argument: value})["text"] == shown


def test_lines_with_finds_and_shows_the_number(google, add, capsys) -> None:
    add(("one", "number"), "Between, two.", ("two", "number"), "End.")
    capsys.readouterr()
    assert sys.modules["nn_gdocs.nn_gdocs__cli"].run_nn_gdocs_cli(["--account", "claude", "read", google.doc_id, "--lines_with", "2. TWO"]) == 0
    assert [line for line in capsys.readouterr().out.splitlines() if line] == ["2. two"]


# Text to find.

# A command -> its options for text to find, those of its MCP tool, and what it makes of the words "two" of an item. {} stands for the text to find.
FINDING = {
    "edit-replace": (["--find", "{}", "--replace", "NEW"], {"find": "{}", "replace": "NEW"}, "NEW"),
    "suggest-replace": (["--find", "{}", "--replace", "NEW"], {"find": "{}", "replace": "NEW"}, "NEW"),
    "edit-insert": (["--after", "{}", "--text", " NEW"], {"after": "{}", "text": " NEW"}, "two NEW"),
    "suggest-insert": (["--after", "{}", "--text", " NEW"], {"after": "{}", "text": " NEW"}, "two NEW"),
    "edit-link": (["--text", "{}", "--url", URL], {"text": "{}", "url": URL}, f"[two]({URL})"),
    "comment": (["--quote", "{}", "--text", "Why?"], {"quote": "{}", "text": "Why?"}, "{two: Why?}two"),
}


@pytest.fixture
def find(google, run_command, run_mcp_tool):
    """Run one of FINDING with this text to find, as a command or as an MCP tool. Gives output_state."""

    def run(name: str, words: str, *, through_mcp: bool = False) -> str:
        options, arguments, _ = FINDING[name]
        if not through_mcp:
            return run_command(name, google.doc_id, *(part.replace("{}", words) for part in options)).state
        tool = "gdocs_" + name.replace("-", "_")
        out = run_mcp_tool(tool, doc_id_or_url=google.doc_id, **{key: value.replace("{}", words) for key, value in arguments.items()})
        return out.get("output_state", str(out))

    return run


@pytest.mark.parametrize(
    ("name", "through_mcp"),
    [(name, number % 2 == 1) for number, name in enumerate(FINDING)],
    ids=["edit-replace", "gdocs_suggest_replace", "edit-insert", "gdocs_suggest_insert", "edit-link", "gdocs_comment"],
)
def test_a_line_with_its_number_finds_the_real_item(add, find, name, through_mcp) -> None:
    doc = add("Say two.", ("one", "number"), ("two", "number"), ("three", "number"), "End.")
    before = doc.snapshot()
    assert find(name, "3. two", through_mcp=through_mcp) == "not_found" and doc.snapshot() == before
    assert find(name, "2. two", through_mcp=through_mcp) == "ok"
    assert doc.view() == f"{HEADER}Say two.\none\n{FINDING[name][2]}\nthree\nEnd.\n"
    assert [kind for kind, _ in doc.lines()[1:]] == ["text", "number", "number", "number", "text"], doc.lines()


@pytest.mark.parametrize(
    ("change", "after"),
    [
        ({"op": "replace", "text": "NEW"}, "NEW"),
        ({"op": "insert_after", "text": " NEW"}, "two NEW"),
        ({"op": "comment", "text": "Why?"}, "{two: Why?}two"),
    ],
    ids=lambda value: value["op"] if isinstance(value, dict) else "",
)
def test_a_change_list_finds_an_item_by_its_number_only(google, add, run_mcp_tool, change, after) -> None:
    doc = add(("one", "number"), ("two", "number"), "End.")
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change | {"find": find} for find in ("2. two", "1. two")])
    assert [entry["status"] for entry in out["changes"]] == ["applied", "not_found"], out
    assert doc.view() == f"{HEADER}one\n{after}\nEnd.\n" and doc.lines()[2][0] == "number"


@pytest.mark.parametrize("words", [" spaced", "\ttabbed"], ids=["space", "tab"])
def test_an_item_whose_words_start_with_a_space_or_a_tab_is_found_as_read_shows_it(add, find, read, words) -> None:
    doc = add(("one", "number"), (words, "number"), "End.")
    assert read()[1] == f"2. {words}"
    assert find("comment", f"3. {words}") == "not_found"
    assert find("comment", f"2. {words}") == "ok"
    assert doc.view() == f"{HEADER}one\n{{{words}: Why?}}{words}\nEnd.\n"


@pytest.mark.parametrize(("kind", "mark", "through_mcp"), [("number", "2.", False), ("bullet", "-", True)], ids=["number", "bullet_gdocs_comment"])
def test_an_item_whose_words_a_suggestion_replaces_is_found_by_its_new_words(google, find, read, run_command, kind, mark, through_mcp) -> None:
    def make():
        parts = [google.text("two", deleted_by="suggest.a"), google.text("better two", inserted_by="suggest.a"), google.text("\n", bullet=kind)]
        doc = google.add(google.text(HEADER), google.text("one\n", bullet=kind), *parts, google.text("three\n", bullet=kind), google.text("End.\n"))
        doc.add_thread("suggestion", "suggest.a", "The user")
        return doc

    doc = make()
    assert read()[1] == f"{mark} [-SUGGESTED_DEL:two][+SUGGESTED_INS:better two]"
    assert kind == "bullet" or find("comment", "3. better two") == "not_found"
    assert find("comment", f"{mark} better two", through_mcp=through_mcp) == "ok"
    assert doc.view() == f"{HEADER}one\n{{better two: Why?}}better two\nthree\nEnd.\n"
    doc = make()
    result = run_command("suggest-replace", google.doc_id, "--find", f"{mark} better two", "--replace", f"{mark} better two more")
    assert result.state == "ok" and doc.lines()[1:] == [(kind, "one"), (kind, "better two more"), (kind, "three"), ("text", "End.")], (result, doc.lines())


def test_lines_with_their_numbers_find_several_items(add, find) -> None:
    doc = add(("one", "number"), ("two", "number"), ("three", "number"), "End.")
    assert find("comment", "1. one\n3. two") == "not_found"
    assert find("comment", "1. one\n2. two") == "ok"
    assert doc.view() == f"{HEADER}{{one\ntwo: Why?}}one\ntwo\nthree\nEnd.\n"


def test_typed_and_real_numbers_find_several_lines(add, find) -> None:
    doc = add("1. typed", ("one", "number"), "2. typed too", ("two", "number"), "End.")
    assert find("comment", "1. typed\n1. one\n2. typed too\n3. two") == "not_found"
    assert find("comment", "1. typed\n1. one\n2. typed too\n2. two") == "ok"
    lines = "1. typed\none\n2. typed too\ntwo"
    assert doc.view() == f"{HEADER}{{{lines}: Why?}}{lines}\nEnd.\n"


ITEMS_WITHOUT_THIS_NUMBER = {
    "indented": (["Above.", ("top", "number of a second list"), ("one", "nested number of a second list")], "1. one"),
    "letter": ([("one", "letter")], "1. one"),
    "roman_numeral": ([("one", "roman number")], "1. one"),
    "bullet": ([("one", "bullet")], "1. one"),
    "the_end_of_a_longer_number": ([("two", "number from 12")], "2. two"),
    "another_mark_in_the_doc": ([("one", "number with a bracket")], "1) one"),
}


@pytest.mark.parametrize(("paragraphs", "words"), ITEMS_WITHOUT_THIS_NUMBER.values(), ids=ITEMS_WITHOUT_THIS_NUMBER)
def test_a_number_matches_only_where_read_shows_it(add, find, paragraphs, words) -> None:
    doc = add(*paragraphs, "End.")
    before = doc.snapshot()
    assert find("edit-replace", words) == "not_found" and doc.snapshot() == before


def test_a_typed_number_and_a_real_one_both_count(google, add, run_command) -> None:
    doc = add("2. two", "Between.", ("one", "number"), ("two", "number"), "End.")
    replace = ["edit-replace", google.doc_id, "--find", "2. two", "--replace", "NEW"]
    result = run_command(*replace)
    assert result.state == "refused" and re.search(r"\b2\b", result.reasons), result
    assert run_command(*replace, "--occurrence", "2").state == "ok" and doc.text() == HEADER + "2. two\nBetween.\none\nNEW\nEnd.\n"
    assert run_command(*replace).state == "ok" and doc.text() == HEADER + "NEW\nBetween.\none\nNEW\nEnd.\n"


THREE_ITEMS = [("number", "one"), ("number", "two"), ("number", "three")]
TYPED_AND_REAL = [("text", "2. typed"), ("number", "a"), ("text", "mid"), ("number", "b")]
NUMBER_IN_ITS_WORDS = [*THREE_ITEMS[:2], ("number", "3. three")]
# Items replaced by their numbers as read shows them: the command, the old lines, the text to find, the new text, and the lines after it.
REPLACED_BY_NUMBER = {
    "one": ("edit-replace", THREE_ITEMS, "2. two", "2. two more", [THREE_ITEMS[0], ("number", "two more"), THREE_ITEMS[2]]),
    "two_suggested": (
        "suggest-replace",
        THREE_ITEMS,
        "1. one\n2. two",
        "1. one more\n2. two more",
        [("number", "one more"), ("number", "two more"), THREE_ITEMS[2]],
    ),
    "two_become_one": ("edit-replace", THREE_ITEMS, "2. two\n3. three", "2. three", [THREE_ITEMS[0], THREE_ITEMS[2]]),
    "two_become_one_suggested": ("suggest-replace", THREE_ITEMS, "2. two\n3. three", "2. three", [THREE_ITEMS[0], THREE_ITEMS[2]]),
    "three_become_two_with_their_old_numbers": ("edit-replace", THREE_ITEMS, "1. one\n2. two\n3. three", "1. one\n3. three", [THREE_ITEMS[0], THREE_ITEMS[2]]),
    "with_the_same_number_typed_below": (
        "edit-replace",
        [("number", "one"), ("text", "Below.")],
        "1. one\nBelow.",
        "1. one\n1. note",
        [("number", "one"), ("text", "1. note")],
    ),
    "with_the_same_number_typed_above": (
        "suggest-replace",
        TYPED_AND_REAL,
        "2. typed\n1. a\nmid\n2. b",
        "2. typed\n1. a2\nmid\n2. b2",
        [("text", "2. typed"), ("number", "a2"), ("text", "mid"), ("number", "b2")],
    ),
    "number_in_its_words_taken_out": ("edit-replace", NUMBER_IN_ITS_WORDS, "3. 3. three", "3. three", THREE_ITEMS),
    "number_in_its_words_kept": (
        "edit-replace",
        NUMBER_IN_ITS_WORDS,
        "3. 3. three",
        "3. 3. three more",
        [*THREE_ITEMS[:2], ("number", "3. three more")],
    ),
}


@pytest.mark.parametrize(("command", "old", "find", "new", "lines"), REPLACED_BY_NUMBER.values(), ids=REPLACED_BY_NUMBER)
def test_an_item_replaced_by_its_number_does_not_get_the_number_twice(google, add, run_command, command, old, find, new, lines) -> None:
    doc = add(*(words if kind == "text" else (words, kind) for kind, words in old), "End.")
    before = doc.lines()
    result = run_command(command, google.doc_id, "--find", find, "--replace", new)
    assert result.state == "ok" and doc.lines() == [before[0], *lines, ("text", "End.")], (result, doc.lines())
    assert set(doc.lists().values()) == {"kix.numbers"} and doc.lines(accepted=False) == (before if doc.suggestions else doc.lines())
    assert bool(doc.suggestions) == (command == "suggest-replace")


def test_an_item_replaced_by_the_same_number_and_words_does_not_change(google, add, run_command) -> None:
    doc = add(("one", "number"), ("two", "number"), "End.")
    before = doc.snapshot()
    result = run_command("edit-replace", google.doc_id, "--find", "2. two", "--replace", "2. two")
    assert (result.state, result.out["changed"]) == ("ok", False) and doc.snapshot() == before, result


def test_a_typed_number_stays_when_its_line_is_replaced(google, add, run_command) -> None:
    doc = add("Above.", "2. two", "End.")
    assert run_command("edit-replace", google.doc_id, "--find", "2. two", "--replace", "2. two more").state == "ok"
    assert doc.lines()[1:] == [("text", "Above."), ("text", "2. two more"), ("text", "End.")]


# export. How the marks around a number look isn't promised.


def test_export_gives_items_the_numbers_that_read_shows(google, run_command, run_mcp_tool, add) -> None:
    items = [("one", "number"), ("two", "number"), "Between.", ("three", "number"), "2. typed", ("five", "number from 5"), ("six", "number from 5")]
    add(*items, "Next.", ("bracket one", "number with a bracket"), "Letters.", ("letter one", "letter"), "End.")
    markdown = run_command("export", google.doc_id).out["markdown"]
    assert run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id)["markdown"] == markdown
    numbered = re.findall(r"^(\d+)[.)] +(.*?) *$", markdown, re.MULTILINE)
    shown = [("1", "one"), ("2", "two"), ("3", "three"), ("5", "five"), ("6", "six"), ("1", "bracket one")]
    assert [item for item in numbered if item[1] != "letter one"] == shown, markdown
    assert re.search(r"^ *([-*+]|\d+[.)]) +letter one *$", markdown, re.MULTILINE), markdown
    assert "2. typed" in re.sub(r"\\([^\w\s])", r"\1", markdown), markdown


def test_an_export_counts_a_suggested_item_only_when_it_applies_the_suggestions(google, run_command) -> None:
    items = [google.text(f"{words}\n", bullet="number", inserted_by=by) for words, by in (("one", None), ("two", "suggest.a"), ("three", None))]
    google.add(google.text(HEADER), *items, google.text("End.\n")).add_thread("suggestion", "suggest.a", "The user")
    for options, shown in (([], ["1. one", "2. three"]), (["--pending-suggestions", "apply"], ["1. one", "2. two", "3. three"])):
        markdown = run_command("export", google.doc_id, *options).out["markdown"]
        assert [" ".join(item) for item in re.findall(r"^(\d+\.) +(\w+)", markdown, re.MULTILINE)] == shown, markdown
