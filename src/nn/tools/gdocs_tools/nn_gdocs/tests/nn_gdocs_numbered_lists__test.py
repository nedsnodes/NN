"""tools__contract, section 2, "Numbered lines and numbered lists": the numbers that read, text to find and export give the items of a real list, and
the numbered lines in new text that become such items.

What drafts do with them is tested in nn_gdocs_drafts__test.py. In create --from-md, Google itself makes the lists, so no test here can show that."""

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


def test_an_item_in_a_table_shows_no_number_and_counts(google, read) -> None:
    table = [token | {"bullet": {"listId": "kix.second"}} if token.get("unit") == "\n" else token for token in google.table(["one", "two"])]
    google.add(google.text(HEADER), table, google.text("three\n", bullet="number of a second list"))
    lines = read()
    assert "| one | two |" in lines and "3. three" in lines, lines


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
    "with_a_typed_number_between_that_goes": (
        "suggest-replace",
        [("number", "a"), ("text", "2. typed"), ("number", "b")],
        "1. a\n2. typed\n2. b",
        "1. a\n2. b",
        [("number", "a"), ("number", "b")],
    ),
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


# New text. A run is a group of numbered lines that directly follow each other.

SUGGEST_HEADER = "Owner: x · #suggest\n"
ONE_TWO = [("number", "one"), ("number", "two")]


@pytest.fixture
def make(google):
    """Make the test doc of these lines, each with its kind as doc.lines() names it, or as a name in OTHER_LIST_ITEMS."""

    def run(*lines: tuple[str, str], header: str = HEADER, **options: str):
        parts = [
            google.text(f"{words}\n", bullet=False if kind in ("text", "h2") else kind, style="HEADING_2" if kind == "h2" else None) for kind, words in lines
        ]
        return google.add(google.text(header), *parts, **options)

    return run


@pytest.fixture
def change(google, run_command, run_mcp_tool):
    """Make one change as an edit, as a suggestion or in a change list. Gives its warnings, as one text."""

    def run(op: str, find: str, new: str, how: str = "edit") -> str:
        if how == "change_list":
            out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": op, "find": find, "text": new}])
            assert out["output_state"] == "applied", out
            if google.docs[google.doc_id].suggestions:
                made = {suggestion["suggestionId"] for suggestion in google.docs[google.doc_id].suggestions}
                assert set(out["changes"][0]["suggestion_ids"]) == made, (out, made)
        else:
            options = ["--find", find, "--replace", new] if op == "replace" else ["--after", find, "--text", new]
            result = run_command(f"{how}-{op.removesuffix('_after')}", google.doc_id, *options)
            assert result.state == "ok", result
            out = result.out
        return "\n".join(out["warnings"])

    return run


def _assert_lines(doc, lines: list[tuple[str, str]], before: list[tuple[str, str]] | None = None) -> None:
    """The lines below the header, with the right indents. If they are only suggested, a reject gives the old ones. Kind "any": see matches()."""
    assert doc.matches([doc.lines()[0], *lines]), (doc.lines(), doc.wrong_indents())
    if doc.suggestions:
        assert doc.lines(accepted=False)[1:] == before and not doc.wrong_indents(accepted=False), (doc.lines(accepted=False), doc.wrong_indents(accepted=False))


def _names(warnings: str, *lines: str) -> bool:
    """The warnings name each of these lines."""
    return all(line in warnings for line in lines)


# What becomes a new list.

RUN = "1. one\n2. two\n3. three"
NEW_LIST = {
    "edit-insert": ["--after", "Above.", "--text", f"\n{RUN}"],
    "suggest-insert": ["--after", "Above.", "--text", f"\n{RUN}"],
    "edit-replace": ["--find", "Above.", "--replace", f"Above.\n{RUN}"],
    "edit-append": ["--text", f"\n{RUN}"],
    "edit-replace-all": ["--text", f"{HEADER}Above.\n{RUN}", "--expected-revision-id", "rev-1"],
}


@pytest.mark.parametrize("name", NEW_LIST)
def test_a_run_from_1_becomes_a_new_list(google, make, run_command, name) -> None:
    doc = make(("text", "Above."))
    result = run_command(name, google.doc_id, *NEW_LIST[name])
    assert result.state == "ok" and result.out["warnings"] == [], result
    lines = [("text", "Above."), *ONE_TWO, ("number", "three")]
    _assert_lines(doc, lines, lines[:1])
    assert len(set(doc.lists().values())) == 1
    text = run_command("read", google.doc_id).out["text"]
    assert name == "suggest-insert" or text.endswith(f"Above.\n{RUN}"), text


def test_a_single_line_with_1_becomes_a_list_in_a_change_list(make, change) -> None:
    doc = make(("text", "Above."), ("text", "Below."))
    assert change("insert_before", "Below.", "1. one\n", "change_list") == ""
    _assert_lines(doc, [("text", "Above."), ("number", "one"), ("text", "Below.")])


def test_two_runs_from_1_are_two_lists(make, change) -> None:
    doc = make(("text", "Above."), ("text", "Below."))
    assert change("insert_after", "Above.", "\n1. one\n2. two\n- point\n1. other one\n2. other two") == ""
    _assert_lines(doc, [("text", "Above."), *ONE_TWO, ("bullet", "point"), ("number", "other one"), ("number", "other two"), ("text", "Below.")])
    lists = doc.lists()
    assert lists["one"] == lists["two"] != lists["other one"] == lists["other two"], lists


