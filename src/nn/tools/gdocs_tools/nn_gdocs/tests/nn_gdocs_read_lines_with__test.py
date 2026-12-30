"""tools__contract, section 8: read --lines_with prints only the lines that hold some words, each below its heading. Also read --format."""

from __future__ import annotations

import asyncio
import contextlib
import io
import re
import sys

import pytest

HEADER = "Owner: x · #edit\n"
URL = "https://example.com/"
PAGE = "PageDoc_0123456789_abcdefghijklmnopqrstuvw"
PAGE_URL = f"https://docs.google.com/document/d/{PAGE}/edit"
NOT_FOR_TEXT = ("--include-closed", "--include-comments", "--include-suggestions", "--include-links")


@pytest.fixture
def read_as_typed(google, capsys):
    """Run read with these arguments. Gives the exit code, stdout and stderr."""

    def run(*arguments: str) -> tuple[int, str, str]:
        capsys.readouterr()
        exit_code = sys.modules["nn_gdocs.nn_gdocs__cli"].run_nn_gdocs_cli(["--account", "claude", "read", *arguments])
        assert google.writes_received == 0
        return exit_code, *capsys.readouterr()

    return run


@pytest.fixture
def read(google, read_as_typed):
    """Run read --lines_with for each of the words. Gives the exit code, stdout and stderr."""

    def run(*words: str, options: tuple[str, ...] = (), doc_id: str = google.doc_id) -> tuple[int, str, str]:
        return read_as_typed(doc_id, *(part for word in words for part in ("--lines_with", word)), *options)

    return run


def _lines(exit_code: int, out: str, err: str) -> list[str]:
    """The printed lines. The contract doesn't say whether there are empty lines, or the dashes that read shows below a table's first row."""
    assert exit_code == 0, (out, err)
    return [line for line in out.splitlines() if line and not re.fullmatch(r"\|( *:?-+:? *\|)+", line)]


@pytest.fixture
def lines(read):
    return lambda *words, options=(): _lines(*read(*words, options=options))


