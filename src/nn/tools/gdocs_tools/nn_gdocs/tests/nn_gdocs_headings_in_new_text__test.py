"""tools__contract, sections 2 to 4 and 8: which new lines become headings, the style of lines beside a heading or a list, and how read shows them."""

from __future__ import annotations

import copy
import itertools
import re

import pytest

URL = "https://example.com/"
TOP = "🎉 Top"
NEW_LINES = "\n## 🙂 Sub\n- one\nPlain"
NEW_PARAGRAPHS = [("h2", "🙂 Sub"), ("bullet", "one"), ("text", "Plain")]


def paragraph(google, kind: str, words: str) -> list[dict]:
    """A paragraph of the kind that doc.lines() names: text, a list item such as nested bullet, h1 to h6, or a heading with a bullet, such as h2 bullet."""
    heading, item = (kind[:2], kind[3:]) if kind.startswith("h") else (None, kind.removeprefix("text"))
    return google.text(words + "\n", bullet=item or False, style=f"HEADING_{heading[1]}" if heading else None)


def _in_turn(cases: list[tuple]) -> list[tuple]:
    """Put one of the ways that the write fixture knows in front of each case, one after the other."""
    return [(way, *case) for way, case in zip(itertools.cycle(["edit", "suggest", "doc_change_list"]), cases)]


def _add(google, lines: list[tuple[str, str]]):
    return google.add(*(paragraph(google, *line) for line in lines))


def _assert_lines(doc, lines: list[tuple[str, str]], before: list[tuple[str, str]]) -> None:
    """The doc has these lines with the right indents, and if they are only suggested, a reject gives those from before. Kind "any": see matches()."""
    assert doc.matches(lines), (doc.lines(), doc.wrong_indents())
    if doc.suggestions:
        assert doc.lines(accepted=False) == before and doc.wrong_indents(accepted=False) == [], (doc.lines(accepted=False), doc.wrong_indents(accepted=False))


@pytest.fixture
def apply(google, run_mcp_tool):
    """Apply a doc_change_list to the doc, and check that every change was found in the doc afterwards."""

    def run(*changes: dict) -> dict:
        out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes))
        assert out["output_state"] == "applied", out
        return out

    return run


@pytest.fixture
def run_ok(google, run_command):
    """Run a command on the doc, and check that its state is ok."""

    def run(name: str, *argv: str) -> dict:
        result = run_command(name, google.doc_id, *argv)
        assert result.state == "ok", result
        return result.out

    return run


# Every command that writes new text.

COMMANDS = {
    "edit-replace": ["--find", TOP, "--replace", TOP + NEW_LINES],
    "suggest-replace": ["--find", TOP, "--replace", TOP + NEW_LINES],
    "edit-insert": ["--after", TOP, "--text", NEW_LINES],
    "suggest-insert": ["--after", TOP, "--text", NEW_LINES],
    "edit-append": ["--text", NEW_LINES],
    "edit-replace-all": ["--text", f"# {TOP}{NEW_LINES}", "--expected-revision-id", "rev-1"],
}


@pytest.mark.parametrize("name", COMMANDS)
def test_new_lines_after_a_heading_are_what_their_marks_say(google, run_ok, name) -> None:
    doc = google.add(google.text(TOP + "\n", style="HEADING_1"))
    out = run_ok(name, *COMMANDS[name])
    assert doc.lines() == [("h1", TOP), *NEW_PARAGRAPHS]
    if name.startswith("suggest"):
        assert out["write_mode"] == "SUGGEST" and doc.lines(accepted=False) == [("h1", TOP)]


@pytest.mark.parametrize(
    "change",
    [{"op": "replace", "find": TOP, "text": TOP + NEW_LINES}, {"op": "insert_after", "find": TOP, "text": NEW_LINES}, {"op": "append", "text": NEW_LINES}],
    ids=lambda change: change["op"],
)
def test_new_lines_in_a_doc_change_list_are_what_their_marks_say(google, apply, change) -> None:
    doc = google.add(google.text(TOP + "\n", style="HEADING_1"))
    apply(change)
    assert doc.lines() == [("h1", TOP), *NEW_PARAGRAPHS]


def test_an_mcp_tool_makes_headings_too(google, run_mcp_tool) -> None:
    doc = google.add(google.text(TOP + "\n", style="HEADING_1"))
    out = run_mcp_tool("gdocs_edit_append", doc_id_or_url=google.doc_id, text=NEW_LINES)
    assert out.get("output_state") == "ok" and doc.lines() == [("h1", TOP), *NEW_PARAGRAPHS], out


def test_unmarked_lines_added_after_a_heading_are_normal_text(google, run_ok) -> None:
    doc = google.add(google.text(TOP + "\n", style="HEADING_1"))
    run_ok("edit-append", "--text", "\nPlain\nMore")
    assert doc.lines() == [("h1", TOP), ("text", "Plain"), ("text", "More")]


# Which lines become headings.


@pytest.mark.parametrize(
    ("line", "paragraph"),
    [
        ("# Title", ("h1", "Title")),
        ("###### Title", ("h6", "Title")),
        ("####### Title", ("text", "####### Title")),
        ("#Title", ("text", "#Title")),
    ],
    ids=["one", "six", "seven", "no_space"],
)
def test_the_number_of_marks_is_the_level(google, run_ok, line, paragraph) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", "\n" + line)
    assert doc.lines() == [("text", "Text."), paragraph]


def test_a_link_in_a_heading_becomes_real(google, run_ok) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", f"\n# See [this]({URL}) page")
    assert doc.lines() == [("text", "Text."), ("h1", "See this page")] and doc.view() == f"Text.\nSee [this]({URL}) page\n"


@pytest.mark.parametrize(
    ("name", "argv", "lines"),
    [
        ("edit-replace", ["--find", "beta", "--replace", "# Title"], [("text", "Some # Title.")]),
        ("edit-insert", ["--after", "Some", "--text", "\n# Title"], [("text", "Some"), ("text", "# Title beta.")]),
        ("edit-append", ["--text", "# Title"], [("text", "Some beta.# Title")]),
    ],
    ids=["replace", "insert", "append"],
)
def test_marks_stay_as_typed_in_a_paragraph_shared_with_old_text(google, run_ok, name, argv, lines) -> None:
    doc = google.add(google.text("Some beta.\n"))
    run_ok(name, *argv)
    assert doc.lines() == lines


@pytest.mark.parametrize(
    ("old", "after", "new", "added"),
    [
        ("Text.\n", "Text.", "\n```\n# run\n```\n# Title", [("text", "```"), ("text", "# run"), ("text", "```"), ("h1", "Title")]),
        ("```\nuv sync\n```\nEnd.\n", "uv sync", "\n# run", [("text", "# run")]),
        ("\ue907uv sync\nls\n\ue907\nEnd.\n", "uv sync", "\n# run\n- x", [("text", "# run"), ("text", "- x")]),
    ],
    ids=["typed_in_the_new_text", "typed_in_the_doc", "googles_own"],
)
def test_marks_stay_as_typed_in_a_code_block(google, run_ok, old, after, new, added) -> None:
    doc = google.add(google.text(old))
    before = doc.lines()
    run_ok("edit-insert", "--after", after, "--text", new)
    place = next(i for i, (_, words) in enumerate(before) if words.endswith(after)) + 1
    assert doc.lines() == [*before[:place], *added, *before[place:]]


@pytest.mark.parametrize(("command", "old", "place"), [("edit-replace", "uv sync", 0), ("suggest-replace", "ls", 1)])
def test_a_replaced_line_of_googles_own_code_block_keeps_its_marks_as_typed(google, run_ok, command, old, place) -> None:
    doc = google.add(google.text("\ue907uv sync\nls\n\ue907\nEnd.\n"))
    lines = doc.lines()
    run_ok(command, "--find", old, "--replace", "- x\n- y")
    edge = "\ue907" if place == 0 else ""
    assert doc.lines() == [*lines[:place], ("text", f"{edge}- x"), ("text", "- y"), *lines[place + 1 :]]


MARKED, MADE = "\n# Title\n- one", [("h1", "Title"), ("bullet", "one")]


@pytest.mark.parametrize(
    ("write", "old", "after", "new", "lines"),
    _in_turn(
        [
            ("```uv sync```\nText.\n", "Text.", MARKED, [("text", "```uv sync```"), ("text", "Text."), *MADE]),
            ("Text.\n", "Text.", "\n```uv sync```" + MARKED, [("text", "Text."), ("text", "```uv sync```"), *MADE]),
            ("Text.\n", "Text.", "\n# ```x``` usage\n- one", [("text", "Text."), ("h1", "```x``` usage"), ("bullet", "one")]),
            (
                "\ue907uv\n```\nls\n\ue907\nText.\n",
                "Text.",
                MARKED,
                [("text", "\ue907uv"), ("text", "```"), ("text", "ls"), ("text", "\ue907"), ("text", "Text."), *MADE],
            ),
            (
                "\ue907uv\nls\n\ue907Text.\n",
                "Text.",
                "\n### Sub\n- x",
                [("text", "\ue907uv"), ("text", "ls"), ("text", "\ue907Text."), ("h3", "Sub"), ("bullet", "x")],
            ),
            ("\ue907uv\nls\n\ue907Text.\n", "ls", "\n# a comment", [("text", "\ue907uv"), ("text", "ls"), ("text", "# a comment"), ("text", "\ue907Text.")]),
        ]
    ),
    ids=[
        "one_line_in_the_doc",
        "one_line_in_the_new_text",
        "in_a_heading",
        "typed_in_googles_own",
        "below_a_shared_closing_edge",
        "above_a_shared_closing_edge",
    ],
    indirect=["write"],
)
def test_only_lines_inside_a_code_block_stay_as_typed(google, write, old, after, new, lines) -> None:
    doc = google.add(google.text(old))
    write("insert", after, new)
    assert doc.lines() == lines


@pytest.mark.parametrize("command", ["edit-replace", "suggest-replace"])
def test_the_whole_visible_text_after_a_code_blocks_closing_edge_can_become_a_heading(google, run_ok, command) -> None:
    doc = google.add(google.text("\ue907uv\n\ue907Text.\nEnd.\n"))
    run_ok(command, "--find", "Text.", "--replace", "# Title")
    assert doc.lines() == [("text", "\ue907uv"), ("h1", "\ue907Title"), ("text", "End.")]


@pytest.mark.parametrize(
    ("write", "old", "after", "new", "added"),
    _in_turn(
        [
            ("```\nuv\n```\nEnd.\n", "uv", "\n- x\n# x", [("text", "- x"), ("text", "# x")]),
            ("```\nuv\n", "uv", "\n- x\n```\n- y\n# Title", [("text", "- x"), ("text", "```"), ("bullet", "y"), ("h1", "Title")]),
            ("```\n```uv sync```\nls\n```\nEnd.\n", "ls", "\n# comment\n- x", [("text", "# comment"), ("text", "- x")]),
            (
                "Text.\n",
                "Text.",
                "\n```\n```uv sync```\n# comment\n- x\n```\n# Title\n- y",
                [("text", w) for w in ("```", "```uv sync```", "# comment", "- x", "```")] + [("h1", "Title"), ("bullet", "y")],
            ),
            ("~~~\nuv\n~~~\nEnd.\n", "uv", "\n```\n- x\n# x", [("text", "```"), ("text", "- x"), ("text", "# x")]),
            (
                "Text.\n",
                "Text.",
                "\n~~~\n```\n# comment\n- x\n~~~\n# Title\n- y",
                [("text", w) for w in ("~~~", "```", "# comment", "- x", "~~~")] + [("h1", "Title"), ("bullet", "y")],
            ),
            ("```\nuv\n", "uv", "\n~~~\n# x\n```\n# Title", [("text", "~~~"), ("text", "# x"), ("text", "```"), ("h1", "Title")]),
        ]
    ),
    ids=[
        "open_in_the_doc",
        "closed_by_the_new_text",
        "one_line_inside_in_the_doc",
        "one_line_inside_in_the_new_text",
        "tildes_in_the_doc",
        "tildes_in_the_new_text",
        "tildes_inside_backticks",
    ],
    indirect=["write"],
)
def test_a_typed_code_block_keeps_marks_until_a_line_of_fence_marks_alone_closes_it(google, write, old, after, new, added) -> None:
    doc = google.add(google.text(old))
    before = doc.lines()
    write("insert", after, new)
    place = next(i for i, (_, words) in enumerate(before) if words == after) + 1
    assert doc.lines() == [*before[:place], *added, *before[place:]]