def test_a_run_from_1_below_a_lettered_item_leaves_that_one_alone(make, change) -> None:
    doc = make(("letter", "item"), ("text", "Below."))
    old = doc.lists()["item"]
    change("insert_after", "item", "\n1. one\n2. two")
    _assert_lines(doc, [("letter", "item"), ("any", "one"), ("any", "two"), ("text", "Below.")])
    assert doc.lists()["item"] == old


def test_a_run_from_1_below_a_bullet_is_a_list_of_its_own(make, change) -> None:
    doc = make(("bullet", "item"), ("text", "Below."))
    old = doc.lists()["item"]
    assert change("insert_after", "item", "\n1. one\n2. two") == ""
    _assert_lines(doc, [("bullet", "item"), *ONE_TWO, ("text", "Below.")])
    lists = doc.lists()
    assert lists["item"] == old != lists["one"] == lists["two"], lists


# A numbered line counts like a - line for the unmarked lines beside it only if it becomes an item.


@pytest.mark.parametrize(("line", "item"), [("1. one", ("number", "one")), ("2. two", ("bullet", "2. two"))], ids=["real", "typed"])
def test_an_unmarked_line_below_a_run_continues_the_old_list_only_if_the_run_stays_typed(make, change, line, item) -> None:
    doc = make(("bullet", "top"), ("text", "Below."))
    warnings = change("insert_after", "top", f"\n{line}\nplain")
    is_typed = item[0] == "bullet"
    assert _names(warnings, line) if is_typed else warnings == "", warnings
    _assert_lines(doc, [("bullet", "top"), item, ("bullet" if is_typed else "text", "plain"), ("text", "Below.")])


@pytest.mark.parametrize(("line", "item"), [("1. one", ("number", "one")), ("2. two", ("bullet", "2. two"))], ids=["real", "typed"])
def test_unmarked_lines_in_place_of_two_items_continue_the_list_only_if_the_run_stays_typed(make, change, line, item) -> None:
    before = [("bullet", "a"), ("bullet", "b"), ("text", "Below.")]
    doc = make(*before, header=SUGGEST_HEADER)
    warnings = change("replace", "a\nb", f"New\n{line}\nMid\nLast", "change_list")
    unmarked = item[0] if item[0] == "bullet" else "text"
    assert _names(warnings, line) if unmarked == "bullet" else warnings == "", warnings
    _assert_lines(doc, [("bullet", "New"), item, (unmarked, "Mid"), (unmarked, "Last"), before[-1]], before)


# What stays as typed.

TYPED_WITH_A_WARNING = {
    "starts_at_2": ("2. two\n3. three", ["2. two"]),
    "leaves_a_number_out": ("1. one\n3. three", ["1. one"]),
    "goes_on_below_a_bullet": ("1. one\n- point\n2. two", ["1. one", "2. two"]),
    "goes_on_below_an_empty_line": ("1. one\n\n2. two", ["1. one", "2. two"]),
}


@pytest.mark.parametrize(("new", "named"), TYPED_WITH_A_WARNING.values(), ids=TYPED_WITH_A_WARNING)
def test_other_runs_stay_as_typed_and_a_warning_names_them(make, change, new, named) -> None:
    doc = make(("text", "Above."), ("text", "Below."))
    warnings = change("insert_after", "Above.", f"\n{new}")
    assert _names(warnings, *named), warnings
    lines = [("bullet", line[2:]) if line.startswith("- ") else ("text", line) for line in new.split("\n")]
    _assert_lines(doc, [("text", "Above."), *lines, ("text", "Below.")])


def test_only_the_list_that_goes_on_further_down_stays_typed(google, make, run_command) -> None:
    doc = make(("text", "Old."))
    text = f"{HEADER}1. one\n2. two\ntext\n1. c\n2. d\nplain\n3. e"
    result = run_command("edit-replace-all", google.doc_id, "--text", text, "--expected-revision-id", doc.revision_id)
    warnings = "\n".join(result.out["warnings"])
    assert result.state == "ok" and _names(warnings, "1. c", "3. e") and "1. one" not in warnings, result
    _assert_lines(doc, [*ONE_TWO, *(("text", line) for line in ("text", "1. c", "2. d", "plain", "3. e"))])


@pytest.mark.parametrize("title", ["some__prompt", "some__instructions"])
def test_only_edit_replace_all_makes_a_new_list_in_a_doc_that_holds_a_files_source(google, make, change, run_command, title) -> None:
    doc = make(("text", "Above."), title=title)
    assert _names(change("insert_after", "Above.", "\n1. one\n2. two"), "1. one")
    _assert_lines(doc, [("text", "Above."), ("text", "1. one"), ("text", "2. two")])
    result = run_command("edit-replace-all", google.doc_id, "--text", f"{HEADER}1. one\n2. two", "--expected-revision-id", doc.revision_id)
    assert result.state == "ok" and result.out["warnings"] == [], result
    _assert_lines(doc, ONE_TWO)