@pytest.fixture
def some_page(google, monkeypatch) -> list[dict]:
    """A link that read shows as [[some_page]]."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("Text.\n"), doc_id=PAGE, title="some_page").drive = {"parents": [google.nn_folder_id]}
    return google.text("some_page", link=PAGE_URL)


def _heading(google, words: str, level: int = 1) -> list[dict]:
    return google.text(f"{words}\n", style=f"HEADING_{level}")


def test_the_lines_stand_as_a_plain_read_shows_them(google, run_command, read, lines, some_page) -> None:
    doc = google.add(
        google.text(HEADER + "Beta and "),
        some_page,
        google.text(" or "),
        google.text("this", link=URL),
        google.text(".\nNothing here.\n"),
        google.text("an item, BETA\n", bullet=True),
        google.text("Old"),
        google.text(" beta", deleted_by="suggest.a"),
        google.text(" new", inserted_by="suggest.a"),
        google.text(".\nThe last beta.\n"),
    )
    doc.add_thread("suggestion", "suggest.a", "The user")
    expected = [
        f"Beta and [[some_page]] or [this]({URL}).",
        "- an item, BETA",
        "Old[-SUGGESTED_DEL: beta][+SUGGESTED_INS: new].",
        "The last beta.",
    ]
    applied, mark, exclude = (("--pending_suggestions", how) for how in ("apply", "mark", "exclude"))
    assert lines("beta", options=mark) == lines("bEtA", options=mark) == expected
    assert set(expected) <= set(run_command("read", google.doc_id, *mark).out["text"].split("\n"))
    assert lines("beta", options=("--link_addresses", *mark)) == [expected[0].replace("[[some_page]]", f"[some_page]({PAGE_URL})"), *expected[1:]]
    for options in ((), applied):
        assert lines("old NEW.", options=options) == ["Old new."]
        assert lines("beta", options=options) == [expected[0], expected[1], expected[3]]
        assert read("old beta", options=options)[:2] == (1, "")
    assert read("old new.", options=mark)[:2] == (1, "")
    assert lines("old beta.", options=exclude) == ["Old beta."] and read("new", options=exclude)[:2] == (1, "")


@pytest.mark.parametrize(
    ("words", "found"),
    [
        (["see some_page now"], "One"),
        (["PAGE now"], "One"),
        (["See SOME"], "One"),
        (["see [[some_page]] now"], "One"),
        (["see", "see some_page"], "One"),
        (["both some_page and some_page here"], "Two"),
        (["about some_page today"], "Heading"),
        (["row some_page x"], "Table"),
    ],
    ids=["around_the_name", "from_inside_it", "up_to_inside_it", "typed_with_brackets", "found_by_two_words", "over_two_names", "heading", "table_row"],
)
def test_words_match_without_the_double_brackets_around_a_docs_name(google, lines, some_page, words, found) -> None:
    table = google.table(["Name", "State"], ["LINK", "beta"])
    doc = google.add(
        *(google.text(HEADER), _heading(google, "Part"), google.text("See "), some_page, google.text(" now.\n")),
        *(google.text("Both "), some_page, google.text(" and "), some_page, google.text(" here.\n"), table),
        *(google.text("About "), some_page, _heading(google, " today"), google.text("Other.\n")),
    )
    doc.tokens[slice(*doc.find("LINK"))] = [*google.text("Row "), *some_page, *google.text(" x")]
    shown = {
        "One": ["# Part", "See [[some_page]] now."],
        "Two": ["# Part", "Both [[some_page]] and [[some_page]] here."],
        "Heading": ["# About [[some_page]] today"],
        "Table": ["# Part", "| Name | State |", "| Row [[some_page]] x | beta |"],
    }
    assert lines(*words) == shown[found]


def test_words_of_an_address_are_found_only_when_the_lines_show_it(google, read, lines, some_page) -> None:
    google.add(google.text(HEADER + "See "), some_page, google.text(" now.\n"))
    assert lines(PAGE, options=("--link_addresses",)) == [f"See [some_page]({PAGE_URL}) now."]
    exit_code, out, _ = read(PAGE)
    assert (exit_code, out) == (1, "")


def test_each_hit_stands_below_its_nearest_heading_which_comes_once(google, lines) -> None:
    google.add(
        google.text(HEADER + "Above beta.\n"),
        *(_heading(google, "One"), google.text("beta a\nother\nbeta b\n")),
        *(_heading(google, "Without"), google.text("other\n")),
        *(_heading(google, "Two"), google.text("beta c\n"), _heading(google, "Nested", 2), google.text("beta d\n")),
        *(_heading(google, "Without its own"), _heading(google, "Below it", 2), google.text("beta e\n")),
        *(_heading(google, "Beta heading"), google.text("beta f\n")),
        *(_heading(google, "Beta alone", 2), google.text("other\n")),
    )
    expected = ["Above beta.", "# One", "beta a", "beta b", "# Two", "beta c", "## Nested", "beta d", "## Below it", "beta e"]
    assert lines("beta") == [*expected, "# Beta heading", "beta f", "## Beta alone"]


def test_a_line_needs_one_of_several_words_and_comes_once(google, lines) -> None:
    google.add(google.text(HEADER), _heading(google, "Part"), google.text("only beta\nboth: gamma, beta\nneither\nonly gamma\n"))
    assert lines("beta", "gamma") == ["# Part", "only beta", "both: gamma, beta", "only gamma"]


@pytest.mark.parametrize(
    ("words", "rows"),
    [("row one", ["one"]), ("same", ["one", "three"]), ("Name", []), ("second paragraph", ["two"]), ("below a line break", ["four"])],
    ids=["one_row", "two_rows", "first_row", "second_paragraph_of_a_cell", "line_break_in_a_paragraph_of_a_cell"],
)
def test_a_table_row_is_one_line_below_the_tables_first_row(google, lines, words, rows) -> None:
    other = google.table(["Other", "Table"], ["x", "y"])
    rows_of_table = ["row one", "same"], ["row two", "a\nsecond paragraph"], ["row three", "same"], ["b\vbelow a line break", "row four"]
    table = google.table(["Name", "State"], *rows_of_table)
    google.add(google.text(HEADER), _heading(google, "Tables"), other, google.text("Between.\n"), table, google.text("End.\n"))
    shown = {
        "one": "| row one | same |",
        "two": "| row two | a second paragraph |",
        "three": "| row three | same |",
        "four": "| b below a line break | row four |",
    }
    assert lines(words) == ["# Tables", "| Name | State |", *(shown[row] for row in rows)]


@pytest.mark.parametrize("typed", [False, True], ids=["googles_own", "typed"])
def test_a_line_in_a_code_block_is_not_a_heading(google, lines, typed) -> None:
    start, end = ("```\n", "```\n") if typed else ("\ue907", "\ue907\n")
    code = google.text(f"{start}# install\nuv sync beta\n# run beta\n{end}After, beta.\n")
    google.add(google.text(HEADER), _heading(google, "Setup"), code, _heading(google, "Next"), google.text("Last beta.\n"))
    assert lines("beta") == ["# Setup", "uv sync beta", "# run beta", "After, beta.", "# Next", "Last beta."]


def test_a_heading_can_start_with_a_code_blocks_closing_edge(google, lines) -> None:
    code = google.text("\ue907# install\nuv sync beta\n\ue907")
    google.add(google.text(HEADER), _heading(google, "Setup"), code, _heading(google, "Next part", 2), google.text("Last beta.\n"))
    assert lines("beta") == ["# Setup", "uv sync beta", "## Next part", "Last beta."]
    assert lines("beta", options=("--section", "Next")) == ["## Next part", "Last beta."]


def test_only_the_given_section_or_tab_is_searched(google, lines) -> None:
    one = [_heading(google, "One"), google.text("beta a\n"), _heading(google, "Nested", 2), google.text("beta b\n")]
    doc = google.add(google.text(HEADER + "Above beta.\n"), *one, _heading(google, "Two"), google.text("beta c\n"))
    google.add_tab(doc, google.text("beta d\n"))
    assert lines("beta", options=("--section", "one")) == ["# One", "beta a", "## Nested", "beta b"]
    assert lines("beta", options=("--tab", "Second")) == ["beta d"]
    assert "beta d" not in lines("beta")


@pytest.mark.parametrize(
    ("words", "options"),
    [
        ([""], ()),
        (["beta", " \t"], ()),
        (["beta"], ("--tail-chars", "5")),
        *((["beta"], (option,)) for option in ("--outline-only", *NOT_FOR_TEXT)),
        *(([], ("--format", "text", option)) for option in NOT_FOR_TEXT),
    ],
    ids=["empty", "one_only_whitespace", "tail_chars", "--outline-only", *NOT_FOR_TEXT, *(f"format_text{option}" for option in NOT_FOR_TEXT)],
)
def test_wrong_usage_asks_google_nothing(google, read, capsys, words, options) -> None:
    google.add(google.text(HEADER + "Some beta.\n"))
    with pytest.raises(SystemExit) as wrong_usage:
        read(*words, options=options)
    out, err = capsys.readouterr()
    assert wrong_usage.value.code == 2 and out == "" and "usage:" in err and google.requests_received == 0, (out, err)


ALL_WITH_ALPHA = ["# One", "An alpha.", "# Two", "More alpha."]
GUESSED = {  # what is typed after read -> the lines that it prints, or None for wrong usage
    "DOC --lines_with --format": ["# One", "Use --format."],
    "DOC --lines_with -i alpha": ALL_WITH_ALPHA,
    "DOC --lines_with -i": ["# One", "Use -i.", "# Two", "More -i."],
    "DOC --lines_with -i --section Two": ["# Two", "More -i."],
    "DOC --lines_with alpha beta --section One": ["# One", "An alpha.", "A beta."],
    "DOC --lines_with alpha beta --lines_with gamma": ["# One", "An alpha.", "A beta.", "A gamma.", "# Two", "More alpha."],
    "--section One DOC --lines_with alpha beta": ["# One", "An alpha.", "A beta."],
    "--lines_with alpha DOC": ALL_WITH_ALPHA,
    "--lines_with -i alpha DOC": ALL_WITH_ALPHA,
    "--section One --lines_with alpha DOC": ["# One", "An alpha."],
    "--lines_with alpha beta DOC": None,
    "DOC --lines_with": None,
}


@pytest.mark.parametrize("typed", GUESSED)
def test_the_words_of_lines_with_can_be_typed_as_agents_guess(google, read_as_typed, capsys, typed) -> None:
    """tools__contract, section 1, Guessed arguments."""
    one = [_heading(google, "One"), google.text("An alpha.\nA beta.\nA gamma.\nUse --format.\nUse -i.\n")]
    google.add(google.text(HEADER), *one, _heading(google, "Two"), google.text("More alpha.\nMore -i.\nUse --section.\n"))
    arguments = [google.doc_id if part == "DOC" else part for part in typed.split()]
    if GUESSED[typed] is not None:
        assert _lines(*read_as_typed(*arguments)) == GUESSED[typed]
        return
    with pytest.raises(SystemExit) as wrong_usage:
        read_as_typed(*arguments)
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == ""


def test_nothing_found_and_a_doc_tab_or_section_that_is_not_there_are_told_apart_on_stderr(google, read) -> None:
    google.add(google.text(HEADER + "Some beta.\n"))
    for missing, run in (
        ("no such words", lambda: read("no such words")),
        (r"document.*(404|not.found)", lambda: read("beta", doc_id="MissingDoc_0123456789_abcdefghijklmnopqrs")),
        (r"\btab\b.*Missing one|Missing one.*\btab\b", lambda: read("beta", options=("--tab", "Missing one"))),
        ("Missing part", lambda: read("beta", options=("--section", "Missing part"))),
    ):
        exit_code, out, err = run()
        assert (exit_code, out) == (1, "") and re.search(missing, err, re.IGNORECASE), (missing, out, err)


def test_words_that_are_only_outside_the_given_section_are_not_found_there(google, read) -> None:
    google.add(google.text(HEADER), _heading(google, "First part"), google.text("Other.\n"), _heading(google, "Second part"), google.text("Some beta.\n"))
    exit_code, out, err = read("beta", options=("--section", "First part"))
    assert (exit_code, out) == (1, "") and "First part" in err, (out, err)


@pytest.mark.parametrize("words", ["", " "], ids=["empty", "only_whitespace"])
def test_a_section_without_words_is_an_error(google, read, words) -> None:
    google.add(_heading(google, "First part"), google.text("Some beta.\n"))
    exit_code, out, err = read("beta", options=("--section", words))
    assert (exit_code, out) == (2, "") and err.strip(), (out, err)


def test_when_google_fails_it_is_an_error(google, read) -> None:
    google.add(google.text(HEADER + "Some beta.\n"))
    google.read_failure = 503
    exit_code, out, err = read("beta")
    assert (exit_code, out) == (2, "") and "503" in err, (out, err)


def test_the_mcp_tool_does_not_have_it(google) -> None:
    tools = asyncio.run(sys.modules["nn_gdocs.nn_gdocs_mcp_server"].mcp.list_tools())
    (tool,) = [tool for tool in tools if tool.name == "gdocs_read"]
    assert "tail_chars" in tool.model_dump_json() and "lines_with" not in tool.model_dump_json()


def test_the_words_of_a_chip_find_its_line(google, lines) -> None:
    table = google.table(["Name", "Due"], ["alpha", "on X"])
    place = next(i for i, token in enumerate(table) if token.get("unit") == "X")
    table[place : place + 1] = google.chip("dateElement", "Jan 5")
    google.add(google.text(HEADER), _heading(google, "Part"), google.text("Due "), google.chip("dateElement", "Jan 5"), google.text(".\nJan 6.\n"), table)
    expected = ["# Part", "Due <chip: Jan 5>."]
    assert lines("jan 5") == [*expected, "| Name | Due |", "| alpha | on <chip: Jan 5> |"]
    assert lines("due <chip: jan") == expected


# --format json and --format text.


@pytest.fixture
def plan(google, monkeypatch) -> object:
    """A #suggest doc in the NN folder, with a comment that waits for an agent."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    doc = google.add(
        *(google.text("Owner: x · #suggest\n"), _heading(google, "Part one"), google.text("Some beta.\nOther.\n")),
        *(google.table(["Name", "State"], ["row beta", "x"]), _heading(google, "Beta part"), google.table(["Beta", "State"], ["beta", "y"])),
        google.text("The end.\n"),
        title="some_plan",
    )
    doc.drive = {"parents": [google.nn_folder_id]}
    doc.comment_on("Other", "comment.a", "The user")
    return doc


