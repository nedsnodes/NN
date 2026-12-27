"""tools__contract, sections 2 to 4 and 8: which new lines become headings, the style of lines beside a heading or a list, and how read shows them."""

from __future__ import annotations

import copy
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


def _add(google, lines: list[tuple[str, str]]):
    return google.add(*(paragraph(google, *line) for line in lines))


def _assert_lines(doc, lines: list[tuple[str, str]], before: list[tuple[str, str]]) -> None:
    """The doc has these lines with the right indents, and if they are only suggested, a reject gives those from before."""
    assert doc.lines() == lines and doc.wrong_indents() == [], (doc.lines(), doc.wrong_indents())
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


def test_an_entry_after_a_heading_is_normal_text_and_its_marked_lines_are_headings(google, run_ok) -> None:
    doc = google.add(google.text(TOP + "\n", style="HEADING_1"))
    run_ok("entry-post", "--to", "agy", "Hi" + NEW_LINES)
    top, (kind, first), *rest = doc.lines()
    assert top == ("h1", TOP) and kind == "text" and first.endswith("→ agy] Hi"), doc.lines()
    assert rest == NEW_PARAGRAPHS


@pytest.mark.parametrize("fence", ["```", "~~~"], ids=["backticks", "tildes"])
def test_a_fence_that_starts_an_entry_has_its_own_line_and_leaves_later_entries_alone(google, run_ok, fence) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("entry-post", "--to", "agy", f"{fence}\n# run\n{fence}")
    _, (kind, header), *block = [line for line in doc.lines() if line[1]]
    assert kind == "text" and header.endswith("→ agy]") and block == [("text", words) for words in (fence, "# run", fence)], doc.lines()
    run_ok("entry-post", "--to", "agy", "Hi" + NEW_LINES)
    assert doc.lines()[-3:] == NEW_PARAGRAPHS


@pytest.mark.parametrize("name", ["edit-append", "entry-post"])
def test_unmarked_lines_added_after_a_heading_are_normal_text(google, run_ok, name) -> None:
    doc = google.add(google.text(TOP + "\n", style="HEADING_1"))
    run_ok(name, *(["--text", "\nPlain\nMore"] if name == "edit-append" else ["--to", "agy", "Plain\nMore"]))
    top, (kind, first), *rest = [line for line in doc.lines() if line[1]]
    assert top == ("h1", TOP) and kind == "text" and first.endswith("Plain") and rest == [("text", "More")], doc.lines()


# Which lines become headings.


@pytest.mark.parametrize(
    ("line", "paragraph"),
    [
        *((f"{'#' * level} Title", (f"h{level}", "Title")) for level in range(1, 7)),
        ("####### Title", ("text", "####### Title")),
        ("#Title", ("text", "#Title")),
    ],
    ids=["one", "two", "three", "four", "five", "six", "seven", "no_space"],
)
def test_the_number_of_marks_is_the_level(google, run_ok, line, paragraph) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", "\n" + line)
    assert doc.lines() == [("text", "Text."), paragraph]


def test_a_link_in_a_heading_becomes_real(google, run_ok) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", f"\n# See [this]({URL}) page")
    assert doc.lines() == [("text", "Text."), ("h1", "See this page")] and doc.view() == f"Text.\nSee [this]({URL}) page\n"


def test_a_heading_can_fill_an_empty_paragraph(google, run_ok) -> None:
    doc = google.add(google.text("Text.\n\n"))
    run_ok("edit-append", "--text", "# Title")
    assert doc.lines() == [("text", "Text."), ("h1", "Title")]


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
    ("old", "after", "new", "lines"),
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
    ],
    ids=[
        "one_line_in_the_doc",
        "one_line_in_the_new_text",
        "in_a_heading",
        "typed_in_googles_own",
        "below_a_shared_closing_edge",
        "above_a_shared_closing_edge",
    ],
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
    ("old", "after", "new", "added"),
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
    ],
    ids=[
        "open_in_the_doc",
        "closed_by_the_new_text",
        "one_line_inside_in_the_doc",
        "one_line_inside_in_the_new_text",
        "tildes_in_the_doc",
        "tildes_in_the_new_text",
        "tildes_inside_backticks",
    ],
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
    assert doc.lines() == [*start, *(("text", line) if isinstance(line, str) else line for line in lines), ("text", "End.")]


