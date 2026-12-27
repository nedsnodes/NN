"""tools__contract, section 4: doc_draft_save and doc_draft_apply."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nn_gdocs.doc_text_index import TextRange, paragraph_at
from nn_gdocs.google_docs_client import build_paragraph_kind_requests

HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"


@pytest.fixture
def draft(google, run_command, tmp_path):
    """Save the doc's draft; the result is its file."""

    def save(folder: str = "draft") -> Path:
        result = run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / folder))
        assert result.state == "ok", result
        return Path(result.out["draft"])

    return save


def _edit(file: Path, *changes: tuple[str, str]) -> None:
    text = file.read_text(encoding="utf-8")
    for old, new in changes:
        assert text.count(old) == 1, (old, text)
        text = text.replace(old, new)
    file.write_text(text, encoding="utf-8")


def _doc(google, header: str = HEADER):
    return google.add(
        google.text(header),
        google.text("First part\n", style="HEADING_2"),
        google.text("One two three four five six.\nSeven eight nine ten.\n"),
        google.text("an item\n", bullet=True),
        google.text("Before the table.\n"),
        google.table(["Name", "State"], ["alpha", "on"], ["beta", ""]),
        google.text("The last line.\n"),
    )


def test_the_draft_shows_marks_and_tables_and_leaves_suggestions_out(google, draft) -> None:
    google.add(
        google.text(HEADER),
        google.text("Part\n", style="HEADING_2"),
        google.text("Old"),
        google.text(" new", inserted_by="suggest.a"),
        google.text(" gone", deleted_by="suggest.b"),
        google.text(" end.\n"),
        google.text("item\n", bullet=True),
        google.table(["a|b", "c"], ["1", "2"]),
        google.text("Last.\n"),
    )
    assert draft().read_text() == HEADER + "## Part\nOld gone end.\n- item\n| a\\|b | c |\n| --- | --- |\n| 1 | 2 |\nLast.\n"


def test_ordinary_edits_of_every_kind_are_made(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(
        file,
        ("two", "2"),
        ("Seven eight nine ten.\n", "Seven eight nine ten.\n\n## Second part\n\nNew text.\n- a point\n"),
        ("- an item\n", "- an item\n- another item\n"),
        ("| alpha | on |\n", "| alpha | off |\n| gamma | on |\n"),
        ("| beta |  |", "| beta | on |"),
        ("The last line.\n", "The last line.\nThe very last.\n"),
    )
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.exit_code) == ("applied", 0), result
    assert doc.view().replace("\n\n", "\n") == doc.view(), doc.view()
    again = draft("again").read_text()
    assert again == file.read_text().replace("\n\n", "\n"), again


def test_only_the_changed_words_are_written(google, run_command, draft) -> None:
    doc = _doc(google, SUGGEST_HEADER)
    file = draft()
    _edit(file, ("two", "2"), ("nine", "9"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and result.out["write_mode"] == "SUGGEST", result
    assert "One two three" in doc.text(accepted=False) and "One 2 three" in doc.text(accepted=True)
    assert [c["op"] for c in result.out["changes"]] == ["replace", "replace"] and all(c["suggestion_ids"] for c in result.out["changes"])


def test_what_someone_typed_after_the_draft_was_saved_stays(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("two", "2"), ("nine", "9"), ("The last line.", "The final line."))
    doc.someone_inserts("One two", "The user's own new line.\n")
    doc.someone_inserts("four five", "really ")
    doc.someone_deletes("last ")
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.exit_code) == ("partly_applied", 1), result
    text = doc.text()
    assert "The user's own new line.\nOne 2 three really four five six.\nSeven eight 9 ten.\n" in text, text
    assert text.endswith("The line.\n"), text
    assert [c["yours"] for c in result.out["conflicts"]] and "someone changed" in result.reasons and "save a new draft" in result.reasons


@pytest.mark.parametrize("typed_at", ["One two", "two three", "Seven", "The last"])
def test_what_someone_types_during_the_write_stays(google, run_command, draft, typed_at) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("three", "3"), ("eight", "8"))

    def type_once() -> None:
        google.before_write = None
        doc.someone_inserts(typed_at, "three eight ")

    google.before_write = type_once
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied", result
    text = doc.text()
    assert "three eight " + typed_at.split()[0] in text, text
    assert " 3 four" in text and "Seven 8 nine" in text, text


def test_a_doc_that_keeps_changing_gets_nothing(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("three", "3"))
    google.before_write = lambda: doc.someone_inserts("Seven", "x ")
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.exit_code) == ("conflict", 1), result
    assert "two three" in doc.text() and "x x x Seven" in doc.text()


def test_words_with_a_pending_suggestion_are_left_and_reported(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "One two"), google.text(" and", inserted_by="suggest.a"), google.text(" three.\nFour five.\n"))
    file = draft()
    _edit(file, ("One two three.", "Another line altogether, with nothing of it."), ("five", "5"))
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.exit_code) == ("partly_applied", 1), result
    assert "Four 5." in doc.text() and "One two" in doc.text(), doc.text()
    assert "pending suggestion" in result.reasons