@pytest.mark.parametrize(
    ("write", "above", "old", "new", "lines"),
    [
        (
            "suggest",
            "",
            "one\ntwo\nthree\nfour\nfive\nsix",
            "```\n# run\n- x\n```\n- y\n# Title",
            ["```", "# run", "- x", "```", ("bullet", "y"), ("h1", "Title")],
        ),
        ("edit", "", "one\ntwo", "```\n# run\n- x\n```\n- y\n# Title", ["```", "# run", "- x", "```", ("bullet", "y"), ("h1", "Title")]),
        ("edit", "```\n", "one\ntwo\nthree", "- x\n```\n- y", ["- x", "```", ("bullet", "y")]),
        ("doc_change_list", "", "```\none\ntwo\n```\nfive", "```\n# run\n- x\n```\n- y", ["```", "# run", "- x", "```", ("bullet", "y")]),
        ("suggest", "```\n", "one\ntwo", "- x\n# run\n```\n- y", ["- x", "# run", "```", ("bullet", "y")]),
    ],
    ids=["as_many_lines", "more_lines", "as_many_in_an_open_block", "unchanged_fences", "more_in_an_open_block"],
    indirect=["write"],
)
def test_a_replacement_over_several_paragraphs_keeps_marks_as_typed_only_inside_a_code_block(google, write, above, old, new, lines) -> None:
    doc = google.add(google.text(f"Top.\n{above}{old}\nEnd.\n"))
    write("replace", old, new)
    start = [("text", words) for words in ("Top.", *above.split())]
    written = [("text", line) if isinstance(line, str) else line for line in lines]
    if len(written) != len(old.split("\n")):
        written = [("any", words) for _, words in written]
    assert doc.matches([*start, *written, ("text", "End.")]), doc.lines()


@pytest.mark.parametrize(
    ("end", "new_line", "joined", "typed", "in_a_list"),
    [("", "\n", "", "# a", False), ("ls\n", "", "ls", "- a", False), ("\n", "", "", "# a", True), ("", "\n", "", "- a", True)],
    ids=["heading_on_a_new_line", "bullet_in_the_last_line", "heading_in_an_empty_last_line_by_a_list", "bullet_on_a_new_line_by_a_list"],
)
def test_marks_appended_to_a_doc_that_ends_in_an_open_code_block_stay_as_typed(google, run_ok, apply, end, new_line, joined, typed, in_a_list) -> None:
    doc = google.add(google.text("```\nuv\n" + end))
    if in_a_list:
        apply({"op": "append", "text": new_line + typed})
    else:
        run_ok("edit-append", "--text", new_line + typed)
    assert doc.lines() == [("text", "```"), ("text", "uv"), ("text", joined + typed)]


@pytest.mark.parametrize("typed", ["# Title", "- one"], ids=["heading", "bullet"])
@pytest.mark.parametrize("op", ["replace", "table_cell_set"])
def test_marks_stay_as_typed_in_a_table_cell(google, apply, op, typed) -> None:
    doc = google.add(google.text("Text.\n"), google.table(["Key", "State"], ["a", "beta"]), google.text("End.\n"))
    apply({"op": "replace", "find": "beta", "text": typed} if op == "replace" else {"op": op, "row_key": "a", "column": "State", "text": typed})
    assert doc.lines() == [("text", words) for words in ("Text.", "Key", "State", "a", typed, "End.")]


@pytest.mark.parametrize("title", ["NN review__prompt", "NN merge SKILL.md__instructions", "path_rules__messages"])
def test_only_edit_replace_all_makes_headings_in_a_doc_that_holds_a_files_source(google, run_ok, apply, title) -> None:
    doc = google.add(google.text("Text.\n"), title=title)
    run_ok("edit-append", "--text", "\n# one")
    apply({"op": "append", "text": "\n# two"})
    assert doc.lines() == [("text", "Text."), ("text", "# one"), ("text", "# two")]
    run_ok("edit-replace-all", "--text", "# Title\nText.", "--expected-revision-id", doc.revision_id)
    assert doc.lines() == [("h1", "Title"), ("text", "Text.")]


# The first line, which lands in a paragraph that is there already, and a last line that joins old text.


@pytest.mark.parametrize(
    ("new", "paragraph"),
    [("New", ("h2", "New")), ("# New", ("h1", "New")), ("- New", ("bullet", "New"))],
    ids=["plain", "heading", "bullet"],
)
def test_a_heading_whose_words_are_replaced_stays_one_unless_the_new_text_is_marked(google, run_ok, new, paragraph) -> None:
    doc = google.add(google.text("Old\n", style="HEADING_2"), google.text("Text.\n"))
    run_ok("edit-replace", "--find", "Old", "--replace", new)
    assert doc.lines() == [paragraph, ("text", "Text.")]


@pytest.mark.parametrize("command", ["edit-replace", "suggest-replace"])
def test_a_heading_in_a_bullets_place_has_no_bullet(google, run_ok, command) -> None:
    doc = google.add(google.text("one\ntwo\nthree\n", bullet=True))
    run_ok(command, "--find", "two", "--replace", "# Title")
    assert doc.lines() == [("bullet", "one"), ("h1", "Title"), ("bullet", "three")]
    if command == "suggest-replace":
        assert doc.lines(accepted=False) == [("bullet", "one"), ("bullet", "two"), ("bullet", "three")]


@pytest.fixture(params=["edit", "suggest", "doc_change_list"])
def write(request, google, run_ok, apply):
    """Replace ``find``, or insert ``new`` after it, with a direct edit, a suggestion or a doc_change_list."""

    def run(op: str, find: str, new: str, *, preserve_link: bool = True) -> dict:
        if request.param == "doc_change_list":
            return apply({"op": "insert_after" if op == "insert" else op, "find": find, "text": new} | ({} if preserve_link else {"preserve_link": False}))
        options = [] if preserve_link else ["--no-preserve-link"]
        out = run_ok(f"{request.param}-{op}", "--after" if op == "insert" else "--find", find, "--text" if op == "insert" else "--replace", new, *options)
        assert request.param != "suggest" or google.docs[google.doc_id].suggestions, out
        return out

    return run


@pytest.mark.parametrize(
    ("write", "op", "new", "lines", "heading"),
    _in_turn(
        [
            ("replace", "New text.\n", [("text", "New text.")], "Top"),
            ("replace", "New text.\nMore.\n", [("text", "New text."), ("text", "More.")], ""),
            ("insert", "Plain.\n", [("text", "Text."), ("text", "Plain.")], ""),
            ("insert", "Plain.\nMore.\n", [("text", "Text."), ("text", "Plain."), ("text", "More.")], "Top"),
            ("insert", "# New\n", [("text", "Text."), ("h1", "New")], "Top"),
            ("insert", "- one\n", [("text", "Text."), ("bullet", "one")], ""),
        ]
    ),
    ids=["replace", "replace_two_lines", "insert", "insert_two_lines", "insert_heading", "insert_bullet"],
    indirect=["write"],
)
def test_whole_lines_written_right_above_a_heading_do_not_take_its_style(google, write, op, new, lines, heading) -> None:
    doc = google.add(google.text("Text.\n"), google.text(heading + "\n", style="HEADING_2"), google.text("End.\n"))
    write(op, "Text.\n", new)
    assert doc.lines() == [*lines, ("h2", heading), ("text", "End.")]


@pytest.mark.parametrize(
    ("write", "above", "new", "added"),
    _in_turn(
        [
            ("h2", "Plain\n", [("text", "Plain")]),
            ("h2 bullet", "Plain\nMore\n", [("text", "Plain"), ("text", "More")]),
            ("text", "Intro:\n- new\n", [("text", "Intro:"), ("bullet", "new")]),
            ("h2 bullet", "- new\nPlain\n", [("bullet", "new"), ("text", "Plain")]),
            ("h2", "# New\n", [("h1", "New")]),
        ]
    ),
    ids=["one_line", "two_lines", "text_and_bullet", "bullet_and_text", "heading"],
    indirect=["write"],
)
def test_whole_lines_inserted_right_above_a_list_are_items_only_if_marked(google, write, above, new, added) -> None:
    doc = google.add(paragraph(google, above, "Top"), google.text("item\nmore\n", bullet=True), google.text("End.\n"))
    write("insert", "Top\n", new)
    lines = [(above, "Top"), *added, ("bullet", "item"), ("bullet", "more"), ("text", "End.")]
    assert doc.lines() == lines and doc.indented_lines() == [words for kind, words in lines if kind.endswith("bullet")]


@pytest.mark.parametrize(
    ("write", "pending"),
    [
        ("edit", None),
        ("suggest", None),
        ("doc_change_list", None),
        ("edit", "inserted_by"),
        ("suggest", "inserted_by"),
        ("edit", "deleted_by"),
        ("suggest", "deleted_by"),
    ],
    indirect=["write"],
)
def test_a_bullet_inserted_after_a_whole_line_goes_below_it_but_never_splits_off_a_persons_pending_words(google, write, pending) -> None:
    persons = google.text(" more", **{pending: "suggest.person"}) if pending else []
    doc = google.add(google.text("Alpha"), persons, google.text("\nBelow\n"))
    before = doc.lines(accepted=False)
    write("insert", "Alpha", "- New")
    if pending:
        assert doc.text() == "Alpha- New more\nBelow\n"
        assert "".join(token["unit"] for token in doc.tokens if token.get(pending) == ["suggest.person"]) == " more"
    else:
        assert doc.lines() == [("text", "Alpha"), ("bullet", "New"), ("text", "Below")] and doc.wrong_indents() == []
    if doc.suggestions:
        assert doc.lines(accepted=False) == before


@pytest.mark.parametrize("level", [1, 3], ids=["same_level", "another_level"])
def test_a_whole_heading_line_replaced_above_another_heading_keeps_its_own_style(google, write, level) -> None:
    doc = google.add(google.text("Old\n", style=f"HEADING_{level}"), google.text("Top\n", style="HEADING_1"), google.text("End.\n"))
    write("replace", "Old\n", "New\n")
    assert doc.lines() == [(f"h{level}", "New"), ("h1", "Top"), ("text", "End.")]