@pytest.mark.parametrize("in_a_list", [False, True], ids=["single", "doc_change_list"])
@pytest.mark.parametrize("typed", ["# a", "- a"], ids=["heading", "bullet"])
@pytest.mark.parametrize(
    ("end", "new_line", "joined"),
    [("", "\n", ""), ("ls\n", "", "ls"), ("\n", "", "")],
    ids=["on_a_new_line", "in_the_last_line", "in_an_empty_last_line"],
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


@pytest.mark.parametrize("title", ["NN review__prompt", "NN merge SKILL.md__instructions"])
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
    ("op", "new", "lines"),
    [
        ("replace", "New text.\n", [("text", "New text.")]),
        ("replace", "New text.\nMore.\n", [("text", "New text."), ("text", "More.")]),
        ("insert", "Plain.\n", [("text", "Text."), ("text", "Plain.")]),
        ("insert", "Plain.\nMore.\n", [("text", "Text."), ("text", "Plain."), ("text", "More.")]),
        ("insert", "# New\n", [("text", "Text."), ("h1", "New")]),
        ("insert", "- one\n", [("text", "Text."), ("bullet", "one")]),
    ],
    ids=["replace", "replace_two_lines", "insert", "insert_two_lines", "insert_heading", "insert_bullet"],
)
@pytest.mark.parametrize("heading", ["Top", ""], ids=["with_words", "empty"])
def test_whole_lines_written_right_above_a_heading_do_not_take_its_style(google, write, op, new, lines, heading) -> None:
    doc = google.add(google.text("Text.\n"), google.text(heading + "\n", style="HEADING_2"), google.text("End.\n"))
    write(op, "Text.\n", new)
    assert doc.lines() == [*lines, ("h2", heading), ("text", "End.")]


@pytest.mark.parametrize("above", ["h2", "h2 bullet", "text"])
@pytest.mark.parametrize(
    ("new", "added"),
    [
        ("Plain\n", [("text", "Plain")]),
        ("Plain\nMore\n", [("text", "Plain"), ("text", "More")]),
        ("Intro:\n- new\n", [("text", "Intro:"), ("bullet", "new")]),
        ("- new\nPlain\n", [("bullet", "new"), ("text", "Plain")]),
        ("# New\n", [("h1", "New")]),
    ],
    ids=["one_line", "two_lines", "text_and_bullet", "bullet_and_text", "heading"],
)
def test_whole_lines_inserted_right_above_a_list_are_items_only_if_marked(google, write, above, new, added) -> None:
    doc = google.add(paragraph(google, above, "Top"), google.text("item\nmore\n", bullet=True), google.text("End.\n"))
    write("insert", "Top\n", new)
    lines = [(above, "Top"), *added, ("bullet", "item"), ("bullet", "more"), ("text", "End.")]
    assert doc.lines() == lines and doc.indented_lines() == [words for kind, words in lines if kind.endswith("bullet")]


@pytest.mark.parametrize("level", [1, 3], ids=["same_level", "another_level"])
def test_a_whole_heading_line_replaced_above_another_heading_keeps_its_own_style(google, write, level) -> None:
    doc = google.add(google.text("Old\n", style=f"HEADING_{level}"), google.text("Top\n", style="HEADING_1"), google.text("End.\n"))
    write("replace", "Old\n", "New\n")
    assert doc.lines() == [(f"h{level}", "New"), ("h1", "Top"), ("text", "End.")]