def test_a_new_table_below_a_table_is_reported_and_not_put_into_it(google, run_command, draft) -> None:
    _doc(google)
    file = draft()
    before = file.read_text()
    _edit(file, ("| beta |  |\n", "| beta |  |\n| gamma | on |\n\nA second table:\n| x | y |\n| --- | --- |\n| 1 | 2 |\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "partly_applied" and "A new table can't be added this way" in result.reasons, result
    assert draft("again").read_text() == before.replace("| beta |  |\n", "| beta |  |\n| gamma | on |\nA second table:\n")


def test_a_table_can_be_written_with_other_marks_and_any_empty_cell_filled(google, run_command, draft) -> None:
    google.add(google.text(HEADER), google.table(["", "State"], ["", "on"], ["a", ""], ["a", ""]), google.text("End.\n"))
    file = draft()
    text = file.read_text()
    new = text.replace("| --- | --- |", "|---|:--:|").replace("|  | State |", "| Name | State |").replace("|  | on |", "| z | on |")
    file.write_text(new[::-1].replace("a |  |"[::-1], "a | off |"[::-1], 1)[::-1])
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert draft("again").read_text() == HEADER + "| Name | State |\n| --- | --- |\n| z | on |\n| a |  |\n| a | off |\nEnd.\n"


@pytest.mark.parametrize("below", ["## Next\n", "- item\n", "[Page](https://example.com/a) explains.\n", ""], ids=["heading", "item", "link", "end"])
def test_text_between_a_table_and_what_is_below_it_can_be_rewritten(google, run_command, draft, below) -> None:
    parts = {"## Next\n": google.text("Next\n", style="HEADING_2"), "- item\n": google.text("item\n", bullet=True), "": []}
    link = [*google.text("Page", link="https://example.com/a"), *google.text(" explains.\n")]
    google.add(google.text(HEADER), google.table(["a", "b"]), google.text("TBD\n"), parts.get(below, link))
    file = draft()
    _edit(file, ("TBD\n", "The first of two whole new paragraphs.\nAnd here is the second, of other words.\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert draft("again").read_text().rstrip("\n") == file.read_text().rstrip("\n")


def test_words_that_look_like_a_list_item_are_changed_where_they_stand(google, run_command, draft) -> None:
    items = google.text("high priority first\nhigh again\n", bullet=True)
    google.add(google.text(HEADER + "Cost - high now, and so on.\nText.\n"), items, google.text("End.\n"))
    file = draft()
    _edit(file, ("Cost - high now", "Cost low now"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert draft("again").read_text() == file.read_text()


def test_a_link_whose_address_has_brackets_stays_a_link(google, run_command, draft) -> None:
    google.add(google.text(HEADER + "See "), google.text("Foo", link="https://example.com/Foo_(bar)"), google.text(" for more of this.\n"))
    file = draft()
    _edit(file, ("[Foo]", "[Food]"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert draft("again").read_text() == file.read_text()


@pytest.mark.parametrize("by", ["--tab", "title", "address"])
def test_a_draft_of_a_second_tab_changes_only_that_tab(google, run_command, tmp_path, by) -> None:
    doc = _doc(google)
    google.add_tab(doc, google.text("One two in the second tab.\n"))
    first = doc.text(0)
    where = (
        [google.doc_id, "--tab", "t.second" if by == "--tab" else "Second"]
        if by != "address"
        else [f"https://docs.google.com/document/d/{google.doc_id}/edit?tab=t.second"]
    )
    file = Path(run_command("doc_draft_save", *where, "--dir", str(tmp_path)).out["draft"])
    _edit(file, ("two", "2"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert doc.text(1) == "One 2 in the second tab.\n" and doc.text(0) == first


def test_the_mode_can_be_chosen(google, run_command, draft) -> None:
    doc = _doc(google, SUGGEST_HEADER)
    file = draft()
    _edit(file, ("two", "2"))
    assert run_command("doc_draft_apply", str(file), "--mode", "edit").out["write_mode"] == "EDIT"
    assert "One 2 three" in doc.text(accepted=False)


def test_what_can_not_be_done_is_reported_and_the_rest_is_done(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("two", "2"), ("| beta |  |\n", ""), ("Before the table.\n", "Before the table.\n| x | y |\n| --- | --- |\n| 1 | 2 |\nBetween.\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "partly_applied" and "One 2 three" in doc.text() and "Before the table.\nBetween.\n" in doc.text(), (result, doc.text())
    assert "A table row can't be deleted this way" in result.reasons and "A new table can't be added this way" in result.reasons


def test_a_heading_becomes_text_and_text_a_heading_or_an_item(google, run_command, draft) -> None:
    _doc(google)
    file = draft()
    _edit(file, ("## First part", "First part"), ("Seven", "### Seven"), ("- an item", "## an item"), ("Before the table.", "- Before the table."))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied", result
    assert draft("again").read_text() == file.read_text()


def test_links_are_added_and_taken_off(google, run_command, draft) -> None:
    google.add(google.text(HEADER + "See "), google.text("the page", link="https://example.com/a"), google.text(" and more words here for this.\n"))
    file = draft()
    assert "[the page](https://example.com/a)" in file.read_text()
    _edit(file, ("[the page](https://example.com/a)", "the page"), ("more words", "[more words](https://example.com/b)"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert draft("again").read_text() == file.read_text()


def test_comments_and_replies_beside_the_draft_are_posted(google, run_command, draft) -> None:
    doc = _doc(google)
    doc.add_thread("comment", "comment.user", "The user")
    file = draft()
    assert json.loads(file.with_suffix(".threads.json").read_text())["comments"][0]["commentId"] == "comment.user"
    changes = [{"op": "comment", "find": "nine", "text": "Why nine?"}, {"op": "reply", "comment_id": "comment.user", "text": "Done"}]
    file.with_suffix(".comments.json").write_text(json.dumps(changes))
    _edit(file, ("two", "2"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert len(doc.comments) == 2 and doc.comments[0]["replies"][0]["content"] == "Done" and "One 2" in doc.text()


def test_a_draft_is_applied_once_and_never_overwritten(google, run_command, draft, tmp_path) -> None:
    doc = _doc(google, SUGGEST_HEADER)
    file = draft()
    unchanged = run_command("doc_draft_apply", str(file))
    assert unchanged.state == "applied" and unchanged.out["changed"] is False and google.writes_received == 0, unchanged
    _edit(file, ("two", "2"))
    assert run_command("doc_draft_apply", str(file), "--dry-run").state == "applied" and google.writes_received == 0
    refused = run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / "draft"))
    assert (refused.state, refused.exit_code) == ("refused", 1) and "One 2 three" in file.read_text(), refused
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    before = doc.snapshot()
    again = run_command("doc_draft_apply", str(file))
    assert again.exit_code == 2 and "was sent already" in again.reasons and doc.snapshot() == before, again


def test_a_line_that_someone_removed_does_not_come_back_among_lines_like_it(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Also: the page on tools, by Ann.\nAlso: the page on names, by Bob.\nAlso: the page on tests, by Cy.\nEnd.\n"))
    file = draft()
    _edit(file, ("by Ann.\n", "by Ann.\nAlso: the page on docs, by Dee.\n"), ("names, by Bob", "good names, by Bob"))
    doc.someone_deletes("names, by Bob")
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "partly_applied" and result.out["conflicts"], result
    assert "Bob" not in doc.text() and "by Dee.\nAlso: the page on" in doc.text(), doc.text()


@pytest.mark.parametrize("below", ["Text below.\n", "## A heading\n", "- an item\n"])
@pytest.mark.parametrize("thing", ["horizontal_line", "picture", "picture after text"])
def test_new_lines_go_below_a_horizontal_line_or_a_picture_and_it_stays(google, run_command, draft, thing, below) -> None:
    style = {"## A": "HEADING_2"}.get(below[:4])
    things = google.horizontal_line() if thing == "horizontal_line" else [*google.picture(), *google.text("\n")]
    before = "See" if thing == "picture after text" else ""
    doc = google.add(
        google.text(HEADER + "Above.\n" + before), things, google.text(below.lstrip("#- "), style=style, bullet=below.startswith("-")), google.text("End.\n")
    )
    size = len(doc.tokens)
    file = draft()
    _edit(file, ("Above.\n" + before + "\n", "Above.\n" + before + "\nNew one.\nNew two.\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and len(doc.tokens) == size + len("New one.\nNew two.\n"), result
    assert draft("again").read_text() == file.read_text()


@pytest.mark.parametrize("thing", ["horizontal_line", "picture"])
def test_a_line_that_holds_something_the_draft_does_not_show_is_not_deleted(google, run_command, draft, thing) -> None:
    things = google.horizontal_line() if thing == "horizontal_line" else [*google.picture(), *google.text("\n")]
    doc = google.add(google.text(HEADER + "Above.\n"), things, google.text("Below.\nEnd.\n"))
    before = doc.snapshot()
    file = draft()
    _edit(file, ("Above.\n\n", "Above.\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "refused" and "holds something" in result.reasons and doc.snapshot() == before, result


@pytest.mark.parametrize("after", ["", "After.\n", "## Heading\n"], ids=["at the end", "above text", "above a heading"])
@pytest.mark.parametrize("new", ["\nA plain line.\n", "A plain line.\n", "\nA plain line.\nAnother.\n- item\nPlain again.\n"])
def test_a_line_without_a_mark_below_a_list_is_plain_text(google, run_command, draft, new, after) -> None:
    google.add(google.text(HEADER), google.text("one\ntwo\n", bullet=True), google.text(after.lstrip("# "), style="HEADING_2" if "#" in after else None))
    file = draft()
    _edit(file, ("- two\n", "- two\n" + new))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert draft("again").read_text() == file.read_text().replace("\n\n", "\n")


def test_words_at_the_end_of_the_last_line_and_a_line_below_it_are_both_added(google, run_command, draft) -> None:
    _doc(google)
    file = draft()
    _edit(file, ("The last line.\n", "The last line. More words.\nAnd a line.\n- and an item\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert draft("again").read_text() == file.read_text()


def test_the_text_is_printed_only_when_asked_for(google, run_command, tmp_path) -> None:
    _doc(google)
    assert "text" not in run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / "a")).out
    shown = run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / "b"), "--with_text").out
    assert shown["text"] == Path(shown["draft"]).read_text(encoding="utf-8")


def test_comments_left_from_an_earlier_draft_are_not_posted_again(google, run_command, draft, tmp_path) -> None:
    _doc(google)
    file = draft()
    file.with_suffix(".comments.json").write_text("[]")
    file.unlink()
    file.with_suffix(".base.json").unlink()
    refused = run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / "draft"))
    assert (refused.state, refused.exit_code) == ("refused", 1) and "comments.json" in refused.reasons, refused


@pytest.mark.parametrize("text", ["New.\\n", "New"])
def test_insert_before_puts_text_in_front_of_what_it_finds(google, run_mcp_tool, text) -> None:
    text = text.replace("\\n", "\n")
    doc = google.add(google.text(HEADER + "Above.\n"), google.text("Heading\n", style="HEADING_2"), google.text("End.\n"))
    change = {"op": "insert_before", "find": "Heading", "text": text}
    assert run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])["output_state"] == "applied"
    expected = [("text", "New."), ("h2", "Heading")] if text.endswith("\n") else [("h2", "NewHeading")]
    assert doc.lines()[2:-1] == expected, doc.lines()


def test_a_draft_goes_back_to_its_tab_when_the_tabs_are_moved(google, run_command, draft) -> None:
    doc = _doc(google)
    google.add_tab(doc, google.text("One two in the second tab.\n"))
    file = draft()
    _edit(file, ("two", "2"))
    doc.tabs.reverse()
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert doc.text(0) == "One two in the second tab.\n" and "One 2 three" in doc.text(1)


def test_a_header_that_someone_changes_between_the_two_writes_is_left(google, run_command, draft) -> None:
    doc = google.add(google.text("Owner: Bob · #suggest\nOne two three.\n"))
    file = draft()
    _edit(file, ("Bob", "Jane"), ("two", "2"))
    google.after_write = lambda: doc.someone_inserts(" · #suggest", "by") if google.writes_received == 1 else None
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "partly_applied" and "Bobby" in doc.text() and "Jane" not in doc.text(), (result, doc.text())
    assert "One 2 three" in doc.text(accepted=True)


def test_words_between_two_changed_ones_are_not_touched(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "one important three.\n"))
    doc.comment_on("important", "comment.user", "The user")
    file = draft()
    _edit(file, ("one important three", "1 important 3"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and len(result.out["changes"]) == 2 and "1 important 3" in doc.text(), result


def test_a_removed_heading_does_not_come_back_as_text(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("## First part", "First part"))
    doc.someone_deletes("First part\n")
    result = run_command("doc_draft_apply", str(file))
    assert "First part" not in doc.text() and result.out["conflicts"], result


@pytest.mark.parametrize("gone", ["B\n", "A\nB\n", "- item\nA\nB\n"])
def test_the_last_lines_can_be_deleted(google, run_command, draft, gone) -> None:
    google.add(google.text(HEADER), google.text("Part\n", style="HEADING_2"), google.text("item\n", bullet=True), google.text("A\nB\n"))
    file = draft()
    _edit(file, (gone, ""))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    # Where the last kept line has another style, Google's last line break stays as an empty line.
    assert draft("again").read_text() in (file.read_text(), file.read_text() + "\n")


def test_an_empty_doc_can_be_filled_and_headings_at_the_top_changed(google, run_command, draft) -> None:
    google.add(google.text("\n"))
    file = draft()
    file.write_text("# Title\nText.\n- item\n")
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    again = draft("again")
    assert again.read_text().rstrip("\n") == "# Title\nText.\n- item"
    again.write_text("Title\n## Text.\n- item\n")
    assert run_command("doc_draft_apply", str(again)).state == "applied"
    assert draft("third").read_text().rstrip("\n") == "Title\n## Text.\n- item"


def test_empty_lines_are_added_where_the_doc_has_them(google, run_command, draft) -> None:
    google.add(google.text("Owner: x · #edit\n\nOne.\n\nTwo.\nThree.\n"))
    file = draft()
    _edit(file, ("Two.\n", "Two.\n\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert draft("again").read_text() == file.read_text()


def test_a_draft_that_was_refused_whole_can_be_corrected_and_applied(google, run_command, draft) -> None:
    doc = _doc(google)
    before = doc.snapshot()
    file = draft()
    _edit(file, ("| beta |  |\n", ""))
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.exit_code) == ("refused", 1) and "can't be deleted" in result.stderr and doc.snapshot() == before, result
    _edit(file, ("| alpha | on |\n", "| alpha | on |\n| beta |  |\n"), ("two", "2"))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and "One 2 three" in doc.text()


def test_a_comment_for_another_doc_is_refused(google, run_command, draft) -> None:
    _doc(google)
    file = draft()
    file.with_suffix(".comments.json").write_text(json.dumps([{"op": "comment", "find": "nine", "text": "Why?", "doc": "another"}]))
    result = run_command("doc_draft_apply", str(file))
    assert result.exit_code == 2 and "leave" in result.reasons and google.writes_received == 0, result


def test_a_row_goes_below_one_whose_cells_hold_links_and_several_paragraphs(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.table(["a", "b"], ["foo\nbar", "c"]), google.text("End.\n"))
    link = {"link": {"url": "https://example.com/a"}}
    for token in doc.tokens:
        if token.get("unit") in ("f", "o"):
            token["text_style"] = link
    file = draft()
    row = "| [foo](https://example.com/a) bar | c |\n"
    _edit(file, (row, row + "| new | d |\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert draft("again").read_text() == file.read_text()


def test_the_name_of_a_doc_goes_back_as_its_link(google, run_command, draft, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    url = "https://docs.google.com/document/d/other-doc-0123456789-ABCDEFGHIJ/edit"
    google.add(google.text("x\n"), doc_id="other-doc-0123456789-ABCDEFGHIJ", title="naming__AA").drive = {"parents": [google.nn_folder_id]}
    google.add(google.text(HEADER + "See "), google.text("naming__AA", link=url), google.text(" for more of this.\nEnd.\n"))
    file = draft()
    assert "See [[naming__AA]] for" in file.read_text()
    _edit(file, ("See [[naming__AA]] for more", "Read [[naming__AA]] for all"), ("End.\n", "End.\nAgain [[naming__AA]].\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert draft("again").read_text() == file.read_text()


def test_a_write_without_a_clear_answer_is_not_made_twice(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("two", "two and more"))
    google.write_failure, google.write_lands = 503, True
    assert run_command("doc_draft_apply", str(file)).exit_code == 2
    google.write_failure = None
    again = run_command("doc_draft_apply", str(file))
    assert again.exit_code == 2 and "was sent already" in again.reasons and doc.text().count("and more") == 1, again


@pytest.mark.parametrize("beside", ["", "Some new text.\n"])
def test_lines_stay_when_the_table_instead_of_them_can_not_be_added(google, run_command, draft, beside) -> None:
    doc = google.add(google.text(HEADER + "Above.\n"), google.text("a: 1\nb: 2\n", bullet=True), google.text("Below.\n"))
    file = draft()
    _edit(file, ("- a: 1\n- b: 2\n", beside + "| k | v |\n| --- | --- |\n| a | 1 |\n| b | 2 |\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == ("partly_applied" if beside else "refused") and result.out["not_made"], result
    assert "a: 1\nb: 2\n" in doc.text() and beside in doc.text(), doc.text()


def test_a_line_stays_when_the_row_instead_of_it_can_not_be_added(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("The last line.\n", "| gamma | on | extra |\n"))
    assert run_command("doc_draft_apply", str(file)).state == "refused"
    assert "The last line." in doc.text()


def test_text_inserted_before_a_link_is_not_part_of_it(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.text("Page", link="https://example.com/a"), google.text(" explains.\n"))
    change = {"op": "insert_before", "find": "Page explains", "text": "New line.\n"}
    assert run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])["output_state"] == "applied"
    assert "New line.\n[Page](https://example.com/a) explains." in doc.view(), doc.view()


def test_a_header_edit_goes_with_a_new_line_right_below_the_header(google, run_command, draft) -> None:
    doc = google.add(google.text("Owner: Bob · #suggest\nOne two three.\n"))
    file = draft()
    _edit(file, ("Bob · #suggest\n", "Jane · #suggest\nNew line.\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and "Jane" in doc.text() and "New line." in doc.text(accepted=True), (result, doc.text())


def test_an_empty_line_above_a_table_that_can_not_be_deleted_is_reported(google, run_command, draft) -> None:
    google.add(google.text(HEADER + "Above.\n\n"), google.table(["a", "b"], ["1", "2"]), google.text("End.\n"))
    file = draft()
    _edit(file, ("Above.\n\n", "Above.\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "refused" and result.out["not_made"], result


def test_a_mail_link_shows_as_its_words(google, draft) -> None:
    google.add(google.text(HEADER + "Ask "), google.text("Anna", link="mailto:anna@example.com"), google.text(".\n"))
    assert draft().read_text() == HEADER + "Ask Anna.\n"


@pytest.mark.parametrize("theirs", ["removes", "changes"])
def test_a_moved_line_that_someone_removed_or_changed_does_not_come_back(google, run_command, draft, theirs) -> None:
    doc = google.add(google.text(HEADER + "Alpha one.\nBravo two.\nCharlie three.\nDelta four.\n"))
    file = draft()
    _edit(file, ("Charlie three.\n", ""), ("Alpha one.\n", "Charlie three.\nAlpha one.\n"))
    if theirs == "removes":
        doc.someone_deletes("Charlie three.\n")
    else:
        doc.someone_inserts("three", "times ")
    result = run_command("doc_draft_apply", str(file))
    assert result.out["conflicts"] and "Charlie three." not in doc.text(), (result, doc.text())
    assert ("Charlie times three." in doc.text()) == (theirs == "changes")


def test_words_put_in_front_of_a_line_leave_the_line_itself_alone(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Budget approved.\n"), google.text("Plan\n", bullet=True))
    file = draft()
    _edit(file, ("Budget", "New Budget"), ("- Plan", "- Old Plan"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and {c["op"] for c in result.out["changes"]} == {"insert_before"}, result
    assert doc.lines()[1:3] == [("text", "New Budget approved."), ("bullet", "Old Plan")], doc.lines()


def test_text_instead_of_a_linked_line_below_a_table_has_no_link(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.table(["a", "b"], ["1", "2"]), google.text("QQQ", link="https://example.com/a"), google.text("\nEnd.\n"))
    file = draft()
    _edit(file, ("[QQQ](https://example.com/a)\n", "Alpha beta.\nMore of it.\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert "Alpha beta.\nMore of it.\nEnd." in doc.view() and "example.com" not in doc.view(), doc.view()


def test_a_header_link_that_someone_changes_between_the_two_writes_stays(google, run_command, draft) -> None:
    doc = google.add(google.text("Owner: Bob · Parent: "), google.text("Page", link="https://example.com/a"), google.text(" · #suggest\nOne two three.\n"))
    file = draft()
    _edit(file, ("Bob", "Jane"), ("two", "2"))

    def change_link() -> None:
        if google.writes_received == 1:
            for token in doc.tokens:
                if token.get("text_style", {}).get("link"):
                    token["text_style"] = {"link": {"url": "https://example.com/b"}}
            doc.revision += 1

    google.after_write = change_link
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "partly_applied" and "Jane" not in doc.text() and "https://example.com/b" in doc.view(accepted=False), (result, doc.view())


def test_a_line_below_a_suggested_paragraph_can_be_deleted(google, run_command, draft) -> None:
    doc = google.add(google.text(SUGGEST_HEADER + "Above.\n"), google.text("Maybe this.\n", inserted_by="suggest.a"), google.text("Old line.\nBelow.\n"))
    file = draft()
    _edit(file, ("Old line.\n", ""))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert "Old line." not in doc.text(accepted=True) and "Maybe this." in doc.text(accepted=True), doc.text(accepted=True)


def test_a_typed_mark_can_be_taken_off_where_it_stands(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\n"), google.text("\ue907# run the tests first\nmake test\n\ue907Below.\n"))
    file = draft()
    _edit(file, ("# run the tests first", "run the tests first"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and "\ue907run the tests first\nmake test\n" in doc.text(), (result, doc.text())


def test_words_in_two_paragraphs_of_a_cell_can_be_changed(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.table(["a", "b"], ["foo\nbar", "c"]), google.text("End.\n"))
    file = draft()
    _edit(file, ("| foo bar |", "| qux quux |"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and "qux\nquux\n" in doc.text(), (result, doc.text())


def test_a_table_and_the_last_line_below_it_are_deleted_as_far_as_possible(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\n"), google.table(["a", "b"], ["1", "2"]), google.text("The last line.\n"))
    file = draft()
    _edit(file, ("| a | b |\n| --- | --- |\n| 1 | 2 |\nThe last line.\n", ""))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "partly_applied" and "The last line." not in doc.text() and "a\nb\n1\n2\n" in doc.text(), (result, doc.text())


def test_a_heading_with_a_picture_keeps_its_style_when_the_last_lines_are_deleted(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\n"), google.text("Heading", style="HEADING_2"), google.picture(), google.text("\n", style="HEADING_2"))
    doc.tokens.extend(google.text("The last line.\n"))
    file = draft()
    _edit(file, ("## Heading\nThe last line.\n", ""))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "partly_applied" and "The last line." not in doc.text(), (result, doc.text())
    assert ("h2", "Heading") in doc.lines(), doc.lines()


@pytest.mark.parametrize("ends_in", ["table", "horizontal line"])
def test_a_section_is_added_at_the_end_of_a_doc_without_text_there(google, run_command, draft, ends_in) -> None:
    end = google.table(["a", "b"], ["1", "2"]) if ends_in == "table" else google.horizontal_line()
    doc = google.add(google.text(HEADER), end, google.text("\n"))
    file = draft()
    file.write_text(file.read_text() + "## New section\n\nNew text.\n- an item\n")
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied", result
    assert [line for line in doc.lines() if line[1]][-3:] == [("h2", "New section"), ("text", "New text."), ("bullet", "an item")], doc.lines()


def test_a_line_with_a_picture_is_not_made_a_heading(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "See it"), google.picture(), google.text("\nBelow.\n"))
    file = draft()
    _edit(file, ("See it", "## See it"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "refused" and result.out["not_made"] and "#" not in doc.text().replace("#edit", ""), result


def test_a_mistake_in_the_comments_file_is_named(google, run_command, draft) -> None:
    _doc(google)
    file = draft()
    file.with_suffix(".comments.json").write_text('[{"op": "comment",}]')
    result = run_command("doc_draft_apply", str(file))
    assert result.exit_code == 2 and ".comments.json" in str(result), result


def _comment_on(google, run_mcp_tool, words: str) -> None:
    change = {"op": "comment", "find": words, "text": "Why?"}
    assert run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])["output_state"] == "applied"


@pytest.mark.parametrize("new, kind", [("### The plan", "h3"), ("- The plan", "bullet"), ("The plan", "text")])
def test_a_line_that_only_gets_another_mark_keeps_its_comments_and_links(google, run_command, run_mcp_tool, draft, new, kind) -> None:
    doc = google.add(
        google.text(HEADER),
        google.text("The ", style="HEADING_2"),
        google.text("plan", link="mailto:a@example.com", style="HEADING_2"),
        google.text("\n", style="HEADING_2"),
    )
    doc.tokens.extend(google.text("End.\n"))
    _comment_on(google, run_mcp_tool, "The plan")
    file = draft()
    _edit(file, ("## The plan", new))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and (kind, "The plan") in doc.lines(), (result, doc.lines())
    assert "{The plan: Why?}" in doc.view().replace("[plan](mailto:a@example.com)", "plan") and "mailto:" in doc.view(), doc.view()


def test_a_suggested_mark_has_its_suggestion_ids(google, run_command, draft) -> None:
    google.add(google.text(SUGGEST_HEADER + "The plan\nEnd.\n"))
    file = draft()
    _edit(file, ("The plan", "## The plan"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and result.out["changes"][0]["suggestion_ids"], result


def test_a_line_stays_when_the_doc_change_list_refuses_what_replaces_it(google, run_command, draft, monkeypatch) -> None:
    from nn_gdocs import doc_draft

    doc = google.add(google.text(HEADER + "Above.\nBudget approved.\nBelow.\n"))
    file = draft()
    _edit(file, ("Budget approved.\n", "Quite other words\nand two lines of them\n"))
    plan_all = doc_draft.plan_doc_changes

    def plan(raw, changes, **options):
        found = plan_all(raw, changes, **options)
        found.results[0] |= {"status": "refused", "reason": "test"}
        return found

    monkeypatch.setattr(doc_draft, "plan_doc_changes", plan)
    assert run_command("doc_draft_apply", str(file)).out["not_made"]
    assert "Budget approved." in doc.text(), doc.text()


def test_lines_that_a_table_was_to_replace_stay_when_someone_types_between_them(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\nAlpha one.\nBravo two.\nBelow.\n"))
    file = draft()
    _edit(file, ("Alpha one.\nBravo two.\n", "| k | v |\n| --- | --- |\n| q | r |\n"))
    doc.someone_inserts("Bravo", "Xylophone.\n")
    result = run_command("doc_draft_apply", str(file))
    assert result.out["not_made"] and "Alpha one.\nXylophone.\nBravo two.\n" in doc.text(), (result, doc.text())


def test_a_link_on_a_second_header_line_that_someone_changes_between_the_writes_stays(google, run_command, draft) -> None:
    doc = google.add(
        google.text("Owner: Bob · #suggest\nRelated: "), google.text("Page", link="https://example.com/a"), google.text(" · x\n\nOne two three.\n")
    )
    file = draft()
    _edit(file, ("[Page](https://example.com/a) · x", "[Page](https://example.com/a) · y"), ("two", "2"))

    def change_link() -> None:
        if google.writes_received == 1:
            for token in doc.tokens:
                if token.get("text_style", {}).get("link"):
                    token["text_style"] = {"link": {"url": "https://example.com/b"}}
            doc.revision += 1

    google.after_write = change_link
    run_command("doc_draft_apply", str(file))
    assert "https://example.com/b" in doc.view(accepted=False), doc.view()


def test_a_line_above_and_words_in_front_of_the_first_line_below_a_table(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.table(["a", "b"], ["1", "2"]), google.text("Budget approved.\nEnd.\n"))
    file = draft()
    _edit(file, ("Budget approved.", "Introduction.\nNew Budget approved."))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and "Introduction.\nNew Budget approved.\nEnd." in doc.text(), (result, doc.text())


def test_the_first_row_of_a_table_is_added_when_its_separator_is_written_anew(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.table(["Name"]), google.text("End.\n"))
    file = draft()
    _edit(file, ("| --- |", "|:-----------:|\n| Bob |"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and "Name\nBob\n" in doc.text(), (result, doc.text())


def test_words_are_added_right_in_front_of_a_picture(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "See it"), google.picture(), google.text("\nEnd.\n"))
    file = draft()
    _edit(file, ("See it", "See it now"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    units = [t.get("unit") for t in doc.tokens]
    assert [t["kind"] for t in doc.tokens if t["kind"] not in ("section", "char")], doc.tokens
    picture = next(n for n, t in enumerate(doc.tokens) if t["kind"] not in ("section", "char"))
    assert units[picture - 4 : picture + 2] == [" ", "n", "o", "w", None, "\n"], units


@pytest.mark.parametrize("new", ["foo middle bar", "baz", "", "foo", "bar", "foo, bar"])
def test_a_cell_with_two_paragraphs_can_be_changed_across_them(google, run_command, draft, new) -> None:
    doc = google.add(google.text(HEADER), google.table(["a", "b"], ["foo\nbar", "c"]), google.text("End.\n"))
    file = draft()
    _edit(file, ("| foo bar |", f"| {new} |"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and draft("again").read_text() == file.read_text(), (result, doc.text())


def test_new_lines_stay_when_someone_removes_others_like_them(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\n```\nfirst command\n```\nMiddle.\nBelow.\n"))
    file = draft()
    _edit(file, ("Below.\n", "Below.\n```\nsecond command\n```\n"))
    doc.someone_deletes("```\nfirst command\n```\n")
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and "Below.\n```\nsecond command\n```" in doc.text(), (result, doc.text())


def test_a_line_below_a_suggested_picture_can_be_deleted(google, run_command, draft) -> None:
    rule = [token | {"inserted_by": ["suggest.a"]} for token in google.horizontal_line()]
    doc = google.add(google.text(SUGGEST_HEADER + "Above.\n"), rule, google.text("\n", inserted_by="suggest.a"), google.text("Old line.\nBelow.\n"))
    file = draft()
    _edit(file, ("Old line.\n", ""))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and "Old line." not in doc.text(accepted=True), (result, doc.text(accepted=True))


def test_a_moved_line_that_can_not_be_put_in_its_new_place_stays_in_the_old_one(google, run_command, draft) -> None:
    doc = google.add(
        google.text(HEADER),
        google.text("an item\n", bullet=True),
        google.text("Middle.\n"),
        google.table(["a", "b"], ["1", "2"]),
        google.picture(),
        google.text(" is here.\n"),
    )
    file = draft()
    _edit(file, ("- an item\n", ""), ("| 1 | 2 |\n", "| 1 | 2 |\n## an item\nmore of it\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.out["not_made"] and "an item" in doc.text(), (result, doc.text())


def test_a_line_above_one_that_starts_with_a_link_is_not_part_of_the_link(google, run_command, draft) -> None:
    doc = google.add(
        google.text(HEADER + "See it"), google.picture(), google.text("\n"), google.text("Page", link="https://example.com/a"), google.text(" goes on.\n")
    )
    file = draft()
    _edit(file, ("See it\n", "See it\nNew line.\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert "\nNew line.\n[Page](https://example.com/a) goes on." in doc.view(), doc.view()


def test_a_link_can_be_taken_off_together_with_a_new_mark(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.text("foo", link="https://example.com/a", bullet=True), google.text("\n", bullet=True), google.text("End.\n"))
    change = {"op": "replace", "find": "- foo", "text": "# foo", "preserve_link": False}
    assert run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])["output_state"] == "applied"
    assert ("h1", "foo") in doc.lines() and "example.com" not in doc.view(), doc.view()


@pytest.mark.parametrize("after", ["End.\n", "## Next\n", ""], ids=["text", "heading", "nothing"])
def test_a_section_below_a_code_block_is_not_written_into_it(google, run_command, draft, after) -> None:
    end = {"End.\n": google.text("End.\n"), "## Next\n": google.text("Next\n", style="HEADING_2"), "": []}[after]
    doc = google.add(google.text(HEADER + "\ue907uv sync\nls\n\ue907\n"), end)
    file = draft()
    text = file.read_text()
    assert text.endswith("ls\n\n" + after), text
    file.write_text(text[: len(text) - len(after)] + "## Next step\nSome text.\n" + after)
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and doc.text().index("ls\n\ue907") < doc.text().index("Next step"), (result, doc.text())
    assert [(kind, words.lstrip("\ue907")) for kind, words in doc.lines()][-3 if after else -2 :][:2] == [("h2", "Next step"), ("text", "Some text.")], (
        doc.lines()
    )


def test_a_new_mark_on_a_line_that_ends_in_a_space_keeps_its_link_and_comment(google, run_command, run_mcp_tool, draft) -> None:
    doc = google.add(google.text(HEADER + "See "), google.text("page", link="mailto:a@example.com"), google.text(" \nEnd.\n"))
    _comment_on(google, run_mcp_tool, "See")
    file = draft()
    _edit(file, ("See page ", "## See page "))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert "{See: Why?}See [page](mailto:a@example.com)" in doc.view() and any(kind == "h2" for kind, _ in doc.lines()), (doc.view(), doc.lines())


def test_words_that_went_into_a_refused_table_stay_in_their_line(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\nCosts: 12\nBelow.\n"))
    file = draft()
    _edit(file, ("Costs: 12\n", "Costs:\n| what | price |\n| --- | --- |\n| all | 12 |\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.out["not_made"] and "Costs: 12\n" in doc.text(), (result, doc.text())


def test_a_header_line_that_someone_extends_between_the_two_writes_is_left(google, run_command, draft) -> None:
    doc = google.add(google.text("Owner: x · #suggest · Related: Bob\nOne two three.\n"))
    file = draft()
    _edit(file, ("Bob", "Jane"), ("two", "2"))
    google.after_write = lambda: doc.someone_inserts("\nOne", "by") if google.writes_received == 1 else None
    run_command("doc_draft_apply", str(file))
    assert "Janeby" not in doc.text() and "Bobby" in doc.text(), doc.text()


def test_a_new_mark_leaves_the_next_paragraph_alone(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.text("one\ntwo\n", bullet=True), google.text("End.\n"))
    change = {"op": "replace", "find": "one\n", "text": "## one\n"}
    assert run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])["output_state"] == "applied"
    assert doc.lines()[1:3] == [("h2", "one"), ("bullet", "two")], doc.lines()


def test_a_line_that_someone_removed_does_not_come_back_in_place_of_another(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Alpha\nBravo\nCharlie\nDelta\nEnd.\n"))
    file = draft()
    _edit(file, ("Alpha\nBravo\nCharlie\nDelta\n", "Bravo\nCharlie\nAlpha\n"))
    doc.someone_deletes("Alpha\n")
    result = run_command("doc_draft_apply", str(file))
    assert result.out["conflicts"] and "Alpha" not in doc.text(), (result, doc.text())


def test_a_line_stays_when_a_name_that_no_doc_has_is_in_what_replaces_it(google, run_command, draft, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("x\n"), doc_id="other-doc-0123456789-ABCDEFGHIJ", title="naming__AA").drive = {"parents": [google.nn_folder_id]}
    doc = google.add(google.text(HEADER + "Above.\nBudget approved.\nBelow.\n"))
    file = draft()
    _edit(file, ("Budget approved.\n", "Quite other words\nand see [[no_such_doc__AA]] for them\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state != "applied" and "Budget approved." in doc.text(), (result, doc.text())


def test_a_line_above_and_words_in_front_of_the_first_line_below_a_rule(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.horizontal_line(), google.text("\nBudget approved.\nEnd.\n"))
    file = draft()
    _edit(file, ("Budget approved.", "## Introduction\nNew Budget approved."))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and "Introduction\nNew Budget approved.\nEnd." in doc.text(), (result, doc.text())
    assert ("h2", "Introduction") in doc.lines() and ("text", "New Budget approved.") in doc.lines(), doc.lines()


def test_a_word_that_went_into_a_refused_line_below_stays(google, run_command, draft, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("x\n"), doc_id="other-doc-0123456789-ABCDEFGHIJ", title="naming__AA").drive = {"parents": [google.nn_folder_id]}
    doc = google.add(google.text(HEADER + "Above.\nBudget 12 approved.\nBelow.\n"))
    file = draft()
    _edit(file, ("Budget 12 approved.\n", "Budget approved. now\nThe 12 is explained in [[no_such_doc__AA]]\n"))
    result = run_command("doc_draft_apply", str(file))
    assert "Budget 12 approved." in doc.text(), (result, doc.text())
    assert any("Budget 12 approved." in item["line"] for item in result.out["not_made"]), result


@pytest.mark.parametrize("change", [("## Due soon", "Due soon"), ("## Due soon", "- Due soon")])
def test_the_mark_of_a_line_that_starts_with_a_chip_is_left_and_reported(google, run_command, draft, change) -> None:
    doc = google.add(google.text(HEADER), google.chip("dateElement", "Jan 5"), google.text("Due soon\n", style="HEADING_2"), google.text("Below.\n"))
    file = draft()
    _edit(file, change)
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "refused" and result.out["not_made"], (result, doc.lines())


@pytest.mark.parametrize("header", ["", "Alpha\n"])
def test_a_line_that_moved_and_got_a_mark_does_not_come_back_when_someone_removed_it(google, run_command, draft, header) -> None:
    """With another line that reads the same, or without."""
    doc = google.add(google.text(HEADER + "Bravo\n" + header + "Charlie\nAlpha\nDelta\nEcho\nFoxtrot\nGolf\n"))
    file = draft()
    _edit(file, ("Alpha\nDelta\nEcho\nFoxtrot\n", "Delta\nEcho\nFoxtrot\n" + ("Alpha\n" if header else "## Alpha\n")))
    doc.someone_deletes("Charlie\nAlpha\n")
    doc.someone_inserts("Delta", "Charlie\n")
    result = run_command("doc_draft_apply", str(file))
    assert result.out["conflicts"] and doc.text().count("Alpha") == header.count("Alpha"), (result, doc.text())


def test_words_that_went_into_a_refused_table_stay_when_someone_types_between(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\nCosts: 12\nBelow.\n"))
    file = draft()
    _edit(file, ("Costs: 12\n", "Costs:\n| k | v |\n| --- | --- |\n| x | 12 |\n"))
    doc.someone_inserts("Below.", "Xylophone.\n")
    result = run_command("doc_draft_apply", str(file))
    assert "Costs: 12\n" in doc.text() and "Xylophone." in doc.text(), (result, doc.text())


def test_words_of_a_cell_that_went_into_a_refused_row_stay(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.table(["a", "b"], ["Costs", "at 12"]), google.text("End.\n"))
    file = draft()
    _edit(file, ("| Costs | at 12 |\n", "| Costs | at |\n| 12 |\n"))
    result = run_command("doc_draft_apply", str(file))
    assert "at 12" in doc.text() and any("12" in item["line"] and "stays" in item["reason"] for item in result.out["not_made"]), (result, doc.text())


def test_a_new_mark_leaves_words_that_look_like_a_link_as_they_are(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Keep [page](https://example.com) here\nEnd.\n"))
    file = draft()
    _edit(file, ("Keep [page]", "## Keep [page]"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert ("h2", "Keep [page](https://example.com) here") in doc.lines() and not any(t.get("text_style", {}).get("link") for t in doc.tokens), doc.lines()


def test_a_header_word_that_someone_suggests_deleting_between_the_writes_does_not_move_the_edit(google, run_command, draft) -> None:
    doc = google.add(google.text("Owner: Bob · Related: Bob · #suggest\nOne two three.\n"))
    file = draft()
    _edit(file, ("Owner: Bob", "Owner: Jane"), ("two", "2"))

    def suggest() -> None:
        if google.writes_received == 1:
            for token in doc.tokens[7:10]:
                token["deleted_by"] = ["suggest.b"]
            doc.revision += 1

    google.after_write = suggest
    run_command("doc_draft_apply", str(file))
    assert "Related: Jane" not in doc.text(), doc.text()


def test_a_change_that_the_change_list_refuses_is_in_not_made(google, run_command, draft, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("x\n"), doc_id="other-doc-0123456789-ABCDEFGHIJ", title="naming__AA").drive = {"parents": [google.nn_folder_id]}
    google.add(google.text(HEADER + "Above.\nBelow.\n"))
    file = draft()
    _edit(file, ("Below.", "[[no_such_doc__AA]]\nBelow."))
    result = run_command("doc_draft_apply", str(file))
    assert [item["line"] for item in result.out["not_made"]] == ["[[no_such_doc__AA]]"], result


def test_a_space_in_a_new_list_item_is_kept_when_only_part_of_a_word_is_replaced(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER + "Step1\nEnd.\n"))
    change = {"op": "replace", "find": "Step", "text": "- Step "}
    assert run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])["output_state"] == "applied"
    assert ("bullet", "Step 1") in doc.lines(), doc.lines()


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER])
@pytest.mark.parametrize(
    ("old", "new", "last"),
    [("- two\n", "Plain line.\n", ("text", "Plain line.")), ("- one\n- two\n", "- one\n## New section\n", ("h2", "New section"))],
)
def test_what_replaces_the_last_line_has_its_own_style(google, run_command, draft, header, old, new, last) -> None:
    doc = google.add(google.text(header + "Above.\n"), google.text("one\ntwo\n", bullet=True))
    file = draft()
    _edit(file, (old, new))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied", result
    assert [line for line in doc.lines(accepted=True) if line[1]][-2:] == [("bullet", "one"), last], doc.lines(accepted=True)


@pytest.mark.parametrize("theirs", ["Alpha - one\n", ""])
def test_a_moved_line_with_a_dash_in_it_and_a_new_mark_is_neither_lost_nor_put_back(google, run_command, draft, monkeypatch, theirs) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("x\n"), doc_id="other-doc-0123456789-ABCDEFGHIJ", title="naming__AA").drive = {"parents": [google.nn_folder_id]}
    words = "Alpha - one" if theirs else "Alpha - [[no_such_doc__AA]]"
    doc = google.add(google.text(HEADER + f"Bravo\n{words}\nCharlie\nDelta\nEcho\n"))
    file = draft()
    _edit(file, (f"{words}\nCharlie\nDelta\n", f"Charlie\nDelta\n## {words}\n"))
    if theirs:
        doc.someone_deletes(theirs)
    result = run_command("doc_draft_apply", str(file))
    assert doc.text().count(words) == (0 if theirs else 1), (result, doc.text())
    assert result.out["conflicts" if theirs else "not_made"], result


@pytest.mark.parametrize(
    ("new", "kind", "words"),
    [
        ("- Ask Anna tomorrow, by mail.", "bullet", "Ask Anna tomorrow, by mail."),
        ("- Do ask Anna today, by mail.", "bullet", "Do ask Anna today, by mail."),
        ("## Ask Anna tomorrow, by mail.", "h2", "Ask Anna tomorrow, by mail."),
        ("- Tell Anna today, by mail.", "bullet", "Tell Anna today, by mail."),
        ("## Ask Anna today, by mail. Now", "h2", "Ask Anna today, by mail. Now"),
        ("### Ask Anna, by mail.", "h3", "Ask Anna, by mail."),
    ],
)
@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER])
def test_a_new_mark_and_new_words_leave_the_other_words_alone(google, run_command, run_mcp_tool, draft, header, new, kind, words) -> None:
    doc = google.add(google.text(header + "Above.\nAsk Anna today, by "), google.text("mail", link="mailto:a@example.com"), google.text(".\nBelow.\n"))
    _comment_on(google, run_mcp_tool, "Anna")
    file = draft()
    _edit(file, ("Ask Anna today, by mail.", new))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and (kind, words) in doc.lines(accepted=True), (result, doc.lines(accepted=True))
    assert "mailto:a@example.com" in doc.view() and "{Anna: " in doc.view(), doc.view()
    assert ("text", "Below.") in doc.lines(accepted=True), doc.lines(accepted=True)


def test_ends_list_with_other_words_is_refused(google, run_mcp_tool) -> None:
    google.add(google.text(HEADER), google.text("Plan\n", bullet=True), google.text("End.\n"))
    change = {"op": "replace", "find": "- Plan", "text": "Plans", "ends_list": True}
    result = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])
    assert result["output_state"] == "refused" and "second call" in str(result["reasons"]), result


def test_a_word_that_moved_within_a_line_to_a_place_that_is_refused_stays(google, run_command, draft, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("x\n"), doc_id="other-doc-0123456789-ABCDEFGHIJ", title="naming__AA").drive = {"parents": [google.nn_folder_id]}
    doc = google.add(google.text(HEADER + "Above.\nBudget 12 approved.\nBelow.\n"))
    file = draft()
    _edit(file, ("Budget 12 approved.", "Budget approved. See [[no_such_doc__AA]] for 12."), ("Below.", "Now below."))
    result = run_command("doc_draft_apply", str(file))
    assert "Budget 12 approved.\nNow below." in doc.text() and "Budget 12 approved." in str(result.out["not_made"]), (result, doc.text())


def test_a_row_that_changed_beside_a_deleted_one_is_told_by_its_first_cell(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.table(["k", "s"], ["a", "ready"], ["b", "waiting for review"]), google.text("End.\n"))
    file = draft()
    _edit(file, ("| a | ready |\n| b | waiting for review |\n", "| b | ready |\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "partly_applied" and "a\nready\nb\nready\n" in doc.text(), (result, doc.text())


def test_short_lines_that_only_get_marks_keep_their_comments(google, run_command, run_mcp_tool, draft) -> None:
    doc = google.add(google.text(HEADER + "Above it.\nQ\nZ\nBelow it.\n"))
    _comment_on(google, run_mcp_tool, "Z")
    file = draft()
    _edit(file, ("\nQ\nZ\n", "\n#### Q\n#### Z\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert [("h4", "Q"), ("h4", "Z")] == doc.lines()[2:4] and "{Z: " in doc.view(), (doc.lines(), doc.view())


def test_a_moved_line_that_someone_made_a_heading_is_there_once(google, run_command, run_mcp_tool, draft) -> None:
    doc = google.add(google.text(HEADER + "Alpha\nBravo\nCharlie\nDelta\n"))
    file = draft()
    _edit(file, ("Alpha\nBravo\nCharlie\n", "Bravo\nCharlie\nAlpha\n"))
    change = {"op": "replace", "find": "Alpha", "text": "## Alpha"}
    assert run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])["output_state"] == "applied"
    result = run_command("doc_draft_apply", str(file))
    assert doc.text().count("Alpha") == 1 and result.out["conflicts"], (result, doc.lines())


def test_a_moved_line_does_not_mix_with_one_that_was_deleted(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\nSome pending end.\n\nPlain words number six stand here.\nBelow.\n"))
    file = draft()
    _edit(file, ("Some pending end.\n\nPlain words number six stand here.\n", "Plain words number six stand here.\n\n"))
    doc.someone_inserts("end.", "THEIR ")
    result = run_command("doc_draft_apply", str(file))
    assert "Plain words number six stand here.\n" in doc.text() and "THEIR" in doc.text(), (result, doc.text())


def test_a_mark_has_only_its_own_suggestion_ids(google, run_mcp_tool) -> None:
    google.add(google.text(SUGGEST_HEADER + "Above.\nPlan\nEnd.\n"))
    changes = [{"op": "insert_before", "find": "Plan", "text": "Intro "}, {"op": "replace", "find": "Plan", "text": "## Plan"}]
    result = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    first, second = (set(change["suggestion_ids"]) for change in result["changes"])
    assert first and second and not first & second, result


def test_two_header_values_that_read_the_same_change_together_with_the_text(google, run_command, draft) -> None:
    doc = google.add(google.text("Owner: x · #suggest · #last_fast_review: pending · #last_full_review: pending\nOne two three.\n"))
    file = draft()
    new = "#last_fast_review: 2026-01-05T12:00Z · #last_full_review: 2026-01-05T12:00Z"
    _edit(file, ("#last_fast_review: pending · #last_full_review: pending", new), ("two", "2"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and new in doc.text(accepted=True), (result, doc.text(accepted=True))


def test_a_new_code_block_keeps_its_fences_when_two_people_delete_others(google, run_command, draft) -> None:
    block = "```\n{0} one\n{0} two\n```\n"
    doc = google.add(google.text(HEADER + "Above.\n" + block.format("a") + "Between them.\n" + block.format("b") + "Below.\nThe end.\n"))
    file = draft()
    _edit(file, (block.format("b"), ""), ("The end.\n", "The end.\n" + block.format("c")))
    doc.someone_deletes(block.format("a"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and doc.text().endswith("Between them.\nBelow.\nThe end.\n" + block.format("c")), (result, doc.text())


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER])
def test_a_new_mark_stays_when_the_last_line_below_it_is_deleted(google, run_command, draft, header) -> None:
    doc = google.add(google.text(header + "Above.\nAlpha.\nBeta.\n"))
    file = draft()
    _edit(file, ("Alpha.\nBeta.\n", "## Alpha.\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert [line for line in doc.lines(accepted=True) if line[1]][-1] == ("h2", "Alpha."), doc.lines(accepted=True)


@pytest.mark.parametrize(("level", "is_taken_off"), [(0, True), (1, False)])
def test_a_bullet_mark_takes_the_old_list_off_only_a_numbered_item(level, is_taken_off) -> None:
    """In this list the top level has numbers and the nested one has bullets, whose nesting would be lost."""
    levels = [{"glyphType": "DECIMAL"}, {"glyphSymbol": "●"}]
    item = {"elements": [{"startIndex": 1, "endIndex": 6, "textRun": {"content": "item\n"}}], "bullet": {"listId": "l", "nestingLevel": level}}
    doc = {"body": {"content": [{"startIndex": 1, "endIndex": 6, "paragraph": item}]}, "lists": {"l": {"listProperties": {"nestingLevels": levels}}}}
    place = paragraph_at(doc, 1)
    requests = build_paragraph_kind_requests(TextRange(1, 5), "item", list_lines=frozenset({0}), headings={}, place=place)
    assert any("deleteParagraphBullets" in request for request in requests) == is_taken_off, requests
    assert any("createParagraphBullets" in request for request in requests)