@pytest.mark.parametrize(
    ("write", "first", "last", "between", "find", "start"),
    _in_turn(
        [
            ("text", "h2", [], "Old\nLast", ""),
            ("h2", "text", ["Mid"], "d\nLast", "Ol"),
            ("h3", "h1", ["Mid", "Mid 2"], "Old\nLast", ""),
            ("h2", "bullet", [], "d\nLast", "Ol"),
            ("bullet", "h2", ["Mid"], "Old\nLast", ""),
            ("bullet", "text", ["Mid", "Mid 2"], "d\nLast", "Ol"),
            ("text", "bullet", ["Mid"], "Old\nLast", ""),
        ]
    ),
    indirect=["write"],
)
def test_two_paragraphs_replaced_by_two_lines_keep_their_styles_and_by_more_lines_have_the_new_words(google, write, first, last, between, find, start) -> None:
    before = [(first, "Old"), (last, "Last"), ("text", "End.")]
    doc = _add(google, before)
    write("replace", find, "\n".join(["New", *between, "New last"]))
    kinds = ["any"] * (len(between) + 2) if between else [first, last]
    _assert_lines(doc, [*zip(kinds, (f"{start}New", *between, "New last"), strict=True), before[-1]], before)


@pytest.mark.parametrize(
    ("write", "old", "below", "more"),
    _in_turn([("h2", "text", []), ("h2", "bullet", ["Plain"]), ("text", "bullet", []), ("bullet", "text", ["Plain"]), ("bullet", "h2", [])]),
    indirect=["write"],
)
def test_a_line_replaced_with_its_line_break_keeps_its_style_and_leaves_the_text_below_alone(google, write, old, below, more) -> None:
    rest = [(below, "one"), (below, "two"), ("text", "End.")]
    doc = google.add(*(paragraph(google, *line) for line in [(old, "Old"), *rest]))
    write("replace", "Old\n", "".join(f"{words}\n" for words in ["New", *more]))
    assert doc.matches([("any" if more else old, "New"), *(("any", words) for words in more), *rest]), doc.lines()  # with more lines, no kind is promised


@pytest.mark.parametrize(
    ("write", "old", "below", "find", "new"),
    [
        ("edit", "number", "text", "Old\n", "New\n"),
        ("suggest", "nested number", "h2", "Old\n", "New\n"),
        ("doc_change_list", "nested number", "text", "Old\n", "New\nPlain\n"),
        ("suggest", "number", "text", "Old\nLast", "New\nMid\nNew last"),
        ("edit", "nested bullet", "h2", "d\nLast", "d words\nNew last"),
        ("edit", "number", "bullet", "Old\n", "New\n"),
        ("suggest", "bullet", "number", "Old\n", "New\n"),
        ("doc_change_list", "nested bullet", "bullet", "Old\n", "New\n"),
        ("suggest", "bullet", "nested bullet", "Old\n", "New\n"),
        ("edit", "number", "other number", "Old\n", "New\n"),
        ("suggest", "bullet", "other bullet", "Old\n", "New\n"),
        ("suggest", "number", "bullet", "Old\nLast", "New\nNew last"),
        ("edit", "nested bullet", "bullet", "Old\nLast", "New\nNew last"),
        ("doc_change_list", "number", "other number", "Old\nLast", "New\nNew last"),
        ("edit", "nested nested bullet", "nested bullet", "Old\n", "New\n"),
        ("suggest", "nested nested bullet", "nested bullet", "Old\nLast", "New\nNew last"),
        ("doc_change_list", "nested bullet", "nested nested bullet", "Old\n", "New\n"),
        ("suggest", "nested bullet", "nested nested bullet", "Old\nLast", "New\nNew last"),
    ],
    ids=lambda value: value.replace("\n", "+"),
    indirect=["write"],
)
def test_an_item_replaced_up_to_or_into_the_next_paragraph_keeps_its_number_level_and_list(google, write, old, below, find, new) -> None:
    before = [(old.removeprefix("nested "), "Top"), (old, "Old"), (below, "Last"), ("text", "End.")]
    doc = _add(google, before)
    lists = doc.lists()
    write("replace", find, new)
    first, *between, last = "Old\nLast".replace(find, new).split("\n")
    is_open = {first, *between, *([last] if "Last" in find else [])} if between else set()  # another number of lines: no look is promised for them
    shown = [(kind.removeprefix("other "), words) for kind, words in before]
    lines = [shown[0], (old, first), *(("any", words) for words in between), (shown[2][0], last), shown[3]]
    _assert_lines(doc, [("any" if words in is_open else kind, words) for kind, words in lines], shown)
    expected = {words: lists[was] for words, was in (("Top", "Top"), (first, "Old"), (last, "Last")) if was in lists and words not in is_open}
    assert {words: name for words, name in doc.lists().items() if words not in is_open} == expected


def test_a_plain_line_after_a_heading_that_is_also_a_list_item_is_normal_text(google, write) -> None:
    doc = google.add(google.text("Top\n", style="HEADING_2", bullet=True), google.text("End.\n"))
    write("insert", "Top", "\nPlain")
    assert doc.lines() == [("h2 bullet", "Top"), ("text", "Plain"), ("text", "End.")] and doc.indented_lines() == ["Top"]


@pytest.mark.parametrize(
    ("write", "op", "find", "new", "words"),
    _in_turn(
        [
            ("insert", "two", "\nNew\nMore", ["one", "two", "New", "More", "three"]),
            ("insert", "one\n", "New\n", ["one", "New", "two", "three"]),
            ("insert", "one\n", "New\nMore\n", ["one", "New", "More", "two", "three"]),
            ("replace", "two", "New\nMore", ["one", "New", "More", "three"]),
            ("replace", "two\n", "New\nMore\n", ["one", "New", "More", "three"]),
        ]
    ),
    ids=["insert", "insert_whole_line", "insert_two_whole_lines", "replace", "replace_whole_line"],
    indirect=["write"],
)
def test_unmarked_lines_in_a_list_continue_it(google, write, op, find, new, words) -> None:
    doc = google.add(google.text("one\ntwo\nthree\n", bullet=True), google.text("End.\n"))
    write(op, find, new)
    assert doc.lines() == [*(("bullet", w) for w in words), ("text", "End.")] and doc.indented_lines() == words


def test_lines_that_take_a_list_items_place_lose_its_bullet_and_indent(google, write) -> None:
    doc = google.add(google.text("one\ntwo\nthree\n", bullet=True), google.text("End.\n"))
    write("replace", "two", "# Title\nPlain")
    assert doc.lines() == [("bullet", "one"), ("h1", "Title"), ("text", "Plain"), ("bullet", "three"), ("text", "End.")]
    assert doc.indented_lines() == ["one", "three"]


NESTED = [
    ("bullet", "a"),
    ("nested bullet", "b"),
    ("nested bullet", "c"),
    ("bullet", "d"),
    ("nested bullet", "e"),
    ("text", "Words."),
    ("nested number", "f"),
    ("nested bullet", "g"),
    ("h2", "Part"),
]


@pytest.mark.parametrize(
    ("write", "op", "find", "new", "added"),
    [
        ("edit", "insert", "b", "\n- new", ["new"]),
        ("suggest", "insert", "c", "\n- new", ["new"]),
        ("doc_change_list", "insert", "e", "\n- new", ["new"]),
        ("suggest", "insert", "f", "\n- new", ["new"]),
        ("edit", "insert", "b", "\n- new\n- more", ["new", "more"]),
        ("doc_change_list", "insert", "b", "\n- new\nPlain", ["new", "Plain"]),
        ("suggest", "replace", "b", "b\n- new", ["new"]),
        ("edit", "insert", "a\n", "- new\n", ["new"]),
        ("suggest", "insert", "b\n", "- new\n", ["new"]),
        ("edit", "insert", "Words.\n", "- new\n", ["new"]),
        ("doc_change_list", "insert", "c\n", "- new\n", ["new"]),
        ("suggest", "insert", "e\n", "- new\n", ["new"]),
        ("edit", "insert", "g\n", "- new\n", ["new"]),
    ],
    ids=[
        "below_one_above_a_nested_item",
        "below_one_above_a_top_level_item",
        "below_one_above_text",
        "below_a_nested_number",
        "two_items",
        "item_and_text",
        "replacement_that_adds_a_line",
        "right_above_the_first_nested_item",
        "right_above_a_second_nested_item",
        "right_above_a_nested_number",
        "right_above_a_top_level_item",
        "right_above_text",
        "right_above_a_heading",
    ],
    indirect=["write"],
)
def test_a_new_marked_line_beside_a_nested_item_leaves_the_items_alone(google, write, op, find, new, added) -> None:
    before = [*NESTED, ("text", "End.")]
    doc = _add(google, before)
    write(op, find, new)
    place = [words for _, words in NESTED].index(find.strip()) + 1
    _assert_lines(doc, [*before[:place], *(("any", words) for words in added), *before[place:]], before)


@pytest.mark.parametrize(
    ("write", "item", "find", "new"),
    [
        ("edit", "nested bullet", "a\n", "- new\n"),
        ("suggest", "nested bullet", "a\n", "- new\n"),
        ("doc_change_list", "nested bullet", "a", "\n- new"),
        ("doc_change_list", "nested number", "a\n", "- new\n"),
        ("suggest", "nested number", "a\n", "- new\n"),
    ],
    ids=["whole_line", "whole_line_suggested", "line_break_first", "number", "number_suggested"],
    indirect=["write"],
)
def test_a_marked_line_above_an_empty_nested_item_leaves_that_one_alone(google, write, item, find, new) -> None:
    before = [(item.removeprefix("nested "), "a"), (item, ""), ("text", "End.")]
    doc = _add(google, before)
    write("insert", find, new)
    _assert_lines(doc, [before[0], ("any", "new"), *before[1:]], before)


@pytest.mark.parametrize("header", ["Owner: x · #edit", "Owner: x · #suggest"], ids=["edit_doc", "suggest_doc"])
def test_marked_lines_inserted_before_a_line_beside_a_nested_item_leave_the_items_alone(google, apply, header) -> None:
    before = [("text", header), *NESTED, ("text", "End.")]
    doc = _add(google, before)
    apply(*({"op": "insert_before", "find": f"{words}\n", "text": f"- new {words}\n"} for words in ("b", "c", "Words.", "f", "Part")))
    a, b, c, d, e, text, f, g, heading = NESTED
    new_b, new_c, new_text, new_f, new_heading = (("any", f"new {words}") for words in ("b", "c", "Words.", "f", "Part"))
    _assert_lines(doc, [("text", header), a, new_b, b, new_c, c, d, e, new_text, text, new_f, f, g, new_heading, heading, ("text", "End.")], before)
    assert bool(doc.suggestions) == ("#suggest" in header)


@pytest.mark.parametrize(("write", "old"), [("edit", "Words."), ("suggest", "Part")], ids=["text", "heading"], indirect=["write"])
def test_a_marked_line_in_the_place_of_a_line_below_a_nested_item_is_at_the_top_level(google, write, old) -> None:
    before = [*NESTED, ("text", "End.")]
    doc = _add(google, before)
    write("replace", old, "- new")
    _assert_lines(doc, [("bullet", "new") if words == old else (kind, words) for kind, words in before], before)


@pytest.mark.parametrize(("last", "options"), [("nested bullet", ["--suggest"]), ("nested number", [])], ids=["suggested", "direct"])
def test_a_marked_line_appended_below_a_nested_item_leaves_the_items_alone(google, run_ok, last, options) -> None:
    before = [("bullet", "a"), (last, "b")]
    doc = _add(google, before)
    run_ok("edit-append", "--text", "\n- new", *options)
    _assert_lines(doc, [*before, ("any", "new")], before)
    assert bool(doc.suggestions) == bool(options)


