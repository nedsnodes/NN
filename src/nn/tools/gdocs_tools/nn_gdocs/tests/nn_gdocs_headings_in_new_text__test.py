"""tools__contract, sections 2 to 4 and 8: which new lines become headings, the style of lines beside a heading or a list, and how read shows them."""

from __future__ import annotations

import pytest

URL = "https://example.com/"
TOP = "🎉 Top"
NEW_LINES = "\n## 🙂 Sub\n- one\nPlain"
NEW_PARAGRAPHS = [("h2", "🙂 Sub"), ("bullet", "one"), ("text", "Plain")]


def paragraph(google, kind: str, words: str) -> list[dict]:
    """A paragraph of the kind that doc.lines() names: text, a list item such as nested bullet, h1 to h6, or a heading with a bullet, such as h2 bullet."""
    heading, item = (kind[:2], kind[3:]) if kind.startswith("h") else (None, kind.removeprefix("text"))
    return google.text(words + "\n", bullet=item or False, style=f"HEADING_{heading[1]}" if heading else None)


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
def write(request, run_ok, apply):
    """Replace ``find``, or insert ``new`` after it, with a direct edit, a suggestion or a doc_change_list."""

    def run(op: str, find: str, new: str) -> None:
        if request.param == "doc_change_list":
            apply({"op": "insert_after" if op == "insert" else op, "find": find, "text": new})
        elif op == "insert":
            run_ok(f"{request.param}-insert", "--after", find, "--text", new)
        else:
            run_ok(f"{request.param}-replace", "--find", find, "--replace", new)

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


def _add(google, lines: list[tuple[str, str]]):
    return google.add(*(paragraph(google, *line) for line in lines))


def _assert_lines(doc, lines: list[tuple[str, str]], before: list[tuple[str, str]]) -> None:
    """The doc has these lines with the right indents, and if they are only suggested, a reject gives those from before."""
    assert doc.lines() == lines and doc.wrong_indents() == [], (doc.lines(), doc.wrong_indents())
    if doc.suggestions:
        assert doc.lines(accepted=False) == before and doc.wrong_indents(accepted=False) == [], (doc.lines(accepted=False), doc.wrong_indents(accepted=False))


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


@pytest.mark.parametrize("header", ["Owner: x · #edit", "Owner: x · #suggest"], ids=["edit_doc", "suggest_doc"])
def test_marked_lines_inserted_before_a_line_beside_a_nested_item_are_at_the_top_level(google, apply, header) -> None:
    before = [("text", header), *NESTED, ("text", "End.")]
    doc = _add(google, before)
    apply(*({"op": "insert_before", "find": f"{words}\n", "text": f"- new {words}\n"} for words in ("b", "c", "Words.", "f", "Part")))
    a, b, c, d, e, text, f, g, heading = NESTED
    new_b, new_c, new_text, new_f, new_heading = (("bullet", f"new {words}") for words in ("b", "c", "Words.", "f", "Part"))
    _assert_lines(doc, [("text", header), a, new_b, b, new_c, c, d, e, new_text, text, new_f, f, g, new_heading, heading, ("text", "End.")], before)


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
        ("edit", "- New", [("bullet", "New")]),
        ("suggest", "- New\n- New last", [("bullet", "New"), ("nested bullet", "New last")]),
        ("doc_change_list", "- New\n- Mid\n- New last", [("bullet", "New"), ("bullet", "Mid"), ("nested bullet", "New last")]),
    ],
    ids=["one_line", "two_lines", "three_lines"],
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