@pytest.mark.parametrize("line", ["2026. x", "01. x", "a. x", "1) x", "1.x", " 1. x"])
def test_a_line_that_is_no_numbered_line_stays_as_typed_without_a_warning(make, change, line) -> None:
    doc = make(("text", "Above."), ("text", "Below."))
    assert change("insert_after", "Above.", f"\n{line}") == ""
    _assert_lines(doc, [("text", "Above."), ("text", line), ("text", "Below.")])


# Where a numbered line lands -> the doc's lines, the text to find, the new text, and the doc's lines after it.
TYPED_WITHOUT_A_WARNING = {
    "heading": ([("h2", "Part")], "Part", "1. one", [("h2", "1. one")]),
    "typed_code_block": ([("text", "```"), ("text", "run"), ("text", "```")], "run", "run\n1. one", ["```", "run", "1. one", "```"]),
    "code_block_in_the_new_text": ([("text", "Above.")], "Above.", "Above.\n```\n1. one\n```", ["Above.", "```", "1. one", "```"]),
    "googles_code_block": ([("text", "\ue907run"), ("text", "\ue907")], "run", "run\n1. one", ["\ue907run", "1. one", "\ue907"]),
    "in_front_of_old_text": ([("text", "beta words.")], "beta", "1. one", ["1. one words."]),
    "in_place_of_a_typed_number": ([("text", "1. old"), ("text", "2. more")], "1. old", "1. one", ["1. one", "2. more"]),
}


@pytest.mark.parametrize(("old", "find", "new", "after"), TYPED_WITHOUT_A_WARNING.values(), ids=TYPED_WITHOUT_A_WARNING)
def test_a_numbered_line_stays_as_typed_without_a_warning_where_it_can_be_no_item(make, change, old, find, new, after) -> None:
    doc = make(*old, ("text", "End."))
    assert change("replace", find, new) == ""
    _assert_lines(doc, [*(line if isinstance(line, tuple) else ("text", line) for line in after), ("text", "End.")])


def test_a_numbered_line_stays_as_typed_in_a_table_cell(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.table(["Name", "State"], ["alpha", "beta"]), google.text("End.\n"))
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "replace", "find": "beta", "text": "1. one\n2. two"}])
    assert (out["output_state"], out["warnings"]) == ("applied", []), out
    _assert_lines(doc, [("text", words) for words in ("Name", "State", "alpha", "1. one", "2. two", "End.")])


# What joins a list.

THREE = [("number", "a"), ("number", "b"), ("number", "c")]
# Where a run lands beside a list of three -> the op, the text to find, the run's first number, and the place of its two items.
PLACES = {
    "above_the_first": ("insert_before", "a", 1, 0),
    "between_two": ("insert_after", "a", 2, 1),
    "below_the_last": ("insert_after", "c", 4, 3),
}


@pytest.mark.parametrize(("header", "where"), [(SUGGEST_HEADER, "above_the_first"), (HEADER, "between_two"), (SUGGEST_HEADER, "below_the_last")])
def test_a_run_beside_a_list_joins_it(make, change, header, where) -> None:
    op, find, first, place = PLACES[where]
    before = [("text", "Above."), *THREE, ("text", "Below.")]
    doc = make(*before, header=header)
    run = f"{first}. x\n{first + 1}. y"
    assert change(op, find, f"{run}\n" if op == "insert_before" else f"\n{run}", "change_list") == ""
    _assert_lines(doc, [before[0], *THREE[:place], ("number", "x"), ("number", "y"), *THREE[place:], before[-1]], before)
    assert set(doc.lists().values()) == {"kix.numbers"}, doc.lists()


@pytest.mark.parametrize("how", ["edit", "suggest"])
def test_a_run_below_an_unchanged_line_of_a_replacement_joins_the_list_below(make, change, how) -> None:
    before = [("text", "Intro."), *THREE]
    doc = make(*before)
    assert change("replace", "Intro.", "Intro.\n1. zero", how) == ""
    _assert_lines(doc, [before[0], ("number", "zero"), *THREE], before)
    assert set(doc.lists().values()) == {"kix.numbers"}


@pytest.mark.parametrize(("how", "is_bold"), [("edit", False), ("suggest", True)], ids=["edit", "suggested_for_bold_words"])
def test_a_run_in_place_of_fewer_paragraphs_is_one_list(make, change, how, is_bold) -> None:
    before = [("text", "Alpha"), ("text", "Beta"), ("text", "Below.")]
    doc = make(*before)
    for token in doc.tokens[slice(*doc.find("Alpha"))] if is_bold else []:
        token["text_style"] = {"bold": True}
    assert change("replace", "Alpha\nBeta", RUN, how) == ""
    _assert_lines(doc, [*ONE_TWO, ("number", "three"), before[-1]], before)
    assert len(set(doc.lists().values())) == 1


@pytest.mark.parametrize("mode", ["edit", "suggest"])
def test_a_new_first_item_joins_the_list_whose_first_item_another_change_deletes(google, make, run_mcp_tool, mode) -> None:
    before = [("text", "Intro."), *THREE]
    doc = make(*before)
    changes = [{"op": "insert_after", "find": "Intro.", "text": "\n1. new"}, {"op": "replace", "find": "a\n", "text": ""}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes, mode=mode)
    assert out["output_state"] == "applied", out
    _assert_lines(doc, [before[0], ("number", "new"), *THREE[1:]], before)
    assert set(doc.lists().values()) == {"kix.numbers"}, doc.lists()


