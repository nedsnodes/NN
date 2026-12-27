"""tools__contract, section 8: the exact form in which read marks pending text, because other programs parse it, and smart chips.

The marks of a plain pending insertion and deletion are tested in nn_gdocs_threads_and_docs__test.py, and that of a
suggested link with a web address in nn_gdocs_names_of_docs__test.py: test_a_read_shows_a_link_that_is_only_suggested_on_text_that_was_there."""

from __future__ import annotations

import json

import pytest

HEADER = "Owner: x · #edit\n"
URL = "https://example.com/"
PAGE = "PageDoc_0123456789_abcdefghijklmnopqrstuvw"
PAGE_URL = f"https://docs.google.com/document/d/{PAGE}/edit"


@pytest.fixture
def read(google, run_command, run_mcp_tool, monkeypatch):
    """Read a doc made of these parts, in an NN folder that also holds the doc some_page, with the command and the MCP tool.

    Gives the text below the header."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("Text.\n"), doc_id=PAGE, title="some_page").drive = {"parents": [google.nn_folder_id]}

    def run(*parts) -> str:
        doc = google.add(google.text(HEADER), *(google.text(part) if isinstance(part, str) else part for part in parts))
        doc.add_thread("suggestion", "suggest.a", "The user")
        text = run_command("read", google.doc_id).out["text"]
        assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)["text"] == text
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
    out = run_command("read", google.doc_id).out
    assert out["text"] == f"{HEADER}Due [+SUGGESTED_INS:<chip: Jan 5>], then ask [-SUGGESTED_DEL:<chip: Ann Lee>] now."
    assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)["text"] == out["text"]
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


# read --pending_suggestions apply.

APPLY = ("--pending_suggestions", "apply")
AS_ACCEPTED = {"text", "text_truncated_from", "header_before_first_hr", "links", "code_blocks", "outline"}


def _add_doc_with_changes(google, *, pending: bool) -> None:
    """Add a doc with suggested changes in every part that a read gives, or the same doc as it is once they are accepted."""

    def change(old: str, new: str) -> list[dict]:
        gone = google.text(old, deleted_by="suggest.a") if pending else []
        return [*gone, *google.text(new, inserted_by="suggest.b" if pending else None)]

    site = _restyled(google.text("site"), {"link": {"url": URL}}) if pending else google.text("site", link=URL)
    new_heading = google.text("New heading\n", style=None if pending else "HEADING_2")
    if pending:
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
    google.add_tab(doc, google.text("Other"), google.text(" text", inserted_by="suggest.other_tab" if pending else None), google.text(".\n"))
    if pending:
        for name in ("a", "b", "c", "other_tab"):
            doc.add_thread("suggestion", f"suggest.{name}", "The user")
        doc.comment_on(" today", "comment.a", "The user")


@pytest.mark.parametrize(
    "options",
    [(), ("--outline-only",), ("--section", "Part two"), ("--tail-chars", "25"), ("--include-links", "--include-comments"), ("--tab", "Second")],
    ids=lambda options: options[0] if options else "whole",
)
def test_a_read_with_the_suggestions_applied_gives_the_text_as_accepted_and_all_else_as_it_is(google, run_command, options) -> None:
    _add_doc_with_changes(google, pending=True)
    applied = run_command("read", google.doc_id, *options, *APPLY).out
    google.docs[google.doc_id].hides_revision = True
    unsure = run_command("read", google.doc_id, *options, *APPLY).out
    google.docs[google.doc_id].hides_revision = False
    unchanged = run_command("read", google.doc_id, *(("--section", "Part") if "--section" in options else options)).out
    _add_doc_with_changes(google, pending=False)
    accepted = run_command("read", google.doc_id, *options).out
    without_any = run_command("read", google.doc_id, *options, *APPLY).out

    ids = ["suggest.other_tab"] if "--tab" in options else ["suggest.a", "suggest.b", "suggest.c"]
    expected = unchanged | {name: value for name, value in accepted.items() if name in AS_ACCEPTED} | {"applied_suggestion_ids": ids}
    if "suggestions" in unchanged:
        expected["suggestions"] = []
    if "counts" in unchanged:
        expected["counts"] = unchanged["counts"] | {"inline_suggestion_ranges": 0}
    if "section" in unchanged:
        expected["section"] = accepted["section"]
    assert not applied.pop("warnings", []) and not without_any.pop("warnings", [])
    assert applied | {"applied_suggestion_ids": sorted(applied["applied_suggestion_ids"])} == expected
    assert without_any == accepted | {"applied_suggestion_ids": []}
    # Without a revision ID, nobody can tell whether all parts are from one version. Only then a warning says so.
    assert unsure["output_state"] == "ok" and unsure["warnings"] and all(isinstance(warning, str) for warning in unsure["warnings"]), unsure
    assert {name: unsure.get(name) for name in AS_ACCEPTED} == {name: applied.get(name) for name in AS_ACCEPTED}
    assert options or applied["text"].endswith("# Part two 😀\nFirst, then.\nRun uv run now\n\nSee the [site](https://example.com/).\n## New heading\nEnd.")


@pytest.mark.parametrize("changes", ["once", "each_time"])
def test_a_read_with_the_suggestions_applied_never_mixes_two_versions_of_the_doc(google, run_command, changes) -> None:
    _add_doc_with_changes(google, pending=True)
    doc = google.docs[google.doc_id]

    def someone_changes_the_doc() -> None:
        if changes == "once":
            google.after_read = None
        doc.someone_inserts("End.", "Newer. ")
        doc.someone_replies("comment.a", "A newer reply.")

    google.after_read = someone_changes_the_doc
    result = run_command("read", google.doc_id, *APPLY)
    if changes == "each_time":
        assert result.state == "conflict" and "text" not in result.out, result
        return
    assert result.state == "ok" and result.out["text"].endswith("\nNewer. End."), result
    assert [reply["content"] for reply in result.out["comments"][0]["replies"]] == ["A newer reply."]
    assert result.out["revision_id"] == doc.revision_id