def test_the_plain_form_names_the_way_to_json_before_its_first_line(google, plan, read) -> None:
    both = io.StringIO()
    with contextlib.redirect_stdout(both), contextlib.redirect_stderr(both):
        read("beta")
    hint, *printed = both.getvalue().splitlines()
    assert "--format json" in hint and printed[0] == "# Part one", both.getvalue()
    _, out, err = read("beta")
    assert out.splitlines() == printed and err == f"{hint}\n", (out, err)
    exit_code, out, err = read("no such words")
    assert (exit_code, out) == (1, "") and err.count("--format json") == 1, err
    google.read_failure = 503
    exit_code, out, err = read("beta")
    assert (exit_code, out) == (2, "") and "--format json" not in err, err


def test_format_json_gives_the_lines_that_were_found(google, plan, read, run_command) -> None:
    def read_as_json(doc: str, *options: str):
        return run_command("read", doc, "--lines_with", "beta", "--format", "json", *options)

    fields = {"output_state", "document_id", "title", "tab_id", "lines", "text"}
    result = read_as_json(google.doc_id)
    assert (result.state, result.exit_code, result.out.keys()) == ("ok", 0, fields), result
    assert (result.out["document_id"], result.out["title"], result.out["tab_id"]) == (google.doc_id, "some_plan", "t.0")
    assert result.out["lines"] == ["Some beta.", "| row beta | x |", "# Beta part", "| Beta | State |", "| beta | y |"]
    assert f"{result.out['text']}\n" == read("beta")[1] and "--format json" not in result.stderr, result

    result = read_as_json("some_plan", "--section", "Part one")
    assert result.exit_code == 0 and result.out.keys() == fields | {"section", "resolved_from_title"}, result
    assert result.out["resolved_from_title"] == "some_plan" and result.out["lines"] == ["Some beta.", "| row beta | x |"], result

    assert run_command("read", google.doc_id, "--lines_with", "no such words", "--format", "json").state == "not_found"
    assert read_as_json(google.doc_id, "--tab", "Missing one").state == "not_found"
    google.read_failure = 403
    assert read_as_json(google.doc_id).state == "error"