def test_a_marked_line_suggested_below_a_nested_item_has_all_its_suggestions_in_suggestion_ids(google, apply) -> None:
    doc = _add(google, [("text", "Owner: x · #suggest"), *NESTED])
    out = apply({"op": "insert_after", "find": "b", "text": "\n- new"})
    made = {suggestion["suggestionId"] for suggestion in doc.suggestions}
    in_text, in_format = ({name for token in doc.tokens for key in keys for name in token.get(key, ())} for keys in (("inserted_by",), ("paragraph_changes",)))
    assert in_text and made == in_text | in_format == set(out["changes"][0]["suggestion_ids"]), (in_text, in_format, out)


@pytest.mark.parametrize(
    ("write", "op", "new", "added"),
    [
        ("edit", "insert", "\n- new", [("nested bullet", "alpha"), ("any", "new beta")]),
        ("suggest", "insert", "\n- new", [("nested bullet", "alpha"), ("any", "new beta")]),
        ("doc_change_list", "insert", "\n- new\n", [("nested bullet", "alpha"), ("any", "new"), ("nested bullet", " beta")]),
        ("suggest", "replace", "- new\n- more", [("any", "new"), ("any", "more beta")]),
    ],
    ids=["direct", "suggested", "whole_line", "replacement"],
    indirect=["write"],
)
def test_a_marked_line_put_into_the_middle_of_a_nested_item_leaves_the_rest_alone(google, write, op, new, added) -> None:
    before = [("bullet", "a"), ("nested bullet", "alpha beta"), ("nested bullet", "c"), ("text", "End.")]
    doc = _add(google, before)
    write(op, "alpha", new)
    _assert_lines(doc, [before[0], *added, *before[2:]], before)


@pytest.mark.parametrize(
    ("item", "old", "font", "new"),
    [("bullet", "old", None, "- new"), ("nested bullet", "old", None, "- new"), ("h2", "old", None, "- new"), ("h2", "Q", "Courier New", "# W\nmore")],
    ids=["bullet", "nested bullet", "heading", "one_letter_heading_of_code"],
)
def test_a_marked_line_suggested_in_a_paragraphs_place_has_all_its_suggestions_in_suggestion_ids(google, apply, item, old, font, new) -> None:
    doc = _add(google, [("text", "Owner: x · #suggest"), ("bullet", "a"), (item, old), ("text", "End.")])
    for token in doc.tokens[doc.find(old)[0] : doc.find(old)[1]]:
        token["text_style"] = {"weightedFontFamily": {"fontFamily": font, "weight": 400}} if font else {}
    out = apply({"op": "replace", "find": old, "text": new})
    assert set(out["changes"][0]["suggestion_ids"]) == {suggestion["suggestionId"] for suggestion in doc.suggestions}, (out, doc.suggestions)


def test_a_marked_line_in_a_nested_items_place_keeps_its_level(google, write) -> None:
    doc = _add(google, NESTED)
    write("replace", "b", "- New")
    _assert_lines(doc, [NESTED[0], ("nested bullet", "New"), *NESTED[2:]], NESTED)


@pytest.mark.parametrize(
    ("write", "old", "below"),
    [
        ("edit", "nested bullet", "nested bullet"),
        ("suggest", "nested bullet", "bullet"),
        ("doc_change_list", "nested bullet", "text"),
        ("suggest", "nested bullet", "h2"),
        ("edit", "bullet", "nested bullet"),
    ],
    ids=["nested_item", "top_level_item", "text", "heading", "top_level_above_nested"],
    indirect=["write"],
)
def test_an_item_replaced_with_its_line_break_by_a_marked_line_keeps_its_level(google, write, old, below) -> None:
    before = [("bullet", "Top"), (old, "Old"), (below, "Last"), ("text", "End.")]
    doc = _add(google, before)
    write("replace", "Old\n", "- New\n")
    _assert_lines(doc, [before[0], (old, "New"), *before[2:]], before)


@pytest.mark.parametrize(
    ("write", "new", "added"),
    [
        ("edit", "- New\n- New last", [("bullet", "New"), ("nested bullet", "New last")]),
        ("suggest", "- New\n- Mid\n- New last", [("any", "New"), ("any", "Mid"), ("any", "New last")]),
    ],
    ids=["two_lines", "three_lines"],
    indirect=["write"],
)
def test_marked_lines_in_the_place_of_a_top_level_and_a_nested_item_keep_the_level_of_each_if_they_are_as_many(google, write, new, added) -> None:
    doc = _add(google, NESTED)
    write("replace", "a\nb", new)
    _assert_lines(doc, [*added, *NESTED[2:]], NESTED)


@pytest.mark.parametrize(("write", "item"), [("edit", "number"), ("suggest", "nested number")], ids=["top_level", "nested"], indirect=["write"])
def test_a_marked_line_in_a_numbered_items_place_is_a_bullet_at_the_top_level(google, write, item) -> None:
    before = [("number", "Top"), (item, "one"), (item, "two"), (item, "three"), ("text", "End.")]
    doc = _add(google, before)
    write("replace", "two", "- New words")
    _assert_lines(doc, [*before[:2], ("bullet", "New words"), *before[3:]], before)


# A replacement with as many lines as the paragraphs that it replaces.

MIXED = [("h2", "Part"), ("number", "one"), ("nested number", "two"), ("bullet", "three"), ("nested bullet", "four"), ("text", "Words.")]


def _suggestions(doc) -> list[set[str]]:
    """The IDs of the pending suggestions in each paragraph of the first tab."""
    found: list[set[str]] = [set()]
    for token in doc.tokens:
        found[-1].update(*(token.get(key, ()) for key in ("inserted_by", "deleted_by", "style_changes", "paragraph_changes")))
        if token.get("unit") == "\n":
            found.append(set())
    return found[:-1]


@pytest.mark.parametrize(
    ("write", "tag", "suggested", "start", "end"),
    [
        ("edit", "#edit", False, "Part", "Words."),
        ("doc_change_list", "#edit", False, "rt", "Wor"),
        ("suggest", "#edit", True, "Part", "Words.\n"),
        ("edit", "#suggest", True, "rt", "Wor"),
        ("doc_change_list", "#suggest", True, "Part", "Words."),
    ],
    ids=["direct", "direct_from_inside", "suggest_command", "suggest_doc_from_inside", "change_list_on_a_suggest_doc"],
    indirect=["write"],
)
def test_as_many_lines_as_before_keep_each_paragraphs_kind_level_and_list(google, write, tag, suggested, start, end) -> None:
    before = [("text", f"Owner: x · {tag}"), *MIXED, ("text", "End.")]
    doc = _add(google, before)
    lists = doc.lists()
    out = write("replace", f"{start}\none\ntwo\nthree\nfour\n{end}", "\n".join(["New", "1", "two", "3", "4", end.replace("Wor", "Sw")]))
    new = ["Part".replace(start, "New"), "1", "two", "3", "4", "Swds."]
    _assert_lines(doc, [before[0], *((kind, words) for (kind, _), words in zip(MIXED, new, strict=True)), before[-1]], before)
    assert doc.lists() == {words: lists[was] for (_, was), words in zip(MIXED, new, strict=True) if was in lists}
    pending = _suggestions(doc)
    assert [bool(ids) for ids in pending] == ([False, True, True, False, True, True, True, False] if suggested else [False] * 8), pending
    if suggested:
        made = {suggestion["suggestionId"] for suggestion in doc.suggestions}
        assert set().union(*pending) == made and ("changes" not in out or set(out["changes"][0]["suggestion_ids"]) == made), (pending, out)


@pytest.mark.parametrize(
    ("write", "above", "below", "link", "preserve_link"),
    [
        ("edit", "Part\n", "\nLast", "Anna", True),
        ("suggest", "Part\n", "\nLast", "Anna", True),
        ("edit", "Part\n", "\nLast", f"[Anna]({URL})", True),
        ("suggest", "Part\n", "\nLast", f"[Anna]({URL})", True),
        ("suggest", "Part\n", "\nLast", f"[Anna]({URL})", False),
        ("edit", "", "\nLast", "Anna", True),
        ("suggest", "", "\nLast", "Anna", True),
        ("edit", "Part\n", "", f"[Anna]({URL})", True),
    ],
    ids=[
        *("direct", "suggested", "link_repeated", "link_repeated_suggested", "link_repeated_and_not_preserved"),
        *("first_line", "first_line_suggested", "last_line_link_repeated"),
    ],
    indirect=["write"],
)
def test_a_line_that_stays_the_same_keeps_its_comment_link_and_font(google, write, above, below, link, preserve_link) -> None:
    kind = {"bullet": True} if above else {"style": "HEADING_1"}  # the line that stays is an item, or without a line above it in the text a heading
    item = [google.text("See 😀 ", **kind), google.text("Anna", link=URL), google.text(" or "), google.text("x_y", font="Roboto Mono")]
    doc = google.add(paragraph(google, "h2", "Part"), *item, google.text("\n", **kind), paragraph(google, "text", "Last"), google.text("End.\n"))
    doc.comment_on("Anna", "c1", "Ned", up_to=" or") if below else doc.comment_on("or", "c1", "Ned")
    start, end = doc.find("See 😀 Anna or x_y\n")
    before = copy.deepcopy(doc.tokens[start:end])
    old, new = f"{above}See 😀 Anna or x_y{below}", f"{above.replace('Part', 'New')}See 😀 {link} or x_y{below.replace('Last', 'New last')}"
    write("replace", old, new, preserve_link=preserve_link)
    stays, last = ("bullet" if above else "h1", "See 😀 Anna or x_y"), ("text", "New last" if below else "Last")
    assert doc.lines() == [("h2", "New" if above else "Part"), stays, last, ("text", "End.")]
    start, end = doc.find("See 😀 Anna or x_y\n")
    assert doc.tokens[start:end] == before


@pytest.mark.parametrize(
    ("write", "linked", "address", "repeated"),
    [
        ("edit", ["Foo ", "bar"], URL, f"[Foo ]({URL})[bar]({URL})then"),
        ("suggest", ["Foo "], URL, f"[Foo]({URL}) then"),
        ("doc_change_list", ["Foo"], f"{URL}Foo_(bar)", f"[Foo]({URL}Foo_%28bar%29)then"),
    ],
    ids=["one_link_whose_second_part_is_bold", "a_space_at_the_end_of_the_link", "an_address_with_brackets"],
    indirect=["write"],
)
def test_a_line_whose_link_is_repeated_as_a_read_shows_it_is_not_touched(google, write, linked, address, repeated) -> None:
    link = google.text(linked[0], link=address)
    link += [token | {"text_style": token["text_style"] | {"bold": True}} for part in linked[1:] for token in google.text(part, link=address)]
    doc = google.add(google.text("Part\n"), link, google.text("then\nLast\nEnd.\n"))
    words = "".join(linked) + "then\n"
    doc.comment_on(words.strip(), "c1", "Ned")
    before = copy.deepcopy(doc.tokens[slice(*doc.find(words))])
    write("replace", f"Part\n{words}Last", f"New\n{repeated}\nNew last")
    assert doc.text(accepted=True) == f"New\n{words}New last\nEnd.\n"
    assert doc.tokens[slice(*doc.find(words))] == before