@pytest.mark.parametrize(
    ("first", "last"),
    [("text", "h2"), ("h2", "text"), ("h3", "h1"), ("h2", "bullet"), ("bullet", "h2"), ("bullet", "text"), ("text", "bullet")],
    ids=lambda kind: kind,
)
@pytest.mark.parametrize("between", [[], ["Mid"], ["Mid", "Mid 2"]], ids=["two_lines", "three_lines", "four_lines"])
@pytest.mark.parametrize(("find", "start"), [("Old\nLast", ""), ("d\nLast", "Ol")], ids=["whole_lines", "from_inside_the_first"])
def test_a_replacement_over_several_paragraphs_keeps_the_style_of_the_first_and_the_last(google, write, first, last, between, find, start) -> None:
    doc = google.add(paragraph(google, first, "Old"), paragraph(google, last, "Last"), google.text("End.\n"))
    write("replace", find, "\n".join(["New", *between, "New last"]))
    lines = [(first, f"{start}New"), *(("text", words) for words in between), (last, "New last"), ("text", "End.")]
    assert doc.lines() == lines and doc.indented_lines() == [words for kind, words in lines if kind == "bullet"]


@pytest.mark.parametrize(
    ("old", "below"),
    [("h2", "text"), ("h2", "bullet"), ("text", "bullet"), ("bullet", "text"), ("bullet", "h2")],
    ids=lambda kind: kind,
)
@pytest.mark.parametrize("more", [[], ["Plain"]], ids=["one_line", "two_lines"])
def test_a_line_replaced_with_its_line_break_keeps_its_style_and_leaves_the_text_below_alone(google, write, old, below, more) -> None:
    rest = [(below, "one"), (below, "two"), ("text", "End.")]
    doc = google.add(*(paragraph(google, *line) for line in [(old, "Old"), *rest]))
    write("replace", "Old\n", "".join(f"{words}\n" for words in ["New", *more]))
    lines = [(old, "New"), *(("text", words) for words in more), *rest]
    assert doc.lines() == lines and doc.indented_lines() == [words for kind, words in lines if kind == "bullet"]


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
    shown = [(kind.removeprefix("other "), words) for kind, words in before]
    _assert_lines(doc, [shown[0], (old, first), *(("text", words) for words in between), (shown[2][0], last), shown[3]], shown)
    assert doc.lists() == {words: lists[was] for words, was in (("Top", "Top"), (first, "Old"), (last, "Last")) if was in lists}


@pytest.mark.parametrize("above", [None, "Owner: x · #edit\n"], ids=["whole_tab", "below_a_line"])
def test_overwriting_a_body_that_ends_in_a_list_item_leaves_an_indent_only_on_list_items(google, run_ok, above) -> None:
    parts = [google.text(above), google.horizontal_line()] if above else []
    doc = google.add(*parts, google.text("Text.\n"), google.text("one\nlast\n", bullet=True))
    run_ok("edit-replace-all", "--text", "# Title\nPlain\n- new\nTail", "--expected-revision-id", doc.revision_id)
    assert doc.lines()[-4:] == [("h1", "Title"), ("text", "Plain"), ("bullet", "new"), ("text", "Tail")]
    assert doc.indented_lines() == ["new"]


def test_a_plain_line_after_a_heading_that_is_also_a_list_item_is_normal_text(google, write) -> None:
    doc = google.add(google.text("Top\n", style="HEADING_2", bullet=True), google.text("End.\n"))
    write("insert", "Top", "\nPlain")
    assert doc.lines() == [("h2 bullet", "Top"), ("text", "Plain"), ("text", "End.")] and doc.indented_lines() == ["Top"]