@pytest.mark.parametrize(
    ("header", "in_a_change_list", "new", "added"),
    [
        (HEADER, False, "3. c\n", [("number", "c"), ("text", "")]),
        (HEADER, True, "3. c\n4. d\nText.", [("number", "c"), ("number", "d"), ("text", "Text.")]),
        (SUGGEST_HEADER, True, "3. c\n4. d\nText.", [("number", "c"), ("number", "d"), ("text", "Text.")]),
    ],
    ids=["edit_append", "change_list", "change_list_suggested"],
)
def test_a_run_appended_above_an_empty_last_line_joins_the_list(google, make, run_command, run_mcp_tool, header, in_a_change_list, new, added) -> None:
    before = [*THREE[:2], ("text", "")]
    doc = make(*before, header=header)
    if in_a_change_list:
        out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "append", "text": new}])
    else:
        out = run_command("edit-append", google.doc_id, "--text", new).out
    assert out["output_state"] == ("applied" if in_a_change_list else "ok") and out["warnings"] == [], out
    _assert_lines(doc, [*THREE[:2], *added], before)
    assert set(doc.lists().values()) == {"kix.numbers"}


@pytest.mark.parametrize(
    ("in_a_change_list", "new", "added"),
    [(True, "2. new\n", [("number", "new"), ("text", "")]), (False, "\n3. three", [("number", ""), ("number", "three")])],
    ids=["change_list_suggested_fills_it", "edit_append_below_it"],
)
def test_a_numbered_line_appended_at_an_empty_last_item_joins_its_list(google, make, run_command, run_mcp_tool, in_a_change_list, new, added) -> None:
    before = [("number", "one"), ("number", "")]
    doc = make(*before, header=SUGGEST_HEADER if in_a_change_list else HEADER)
    if in_a_change_list:
        out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "append", "text": new}])
    else:
        out = run_command("edit-append", google.doc_id, "--text", new).out
    assert out["output_state"] == ("applied" if in_a_change_list else "ok") and out["warnings"] == [], out
    _assert_lines(doc, [before[0], *added], before)
    assert set(doc.lists().values()) == {"kix.numbers"}


@pytest.mark.parametrize(
    ("mode", "line", "item"),
    [("edit", "1. x", ("number", "x")), ("suggest", "1. x", ("number", "x")), ("edit", "2. x", ("text", "2. x"))],
    ids=["own_list", "own_list_suggested", "typed"],
)
def test_a_new_line_above_an_item_that_another_change_takes_off_its_list_keeps_its_number(google, make, run_mcp_tool, mode, line, item) -> None:
    before = [("text", "Above."), *THREE]
    doc = make(*before)
    changes = [{"op": "insert_before", "find": "1. a", "text": f"{line}\n"}, {"op": "paragraph_kind_set", "find": "1. a", "kind": "normal_text"}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes, mode=mode)
    warnings = "\n".join(out["warnings"])
    assert out["output_state"] == "applied" and (line in warnings if item[0] == "text" else warnings == ""), out
    _assert_lines(doc, [before[0], item, ("text", "a"), *THREE[1:]], before)
    assert doc.lists().get("x") != "kix.numbers"


@pytest.mark.parametrize(
    ("mode", "other", "number"),
    [
        ("edit", {"op": "replace", "find": "a\n", "text": ""}, 3),
        ("suggest", {"op": "replace", "find": "a\n", "text": ""}, 4),
        ("edit", {"op": "insert_after", "find": "a", "text": "\n2. new"}, 5),
    ],
    ids=["deleted_above", "deletion_suggested_above", "added_above"],
)
def test_a_warning_gives_the_number_that_an_item_has_after_all_changes_of_the_list(google, make, run_mcp_tool, mode, other, number) -> None:
    make(*THREE)
    changes = [other, {"op": "insert_after", "find": "c", "text": "\n9. x"}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes, mode=mode)
    (warning,) = out["warnings"]
    assert out["output_state"] == "applied" and re.findall(r"\d+", warning) == ["9", str(number)], out


def test_a_run_with_other_numbers_joins_too_and_a_warning_says_so(google, make, change, run_command) -> None:
    doc = make(("number from 5", "a"), ("text", "Below."))
    warnings = change("insert_after", "a", "\n2. x\n3. y")
    assert re.search(r"\b2\b", warnings) and re.search(r"\b6\b", warnings), warnings
    assert run_command("read", google.doc_id).out["text"] == f"{HEADER}5. a\n6. x\n7. y\nBelow."
    assert set(doc.lists().values()) == {"kix.from_5"}


def test_a_run_joins_a_list_in_a_doc_that_holds_a_files_source(make, change) -> None:
    doc = make(*THREE, ("text", "Below."), title="some__prompt")
    assert change("insert_after", "c", "\n4. x") == ""
    _assert_lines(doc, [*THREE, ("number", "x"), ("text", "Below.")])
    assert set(doc.lists().values()) == {"kix.numbers"}