@pytest.mark.parametrize(("write", "tag"), [("edit", "#suggest"), ("edit", "#edit"), ("doc_change_list", "#suggest")], indirect=["write"])
def test_nothing_is_written_when_every_line_stays_the_same_and_repeats_its_link(google, write, tag) -> None:
    header = google.text(f"Owner: x · {tag} · #last_edit: 2026-01-02T03:04Z\n")
    doc = google.add(
        header, google.text("Part\nSee "), google.text("Anna", link=URL), google.text(" or Ben\n"), google.text("Last", link=URL), google.text("\nEnd.\n")
    )
    before = doc.snapshot()
    out = write("replace", "Part\nSee Anna or Ben\nLast", f"Part\nSee [Anna]({URL}) or Ben\n[Last]({URL})")
    assert out["changed"] is False and google.writes_received == 0 and doc.snapshot() == before, out


@pytest.mark.parametrize(
    ("write", "line"),
    [("edit", f"See [Anna]({URL}new) or Ben"), ("suggest", f"See Anna or [Ben]({URL})"), ("edit", f"See [An]({URL})[na]({URL}new) or Ben")],
    ids=["another_address", "on_other_words_suggested", "two_parts_with_two_addresses"],
    indirect=["write"],
)
def test_a_line_with_the_same_words_and_another_link_gets_that_link(google, write, line) -> None:
    doc = google.add(google.text("Part\nSee "), google.text("Anna", link=URL), google.text(" or Ben\nLast\nEnd.\n"))
    before = doc.view()
    write("replace", "Part\nSee Anna or Ben\nLast", f"New\n{line}\nNew last")
    assert doc.view() == f"New\n{line}\nNew last\nEnd.\n"
    assert not doc.suggestions or doc.view(accepted=False) == before


@pytest.mark.parametrize(("write", "item"), [("edit", "nested bullet"), ("suggest", "nested number")], indirect=["write"])
def test_an_empty_item_that_is_filled_keeps_its_list_and_level_and_takes_no_link_from_beside_it(google, write, item) -> None:
    top = item.removeprefix("nested ")
    parts = [google.text("Alpha", link=URL + "a"), google.text("\n", bullet=top), google.text("\n", bullet=item), google.text("Last", link=URL + "b")]
    doc = google.add(*parts, google.text("\nEnd.\n"))
    before, links_before = doc.lines(), doc.view()
    write("replace", "Alpha\n\nLast", "New\nFilled\nNew last")
    _assert_lines(doc, [(top, "New"), (item, "Filled"), ("text", "New last"), ("text", "End.")], before)
    assert doc.view() == f"[New]({URL}a)\nFilled\n[New last]({URL}b)\nEnd.\n"
    assert not doc.suggestions or doc.view(accepted=False) == links_before


@pytest.mark.parametrize(
    ("write", "old", "new"),
    [
        ("edit", MIXED, [("h2", "New"), ("number", "1"), ("nested number", ""), ("bullet", ""), ("nested bullet", "4"), ("text", "Last")]),
        (
            "suggest",
            [("h2", "Part"), ("bullet", "one"), ("nested bullet", "two"), ("h3", "three")],
            [("h2", "New"), ("bullet", "1"), ("nested bullet", ""), ("h3", "Last")],
        ),
    ],
    ids=["direct", "suggested"],
    indirect=["write"],
)
def test_a_line_that_becomes_empty_keeps_its_item(google, write, old, new) -> None:
    before = [*old, ("text", "End.")]
    doc = _add(google, before)
    write("replace", "\n".join(words for _, words in old), "\n".join(words for _, words in new))
    _assert_lines(doc, [*new, before[-1]], before)


@pytest.mark.parametrize("write", ["edit", "suggest"], indirect=True)
def test_the_links_of_two_items_do_not_go_over_to_three_new_lines(google, write) -> None:
    items = [part for words, name in (("Alpha", "a"), ("Beta", "b")) for part in (google.text(words, link=URL + name), google.text("\n", bullet=True))]
    doc = google.add(*items, google.text("End.\n"))
    before = doc.view()
    write("replace", "Alpha\nBeta", f"New\nsee [Own]({URL}own)\nLast")
    assert doc.view() == f"New\nsee [Own]({URL}own)\nLast\nEnd.\n"
    assert not doc.suggestions or doc.view(accepted=False) == before


@pytest.mark.parametrize(
    ("write", "start", "preserve_link", "expected"),
    [
        ("edit", "Alpha one", True, f"[New]({URL}a)\n[Own]({URL}own)\nsee this end\n[Same]({URL}d)\nNew last\n"),
        ("suggest", "one", True, f"[Alpha New]({URL}a)\n[Own]({URL}own)\nsee this end\n[Same]({URL}d)\nNew last\n"),
        ("doc_change_list", "Alpha one", False, f"New\n[Own]({URL}own)\nsee this end\nSame\nNew last\n"),
    ],
    ids=["direct", "from_inside_a_link_suggested", "links_dropped"],
    indirect=["write"],
)
def test_the_rules_on_links_hold_for_each_of_as_many_lines_as_before(google, write, start, preserve_link, expected) -> None:
    linked = [google.text(words, link=URL + name) for words, name in (("Alpha one", "a"), ("Beta", "b"), ("that", "c"), ("Same", "d"))]
    parts = [linked[0], google.text("\n", style="HEADING_2"), linked[1], google.text("\n", bullet=True), google.text("see "), linked[2], google.text(" end\n")]
    doc = google.add(*parts, linked[3], google.text("\nLast\n"))
    before = doc.view()
    write("replace", f"{start}\nBeta\nsee that end\nSame\nLast", f"New\n[Own]({URL}own)\nsee this end\nSame\nNew last", preserve_link=preserve_link)
    assert doc.view() == expected
    assert not doc.suggestions or doc.view(accepted=False) == before


@pytest.mark.parametrize(
    ("write", "old", "find", "new", "kind", "words"),
    [
        ("edit", ["h2", "text", "nested number"], "0\n1\n2", "New", "any", "New"),
        ("suggest", ["bullet", "text"], "0\n1", "New", "any", "New"),
        ("doc_change_list", ["nested bullet", "h2"], "0\n", "New ", "h2", "New 1"),
        ("suggest", ["number", "bullet"], "0\n1", "# New", "any", "New"),
        ("edit", ["nested bullet", "nested bullet"], "0\n1", "- New", "any", "New"),
        ("suggest", ["bullet", "nested bullet"], "0\n1", "- New", "any", "New"),
    ],
    ids=["three_lines", "suggested", "only_the_line_break_of_the_first", "heading", "item_for_items_of_one_level", "item_for_items_of_two_levels"],
    indirect=["write"],
)
def test_one_line_in_place_of_several_paragraphs_leaves_those_around_it_alone(google, write, old, find, new, kind, words) -> None:
    before = [("bullet", "Top"), *((kind, str(i)) for i, kind in enumerate(old)), ("text", "End.")]
    doc = _add(google, before)
    write("replace", find, new)
    _assert_lines(doc, [before[0], (kind, words), before[-1]], before)


def test_marked_lines_among_as_many_as_before_are_what_their_marks_say(google, write) -> None:
    old = [
        ("h2", "Part"),
        ("bullet", "a"),
        ("nested bullet", "b"),
        ("text", "Words."),
        ("number", "c"),
        ("nested number", "d"),
        ("nested bullet", "e"),
        ("text", "Last"),
    ]
    before = [*old, ("text", "End.")]
    doc = _add(google, before)
    write("replace", "\n".join(words for _, words in old), "New\nA\n- B\n- Text\n- C\n- D\n# E\nNew last")
    new = [("h2", "New"), ("bullet", "A"), ("nested bullet", "B"), ("bullet", "Text"), ("bullet", "C"), ("bullet", "D"), ("h1", "E"), ("text", "New last")]
    _assert_lines(doc, [*new, before[-1]], before)


@pytest.mark.parametrize(
    ("write", "between"), [("edit", ["1", "2", "3", "4", "5"]), ("suggest", ["1", "2", "3"])], ids=["one_more", "one_fewer"], indirect=["write"]
)
def test_unlike_paragraphs_replaced_by_more_or_fewer_lines_have_the_new_words_in_order(google, write, between) -> None:
    before = [*MIXED, ("text", "End.")]
    doc = _add(google, before)
    write("replace", "\n".join(words for _, words in MIXED), "\n".join(["New", *between, "Last"]))
    _assert_lines(doc, [*(("any", words) for words in ("New", *between, "Last")), before[-1]], before)


@pytest.mark.parametrize(
    ("tag", "old", "new"),
    [
        ("#edit", ["bullet", "nested bullet", "nested bullet", "text"], ["x", "- w"]),
        ("#suggest", ["bullet", "nested bullet", "nested bullet", "text"], ["x", "- w"]),
        ("#suggest", ["text", "h2"], ["x", "- y", "# z", "w"]),
        ("#suggest", ["text", "text", "h2"], ["x", "- w"]),
        ("#suggest", ["bullet", "bullet"], ["x", "- y", "z"]),
        ("#suggest", ["bullet", "bullet"], ["x", "- y", ""]),
        ("#suggest", ["bullet", "bullet", "bullet"], ["- x", ""]),
        ("#suggest", ["bullet", "nested bullet"], ["x", "- y", "w"]),
        ("#edit", ["bullet", "number"], ["x", "- y", "w"]),
        ("#suggest", ["bullet", "other bullet"], ["x", "- y", "w"]),
    ],
    ids=[
        "item_for_text_below_nested",
        "item_for_text_below_nested_suggested",
        "text_and_heading",
        "item_for_a_heading",
        "text_below_items_of_one_list",
        "empty_line_below_items",
        "empty_line_with_deleted_items_between",
        "last_item_of_another_level",
        "last_item_of_another_list",
        "last_item_of_another_list_of_the_same_kind",
    ],
)
def test_marked_and_unmarked_lines_when_their_number_changes(google, apply, tag, old, new) -> None:
    doc = _add(google, [("text", f"Owner: x · {tag}"), *((kind, f"old {i}") for i, kind in enumerate(old)), ("text", "End.")])
    before = doc.lines()
    out = apply({"op": "replace", "find": "\n".join(words for _, words in before[1:-1]), "text": "\n".join(new)})
    _assert_lines(doc, [before[0], *(("any", line.lstrip("-# ")) for line in new), before[-1]], before)
    made = {suggestion["suggestionId"] for suggestion in doc.suggestions}
    assert bool(made) == (tag == "#suggest") and set(out["changes"][0].get("suggestion_ids", ())) == made, (out, doc.suggestions)