@pytest.mark.parametrize(
    ("op", "find", "new", "words"),
    [
        ("insert", "two", "\nNew\nMore", ["one", "two", "New", "More", "three"]),
        ("insert", "one\n", "New\n", ["one", "New", "two", "three"]),
        ("insert", "one\n", "New\nMore\n", ["one", "New", "More", "two", "three"]),
        ("replace", "two", "New\nMore", ["one", "New", "More", "three"]),
        ("replace", "two\n", "New\nMore\n", ["one", "New", "More", "three"]),
        ("replace", "one\ntwo", "New\nMid\nMore", ["New", "Mid", "More", "three"]),
    ],
    ids=["insert", "insert_whole_line", "insert_two_whole_lines", "replace", "replace_whole_line", "replace_two_items"],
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
        ("edit", "insert", "b", "\n- new", [("bullet", "new")]),
        ("suggest", "insert", "c", "\n- new", [("bullet", "new")]),
        ("doc_change_list", "insert", "e", "\n- new", [("bullet", "new")]),
        ("suggest", "insert", "f", "\n- new", [("bullet", "new")]),
        ("edit", "insert", "b", "\n- new\n- more", [("bullet", "new"), ("bullet", "more")]),
        ("doc_change_list", "insert", "b", "\n- new\nPlain", [("bullet", "new"), ("text", "Plain")]),
        ("suggest", "replace", "b", "b\n- new", [("bullet", "new")]),
        ("edit", "insert", "a\n", "- new\n", [("bullet", "new")]),
        ("suggest", "insert", "b\n", "- new\n", [("bullet", "new")]),
        ("edit", "insert", "Words.\n", "- new\n", [("bullet", "new")]),
        ("doc_change_list", "insert", "c\n", "- new\n", [("bullet", "new")]),
        ("suggest", "insert", "e\n", "- new\n", [("bullet", "new")]),
        ("edit", "insert", "g\n", "- new\n", [("bullet", "new")]),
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
def test_a_new_marked_line_beside_a_nested_item_is_at_the_top_level(google, write, op, find, new, added) -> None:
    before = [*NESTED, ("text", "End.")]
    doc = _add(google, before)
    write(op, find, new)
    place = [words for _, words in NESTED].index(find.strip()) + 1
    _assert_lines(doc, [*before[:place], *added, *before[place:]], before)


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
def test_a_marked_line_above_an_empty_nested_item_is_at_the_top_level_and_leaves_that_one_alone(google, write, item, find, new) -> None:
    before = [(item.removeprefix("nested "), "a"), (item, ""), ("text", "End.")]
    doc = _add(google, before)
    write("insert", find, new)
    _assert_lines(doc, [before[0], ("bullet", "new"), *before[1:]], before)


@pytest.mark.parametrize("header", ["Owner: x · #edit", "Owner: x · #suggest"], ids=["edit_doc", "suggest_doc"])
def test_marked_lines_inserted_before_a_line_beside_a_nested_item_are_at_the_top_level(google, apply, header) -> None:
    before = [("text", header), *NESTED, ("text", "End.")]
    doc = _add(google, before)
    apply(*({"op": "insert_before", "find": f"{words}\n", "text": f"- new {words}\n"} for words in ("b", "c", "Words.", "f", "Part")))
    a, b, c, d, e, text, f, g, heading = NESTED
    new_b, new_c, new_text, new_f, new_heading = (("bullet", f"new {words}") for words in ("b", "c", "Words.", "f", "Part"))
    _assert_lines(doc, [("text", header), a, new_b, b, new_c, c, d, e, new_text, text, new_f, f, g, new_heading, heading, ("text", "End.")], before)
    assert bool(doc.suggestions) == ("#suggest" in header)


@pytest.mark.parametrize(("write", "old"), [("edit", "Words."), ("suggest", "Part")], ids=["text", "heading"], indirect=["write"])
def test_a_marked_line_in_the_place_of_a_line_below_a_nested_item_is_at_the_top_level(google, write, old) -> None:
    before = [*NESTED, ("text", "End.")]
    doc = _add(google, before)
    write("replace", old, "- new")
    _assert_lines(doc, [("bullet", "new") if words == old else (kind, words) for kind, words in before], before)


@pytest.mark.parametrize(("last", "options"), [("nested bullet", ["--suggest"]), ("nested number", [])], ids=["suggested", "direct"])
def test_a_marked_line_appended_below_a_nested_item_is_at_the_top_level(google, run_ok, last, options) -> None:
    before = [("bullet", "a"), (last, "b")]
    doc = _add(google, before)
    run_ok("edit-append", "--text", "\n- new", *options)
    _assert_lines(doc, [*before, ("bullet", "new")], before)
    assert bool(doc.suggestions) == bool(options)


def test_a_marked_line_suggested_below_a_nested_item_has_all_its_suggestions_in_suggestion_ids(google, apply) -> None:
    doc = _add(google, [("text", "Owner: x · #suggest"), *NESTED])
    out = apply({"op": "insert_after", "find": "b", "text": "\n- new"})
    made = {suggestion["suggestionId"] for suggestion in doc.suggestions}
    in_text, in_format = ({name for token in doc.tokens for key in keys for name in token.get(key, ())} for keys in (("inserted_by",), ("paragraph_changes",)))
    assert in_text and in_format and made == in_text | in_format == set(out["changes"][0]["suggestion_ids"]), (in_text, in_format, out)


@pytest.mark.parametrize(
    ("write", "op", "new", "added"),
    [
        ("edit", "insert", "\n- new", [("nested bullet", "alpha"), ("bullet", "new beta")]),
        ("suggest", "insert", "\n- new", [("nested bullet", "alpha"), ("bullet", "new beta")]),
        ("doc_change_list", "insert", "\n- new\n", [("nested bullet", "alpha"), ("bullet", "new"), ("nested bullet", " beta")]),
        ("suggest", "replace", "- new\n- more", [("nested bullet", "new"), ("bullet", "more beta")]),
    ],
    ids=["direct", "suggested", "whole_line", "replacement"],
    indirect=["write"],
)
def test_a_marked_line_put_into_the_middle_of_a_nested_item_is_at_the_top_level(google, write, op, new, added) -> None:
    before = [("bullet", "a"), ("nested bullet", "alpha beta"), ("nested bullet", "c"), ("text", "End.")]
    doc = _add(google, before)
    write(op, "alpha", new)
    _assert_lines(doc, [before[0], *added, *before[2:]], before)


@pytest.mark.parametrize("item", ["bullet", "nested bullet", "h2"])
def test_a_marked_line_suggested_in_a_paragraphs_place_has_all_its_suggestions_in_suggestion_ids(google, apply, item) -> None:
    doc = _add(google, [("text", "Owner: x · #suggest"), ("bullet", "a"), (item, "old"), ("text", "End.")])
    out = apply({"op": "replace", "find": "old", "text": "- new"})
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
        ("suggest", "- New\n- Mid\n- New last", [("bullet", "New"), ("bullet", "Mid"), ("nested bullet", "New last")]),
    ],
    ids=["two_lines", "three_lines"],
    indirect=["write"],
)
def test_marked_lines_in_the_place_of_a_top_level_and_a_nested_item_keep_the_level_of_each(google, write, new, added) -> None:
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
    ("write", "link", "preserve_link"),
    [
        ("edit", "Anna", True),
        ("suggest", "Anna", True),
        ("edit", f"[Anna]({URL})", True),
        ("suggest", f"[Anna]({URL})", True),
        ("suggest", f"[Anna]({URL})", False),
    ],
    ids=["direct", "suggested", "link_repeated", "link_repeated_suggested", "link_repeated_and_not_preserved"],
    indirect=["write"],
)
def test_a_line_that_stays_the_same_keeps_its_comment_link_and_font(google, write, link, preserve_link) -> None:
    item = [google.text("See ", bullet=True), google.text("Anna", link=URL), google.text(" or "), google.text("x_y", font="Roboto Mono")]
    doc = google.add(paragraph(google, "h2", "Part"), *item, google.text("\n", bullet=True), paragraph(google, "text", "Last"), google.text("End.\n"))
    doc.comment_on("Anna or", "c1", "Ned")
    start, end = doc.find("See Anna or x_y\n")
    before = copy.deepcopy(doc.tokens[start:end])
    write("replace", "Part\nSee Anna or x_y\nLast", f"New\nSee {link} or x_y\nNew last", preserve_link=preserve_link)
    assert doc.lines() == [("h2", "New"), ("bullet", "See Anna or x_y"), ("text", "New last"), ("text", "End.")]
    start, end = doc.find("See Anna or x_y\n")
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
    ("write", "old", "find", "new", "kinds", "words"),
    [
        ("edit", ["h2", "text", "nested number"], "0\n1\n2", "New", ["nested number"], "New"),
        ("suggest", ["bullet", "text"], "0\n1", "New", ["text"], "New"),
        ("doc_change_list", ["nested bullet", "h2"], "0\n", "New ", ["h2"], "New 1"),
        ("suggest", ["number", "bullet"], "0\n1", "# New", ["h1"], "New"),
        ("edit", ["nested bullet", "nested bullet"], "0\n1", "- New", ["nested bullet"], "New"),
        ("suggest", ["bullet", "nested bullet"], "0\n1", "- New", ["bullet", "nested bullet"], "New"),
    ],
    ids=["three_lines", "suggested", "only_the_line_break_of_the_first", "heading", "item_for_items_of_one_level", "item_for_items_of_two_levels"],
    indirect=["write"],
)
def test_one_line_in_place_of_several_paragraphs_has_the_style_of_the_last_unless_marked(google, write, old, find, new, kinds, words) -> None:
    before = [("bullet", "Top"), *((kind, str(i)) for i, kind in enumerate(old)), ("text", "End.")]
    doc = _add(google, before)
    write("replace", find, new)
    assert doc.lines()[1][0] in kinds, doc.lines()
    _assert_lines(doc, [before[0], (doc.lines()[1][0], words), before[-1]], before)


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
def test_the_lines_between_are_normal_text_when_there_are_more_or_fewer_than_before(google, write, between) -> None:
    before = [*MIXED, ("text", "End.")]
    doc = _add(google, before)
    write("replace", "\n".join(words for _, words in MIXED), "\n".join(["New", *between, "Last"]))
    _assert_lines(doc, [("h2", "New"), *(("text", words) for words in between), ("text", "Last"), before[-1]], before)