def test_a_run_between_two_lists_joins_the_one_above(make, change) -> None:
    doc = make(("number", "a"), ("number of a second list", "b"))
    assert change("insert_after", "a", "\n2. x") == ""
    _assert_lines(doc, [("number", "a"), ("number", "x"), ("number", "b")])
    assert doc.lists() == {"a": "kix.numbers", "x": "kix.numbers", "b": "kix.second"}


@pytest.mark.parametrize(
    ("op", "find", "new", "place"),
    [("insert_after", "first", "\n2. x", 1), ("insert_after", "in it", "\n2. x", 2)],
    ids=["above_an_indented_item", "between_an_indented_and_a_top_level_item"],
)
def test_a_run_beside_an_indented_item_leaves_the_items_alone(make, change, op, find, new, place) -> None:
    before = [("number", "first"), ("nested number", "in it"), ("number", "second"), ("text", "Below.")]
    doc = make(*before)
    change(op, find, new, "change_list")
    _assert_lines(doc, [*before[:place], ("any", "x"), *before[place:]])
    assert {doc.lists()[words] for words in ("first", "in it", "second")} == {"kix.numbers"}


def test_a_run_between_a_bullet_and_an_indented_item_is_named_in_a_warning(make, change) -> None:
    before = [("bullet", "p"), ("nested number", "in it"), BELOW]
    doc = make(*before)
    assert _names(change("insert_before", "in it", "2. x\n", "change_list"), "2. x")
    _assert_lines(doc, [before[0], ("any", "x"), *before[1:]])


@pytest.mark.parametrize(
    "below", [[("nested number", "in b"), ("number", "c")], [("text", "Below.")], [("h2", "Part")], []], ids=["indented_item", "text", "heading", "the_end"]
)
def test_a_run_below_an_indented_item_stays_typed_where_google_can_make_it_no_top_level_item(make, change, below) -> None:
    before = [("number", "a"), ("nested number", "in a")]
    doc = make(*before, *below)
    warnings = change("insert_after", "in a", "\n2. x\n3. y")
    assert _names(warnings, "2. x"), warnings
    _assert_lines(doc, [*before, ("text", "2. x"), ("text", "3. y"), *below])


# Several changes beside each other in one change list. Each has: the mode, the old lines, the changes, the lines after them, the words of the items that are
# in one list, and what the warnings name.


def _change(op: str, find: str, text: str) -> dict:
    return {"op": op, "find": find, "text": text}