# Whole lines that stay the same at the start or the end of the text, while the number of lines changes. Each has: the old lines, the new text, the lines after
# it, and what is special: a code font for all old lines, in which they have no link, no preserve_link, a second change in the same doc_change_list, which
# replaces Setup by Install, so that only the word tool stays, only the second line replaced, where all old lines stay, without a link, or one link over all
# old lines. No other line has a link, but a name of a doc is linked to it.
NAMED_DOC, NAMED_DOC_ID = "named__page", "1NamedDocForTests-0123456789-abcdefghijklmno"
LINES_THAT_STAY = {
    "heading_above": ([("h2", "Setup"), ("text", "old")], "Setup\nnew\nmore", [("h2", "Setup"), ("any", "new"), ("any", "more")], ""),
    "heading_below": ([("text", "old"), ("h2", "Setup")], "new\nmore\nSetup", [("any", "new"), ("any", "more"), ("h2", "Setup")], ""),
    "both_ends_and_fewer_lines": (
        [("text", "first"), ("text", "a"), ("text", "b"), ("text", "last")],
        "first\n# c\nlast",
        [("text", "first"), ("h1", "c"), ("text", "last")],
        "",
    ),
    "item_added": ([("text", "uv sync")], "uv sync\n- Run it", [("text", "uv sync"), ("bullet", "Run it")], ""),
    "line_gone": ([("text", "keep"), ("text", "gone")], "keep", [("text", "keep")], ""),
    "text_above_a_heading": ([("text", "plain"), ("h1", "alpha")], "plain\nOne.\nTwo.", [("text", "plain"), ("any", "One."), ("any", "Two.")], ""),
    "text_above_a_heading_in_code": ([("text", "plain"), ("h1", "alpha")], "plain\nOne.\nTwo.", [("text", "plain"), ("any", "One."), ("any", "Two.")], "code"),
    "item_above_a_nested_one_in_code": (
        [("bullet", "first cmd"), ("nested bullet", "inner cmd")],
        "first cmd\nmiddle one\ninner two",
        [("bullet", "first cmd"), ("any", "middle one"), ("any", "inner two")],
        "code",
    ),
    "link_not_preserved": ([("h2", "Setup"), ("text", "old")], "Setup\nnew\nmore", [("h2", "Setup"), ("any", "new"), ("any", "more")], "no preserve_link"),
    "word_of_the_line_changed_too": (
        [("text", "Setup tool")],
        "Setup tool\nnew\nmore",
        [("any", "Install tool"), ("any", "new"), ("any", "more")],
        "second change",
    ),
    "word_of_the_line_below_changed_too": (
        [("text", "Setup tool")],
        "new\nmore\nSetup tool",
        [("any", "new"), ("any", "more"), ("any", "Install tool")],
        "second change",
    ),
    "item_in_the_middle_of_a_numbered_list": (
        [("number", "wash"), ("number", "rinse"), ("number", "dry")],
        "rinse\n3. soak",
        [("number", "wash"), ("number", "rinse"), ("number", "soak"), ("number", "dry")],
        "only the second line",
    ),
    "one_link_over_a_line_that_stays_and_one_that_changes": (
        [("h2", "Setup"), ("text", "old")],
        f"Setup\n{NAMED_DOC}\nmore",
        [("h2", "Setup"), ("any", NAMED_DOC), ("any", "more")],
        "one link",
    ),
    "numbered_line_above_a_typed_number": ([("text", "2. old")], "1. new\n2. old", [("number", "new"), ("text", "2. old")], ""),
}


@pytest.mark.parametrize(
    ("write", "case", "tag", "is_second_first"),
    [
        *(
            (way, case, "#edit", False)
            for way in ("edit", "suggest")
            for case, (*_, special) in LINES_THAT_STAY.items()
            if special in ("", "code", "no preserve_link", "one link")
        ),
        ("edit", "item_in_the_middle_of_a_numbered_list", "#edit", False),
        ("doc_change_list", "heading_above", "#edit", False),
        *(("doc_change_list", "word_of_the_line_changed_too", tag, is_second_first) for tag in ("#edit", "#suggest") for is_second_first in (False, True)),
        *(("doc_change_list", "word_of_the_line_below_changed_too", tag, False) for tag in ("#edit", "#suggest")),
    ],
    indirect=["write"],
)
def test_lines_that_stay_at_either_end_are_not_touched_when_the_number_of_lines_changes(google, write, apply, monkeypatch, case, tag, is_second_first) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("Text.\n"), doc_id=NAMED_DOC_ID, title=NAMED_DOC).drive = {"parents": [google.nn_folder_id]}
    old, new, after, special = LINES_THAT_STAY[case]
    if special == "second change":
        stay = ["tool"]
    else:
        stay = [words for _, words in old if special == "only the second line" or words in new.splitlines()]
    link = None if special in ("code", "only the second line") else URL
    font = "Courier New" if special == "code" else None
    parts = []
    for kind, words in old:
        line = paragraph(google, kind, words)
        for piece in re.split(f"({'|'.join(stay)})", words):
            parts.append(google.text(piece, font=font, link=link if piece in stay or special == "one link" else None))
        parts.append(line[-1:])
    doc = google.add(google.text(f"Owner: x · {tag}\n"), *parts, google.text("End.\n"))
    for words in stay:
        doc.comment_on(words, f"comment on {words}", "The user")
    before, view_before, fonts_before = doc.lines(), doc.view(accepted=False), doc.fonts()
    lines_before = {words: copy.deepcopy(doc.tokens[slice(*doc.find(words))]) for words in stay}
    find = old[1][1] if special == "only the second line" else "\n".join(words for _, words in old)
    if special == "second change":
        changes = _replacing((find, new), ("Setup", "Install"))
        apply(*(reversed(changes) if is_second_first else changes))
        assert bool(doc.suggestions) == (tag == "#suggest"), doc.suggestions
    else:
        write("replace", find, new, preserve_link=special != "no preserve_link")
    _assert_lines(doc, [before[0], *after, before[-1]], before)
    links = {words: link for words in stay if link and special != "no preserve_link"} | {NAMED_DOC: f"https://docs.google.com/document/d/{NAMED_DOC_ID}/edit"}
    in_order = [words for _, line in after for words in links if words in line]
    assert re.findall(r"\[(.*?)\]\((.*?)\)", doc.view()) == [(words, links[words]) for words in in_order], doc.view()
    for thread, words in zip(doc.comments, stay, strict=True):
        commented = [token for token in doc.tokens if thread["anchorId"] in token.get("anchors", [])]
        wanted = lines_before[words]
        if special == "no preserve_link":  # only the link goes: at once, or as the one pending change of the line
            plain = [{name: value for name, value in token["text_style"].items() if name != "link"} for token in wanted]
            if doc.suggestions:
                assert [list(token["style_changes"].values()) for token in commented] == [[style] for style in plain], commented
                commented = [token | {"style_changes": {}} for token in commented]
            else:
                wanted = [token | {"text_style": style} for token, style in zip(wanted, plain, strict=True)]
        assert commented == wanted, (words, doc.view())  # the same words with their comment, link and font, and no pending change
    if doc.suggestions:
        assert (doc.view(accepted=False), doc.fonts(accepted=False)) == (view_before, fonts_before)


@pytest.mark.parametrize("other", ["", "Other\n"], ids=["alone", "with_a_line_that_another_change_adds"])
@pytest.mark.parametrize("command", ["accept-suggestion", "reject-suggestion"])
def test_the_suggestion_ids_name_the_suggestion_that_takes_the_link_off_a_line_that_stays_too(google, run_mcp_tool, run_ok, command, other) -> None:
    def change(mode: str) -> tuple:
        words = [google.text("Setup", link=URL), google.text("\n", style="HEADING_2"), google.text("old\nEnd.\n")]
        doc = google.add(*words)
        doc.comment_on("Setup", "c1", "The user")
        before = seen(doc)
        changes = [{"op": "replace", "find": "Setup\nold", "text": "Setup\nnew\nmore", "preserve_link": False}]
        changes += [{"op": "insert_before", "find": "old", "text": other}] if other else []
        out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes, mode=mode)
        assert out["output_state"] == "applied", out
        return doc, before, [set(change.get("suggestion_ids", [])) for change in out["changes"]]

    def seen(doc) -> tuple:
        """The words and links, and the words with a comment."""
        return doc.view(), "".join(token["unit"] for token in doc.tokens if token.get("anchors"))

    edited, _, _ = change("edit")
    after_the_edit = seen(edited)
    assert after_the_edit == (f"Setup\n{other}new\nmore\nEnd.\n", "Setup")
    doc, before, (of_the_replacement, *of_the_insert) = change("suggest")
    link_taken_off = {suggestion for token in doc.tokens if token.get("anchors") for suggestion in token["style_changes"]}
    assert link_taken_off and link_taken_off <= of_the_replacement, (link_taken_off, of_the_replacement)
    assert not link_taken_off & set().union(*of_the_insert), (link_taken_off, of_the_insert)
    made = of_the_replacement.union(*of_the_insert)
    assert made == {suggestion["suggestionId"] for suggestion in doc.suggestions}, (made, doc.suggestions)
    for suggestion in made:
        run_ok(command, "--suggestion-id", suggestion)
    assert not doc.suggestions and seen(doc) == (after_the_edit if command == "accept-suggestion" else before), doc.view()


@pytest.mark.parametrize("command", ["accept-suggestion", "reject-suggestion"])
def test_settling_the_suggestions_of_a_change_over_several_lines_leaves_those_of_another_pending(google, run_ok, run_mcp_tool, command) -> None:
    before = [("bullet", "a"), ("nested bullet", "b"), ("text", "Between."), ("text", "Last.")]
    doc = _add(google, before)
    changes = [{"op": "replace", "find": "a\nb", "text": "x\ny"}, {"op": "replace", "find": "Last.", "text": "End."}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes, mode="suggest")
    ours, other = (change["suggestion_ids"] for change in out["changes"])
    for suggestion in ours:
        run_ok(command, "--suggestion-id", suggestion)
    settled = [("bullet", "x"), ("nested bullet", "y")] if command == "accept-suggestion" else before[:2]
    assert {suggestion["suggestionId"] for suggestion in doc.suggestions} == set(other), (out, doc.suggestions)
    assert (doc.lines(accepted=False), doc.lines()) == ([*settled, *before[2:]], [*settled, before[2], ("text", "End.")])


PART = ("h2", "The Part")
LINKED = f"See [Anna]({URL}a)."
A_LINE_BREAK_IN_A_HEADING = {"op": "insert_after", "find": "The", "text": f"\n- See [Anna]({URL}a)"}


ACROSS_A_HEADING = [("text", "y"), ("h1", "a e"), ("text", "z w"), ("text", "v")]


def _set(kind: str, find: str = "two") -> dict:
    return {"op": "paragraph_kind_set", "find": find, "kind": kind}


def _accept_one_by_one(doc, *, is_last_first: bool) -> None:
    """Accept each pending suggestion, in the order of the text or in the opposite one."""
    keys = ("inserted_by", "deleted_by", "style_changes", "paragraph_changes")
    in_order = list(dict.fromkeys(suggestion for token in doc.tokens for key in keys for suggestion in token.get(key, ())))
    assert in_order and set(in_order) == {suggestion["suggestionId"] for suggestion in doc.suggestions}
    for suggestion in reversed(in_order) if is_last_first else in_order:
        doc._settle(suggestion, accept=True)