@pytest.mark.parametrize(
    "options", [(), ("--section", "Part one"), ("--tail-chars", "5"), ("--outline-only",)], ids=["whole_doc", "section", "tail_chars", "outline"]
)
def test_format_text_prints_the_text_or_the_outline_and_one_line_break(google, plan, read, run_command, options) -> None:
    for end in ("", "\n"):
        plan.tokens.extend(google.text(end))
        shown = run_command("read", google.doc_id, *options).out
        text = "\n".join(shown["outline"]) if "--outline-only" in options else shown["text"]
        exit_code, out, err = read(options=("--format", "text", *options))
        assert (exit_code, out) == (0, f"{text}\n"), (out, err)
        (line,) = err.splitlines()
        assert "#suggest" in line and re.findall(r"\d+", line) == ["1"], err


def test_format_text_says_on_stderr_what_stdout_leaves_out(google, read, run_command) -> None:
    google.add(google.text(HEADER + "Text"), google.text(" more", inserted_by="suggest.a"), google.text(".\n")).hides_revision = True
    options = ("--pending_suggestions", "apply")
    warnings = run_command("read", google.doc_id, *options).out["warnings"]
    exit_code, _, err = read(options=("--format", "text", *options))
    assert exit_code == 0 and warnings and all(warning in err for warning in warnings), (warnings, err)
    (line,) = [line for line in err.splitlines() if "#edit" in line]
    assert not re.search(r"\d", line), err
    exit_code, out, err = read(options=("--format", "text", "--outline-only"))
    assert (exit_code, out) == (0, "") and "#edit" in err, (out, err)  # the doc has no headings
    exit_code, out, err = read(options=("--format", "text", "--section", "Missing part"))
    assert (exit_code, out) == (1, "") and "Missing part" in err, (out, err)
    google.read_failure = 403
    exit_code, out, err = read(options=("--format", "text"))
    assert (exit_code, out) == (2, "") and "403" in err, (out, err)