ABOVE, BELOW, NEW_TOP = ("text", "Above."), ("text", "Below."), _change("insert_after", "Above.", "\n1. new")
SECOND = _change("insert_before", "Below.", "2. new\n")
TWO_TO_H2 = {"op": "paragraph_kind_set", "find": "two", "kind": "h2"}
BESIDE_EACH_OTHER = {
    "text_between": (
        "edit",
        [ABOVE, *ONE_TWO],
        [NEW_TOP, _change("insert_before", "one", "Plain\n")],
        [ABOVE, ("number", "new"), ("text", "Plain"), *ONE_TWO],
        [{"new"}, {"one", "two"}],
        [],
    ),
    "bullet_between": (
        "suggest",
        [ABOVE, *ONE_TWO],
        [NEW_TOP, _change("insert_before", "one", "- b\n")],
        [ABOVE, ("number", "new"), ("bullet", "b"), *ONE_TWO],
        [{"new"}, {"b"}, {"one", "two"}],
        [],
    ),
    "above_replaced_items": (
        "suggest",
        [ABOVE, *ONE_TWO],
        [NEW_TOP, _change("replace", "1. one\n2. two", "1. ONE\n2. TWO")],
        [ABOVE, ("number", "new"), ("number", "ONE"), ("number", "TWO")],
        [{"new", "ONE", "TWO"}],
        ["1. ONE"],
    ),
    "below_an_item_that_becomes_text": (
        "edit",
        [("number", "a"), BELOW],
        [SECOND, {"op": "paragraph_kind_set", "find": "a", "kind": "normal_text"}],
        [("text", "a"), ("text", "2. new"), BELOW],
        [],
        ["2. new"],
    ),
    "below_an_item_that_becomes_a_heading": (
        "suggest",
        [("number", "a"), BELOW],
        [SECOND, {"op": "paragraph_kind_set", "find": "a", "kind": "h2"}],
        [("h2", "a"), ("text", "2. new"), BELOW],
        [],
        ["2. new"],
    ),
    "below_an_item_that_goes": (
        "suggest",
        [ABOVE, ("number", "a"), BELOW],
        [SECOND, _change("replace", "a\n", "")],
        [ABOVE, ("text", "2. new"), BELOW],
        [],
        ["2. new"],
    ),
    "below_an_item_that_gets_a_bullet_below_it": (
        "edit",
        [("number", "one"), BELOW],
        [_change("replace", "one", "one\n- b"), _change("insert_after", "one", "\n2. x")],
        [("number", "one"), ("bullet", "b"), ("text", "2. x"), BELOW],
        [{"one"}, {"b"}],
        ["2. x"],
    ),
    "below_an_item_that_becomes_a_bullet": (
        "suggest",
        [("number", "one"), BELOW],
        [_change("replace", "1. one", "- one"), _change("insert_after", "one", "\n2. x")],
        [("bullet", "one"), ("text", "2. x"), BELOW],
        [{"one"}],
        ["2. x"],
    ),
    "below_a_new_line_of_text": (
        "edit",
        [("number", "a"), BELOW],
        [SECOND, _change("insert_after", "a", "\nPlain") | {"ends_list": True}],
        [("number", "a"), ("text", "Plain"), ("text", "2. new"), BELOW],
        [{"a"}],
        ["2. new"],
    ),
    "below_a_new_item": (
        "suggest",
        [("number", "a"), BELOW],
        [SECOND, _change("insert_after", "a", "\nplain")],
        [("number", "a"), ("number", "plain"), ("number", "new"), BELOW],
        [{"a", "plain", "new"}],
        ["2. new", "item 3"],
    ),
    "in_front_of_an_item_that_becomes_a_heading": (
        "suggest",
        ONE_TWO,
        [TWO_TO_H2, _change("insert_before", "two", "2. new ")],
        [ONE_TWO[0], ("h2", "2. new two")],
        [{"one"}],
        [],
    ),
    "in_an_item_that_becomes_a_heading": (
        "edit",
        ONE_TWO,
        [TWO_TO_H2, _change("replace", "2. two", "1. Overview")],
        [ONE_TWO[0], ("h2", "1. Overview")],
        [{"one"}],
        [],
    ),
    "in_front_of_an_item_that_becomes_a_bullet": (
        "suggest",
        ONE_TWO,
        [_change("replace", "two", "- two"), _change("insert_before", "two", "1. prefix ")],
        [ONE_TWO[0], ("bullet", "1. prefix two")],
        [{"one"}, {"1. prefix two"}],
        [],
    ),
    "whose_last_line_gets_more_words": (
        "edit",
        [("text", "Intro."), *ONE_TWO, BELOW],
        [_change("insert_after", "Intro.", "!!!"), _change("replace", "Intro.", "Intro.\n1. x")],
        [("text", "Intro."), ("number", "x!!!"), *ONE_TWO, BELOW],
        [{"x!!!"}, {"one", "two"}],
        [],
    ),
    "whose_last_line_gets_more_words_and_a_line": (
        "suggest",
        [("text", "Intro."), *ONE_TWO, BELOW],
        [_change("replace", "Intro.", "Intro.\n1. x"), _change("insert_after", "Intro.", "!!!\n2. y")],
        [("text", "Intro."), ("number", "x!!!"), ("number", "y"), *ONE_TWO, BELOW],
        [{"x!!!"}, {"y", "one", "two"}],
        ["2. y", "item 1"],
    ),
    "above_a_new_plain_line": (
        "suggest",
        [*ONE_TWO, BELOW],
        [_change("replace", "1. one", "1. ONE\n2. x"), {**_change("insert_after", "one", "\nPlain"), "ends_list": True}],
        [("number", "ONE"), ("number", "x"), ("text", "Plain"), ONE_TWO[1], BELOW],
        [{"ONE", "x", "two"}],
        [],
    ),
    "below_a_typed_number": (
        "edit",
        [("text", "1. old"), BELOW],
        [_change("replace", "1. old", "1. old\n2. new")],
        [("text", "1. old"), ("text", "2. new"), BELOW],
        [],
        ["2. new"],
    ),
    "in_front_of_old_words": (
        "suggest",
        [ABOVE, ("text", "foo bar")],
        [_change("replace", "foo", "1. one\n2. two\nend")],
        [ABOVE, *ONE_TWO, ("text", "end bar")],
        [{"one", "two"}],
        [],
    ),
    "whose_last_line_goes_on_with_old_words": (
        "edit",
        [ABOVE, ("text", "foo bar")],
        [_change("replace", "foo", "1. one\n2. two")],
        [ABOVE, ("text", "1. one"), ("text", "2. two bar")],
        [],
        ["1. one"],
    ),
    "in_an_item_that_becomes_a_bullet": (
        "suggest",
        [("number", "foo bar")],
        [_change("replace", "foo", "- foo"), _change("replace", "bar", "bar\n2. x")],
        [("bullet", "foo bar"), ("text", "2. x")],
        [{"foo bar"}],
        ["2. x"],
    ),
    "below_a_new_bullet": (
        "edit",
        [ABOVE, ("text", "Alpha")],
        [_change("replace", "Alpha", "1. one"), _change("insert_before", "Alpha", "- bullet\n")],
        [ABOVE, ("bullet", "bullet"), ("number", "one")],
        [{"bullet"}, {"one"}],
        [],
    ),
    "below_the_only_item_that_becomes_text": (
        "suggest",
        [ABOVE, ("number", "one"), ("text", "Alpha")],
        [{"op": "paragraph_kind_set", "find": "one", "kind": "normal_text"}, _change("replace", "Alpha", "1. New")],
        [ABOVE, ("text", "one"), ("number", "New")],
        [{"New"}],
        [],
    ),
    "below_replaced_items_that_leave_the_list": (
        "suggest",
        [*THREE, BELOW],
        [_change("replace", "1. a\n2. b\n3. c", "- a\nPlain"), SECOND],
        [("bullet", "a"), ("text", "Plain"), ("text", "2. new"), BELOW],
        [{"a"}],
        ["2. new"],
    ),
    "in_a_new_heading_below_an_item_that_becomes_text": (
        "edit",
        [("number", "one"), ("text", "Intro")],
        [
            {"op": "paragraph_kind_set", "find": "one", "kind": "normal_text"},
            {"op": "paragraph_kind_set", "find": "Intro", "kind": "h2"},
            _change("replace", "Intro", "1. Overview"),
        ],
        [("text", "one"), ("h2", "1. Overview")],
        [],
        [],
    ),
    "in_a_new_heading_below_an_item_that_becomes_text_suggested": (
        "suggest",
        [("number", "one"), ("text", "Intro")],
        [
            {"op": "paragraph_kind_set", "find": "one", "kind": "normal_text"},
            {"op": "paragraph_kind_set", "find": "Intro", "kind": "h2"},
            _change("replace", "Intro", "1. Overview"),
        ],
        [("text", "one"), ("h2", "1. Overview")],
        [],
        [],
    ),
    "above_an_item_with_the_number_that_it_gets": (
        "edit",
        [ABOVE, *ONE_TWO],
        [NEW_TOP, _change("replace", "2. two", "3. TWO")],
        [ABOVE, ("number", "new"), ("number", "one"), ("number", "TWO")],
        [{"new", "one", "TWO"}],
        [],
    ),
    "above_an_item_with_its_old_number": (
        "suggest",
        [ABOVE, *ONE_TWO],
        [NEW_TOP, _change("replace", "2. two", "2. TWO")],
        [ABOVE, ("number", "new"), ("number", "one"), ("number", "TWO")],
        [{"new", "one", "TWO"}],
        ["2. TWO", "item 3"],
    ),
}