@pytest.mark.parametrize(
    ("write", "old", "new", "between"),
    [
        ("edit", ["bullet", "nested bullet"], "New\nMid\nLast", "bullet"),
        ("suggest", ["nested bullet", "bullet"], "New\nMid\nLast", "nested bullet"),
        ("doc_change_list", ["number", "bullet"], "New\nMid\nLast", "number"),
        ("suggest", ["number", "number"], "New\nMid\nLast", "number"),
        ("edit", ["nested number", "text", "h2", "bullet"], "New\nMid\nLast", "nested number"),
        ("suggest", ["bullet", "nested bullet"], "New\nMid\n- Last", "text"),
        ("edit", ["bullet", "nested bullet"], "New\nMid\n# Last", "text"),
        ("edit", ["h2 bullet", "bullet"], "New\nMid\nLast", "bullet"),
        ("suggest", ["h2 nested number", "nested number"], "New\nMid\nLast", "nested number"),
    ],
    ids=[
        *("above_nested", "nested_above_top_level", "number_above_bullet", "one_list", "one_fewer", "marked_item", "marked_heading"),
        *("a_heading_with_a_bullet", "a_heading_with_a_nested_number"),
    ],
    indirect=["write"],
)
def test_unmarked_lines_between_two_replaced_items_continue_the_first_ones_list(google, write, old, new, between) -> None:
    before = [(old[0].removeprefix("h2 ").removeprefix("nested "), "Top"), *((kind, f"old {i}") for i, kind in enumerate(old)), ("text", "End.")]
    doc = _add(google, before)
    lists = doc.lists()
    write("replace", "\n".join(words for _, words in before[1:-1]), new)
    last = "h1" if "#" in new else old[-1]
    _assert_lines(doc, [before[0], (old[0], "New"), (between, "Mid"), (last, "Last"), before[-1]], before)
    assert doc.lists()["New"] == lists["old 0"] and doc.lists().get("Mid") == (None if between == "text" else lists["old 0"])