@pytest.mark.parametrize(
    ("old", "changes", "expected"),
    [
        ([PART, ("text", "End.")], [{"op": "insert_after", "find": "Part", "text": f"\n{LINKED}"}], [PART, ("text", "See Anna."), ("text", "End.")]),
        ([PART, ("text", "End.")], [{"op": "insert_after", "find": "Part", "text": f"\n- {LINKED}"}], [PART, ("bullet", "See Anna."), ("text", "End.")]),
        ([PART], [{"op": "insert_after", "find": "Part", "text": f"\n{LINKED}"}], [PART, ("text", "See Anna.")]),
        ([PART], [{"op": "insert_after", "find": "Part", "text": f"\n- {LINKED}"}], [PART, ("bullet", "See Anna.")]),
        (
            [PART, ("text", "End.")],
            [{"op": "replace", "find": "The Part", "text": f"A Part\n{LINKED}"}],
            [("h2", "A Part"), ("text", "See Anna."), ("text", "End.")],
        ),
        ([PART, ("text", "End.")], [A_LINE_BREAK_IN_A_HEADING], [("h2", "The"), ("bullet", "See Anna Part"), ("text", "End.")]),
        ([("number", "one"), ("number", "two")], [_set("bullet")], [("number", "one"), ("bullet", "two")]),
        ([("number", "one"), ("nested number", "two")], [_set("bullet")], [("number", "one"), ("bullet", "two")]),
        ([("bullet", "one"), ("nested bullet", "two")], [_set("normal_text")], [("bullet", "one"), ("text", "two")]),
        ([("bullet", "one"), ("nested bullet", "two")], [_set("h2")], [("bullet", "one"), ("h2", "two")]),
        (
            ACROSS_A_HEADING,
            [{"op": "replace", "find": "y\na e", "text": "x\nm\n- n"}, _set("h2", "z")],
            [("text", "x"), ("text", "m"), ("bullet", "n"), ("h2", "z w"), ("text", "v")],
        ),
        (
            [*ACROSS_A_HEADING[:2], ("h2", "z w"), ("text", "v")],
            [{"op": "replace", "find": "y\na e", "text": "x\nm\n- n"}, {"op": "replace", "find": "z w\nv", "text": "- Z"}],
            [("text", "x"), ("text", "m"), ("bullet", "n"), ("bullet", "Z")],
        ),
        (
            [("h2", "The kept Part"), ("text", "End.")],
            [{"op": "replace", "find": "Part", "text": LINKED}, _set("bullet", "kept")],
            [("bullet", "The kept See Anna."), ("text", "End.")],
        ),
        (
            [PART, ("text", "Middle."), ("text", "Some kept words.")],
            [{"op": "replace", "find": "The Part\nMiddle.", "text": f"New\n- {LINKED}"}],
            [("h2", "New"), ("bullet", "See Anna."), ("text", "Some kept words.")],
        ),
    ],
    ids=[
        "text",
        "bullet",
        "text_at_the_end",
        "bullet_at_the_end",
        "replace",
        "in_the_middle",
        "number",
        "nested_number",
        "item_to_text",
        "item_to_heading",
        "above_a_new_heading",
        "above_paragraphs_that_become_one_item",
        "comment_in_the_paragraph",
        "comment_in_the_paragraph_below",
    ],
)
def test_suggestions_accepted_in_any_order_give_what_the_direct_edit_gives(google, apply, old, changes, expected) -> None:
    def result(tag: str, *, is_last_first: bool = False) -> tuple:
        doc = _add(google, [("text", f"Owner: x · {tag}"), *old])
        if commented:
            doc.comment_on(commented, "comment.a", "The user")
        apply(*changes)
        assert bool(doc.suggestions) == (tag == "#suggest")
        if doc.suggestions:
            assert not commented or len(doc.suggestions) > 1  # otherwise there is no order to test
            _accept_one_by_one(doc, is_last_first=is_last_first)
        # The indent of a last new line may depend on the order at the end of the doc and in the middle of a heading.
        is_loose = changes[0]["op"] == "insert_after" and (len(old) == 1 or changes[0]["find"] == "The")
        anchors = [(anchor, token["unit"]) for token in doc.tokens for anchor in token.get("anchors", [])]
        comments = [(c["commentId"], c["status"], "".join(unit for anchor, unit in anchors if anchor == c["anchorId"])) for c in doc.comments]
        return doc.lines()[1:], re.findall(r"\[.*?\]\(.*?\)", doc.view()), comments, [] if is_loose else doc.wrong_indents()

    links = [f"[Anna]({URL}a)"] if "Anna" in str(expected) else []
    commented = "kept" if "kept" in str(old) else ""
    comments = [("comment.a", "OPEN", commented)] if commented else []
    assert [result("#edit"), result("#suggest"), result("#suggest", is_last_first=True)] == [(expected, links, comments, [])] * 3


@pytest.mark.parametrize("is_last_first", [False, True], ids=["in_order", "last_first"])
def test_a_suggested_replace_up_to_the_line_break_of_a_heading_that_another_change_replaces_loses_no_words(google, apply, is_last_first) -> None:
    doc = _add(google, [("text", "Owner: x · #suggest"), *ACROSS_A_HEADING])
    apply({"op": "replace", "find": "y\na e", "text": "x\nm\n- n"}, {"op": "replace", "find": "\nz", "text": " z"})
    _accept_one_by_one(doc, is_last_first=is_last_first)
    assert doc.text() == "Owner: x · #suggest\nx\nm\nn z w\nv\n"


def _replacing(*changes: tuple[str, str]) -> list[dict]:
    return [{"op": "replace", "find": find, "text": new} for find, new in changes]


@pytest.mark.parametrize(
    ("kind", "old", "changes", "without_the_first"),
    [
        ("text", "First\nSecond\n", _replacing(("First\n", "One\n"), ("Second", "Two")), "First\nTwo\n"),
        ("text", "First\n🎉 Second rest\n", _replacing(("First\n🎉 Second", "One\n🎉 Second"), (" rest", " more")), "First\n🎉 Second more\n"),
        ("text", "Old\nChange\n", _replacing(("Old", "New"), ("\nChange", "\nDone")), "Old\nDone\n"),
        ("text", "Alpha\nOld\n", _replacing(("Alpha", "Beta"), ("\nOld", "\nx\ny")), "Alpha\nx\ny\n"),
        ("number", "First\nSecond\n", _replacing(("First\n", "One\nMid\n"), ("Second", "Two")), "First\nTwo\n"),
        ("bullet", "a\nb\nc\n", _replacing(("a\n", "- x\ny\n"), ("b", "z")), "a\nz\nc\n"),
        ("text", "a\nb\n", [{"op": "insert_before", "find": "b", "text": "y\n"}, *_replacing(("b", "z"))], "a\nz\n"),
        ("text", "word\nend\n", [{"op": "insert_before", "find": "word", "text": "inserted\n"}, *_replacing(("word\nend", "\nend"))], "\nend\n"),
        ("bullet", "a\nb\nc\nlast\n", _replacing(("a\nb\nc\n", "- x\n"), ("last", "y")), "a\nb\nc\ny\n"),
    ],
    ids=[
        *("line_break_stays", "last_line_with_an_emoji_stays", "first_line_break_stays", "more_lines_below", "more_lines_above"),
        *("new_line_right_above_the_changed_word", "line_inserted_right_above_the_changed_word", "line_inserted_right_above_a_deleted_word"),
        "items_deleted_right_above_the_changed_one",
    ],
)
def test_two_suggested_changes_that_touch_each_name_only_their_own_suggestions(google, apply, run_ok, kind, old, changes, without_the_first) -> None:
    head = "Owner: x · #suggest\n"
    doc = _add(google, [("text", head[:-1]), *((kind, words) for words in old.splitlines()), ("text", "End.")])
    out = apply(*changes)
    first, second = (set(change["suggestion_ids"]) for change in out["changes"])
    assert first and second and not first & second and first | second == {suggestion["suggestionId"] for suggestion in doc.suggestions}, out
    for suggestion in first:
        run_ok("reject-suggestion", "--suggestion-id", suggestion)
    assert (doc.text(accepted=True), doc.text(accepted=False)) == (f"{head}{without_the_first}End.\n", f"{head}{old}End.\n")


@pytest.mark.parametrize(
    ("kind", "old", "changes", "shared_word"),
    [
        ("text", ["a", "b"], [*_replacing(("a", "x")), {"op": "insert_after", "find": "a", "text": "\ny"}], "a"),
        ("text", ["a b c"], [*_replacing(("b", "x")), {"op": "insert_after", "find": "b", "text": " y"}], "b"),
    ],
    ids=["line_inserted_below_the_changed_word", "word_inserted_behind_the_changed_one"],
)
def test_two_suggested_changes_that_google_makes_one_suggestion_both_name_it(google, apply, kind, old, changes, shared_word) -> None:
    doc = _add(google, [("text", "Owner: x · #suggest"), *((kind, words) for words in old)])
    out = apply(*changes)
    (shared,) = next(token["deleted_by"] for token in doc.tokens if token.get("unit") == shared_word)
    assert all(shared in change["suggestion_ids"] for change in out["changes"]), (out, doc.tokens)


@pytest.mark.parametrize("tag", ["#edit", "#suggest"])
@pytest.mark.parametrize(
    "changes",
    [
        _replacing(("a\n", "x\n- y\n"), ("b", "# b")),
        [*_replacing(("a", "x\n- y")), {"op": "paragraph_kind_set", "find": "b", "kind": "h1"}],
    ],
    ids=["replaced_by_a_heading", "made_a_heading"],
)
def test_new_lines_do_not_take_the_kind_that_another_change_gives_the_paragraph_below(google, apply, tag, changes) -> None:
    before = [("text", f"Owner: x · {tag}"), *(("bullet", words) for words in "abc")]
    doc = _add(google, before)
    apply(*changes)
    _assert_lines(doc, [before[0], ("bullet", "x"), ("bullet", "y"), ("h1", "b"), ("bullet", "c")], before)


DELETED = _replacing(("One. ", ""), ("Two.\n", ""))


@pytest.mark.parametrize(
    ("tag", "line", "below", "changes", "added"),
    [
        ("#edit", ("text", "One. Two."), "h2", DELETED, []),
        ("#suggest", ("text", "One. Two."), "h2", DELETED, []),
        ("#edit", ("h1", "One. Two."), "text", DELETED, []),
        ("#edit", ("text", "One. Two. Three."), "h2", _replacing(("One. ", ""), ("Two. ", ""), ("Three.\n", "")), []),
        ("#edit", ("text", "One. Two."), "h2", _replacing(("One. ", "X\n"), ("Two.\n", "")), [("any", "X")]),
        ("#edit", ("text", "One. Two."), "h2", [{"op": "insert_after", "find": "One. ", "text": "X\n"}, DELETED[1]], [("any", "One. X")]),
    ],
    ids=["above_a_heading", "suggested", "a_heading_above_text", "three_changes", "one_writes_a_line", "one_adds_a_line"],
)
def test_changes_that_delete_a_line_together_leave_the_style_of_the_paragraph_below(google, apply, tag, line, below, changes, added) -> None:
    head, rest = ("text", f"Owner: x · {tag}"), [(below, "Next"), ("text", "End.")]
    before = [head, line, *rest]
    doc = _add(google, before)
    apply(*changes)
    _assert_lines(doc, [head, *added, *rest], before)


@pytest.mark.parametrize("tag", ["#edit", "#suggest"])
@pytest.mark.parametrize(
    ("lines", "changes", "expected"),
    [
        (
            [("text", "We ship on Friday. To be confirmed."), ("h2", "Draft: Open questions")],
            _replacing((" To be confirmed.\n", "\n"), ("Draft: ", "")),
            [("text", "We ship on Friday."), ("h2", "Open questions")],
        ),
        (
            [("text", "Top"), ("text", "Old intro."), ("text", "Budget: 500 euro")],
            _replacing(("Old intro.\nBudget:", "\nBudget:"), (" 500 euro", "")),
            [("text", "Top"), ("any", ""), ("any", "Budget:")],
        ),
    ],
    ids=["line_break", "words"],
)
def test_what_a_replace_puts_back_stays_beside_a_deletion(google, apply, tag, lines, changes, expected) -> None:
    head, end = ("text", f"Owner: x · {tag}"), ("text", "End.")
    before = [head, *lines, end]
    doc = _add(google, before)
    apply(*changes)
    _assert_lines(doc, [head, *expected, end], before)


