"""tools__contract, section 8: the exact form in which read marks pending text, because other programs parse it, and smart chips.

The marks of a plain pending insertion and deletion are tested in nn_gdocs_threads_and_docs__test.py, and that of a
suggested link with a web address in nn_gdocs_names_of_docs__test.py: test_a_read_shows_a_link_that_is_only_suggested_on_text_that_was_there."""

from __future__ import annotations

import json
import re
import sys

import pytest

HEADER = "Owner: x · #edit\n"
URL = "https://example.com/"
PAGE = "PageDoc_0123456789_abcdefghijklmnopqrstuvw"
PAGE_URL = f"https://docs.google.com/document/d/{PAGE}/edit"
APPLY, MARK, EXCLUDE = (("--pending_suggestions", how) for how in ("apply", "mark", "exclude"))


@pytest.fixture
def read(google, run_command, run_mcp_tool, monkeypatch):
    """Read a doc made of these parts, in an NN folder that also holds the doc some_page, with the command and the MCP tool.

    Gives the text below the header."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("Text.\n"), doc_id=PAGE, title="some_page").drive = {"parents": [google.nn_folder_id]}

    def run(*parts) -> str:
        doc = google.add(google.text(HEADER), *(google.text(part) if isinstance(part, str) else part for part in parts))
        doc.add_thread("suggestion", "suggest.a", "The user")
        text = run_command("read", google.doc_id, *MARK).out["text"]
        assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, pending_suggestions="mark")["text"] == text
        assert text.startswith(HEADER), text
        return text.removeprefix(HEADER)

    return run


def _restyled(tokens: list[dict], new_style: dict) -> list[dict]:
    return [token | {"style_changes": {"suggest.a": new_style}} for token in tokens]


@pytest.mark.parametrize(
    ("words", "old", "new", "mark"),
    [
        ("some_page", {}, {"link": {"url": PAGE_URL}}, "[+SUGGESTED_LINK:[[some_page]]]"),
        ("this", {}, {"link": {"heading": {"id": "h.a", "tabId": "t.0"}}}, "[+SUGGESTED_LINK:this]"),
        ("this", {"link": {"url": URL}}, {}, "[-SUGGESTED_LINK:this]"),
        ("this", {}, {"bold": True}, "this"),
    ],
    ids=["nn_doc", "heading", "link_taken_off", "bold"],
)
def test_a_suggested_link_is_marked_and_another_format_is_not(google, read, words, old, new, mark) -> None:
    tokens = [token | {"text_style": old} for token in google.text(words)]
    assert read("See ", _restyled(tokens, new), " now.\n") == f"See {mark} now."


def test_a_pending_line_break_stands_behind_the_mark(google, read) -> None:
    text = read("One", google.text(" new\n", inserted_by="suggest.a"), "Two", google.text(" gone\n", deleted_by="suggest.a"), "Three.\n")
    assert text == "One[+SUGGESTED_INS: new]\nTwo[-SUGGESTED_DEL: gone]\nThree."


def test_text_that_is_both_suggested_and_pending_deletion_has_the_mark_of_a_deletion(google, read) -> None:
    assert read("One ", google.text("both", inserted_by="suggest.b", deleted_by="suggest.a"), " two.\n") == "One [-SUGGESTED_DEL:both] two."


@pytest.mark.parametrize(
    ("chip", "before", "after", "bullet", "line"),
    [
        (("dateElement", "Jan 5"), "Due ", ", then.\n", False, "Due <chip: Jan 5>, then."),
        (("person", "Ann Lee"), "", " asks.\n", False, "<chip: Ann Lee> asks."),
        (("email", "ann@example.com"), "Ask ", "\n", False, "Ask <chip: ann@example.com>"),
        (("richLink", "The plan"), "See ", " first.\n", True, "- See <chip: The plan> first."),
        (("dropdown", "Done"), "", "\n", False, "<chip: Done>"),
    ],
    ids=["date_in_the_middle", "person_at_the_start", "person_without_a_name_at_the_end", "file_in_a_list_item", "dropdown_alone"],
)
def test_a_chip_shows_its_words_at_its_place(google, read, chip, before, after, bullet, line) -> None:
    assert read("Above.\n", before, google.chip(*chip), google.text(after, bullet=bullet), "End.\n") == f"Above.\n{line}\nEnd."


def test_a_chip_that_is_only_suggested_or_pending_deletion_has_the_marks_of_pending_text(google, run_command, run_mcp_tool) -> None:
    added = google.chip("dateElement", "Jan 5", inserted_by="suggest.a")
    gone = google.chip("person", "Ann Lee", deleted_by="suggest.b")
    doc = google.add(google.text(HEADER + "Due "), added, google.text(", then ask "), gone, google.text(" now.\n"))
    for name in ("suggest.a", "suggest.b"):
        doc.add_thread("suggestion", name, "The user")
    out = run_command("read", google.doc_id, *MARK).out
    assert out["text"] == f"{HEADER}Due [+SUGGESTED_INS:<chip: Jan 5>], then ask [-SUGGESTED_DEL:<chip: Ann Lee>] now."
    assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, pending_suggestions="mark")["text"] == out["text"]
    assert all(name in json.dumps(out["suggestions"]) for name in ("suggest.a", "suggest.b")), out


def test_chips_show_in_a_table_and_with_section_too(google, read, run_command, run_mcp_tool) -> None:
    table = google.table(["Name", "Due"], ["alpha", "on X"])
    place = next(i for i, token in enumerate(table) if token.get("unit") == "X")
    table[place : place + 1] = google.chip("dateElement", "Jan 5")
    text = read("Above.\n", google.text("Part\n", style="HEADING_1"), google.chip("dropdown", "Done"), google.chip("person", "Ann Lee"), "\n", table, "End.\n")
    part = "# Part\n<chip: Done><chip: Ann Lee>\n"
    assert part in text and "| alpha | on <chip: Jan 5> |" in text, text
    from_mcp = run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, section="Part")["text"]
    assert run_command("read", google.doc_id, "--section", "Part").out["text"] == from_mcp
    assert from_mcp.startswith(part) and "| alpha | on <chip: Jan 5> |" in from_mcp, from_mcp


def test_the_places_of_code_blocks_count_the_chips_above_them(google, run_command, run_mcp_tool) -> None:
    google.add(google.text(HEADER + "Due "), google.chip("dateElement", "Jan 5"), google.text(".\n\ue907uv sync\nls\n\ue907\nEnd.\n"))
    for out in (run_command("read", google.doc_id).out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)):
        assert "Due <chip: Jan 5>." in out["text"], out
        assert [out["text"][start:end] for start, end in out["code_blocks"]] == ["uv sync\nls\n"], out


# read --pending_suggestions apply and exclude, and which of them is the default.

WITHOUT_SUGGESTIONS = {"text", "text_truncated_from", "header_before_first_hr", "links", "code_blocks", "outline"}
OPEN_TO_ANYONE = {"permissionIds": ["01234567890123456789", "anyoneWithLink"]}


def _add_doc_with_changes(google, how: str = "mark", drive: dict | None = None):
    """Add a doc with suggested changes in every part that a read gives, or the same doc once they are all accepted (apply) or rejected (exclude)."""

    def change(old: str, new: str) -> list[dict]:
        if how == "mark":
            return [*google.text(old, deleted_by="suggest.a"), *google.text(new, inserted_by="suggest.b")]
        return google.text(new if how == "apply" else old)

    is_pending = how == "mark"
    site = _restyled(google.text("site"), {"link": {"url": URL}}) if is_pending else google.text("site", link=URL if how == "apply" else None)
    new_heading = google.text("New heading\n", style="HEADING_2" if how == "apply" else None)
    if is_pending:
        new_heading[-1]["paragraph_changes"] = {"suggest.c": {"bullet": None, "paragraph_style": {"namedStyleType": "HEADING_2"}}}
    doc = google.add(
        *(google.text("Owner: "), change("x", "new_owner"), google.text(" · "), change("#edit", "#suggest"), google.text("\n"), google.horizontal_line()),
        *(
            google.text("\nPart "),
            change("one", "two 😀"),
            google.text("\n", style="HEADING_1"),
            google.text("First,"),
            change("\n", ""),
            google.text(" then.\n"),
        ),
        *(
            google.text("Run \ue907uv "),
            change("sync", "run"),
            google.text(" now\n\ue907\nSee the "),
            site,
            change(" today", ""),
            google.text(".\n"),
            new_heading,
        ),
        google.text("End.\n"),
    )
    google.add_tab(
        doc, google.text("Other"), change("", " text") if how != "mark" else google.text(" text", inserted_by="suggest.other_tab"), google.text(".\n")
    )
    doc.drive = drive or {}
    if is_pending:
        for name in ("a", "b", "c", "other_tab"):
            doc.add_thread("suggestion", f"suggest.{name}", "The user")
        doc.comment_on(" today", "comment.a", "The user")
    return doc


@pytest.mark.parametrize(
    ("how", "options"),
    [
        ("apply", ()),
        ("apply", ("--outline-only",)),
        ("apply", ("--section", "PART")),
        ("apply", ("--tail-chars", "25")),
        ("apply", ("--include-links", "--include-comments")),
        ("apply", ("--tab", "Second")),
        ("exclude", ()),
        ("exclude", ("--section", "PART")),  # the heading has other words then
    ],
    ids=lambda value: value if isinstance(value, str) else (value or ["whole"])[0],
)
def test_a_read_applies_the_suggestions_or_leaves_them_out_and_gives_all_else_as_it_is(google, run_command, options, how) -> None:
    """Without --pending_suggestions, a read applies them, but it leaves them out in a doc that anyone with its link can open."""

    def read(way: str | None, part: str | None = None) -> dict:
        part = part or {"apply": "Part two", "exclude": "Part one"}.get(way or how, "Part")
        words = [part if option == "PART" else option for option in options]
        out = run_command("read", google.doc_id, *words, *(("--pending_suggestions", way) if way else ())).out
        return out | ({"applied_suggestion_ids": sorted(out["applied_suggestion_ids"])} if "applied_suggestion_ids" in out else {})

    drive = OPEN_TO_ANYONE if how == "exclude" else None
    doc = _add_doc_with_changes(google, drive=drive)
    shown, by_default, marked = read(how), read(None), read("mark")
    doc.hides_revision = True
    unsure = [read(how), read(None)]
    _add_doc_with_changes(google, how, drive)
    clean, without_any = read("mark", "Part two" if how == "apply" else "Part one"), read(how)

    assert by_default == shown
    assert shown.pop("pending_suggestions_note") and not any("pending_suggestions_note" in out for out in (marked, clean, without_any))
    ids = ["suggest.other_tab"] if "--tab" in options else ["suggest.a", "suggest.b", "suggest.c"]
    expected = marked | {name: value for name, value in clean.items() if name in WITHOUT_SUGGESTIONS}
    expected["applied_suggestion_ids"] = ids if how == "apply" else []
    if "suggestions" in marked:
        expected["suggestions"] = []
    if "counts" in marked:
        expected["counts"] = marked["counts"] | {"inline_suggestion_ranges": 0}
    if "section" in marked:
        expected["section"] = clean["section"]
    assert not shown.pop("warnings", []) and not without_any.pop("warnings", []) and "applied_suggestion_ids" not in marked
    assert shown == expected
    assert without_any == clean | {"applied_suggestion_ids": []}
    # Without a revision ID, nobody can tell whether all parts are from one version. Only then a warning says so.
    for out in unsure:
        assert out["output_state"] == "ok" and out["warnings"] and all(isinstance(warning, str) for warning in out["warnings"]), out
        assert {name: out.get(name) for name in WITHOUT_SUGGESTIONS} == {name: shown.get(name) for name in WITHOUT_SUGGESTIONS}
    texts = {
        "apply": "# Part two 😀\nFirst, then.\nRun uv run now\n\nSee the [site](https://example.com/).\n## New heading\nEnd.",
        "exclude": "# Part one\nFirst,\n then.\nRun uv sync now\n\nSee the site today.\nNew heading\nEnd.",
    }
    assert options or shown["text"].endswith(texts[how])


@pytest.mark.parametrize("how", ["apply", "exclude"])
def test_the_mcp_tool_applies_the_suggestions_or_leaves_them_out_as_the_command_does(google, run_command, run_mcp_tool, how) -> None:
    _add_doc_with_changes(google, drive=OPEN_TO_ANYONE if how == "exclude" else None)
    by_default = run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)
    assert by_default == run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, pending_suggestions=how)
    assert by_default["text"] == run_command("read", google.doc_id, "--pending_suggestions", how).out["text"]
    assert 'pending_suggestions="mark"' in by_default["pending_suggestions_note"], by_default


SHARINGS = {
    "anyone_with_the_link_can_comment": ("anyoneWithLink", "commenter"),
    "anyone_with_the_link_can_edit": ("anyoneWithLink", "writer"),
    "public_on_the_web": ("anyone", "reader"),
    "drive_does_not_say": None,
}


@pytest.mark.parametrize("sharing", SHARINGS.values(), ids=SHARINGS)
def test_a_strangers_suggestion_is_no_text_of_a_doc_that_anyone_can_open(google, run_command, run_mcp_tool, sharing) -> None:
    stranger = {"inserted_by": "suggest.a"}
    doc = google.add(
        google.text(HEADER + "Pay"),
        google.text(" STRANGER", **stranger),
        google.text(" STRANGER", link="https://example.com/STRANGER", **stranger),
        google.text(" Ann.\n"),
        google.text("STRANGER\n", style="HEADING_1", **stranger),
        google.text("End.\n"),
    )
    doc.add_thread("suggestion", "suggest.a", "A stranger")
    permissions = [{"id": sharing[0], "type": "anyone", "role": sharing[1]}] if sharing else None
    doc.drive = {"permissionIds": [sharing[0]] if sharing else None, "permissions": permissions}
    reads = {
        "default": [run_command("read", google.doc_id).out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, include_links=True)],
        **{
            how: [
                run_command("read", google.doc_id, "--pending_suggestions", how).out,
                run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, pending_suggestions=how),
            ]
            for how in ("apply", "mark")
        },
    }
    for out in reads["default"]:
        assert out["text"] == HEADER + "Pay Ann.\nEnd.", out
        assert "STRANGER" not in json.dumps([out.get("links"), out.get("outline"), out.get("header_before_first_hr")]), out
    assert all("\n# STRANGER\n" in out["text"] and "[+SUGGESTED" not in out["text"] for out in reads["apply"]), reads["apply"]
    assert all("[+SUGGESTED_INS: STRANGER]" in out["text"] for out in reads["mark"]), reads["mark"]


def test_the_suggestions_are_applied_when_drive_gives_no_answer(google, run_command) -> None:
    _add_doc_with_changes(google)
    google.properties_failure, google.drive_failures = 503, {(google.doc_id, "file"): 503}
    out = run_command("read", google.doc_id).out
    assert out["output_state"] == "ok" and "# Part two 😀\n" in out["text"] and "SUGGESTED" not in out["text"], out


def test_a_note_says_how_many_suggestions_a_read_applied_or_left_out(google, run_command, capsys) -> None:
    doc = google.add(
        google.text(HEADER + "One"), google.text(" two", inserted_by="suggest.a"), google.text(" three", deleted_by="suggest.b"), google.text(".\n")
    )
    google.add_tab(doc, google.text("Other"), google.text(" text", inserted_by="suggest.c"), google.text(".\n"))
    google.add_tab(doc, google.text("Nothing.\n"), tab_id="t.third", title="Third")
    for name in "abc":
        doc.add_thread("suggestion", f"suggest.{name}", "The user")
    applied, left_out = (run_command("read", google.doc_id, *options).out["pending_suggestions_note"] for options in ((), EXCLUDE))
    assert applied != left_out and all("\n" not in note and "2" in re.findall(r"\d+", note) for note in (applied, left_out)), (applied, left_out)
    assert "--pending_suggestions mark" in applied and "--pending_suggestions mark" in left_out
    for options in (MARK, ("--tab", "Third")):
        assert "pending_suggestions_note" not in run_command("read", google.doc_id, *options).out
    for options in (("--lines_with", "one"), ("--format", "text")):
        for way, note in (((), applied), (EXCLUDE, left_out)):
            capsys.readouterr()
            assert sys.modules["nn_gdocs.nn_gdocs__cli"].run_nn_gdocs_cli(["--account", "claude", "read", google.doc_id, *options, *way]) == 0
            out, err = capsys.readouterr()
            assert note in err and "pending_suggestions" not in out, (out, err)


@pytest.mark.parametrize("changes", ["once", "each_time"])
@pytest.mark.parametrize(
    ("options", "drive", "how"),
    [(APPLY, None, "apply"), (EXCLUDE, None, "exclude"), ((), None, "apply"), ((), OPEN_TO_ANYONE, "exclude")],
    ids=["apply", "exclude", "default", "default_for_a_doc_that_anyone_can_open"],
)
def test_a_read_that_applies_the_suggestions_or_leaves_them_out_never_mixes_two_versions(google, run_command, changes, options, drive, how) -> None:
    doc = _add_doc_with_changes(google, drive=drive)

    def someone_changes_the_doc() -> None:
        if changes == "once":
            google.after_read = None
        doc.someone_inserts("End.", "Newer. ")
        doc.someone_replies("comment.a", "A newer reply.")

    google.after_read = someone_changes_the_doc
    result = run_command("read", google.doc_id, *options)
    if changes == "each_time" and options:
        assert result.state == "conflict" and "text" not in result.out, result
        return
    text = result.out["text"]
    assert result.state == "ok" and text.count("Newer. ") == len(result.out["comments"][0]["replies"]), result
    if changes == "each_time":  # nobody asked for a text without marks, so the marks are better than no text
        assert all(mark in text for mark in ("[-SUGGESTED_DEL:one]", "[+SUGGESTED_INS:two 😀]")) and result.out["warnings"], result
        assert "two 😀" not in text.replace("[+SUGGESTED_INS:two 😀]", "")
        return
    assert text.endswith("\nNewer. End.") and ("# Part two 😀\n" if how == "apply" else "# Part one\n") in text and "SUGGESTED" not in text, text
    assert result.out["revision_id"] == doc.revision_id


def test_asking_for_the_suggestions_gives_the_marks(google, run_command) -> None:
    _add_doc_with_changes(google)
    out = run_command("read", google.doc_id, "--include-suggestions").out
    assert "[+SUGGESTED_INS:two 😀]" in out["text"] and out["suggestions"] and "applied_suggestion_ids" not in out, out
    for options in (APPLY, EXCLUDE):
        with pytest.raises(SystemExit) as wrong_usage:
            run_command("read", google.doc_id, "--include-suggestions", *options)
        assert wrong_usage.value.code == 2