@pytest.mark.parametrize(
    ("tag", "old", "new"),
    [
        ("#edit", ["bullet", "nested bullet", "nested bullet", "text"], [("bullet", "x"), ("bullet", "- w")]),
        ("#suggest", ["bullet", "nested bullet", "nested bullet", "text"], [("bullet", "x"), ("bullet", "- w")]),
        ("#suggest", ["text", "h2"], [("text", "x"), ("bullet", "- y"), ("h1", "# z"), ("h2", "w")]),
        ("#suggest", ["text", "text", "h2"], [("text", "x"), ("bullet", "- w")]),
        ("#suggest", ["bullet", "bullet"], [("bullet", "x"), ("bullet", "- y"), ("text", "z")]),
        ("#suggest", ["bullet", "bullet"], [("bullet", "x"), ("bullet", "- y"), ("text", "")]),
        ("#suggest", ["bullet", "bullet", "bullet"], [("bullet", "- x"), ("text", "")]),
        ("#suggest", ["bullet", "nested bullet"], [("bullet", "x"), ("bullet", "- y"), ("nested bullet", "w")]),
        ("#edit", ["bullet", "number"], [("bullet", "x"), ("bullet", "- y"), ("number", "w")]),
        ("#suggest", ["bullet", "other bullet"], [("bullet", "x"), ("bullet", "- y"), ("bullet", "w")]),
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
    list_of_last = doc.lists().get(before[-2][1])
    out = apply({"op": "replace", "find": "\n".join(words for _, words in before[1:-1]), "text": "\n".join(words for _, words in new)})
    _assert_lines(doc, [before[0], *((kind, words.lstrip("-# ")) for kind, words in new), before[-1]], before)
    assert new[-1][1] != "w" or doc.lists().get("w") == list_of_last
    made = {suggestion["suggestionId"] for suggestion in doc.suggestions}
    assert bool(made) == (tag == "#suggest") and set(out["changes"][0].get("suggestion_ids", ())) == made, (out, doc.suggestions)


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
    ],
)
def test_suggestions_accepted_in_any_order_give_what_the_direct_edit_gives(google, apply, old, changes, expected) -> None:
    def result(tag: str, *, is_last_first: bool = False) -> tuple:
        doc = _add(google, [("text", f"Owner: x · {tag}"), *old])
        apply(*changes)
        assert bool(doc.suggestions) == (tag == "#suggest")
        if doc.suggestions:
            _accept_one_by_one(doc, is_last_first=is_last_first)
        # The indent of a last new line may depend on the order at the end of the doc and in the middle of a heading.
        is_loose = changes[0]["op"] == "insert_after" and (len(old) == 1 or changes[0]["find"] == "The")
        return doc.lines()[1:], re.findall(r"\[.*?\]\(.*?\)", doc.view()), [] if is_loose else doc.wrong_indents()

    links = [f"[Anna]({URL}a)"] if "Anna" in str(expected) else []
    assert [result("#edit"), result("#suggest"), result("#suggest", is_last_first=True)] == [(expected, links, [])] * 3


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
    ],
    ids=[
        *("line_break_stays", "last_line_with_an_emoji_stays", "first_line_break_stays", "more_lines_below", "more_lines_above"),
        *("new_line_right_above_the_changed_word", "line_inserted_right_above_the_changed_word", "line_inserted_right_above_a_deleted_word"),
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
        ("bullet", ["a", "b", "c", "d"], _replacing(("a\nb\nc\n", "- x\n"), ("d", "y")), "d"),
        ("text", ["a", "b"], [*_replacing(("a", "x")), {"op": "insert_after", "find": "a", "text": "\ny"}], "a"),
        ("text", ["a b c"], [*_replacing(("b", "x")), {"op": "insert_after", "find": "b", "text": " y"}], "b"),
    ],
    ids=["deleted_items_up_to_the_changed_one", "line_inserted_below_the_changed_word", "word_inserted_behind_the_changed_one"],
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
    ("write", "look", "old", "new"),
    [
        ("edit", "bold", "Question\n*Recommendation:* yes\n", "New\nMid\nLast"),
        ("suggest", "italic", "Question\n*Recommendation:* yes\n", "New\nMid\nLast"),
        ("doc_change_list", "bold", "Question\n*Recommendation:* yes\n", "New"),
        ("edit", "bold", "*Limit the length.\n*Plain.\n", "New\nMid\nLast"),
        ("suggest", "bold", "*Limit the length.\n*Plain.\n", "New\nMid\nLast"),
    ],
    ids=["more", "more_suggested", "fewer", "below_a_bold_item", "below_a_bold_item_suggested"],
    indirect=["write"],
)
def test_new_lines_do_not_take_bold_or_italic_that_only_some_old_words_had(google, write, look, old, new) -> None:
    """The words between asterisks in ``old`` have the look. If they start it, both lines are items of one list."""
    in_a_list = old.startswith("*")
    parts = [google.text(words, bullet=in_a_list) for words in old.split("*")]
    parts[1] = [token | {"text_style": {look: True}} for token in parts[1]]
    doc = google.add(*parts, google.text("End.\n"))
    write("replace", old.replace("*", "").removesuffix("\n"), new)
    shown = [token for token in doc.tokens if token["kind"] == "char" and token["unit"] != "\n" and not token["deleted_by"]]
    assert doc.text(accepted=True) == f"{new}\nEnd.\n"
    assert not any(next(iter(token["style_changes"].values()), token["text_style"]).get(look) for token in shown), shown