@pytest.mark.parametrize(
    ("write", "place"), [("edit", {"bookmark": {"id": "kix.a", "tabId": "t.0"}}), ("suggest", {"heading": {"id": "h.a", "tabId": "t.0"}})], indirect=["write"]
)
def test_an_unchanged_line_loses_a_link_to_a_place_in_the_doc_with_no_preserve_link(google, write, place) -> None:
    linked = [token | {"text_style": {"link": place}} for token in google.text("beta")]
    doc = google.add(google.text("Alpha\n"), linked, google.text("\nLast\nEnd.\n"))
    write("replace", "Alpha\nbeta\nLast", "New\nbeta\nNew last", preserve_link=False)
    styles = [next(iter(token["style_changes"].values()), token["text_style"]) for token in doc.tokens if token["kind"] == "char" and not token["deleted_by"]]
    assert doc.text(accepted=True) == "New\nbeta\nNew last\nEnd.\n" and not any("link" in style for style in styles), doc.tokens


@pytest.mark.parametrize(
    ("tag", "find", "new"),
    [("#edit", "\tOld", "- New"), ("#suggest", "Above\n\tOld\nLast", "One\n- New\nThree"), ("#edit", "\tOld\nLast", "- New\nTwo\nThree")],
    ids=["one_line", "one_of_as_many", "the_first_of_more"],
)
def test_a_marked_line_for_text_that_starts_with_a_tab_is_refused_until_the_tab_is_gone(google, run_command, run_mcp_tool, tag, find, new) -> None:
    doc = google.add(google.text(f"Owner: x · {tag}\nAbove\n\tOld\nLast\nEnd.\n"))
    before, says_how_to_go_on = doc.snapshot(), re.compile(r"(?s)delete the tab.*\b(its|their) own\b")
    for name in ("edit-replace", "suggest-replace"):
        result = run_command(name, google.doc_id, "--find", find, "--replace", new)
        assert (result.exit_code, result.state) == (2, "error") and says_how_to_go_on.search(result.reasons) and doc.snapshot() == before, result
    changes = [{"op": "replace", "find": find, "text": new}, {"op": "replace", "find": "End.", "text": "Done."}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert [change["status"] for change in out["changes"]] == ["invalid", "applied"] and says_how_to_go_on.search(out["changes"][0]["reason"]), out
    assert [words for _, words in doc.lines()][1:] == ["Above", "\tOld", "Last", "Done."]
    assert run_command("edit-replace", google.doc_id, "--find", "\tOld", "--replace", "Old", "--mode", "edit").state == "ok"
    assert run_command("edit-replace", google.doc_id, "--find", find.replace("\t", ""), "--replace", new).state == "ok"
    assert doc.view().replace("- New", "New").count("\nNew\n") == 1, doc.view()
    assert ("bullet", "New") in doc.lines() or new.count("\n") > find.count("\n"), doc.lines()


@pytest.mark.parametrize(
    ("write", "old", "words", "new", "line"),
    [
        ("edit", "text", "\tOld", "New", ("text", "New")),
        ("suggest", "text", "Old\twords", "- New", ("bullet", "New")),
        ("doc_change_list", "bullet", "\tOld", "- New", ("bullet", "New")),
    ],
    ids=["unmarked_line", "tab_in_the_middle", "bullet"],
    indirect=["write"],
)
def test_other_replacements_of_text_with_a_tab_are_made(google, write, old, words, new, line) -> None:
    before = [("text", "Above"), (old, words), ("text", "End.")]
    doc = _add(google, before)
    write("replace", words, new)
    _assert_lines(doc, [before[0], line, before[2]], before)


def test_a_last_line_that_joins_old_text_keeps_that_paragraphs_style(google, run_ok) -> None:
    doc = google.add(google.text("Old words\n", style="HEADING_2"), google.text("Text.\n"))
    run_ok("edit-insert", "--after", "Old", "--text", " title\nPlain\nnew")
    assert doc.lines() == [("h2", "Old title"), ("text", "Plain"), ("h2", "new words"), ("text", "Text.")]


# Section 3: a heading in the header.


def test_a_change_that_makes_a_heading_in_the_header_of_a_suggest_doc_is_a_suggestion(google, run_ok) -> None:
    doc = google.add(google.text("Parent: up · Owner: x · #suggest\nRelated: other\nSome text.\n"))
    before = doc.lines()
    out = run_ok("edit-replace", "--find", "Related: other", "--replace", "# Related: other")
    assert out["write_mode"] == "SUGGEST" and doc.lines(accepted=False) == before
    assert doc.lines() == [before[0], ("h1", "Related: other"), before[2]]


# Section 2: text to find that starts with the # marks of a heading.


def _replace_by_marks(find: str, new: str, *more: str, command: str = "edit-replace") -> list[str]:
    return [command, "--find", find, "--replace", new, *more]


PLANS = [("h2", "Plan"), ("text", "Text one."), ("h3", "Plan"), ("text", "Text two.")]
GOAL_3 = [*PLANS[:2], ("h3", "Goal"), PLANS[3]]
TYPED = [("text", "## Plan"), ("text", "Text."), ("h2", "Plan")]
UNCHANGED = "ok"
# The change (a command, or one change of a doc_change_list), the doc's lines, and what comes of it: its lines afterwards, its view, or a state that leaves it alone.
FOUND_BY_MARKS = {
    "edit": (_replace_by_marks("### Plan", "### Goal"), PLANS, GOAL_3),
    "suggest": (_replace_by_marks("### Plan", "### Goal", command="suggest-replace"), PLANS, GOAL_3),
    "change_list": ({"op": "replace", "find": "### Plan", "text": "### Goal"}, PLANS, GOAL_3),
    "in_a_doc_that_holds_a_files_source": (_replace_by_marks("### Plan", "### Goal"), PLANS, GOAL_3),
    "a_level_that_is_not_there": (_replace_by_marks("# Plan", "# Goal"), PLANS, "not_found"),
    "another_level": (_replace_by_marks("## Plan", "# Goal", command="suggest-replace"), PLANS, [("h1", "Goal"), *PLANS[1:]]),
    "no_marks": ({"op": "replace", "find": "## Plan", "text": "Goal"}, PLANS, [("h2", "Goal"), *PLANS[1:]]),
    "the_same_words_without_marks": (_replace_by_marks("## Plan", "Plan"), PLANS, UNCHANGED),
    "the_beginning_of_a_heading": (
        _replace_by_marks("## Plans", "## Aims", command="suggest-replace"),
        [("h2", "Plans for May"), *PLANS[1:]],
        [("h2", "Aims for May"), *PLANS[1:]],
    ),
    "title_style": ({"op": "replace", "find": "# Report", "text": "# Review"}, [("TITLE", "Report"), *PLANS], [("TITLE", "Review"), *PLANS]),
    "with_the_line_below": (_replace_by_marks("## Plan\nText one.", "## Goal\nText 1."), PLANS, [("h2", "Goal"), ("text", "Text 1."), *PLANS[2:]]),
    "with_the_line_below_in_place_of_more": (
        _replace_by_marks("## Plan\nText one.", "## Goal\nText 1.\nMore.", command="suggest-replace"),
        PLANS,
        [("h2", "Goal"), ("any", "Text 1."), ("any", "More."), *PLANS[2:]],
    ),
    "with_the_line_above": (
        {"op": "replace", "find": "Text one.\n### Plan", "text": "Text 1.\n### Goal"},
        PLANS,
        [PLANS[0], ("text", "Text 1."), ("h3", "Goal"), PLANS[3]],
    ),
    "beside_typed_marks": (_replace_by_marks("## Plan", "## Goal"), TYPED, "refused"),
    "beside_typed_marks_by_occurrence": (_replace_by_marks("## Plan", "## Goal", "--occurrence", "2"), TYPED, [*TYPED[:2], ("h2", "Goal")]),
    "insert": (["edit-insert", "--after", "### Plan", "--text", "\nNew line."], PLANS, [*PLANS[:3], ("text", "New line."), PLANS[3]]),
    "comment": (["comment", "--quote", "### Plan", "--text", "Why?"], PLANS, "Plan\nText one.\n{Plan: Why?}Plan\nText two.\n"),
    "link": (["edit-link", "--text", "### Plan", "--url", URL], PLANS, f"Plan\nText one.\n[Plan]({URL})\nText two.\n"),
}


@pytest.mark.parametrize("case", FOUND_BY_MARKS)
def test_marks_find_the_heading_of_that_level_and_never_go_in_as_typed(google, run_command, apply, case) -> None:
    change, before, after = FOUND_BY_MARKS[case]
    title = "NN merge SKILL.md__instructions" if case == "in_a_doc_that_holds_a_files_source" else "Test doc"
    doc = google.add(*(google.text("Report\n", style="TITLE") if kind == "TITLE" else paragraph(google, kind, words) for kind, words in before), title=title)
    snapshot = doc.snapshot()
    if isinstance(change, dict):
        out = apply(change)
    else:
        result = run_command(change[0], google.doc_id, *change[1:])
        assert result.state == (after if after in ("not_found", "refused") else "ok"), result
        out = result.out
    if after in ("not_found", "refused", UNCHANGED):
        assert not out.get("changed") and google.writes_received == 0 and doc.snapshot() == snapshot, out
    elif isinstance(after, str):
        assert doc.view() == after and doc.lines() == before, (doc.view(), out)
    else:
        assert bool(doc.suggestions) == (change[0] == "suggest-replace" if isinstance(change, list) else False), out
        _assert_lines(doc, after, before)
        assert doc.text(accepted=True).count("#") == sum(words.count("#") for _, words in after), doc.lines()


# Section 4: typed marks replaced with the same text.


@pytest.mark.parametrize("in_a_list", [False, True], ids=["single", "doc_change_list"])
@pytest.mark.parametrize(
    ("line", "title", "is_written"),
    [("# Title", "Test doc", True), ("See # Title", "Test doc", False), ("# Title", "NN review__prompt", False)],
    ids=["start_of_a_paragraph", "middle_of_a_line", "doc_that_holds_a_files_source"],
)
def test_typed_marks_replaced_with_themselves_are_a_change_only_if_they_make_a_heading(google, run_ok, apply, line, title, is_written, in_a_list) -> None:
    doc = google.add(google.text(f"Above.\n{line}\nBelow.\n"), title=title)
    if in_a_list:
        out = apply({"op": "replace", "find": "# Title", "text": "# Title"})
    else:
        out = run_ok("edit-replace", "--find", "# Title", "--replace", "# Title")
    assert out["changed"] is is_written and google.writes_received == int(is_written), out
    assert doc.lines() == [("text", "Above."), ("h1", "Title") if is_written else ("text", line), ("text", "Below.")]


# Section 8: how read shows headings and list items.


def test_read_shows_the_marks_of_headings_and_bullets_that_a_command_wrote(google, run_ok) -> None:
    google.add(google.text("Text.\n"))
    marked = "".join(f"\n{'#' * level} Title {level}" for level in range(1, 7)) + "\n- one"
    run_ok("edit-append", "--text", marked)
    assert run_ok("read")["text"].rstrip("\n") == "Text." + marked


def test_read_marks_a_title_but_not_an_empty_heading_or_what_is_in_a_table(google, run_ok) -> None:
    cells = google.table(["Head", "item"])
    ends = [token for token in cells if token.get("unit") == "\n"]
    ends[0]["paragraph_style"], ends[1]["bullet"] = {"namedStyleType": "HEADING_2"}, {"listId": "kix.list"}
    google.add(google.text("Name\n", style="TITLE"), google.text("\n", style="HEADING_1"), cells, google.text("End.\n"))
    shown = run_ok("read")["text"]
    assert shown.startswith("# Name\n") and "Head" in shown and "item" in shown
    assert shown.count("#") == 1 and "- item" not in shown, shown