@pytest.mark.parametrize(("mode", "before", "changes", "after", "lists", "named"), BESIDE_EACH_OTHER.values(), ids=BESIDE_EACH_OTHER)
def test_a_run_beside_another_change_of_the_list_is_what_its_new_place_makes_it(google, make, run_mcp_tool, mode, before, changes, after, lists, named) -> None:
    doc = make(*before)
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes, mode=mode)
    assert out["output_state"] == "applied" and bool(doc.suggestions) == (mode == "suggest"), out
    _assert_lines(doc, after, before)
    found = doc.lists()
    assert sorted(sorted(words for words in found if found[words] == name) for name in set(found.values())) == sorted(sorted(group) for group in lists), found
    assert _names("\n".join(out["warnings"]), *named) and bool(out["warnings"]) == bool(named), out["warnings"]


@pytest.mark.parametrize(
    ("how", "kind", "op", "find", "new"),
    [
        ("suggest", "number", "insert_after", "one", "\nplain\n3. x"),
        ("change_list", "number", "insert_before", "two", "plain\n2. x\n"),
        ("change_list", "bullet", "insert_before", "two", "plain\n- x\n"),
    ],
    ids=["below_an_item_suggested", "above_an_item", "bullet_above_a_bullet"],
)
def test_an_unmarked_line_above_a_marked_one_is_normal_text_between_two_items(make, change, how, kind, op, find, new) -> None:
    before = [(kind, "one"), (kind, "two")]
    doc = make(*before)
    change(op, find, new, how)
    _assert_lines(doc, [before[0], ("text", "plain"), (kind, "x"), before[1]], before)
    assert kind == "bullet" or set(doc.lists().values()) == {"kix.numbers"}


@pytest.mark.parametrize("how", ["edit", "suggest"])
def test_a_numbered_line_with_a_line_break_in_place_of_three_paragraphs_is_an_item(make, change, how) -> None:
    before = [("text", "p"), ("text", "q"), ("text", "r"), BELOW]
    doc = make(*before)
    assert change("replace", "p\nq\nr", "1. one\n", how) == ""
    _assert_lines(doc, [("number", "one"), ("text", ""), BELOW], before)


@pytest.mark.parametrize(
    ("op", "find", "new", "words"),
    [("insert_after", "foo", "\n2. new ", ["foo", "new  bar"]), ("replace", "bar", "1. mid\n2. new", ["foo 1. mid", "new"])],
    ids=["insert", "replace"],
)
def test_a_numbered_line_put_into_the_middle_of_an_item_is_the_next_item(make, change, op, find, new, words) -> None:
    doc = make(("number", "foo bar"), BELOW)
    assert change(op, find, new) == ""
    _assert_lines(doc, [*(("number", item) for item in words), BELOW])
    assert set(doc.lists().values()) == {"kix.numbers"}


def test_a_lone_carriage_return_between_numbered_lines_is_a_line_break(make, change) -> None:
    doc = make(ABOVE)
    assert change("insert_after", "Above.", "\n1. one\r2. two", "suggest") == ""
    _assert_lines(doc, [ABOVE, *ONE_TWO], [ABOVE])
    assert len(set(doc.lists().values())) == 1


# In place of old text.