@pytest.mark.parametrize(
    ("write", "look", "parts", "find", "new", "expected"),
    [
        ("edit", "bold", ["Old\n", "Status:", " open\nEnd.\n"], "Old\n", "x\ny\n", "x\ny\nStatus: open\nEnd.\n"),
        ("suggest", "italic", ["Old\n", "Status:", " open\nEnd.\n"], "Old\n", "x\ny\n", "x\ny\nStatus: open\nEnd.\n"),
        ("edit", "italic", ["It is ", "done", "\nOld\nEnd.\n"], "\nOld", "\nx\ny", "It is done\nx\ny\nEnd.\n"),
        ("suggest", "bold", ["It is ", "done", "\nOld\nEnd.\n"], "\nOld", "\nx\ny", "It is done\nx\ny\nEnd.\n"),
    ],
    ids=["label_below", "label_below_suggested", "end_of_the_line_above", "end_of_the_line_above_suggested"],
    indirect=["write"],
)
def test_new_lines_do_not_take_bold_or_italic_from_the_words_beside_them(google, write, look, parts, find, new, expected) -> None:
    """The second part has the look, and only it has it afterwards."""
    styled = [token | {"text_style": {look: True}} for token in google.text(parts[1])]
    doc = google.add(google.text(parts[0]), styled, google.text(parts[2]))
    write("replace", find, new)
    assert doc.text(accepted=True) == expected
    shown = [token for token in doc.tokens if token["kind"] == "char" and token["unit"] != "\n" and not token["deleted_by"]]
    assert "".join(t["unit"] for t in shown if next(iter(t["style_changes"].values()), t["text_style"]).get(look)) == parts[1], shown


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
    assert ("bullet", "New") in doc.lines(), doc.lines()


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