@pytest.mark.parametrize(
    ("how", "words", "new", "number"),
    [("edit", "b", "new", 2), ("suggest", "b", "new", 5), ("edit", " b", " new", 2), ("suggest", "\tb", "\tb more", 2)],
    ids=["its_number", "another_number_suggested", "space_in_front", "tab_in_front_suggested"],
)
def test_a_numbered_line_in_place_of_an_items_words_changes_only_the_words(make, change, how, words, new, number) -> None:
    before = [THREE[0], ("number", words), THREE[2], ("text", "Below.")]
    doc = make(*before)
    warnings = change("replace", f"2. {words}", f"{number}. {new}", how)
    assert (warnings == "") if number == 2 else re.search(r"\b5\b", warnings), warnings
    _assert_lines(doc, [before[0], ("number", new), *before[2:]], before)
    assert set(doc.lists().values()) == {"kix.numbers"}


@pytest.mark.parametrize("how", ["edit", "suggest"])
def test_one_numbered_line_in_place_of_two_items_is_one_item(make, change, how) -> None:
    before = [*THREE, ("text", "Below.")]
    doc = make(*before)
    warnings = change("replace", "1. a\n2. b", "1. a and b", how)
    _assert_lines(doc, [("number", "a and b"), *before[2:]], before)
    assert set(doc.lists().values()) == {"kix.numbers"}
    # An item that is pending deletion still counts.
    assert re.findall(r"\d+", warnings) == ([] if how == "edit" else ["1", "2"]), warnings


@pytest.mark.parametrize(
    ("how", "first", "title"), [("edit", "- ", "Page"), ("suggest", "# ", "Page"), ("edit", "# Title", "some__prompt")], ids=["bullet", "heading", "prompt"]
)
def test_an_item_replaced_by_a_mark_that_stays_typed_stays_an_item_and_the_numbered_line_below_joins(make, change, how, first, title) -> None:
    doc = make(*THREE, title=title)
    assert change("replace", "1. a", f"{first}\n2. x", how) == ""
    _assert_lines(doc, [("number", first), ("number", "x"), *THREE[1:]], THREE)
    assert set(doc.lists().values()) == {"kix.numbers"}


def test_a_numbered_line_below_an_item_that_becomes_a_heading_stays_typed(make, change) -> None:
    doc = make(("number", "a"), BELOW)
    assert _names(change("replace", "1. a", "##\tPart\n2. x"), "2. x")
    _assert_lines(doc, [("h2", "Part"), ("text", "2. x"), BELOW])


@pytest.mark.parametrize(("number", "named"), [(2, []), (3, ["3", "2"])], ids=["right", "wrong"])
def test_a_warning_counts_the_items_that_a_replacement_over_several_leaves(make, change, number, named) -> None:
    doc = make(*THREE, BELOW)
    warnings = change("replace", "1. a\n2. b\n3. c", f"1. A\nMid\n{number}. x\n3. C")
    assert re.findall(r"\d+", warnings) == named, warnings
    _assert_lines(doc, [("number", "A"), ("text", "Mid"), ("number", "x"), ("number", "C"), BELOW])


@pytest.mark.parametrize(
    ("find", "new", "lines"),
    [
        ("b", "2. new\n3. more", [THREE[0], ("number", "new"), ("number", "more"), THREE[2]]),
        ("1. a\n2. b", "1. a\n- bullet\n2. b", [THREE[0], ("bullet", "bullet"), *THREE[1:]]),
    ],
    ids=["one_more", "bullet_between"],
)
def test_more_numbered_lines_below_the_new_words_of_an_item_join_its_list(make, change, find, new, lines) -> None:
    doc = make(*THREE, ("text", "Below."))
    assert change("replace", find, new) == ""
    _assert_lines(doc, [*lines, ("text", "Below.")])
    assert {doc.lists()[words] for kind, words in lines if kind == "number"} == {"kix.numbers"}


@pytest.mark.parametrize("old", ["text", "bullet"])
def test_a_numbered_line_in_place_of_a_whole_paragraph_is_an_item_of_a_new_list(make, change, old) -> None:
    doc = make((old, "top"), (old, "old words"), ("text", "Below."))
    assert change("replace", "old words", "1. new") == ""
    _assert_lines(doc, [(old, "top"), ("number", "new"), ("text", "Below.")])
    assert doc.lists()["new"] != doc.lists().get("top")


@pytest.mark.parametrize(
    ("old", "argv"), [("text", None), ("bullet", None), ("text", ["edit-append", "--text", "1. new"])], ids=["text", "bullet", "empty_end"]
)
def test_a_run_in_place_of_a_paragraph_beside_a_list_stays_typed(google, make, change, run_command, old, argv) -> None:
    doc = make(("number", "a"), (old, "" if argv else "old words"))
    if argv:
        warnings = "\n".join(run_command(argv[0], google.doc_id, *argv[1:]).out["warnings"])
    else:
        warnings = change("replace", "old words", "1. new")
    assert _names(warnings, "1. new"), warnings
    _assert_lines(doc, [("number", "a"), (old, "1. new")])


@pytest.mark.parametrize("item", ["letter", "nested number"])
def test_a_numbered_line_in_place_of_an_item_without_a_shown_number_stays_typed(make, change, item) -> None:
    top = ("letter" if item == "letter" else "number", "top")
    doc = make(top, (item, "old words"), ("text", "Below."))
    assert _names(change("replace", "old words", "1. new"), "1. new")
    _assert_lines(doc, [top, (item, "1. new"), ("text", "Below.")])
