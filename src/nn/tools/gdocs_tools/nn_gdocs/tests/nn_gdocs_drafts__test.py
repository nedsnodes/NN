"""tools__contract, section 4: doc_draft_save and doc_draft_apply."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
ANNA, BOLD = {"link": {"url": "https://example.com/anna"}}, {"bold": True}  # text styles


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


def _apply_refused(run_command, doc, file: Path, *reasons: str):
    """Apply a draft that can't be made as a whole: nothing is written, the reasons say why, and it can be corrected and sent again."""
    before = doc.text(), doc.lines(), len(doc.comments)
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.exit_code, result.out["changed"]) == ("refused", 1, False), result
    assert "doc_change_list_apply" in result.out["how_to_change"]
    assert (doc.text(), doc.lines(), len(doc.comments)) == before
    assert all(reason in result.reasons for reason in (*reasons, "Nothing was written.")), result.reasons
    return result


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
        title="Plan: A/B (v2)-x.y",
    )
    file = draft()
    assert sorted(path.name for path in file.parent.iterdir()) == [f"Plan_A_B_v2_-x.y.{ending}" for ending in ("base.json", "md", "threads.json")]
    assert file.name == "Plan_A_B_v2_-x.y.md"
    assert file.read_text() == HEADER + "## Part\nOld gone end.\n- item\n| a\\|b | c |\n| --- | --- |\n| 1 | 2 |\nLast.\n"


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
    doc.tokens.extend(google.text("Hi 😀 the old word stays.\n"))
    before = doc.text()
    file = draft()
    _edit(file, ("two", "2"), ("nine", "9"), ("old", "newer"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and result.out["write_mode"] == "SUGGEST", result
    assert doc.text(accepted=False) == before
    assert doc.text(accepted=True) == before.replace("two", "2").replace("nine", "9").replace("old", "newer")
    pending = {key: "".join(token["unit"] for token in doc.tokens if token.get(key)) for key in ("deleted_by", "inserted_by")}
    assert pending == {"deleted_by": "twonineold", "inserted_by": "29newer"}, doc.tokens
    assert not [token for token in doc.tokens if token.get("style_changes") or token.get("paragraph_changes")], doc.tokens
    assert [c["op"] for c in result.out["changes"]] == ["replace"] * 3 and all(c["suggestion_ids"] for c in result.out["changes"])


def test_what_someone_typed_after_the_draft_was_saved_stays(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("two", "2"), ("nine", "9"), ("The last line.", "The last line, ours."))
    doc.someone_inserts("One two", "The user's own new line.\n")
    doc.someone_deletes("an item\n")
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.exit_code) == ("applied", 0), result
    text = doc.text()
    assert "The user's own new line.\nOne 2 three four five six.\nSeven eight 9 ten.\n" in text, text
    assert "an item" not in text and text.endswith("The last line, ours.\n"), text


@pytest.mark.parametrize(
    "old, theirs, ours",
    [("two three", "two THEIR", "two 3"), ("two three", "two THEIR", None), ("nine", "THEIR", "9")],
    ids=["same word", "line that ours deletes", "one word"],
)
def test_words_that_both_changed_are_a_conflict_and_nothing_is_written(google, run_command, draft, old, theirs, ours) -> None:
    doc = _doc(google)
    file = draft()
    line = next(line for line in file.read_text().splitlines() if old in line)
    _edit(file, (line + "\n", "" if ours is None else line.replace(old, ours) + "\n"), ("Before", "Right before"))
    doc.someone_inserts(old, theirs + " ")
    doc.someone_deletes(old)
    result = _apply_refused(run_command, doc, file, "someone changed", "Save a new draft")
    (conflict,) = result.out["conflicts"]
    assert conflict["was"] == line and "THEIR" in conflict["is_now"] and conflict["yours"] == ("" if ours is None else line.replace(old, ours))


def test_a_line_that_both_changed_is_a_conflict_also_when_the_words_differ(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("nine", "9"))
    doc.someone_inserts("Seven", "Not ")
    (conflict,) = _apply_refused(run_command, doc, file, "someone changed").out["conflicts"]
    assert "Not Seven eight nine" in conflict["is_now"] and "Seven eight 9" in conflict["yours"]


def test_what_someone_types_during_the_write_stays(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("three", "3"), ("eight", "8"))

    def type_once() -> None:
        google.before_write = None
        doc.someone_inserts("The last", "three eight ")

    google.before_write = type_once
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied", result
    text = doc.text()
    assert "three eight The last" in text, text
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
    _apply_refused(run_command, doc, file, "pending suggestion")


def test_a_new_table_below_a_table_is_reported_and_not_put_into_it(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("| beta |  |\n", "| beta |  |\n| gamma | on |\n\nA second table:\n| x | y |\n| --- | --- |\n| 1 | 2 |\n"))
    _apply_refused(run_command, doc, file, "A new table can't be added this way")
    _edit(file, ("A second table:\n| x | y |\n| --- | --- |\n| 1 | 2 |\n", ""))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and "beta\n\ngamma\non\n" in doc.text(), doc.text()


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


def test_lines_right_below_a_table_can_be_changed_when_someone_else_deleted_the_first(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.table(["a", "b"]), google.text("First.\nSecond.\nThird.\n"))
    file = draft()
    _edit(file, ("First.\nSecond.\n", "New.\nFirst.\n"))
    doc.someone_deletes("First.\n")
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert doc.lines()[1:] == [("text", "a"), ("text", "b"), ("text", "New."), ("text", "Third.")]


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


def test_all_that_can_not_be_done_is_reported_at_once(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("two", "2"), ("| beta |  |\n", ""), ("Before the table.\n", "Before the table.\n| x | y |\n| --- | --- |\n| 1 | 2 |\nBetween.\n"))
    file.with_suffix(".comments.json").write_text('[{"op": "comment", "find": "no such words", "text": "Why?"}]')
    _apply_refused(run_command, doc, file, "A table row can't be deleted this way", "A new table can't be added this way", "no such words")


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


def test_comments_and_replies_beside_the_draft_are_posted(google, run_command, tmp_path) -> None:
    doc = _doc(google)
    doc.add_thread("comment", "comment.user", "The user")
    doc.add_thread("comment", "comment.closed", "The user", status="RESOLVED")
    doc.add_thread("suggestion", "suggest.user", "The user")
    doc.add_thread("suggestion", "suggest.closed", "The user", status="REJECTED")
    saved = run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / "draft")).out
    file = Path(saved["draft"])
    threads = json.loads(Path(saved["threads"]).read_text())
    assert ([t["commentId"] for t in threads["comments"]], [t["suggestionId"] for t in threads["suggestions"]]) == (["comment.user"], ["suggest.user"])
    assert (saved["open_comments"], saved["open_suggestions"]) == (1, 1)
    changes = [{"op": "comment", "find": "nine", "text": "Why nine?"}, {"op": "reply", "comment_id": "comment.user", "text": "Done"}]
    changes.append({"op": "reply", "suggestion_id": "suggest.user", "text": "Question: why?"})
    file.with_suffix(".comments.json").write_text(json.dumps(changes))
    _edit(file, ("two", "2"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert len(doc.comments) == 3 and doc.comments[0]["replies"][0]["content"] == "Done" and "One 2" in doc.text()
    assert doc.suggestions[0]["replies"][0]["content"] == "Question: why?"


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


def test_a_draft_can_be_saved_to_a_file_that_is_named(google, run_command, capsys, tmp_path, monkeypatch) -> None:
    """tools__contract, section 1, Guessed arguments."""
    doc = _doc(google)
    folder = tmp_path / "drafts"
    folder.mkdir()
    monkeypatch.chdir(folder)
    none = folder / "none"
    for arguments in ([none / "notes.txt"], [none / "notes.md", "--dir", none], [none / "notes.md", "-o", none / "other.md"], []):
        with pytest.raises(SystemExit) as wrong_usage:
            run_command("doc_draft_save", google.doc_id, *map(str, arguments))
        assert wrong_usage.value.code == 2 and capsys.readouterr().out == "" and not list(folder.iterdir()), arguments

    for option in ("-o", "--output", "--file"):
        named = folder / f"with{option}.md"
        assert run_command("doc_draft_save", google.doc_id, option, str(named)).out["draft"] == str(named) and "One two" in named.read_text()

    file = folder / "new" / "notes.v2.md"
    saved = run_command("doc_draft_save", google.doc_id, str(file))
    assert saved.state == "ok" and sorted(path.name for path in file.parent.iterdir()) == [
        f"notes.v2.{ending}" for ending in ("base.json", "md", "threads.json")
    ]
    assert (saved.out["draft"], saved.out["threads"]) == (str(file), str(file.with_name("notes.v2.threads.json"))), saved
    _edit(file, ("nine", "9"))
    refused = run_command("doc_draft_save", google.doc_id, str(file))
    assert (refused.state, refused.exit_code) == ("refused", 1) and "Seven eight 9 ten." in file.read_text(), refused
    doc.someone_inserts("Before the table", "Theirs. ")
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert "Seven eight 9 ten.\n" in doc.text() and "Theirs. Before the table.\n" in doc.text(), doc.text()


def test_a_line_that_someone_removed_does_not_come_back_among_lines_like_it(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Also: the page on tools, by Ann.\nAlso: the page on names, by Bob.\nAlso: the page on tests, by Cy.\nEnd.\n"))
    file = draft()
    _edit(file, ("by Ann.\n", "by Ann.\nAlso: the page on docs, by Dee.\n"), ("names, by Bob", "good names, by Bob"))
    doc.someone_deletes("names, by Bob")
    assert _apply_refused(run_command, doc, file).out["conflicts"]


HIDDEN = {"horizontal_line": "---", "picture": "<!-- something that the draft can't show -->"}  # how a line shows that has nothing else


@pytest.mark.parametrize("below", ["Text below.\n", "## A heading\n", "- an item\n"])
@pytest.mark.parametrize("thing", ["horizontal_line", "picture", "picture after text"])
def test_new_lines_go_below_a_horizontal_line_or_a_picture_and_it_stays(google, run_command, draft, thing, below) -> None:
    style = {"## A": "HEADING_2"}.get(below[:4])
    things = google.horizontal_line() if thing == "horizontal_line" else [*google.picture(), *google.text("\n")]
    text = "See" if thing == "picture after text" else ""
    before = text or HIDDEN[thing]
    doc = google.add(
        google.text(HEADER + "Above.\n" + text), things, google.text(below.lstrip("#- "), style=style, bullet=below.startswith("-")), google.text("End.\n")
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
    _edit(file, (HIDDEN[thing] + "\n", ""))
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


def test_lines_stay_when_the_table_instead_of_them_can_not_be_added(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\n"), google.text("a: 1\nb: 2\n", bullet=True), google.text("Below.\n"))
    file = draft()
    _edit(file, ("- a: 1\n- b: 2\n", "Some new text.\n| k | v |\n| --- | --- |\n| a | 1 |\n| b | 2 |\n"))
    _apply_refused(run_command, doc, file, "A new table can't be added")


def test_a_line_stays_when_the_row_instead_of_it_can_not_be_added(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("The last line.\n", "| gamma | on | extra |\n"))
    assert run_command("doc_draft_apply", str(file)).state == "refused"
    assert "The last line." in doc.text()


def test_a_header_edit_goes_with_a_new_line_right_below_the_header(google, run_command, draft) -> None:
    doc = google.add(google.text("Owner: Bob · #suggest\nOne two three.\n"))
    file = draft()
    _edit(file, ("Bob · #suggest\n", "Jane · #suggest\nNew line.\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and "Jane" in doc.text() and "New line." in doc.text(accepted=True), (result, doc.text())


def test_an_empty_line_that_google_needs_stays_and_holds_nothing_up(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\n\n"), google.table(["a", "b"], ["1", "2"]), google.text("\n"))
    file = draft()
    file.write_text(file.read_text().replace("Above.\n\n", "Above it.\n").rstrip("\n") + "\n")
    assert run_command("doc_draft_apply", str(file)).state == "applied" and "Above it.\n\na\nb\n1\n2\n" in doc.text(), doc.text()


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


def test_a_table_can_not_be_deleted(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\n"), google.table(["a", "b"], ["1", "2"]), google.text("The last line.\n"))
    file = draft()
    _edit(file, ("| a | b |\n| --- | --- |\n| 1 | 2 |\nThe last line.\n", ""))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "refused" and "The last line." in doc.text() and len(result.out["not_made"]) == 2, (result, doc.text())


def test_a_heading_with_a_picture_keeps_its_style_when_the_last_line_is_deleted(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\n"), google.text("Heading", style="HEADING_2"), google.picture(), google.text("\n", style="HEADING_2"))
    doc.tokens.extend(google.text("The last line.\n"))
    file = draft()
    _edit(file, ("The last line.\n", ""))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and "The last line." not in doc.text(), doc.text()
    assert ("h2", "Heading") in doc.lines(), doc.lines()
    again = draft("again")
    _edit(again, ("## Heading\n", ""))
    _apply_refused(run_command, doc, again, "a picture")


@pytest.mark.parametrize("ends_in", ["table", "horizontal line"])
def test_a_section_is_added_at_the_end_of_a_doc_without_text_there(google, run_command, draft, ends_in) -> None:
    end = google.table(["a", "b"], ["1", "2"]) if ends_in == "table" else google.horizontal_line()
    doc = google.add(google.text(HEADER), end, google.text("\n"))
    file = draft()
    file.write_text(file.read_text() + "## New section\n\nNew text.\n- an item\n")
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied", result
    assert [line for line in doc.lines() if line[1]][-3:] == [("h2", "New section"), ("text", "New text."), ("bullet", "an item")], doc.lines()


def test_a_line_with_a_picture_can_become_a_heading(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "See it"), google.picture(), google.text("\nBelow.\n"))
    file = draft()
    _edit(file, ("See it", "## See it"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and ("h2", "See it") in doc.lines() and any(t["kind"] == "picture" for t in doc.tokens), result


@pytest.mark.parametrize(
    "content, why",
    [
        ('[{"op": "comment",}]', "isn't valid JSON"),
        ('{"op": "comment"}', "must hold a JSON list"),
        ('[{"op": "replace"}]', "Edit the text in the draft itself"),
    ],
    ids=["no JSON", "no list", "a change of the text"],
)
def test_a_mistake_in_the_comments_file_is_named(google, run_command, draft, content, why) -> None:
    _doc(google)
    file = draft()
    file.with_suffix(".comments.json").write_text(content)
    result = run_command("doc_draft_apply", str(file))
    assert result.exit_code == 2 and ".comments.json" in result.reasons and why in result.reasons and google.writes_received == 0, result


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


def test_lines_that_a_table_was_to_replace_stay_when_someone_types_between_them(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\nAlpha one.\nBravo two.\nBelow.\n"))
    file = draft()
    _edit(file, ("Alpha one.\nBravo two.\n", "| k | v |\n| --- | --- |\n| q | r |\n"))
    doc.someone_inserts("Bravo", "Xylophone.\n")
    result = run_command("doc_draft_apply", str(file))
    assert result.out["not_made"] and "Alpha one.\nXylophone.\nBravo two.\n" in doc.text(), (result, doc.text())


def test_a_header_word_right_behind_a_link_changes_alone(google, run_command, draft) -> None:
    doc = google.add(google.text("Parent: "), google.text("Some page", link="https://example.com/a"), google.text(" old · #suggest\nThe old text.\n"))
    file = draft()
    _edit(file, (" old · ", " new · "))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and not doc.suggestions, result
    assert doc.view() == "Parent: [Some page](https://example.com/a) new · #suggest\nThe old text.\n"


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
    _apply_refused(run_command, doc, file, "no_such_doc__AA")


@pytest.mark.parametrize("new, kind", [("<chip: Jan 5>Due soon", "text"), ("- <chip: Jan 5>Due soon", "bullet")])
def test_a_line_that_starts_with_a_chip_gets_another_mark(google, run_command, draft, new, kind) -> None:
    doc = google.add(google.text(HEADER), google.chip("dateElement", "Jan 5"), google.text("Due soon\n", style="HEADING_2"), google.text("Below.\n"))
    file = draft()
    _edit(file, ("## <chip: Jan 5>Due soon", new))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and (kind, "Due soon") in doc.lines() and "\n⟨Jan 5⟩Due soon\n" in doc.text_with_chips(), (result, doc.lines())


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
    _apply_refused(run_command, doc, file, "columns")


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


def test_a_word_that_moved_within_a_line_to_a_place_that_is_refused_stays(google, run_command, draft, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("x\n"), doc_id="other-doc-0123456789-ABCDEFGHIJ", title="naming__AA").drive = {"parents": [google.nn_folder_id]}
    doc = google.add(google.text(HEADER + "Above.\nBudget 12 approved.\nBelow.\n"))
    file = draft()
    _edit(file, ("Budget 12 approved.", "Budget approved. See [[no_such_doc__AA]] for 12."), ("Below.", "Now below."))
    _apply_refused(run_command, doc, file, "no_such_doc__AA")


def test_a_row_can_not_be_deleted_even_beside_a_changed_one(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.table(["k", "s"], ["a", "ready"], ["b", "waiting for review"]), google.text("End.\n"))
    file = draft()
    _edit(file, ("| a | ready |\n| b | waiting for review |\n", "| b | ready |\n"))
    _apply_refused(run_command, doc, file, "A table row can't be deleted")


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


def test_two_header_values_that_read_the_same_change_together_with_the_text(google, run_command, draft) -> None:
    doc = google.add(google.text("Owner: x · #suggest · #last_fast_review: pending · #last_full_review: pending\nOne two three.\n"))
    file = draft()
    new = "#last_fast_review: 2026-01-05T12:00Z · #last_full_review: 2026-01-05T12:00Z"
    _edit(file, ("#last_fast_review: pending · #last_full_review: pending", new), ("two", "2"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and new in doc.text(accepted=False) and "One two three" in doc.text(accepted=False), (result, doc.text(accepted=False))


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


@pytest.mark.parametrize("new", ["- Fix the tests", "## Fix the tests", "- Mend the tests", "## 2. Mend tests"])
@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER])
def test_a_line_gets_a_mark_and_other_first_words_at_once(google, run_command, run_mcp_tool, draft, header, new) -> None:
    doc = google.add(google.text(header + "Above.\n1. Fix the "), google.text("tests", link="mailto:a@example.com"), google.text("\nBelow.\n"))
    _comment_on(google, run_mcp_tool, "tests")
    file = draft()
    _edit(file, ("1. Fix the tests", new))
    result = run_command("doc_draft_apply", str(file))
    kind, words = ("bullet", new[2:]) if new[0] == "-" else ("h2", new[3:])
    assert result.state == "applied" and doc.lines()[2] == (kind, words), (result, doc.lines())
    assert "mailto:" in doc.view() and "{tests: " in doc.view().replace("[tests](mailto:a@example.com)", "tests"), doc.view()


def test_a_line_in_a_typed_code_block_can_be_commented_out(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Run:\n```\nmake test\nls\n```\nEnd.\n"))
    file = draft()
    _edit(file, ("make test\nls", "# make test\n- ls"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert doc.lines()[2:6] == [("text", "```"), ("text", "# make test"), ("text", "- ls"), ("text", "```")], doc.lines()


@pytest.mark.parametrize("new", ["New plain.\n", "## Heading\nBody.\n", "- item\nPlain.\nMore.\n"])
@pytest.mark.parametrize("below", ["horizontal line", "table"])
def test_the_last_section_of_a_short_doc_can_be_rewritten(google, run_command, draft, below, new) -> None:
    thing = google.horizontal_line() if below == "horizontal line" else google.table(["a", "b"], ["1", "2"])
    doc = google.add(google.text(HEADER), thing, google.text("Beta.\n", style="HEADING_2"), google.text("Gamma.\n"))
    file = draft()
    _edit(file, ("## Beta.\nGamma.\n", new))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied", result
    mark = "" if new.count("\n") == 2 else r"^(- |#+ )"  # another number of lines: no look is promised for them
    again, ours = ([re.sub(mark, "", line) for line in saved.read_text().splitlines() if line] for saved in (draft("again"), file))
    assert again == ours, doc.lines()


def test_a_paragraph_that_holds_a_floating_picture_is_not_deleted(google, run_command, draft, monkeypatch) -> None:
    doc = google.add(google.text(HEADER + "Above.\nIts paragraph.\nEnd.\n"))
    as_json = doc.as_json

    def with_picture(parameters):
        out = as_json(parameters)
        for tab in out.get("tabs") or []:
            for element in tab["documentTab"]["body"]["content"]:
                if "Its paragraph" in str(element):
                    element["paragraph"]["positionedObjectIds"] = ["kix.picture"]
        return out

    monkeypatch.setattr(doc, "as_json", with_picture)
    file = draft()
    _edit(file, ("Its paragraph.\n", ""))
    _apply_refused(run_command, doc, file, "a picture")


GONE = {"deleted_by": "suggest.old"}


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER])
def test_a_new_line_below_a_paragraph_that_is_pending_deletion_stands_on_its_own(google, run_command, draft, header) -> None:
    doc = google.add(google.text(header + "Above.\n"), google.text("Gone.\n", **GONE), google.text("Below.\n"))
    file = draft()
    _edit(file, ("Gone.\n", "Gone.\nNew.\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and doc.lines(accepted=True)[1:] == [("text", "Above."), ("text", "New."), ("text", "Below.")], (result, doc.lines())
    assert "Above.\nGone.\nNew.\nBelow.\n" in doc.text()


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER])
@pytest.mark.parametrize(
    "before, gone, after, old, new",
    [
        ("Above.\n", "Gone.\n", "Below.\n", "Gone.", "Gone. More."),
        ("Above.\n", "Gone.\n", "Below.\n", "Gone.\n", ""),
        ("See ", "cat ", "cat today.\n", "See cat", "See dog"),
        ("One", " ", "\nTwo.\n", "One \n", "One\n"),
        ("One ", "two three four ", "five.\n", "two three", "two new three"),
        ("One", "\n", "two.\n", "One\n", "One\nNew.\n"),
        ("One", "\nGone.\n", "two.\n", "Gone.\n", "Gone.\nNew.\n"),
    ],
    ids=["words behind it", "deleted again", "the same word follows", "a space at the end", "words inside", "a line break", "a line and the break above"],
)
def test_a_change_to_words_that_are_pending_deletion_is_refused(google, run_command, draft, header, before, gone, after, old, new) -> None:
    doc = google.add(google.text(header + before), google.text(gone, **GONE), google.text(after))
    file = draft()
    _edit(file, (old, new))
    _apply_refused(run_command, doc, file, "pending suggestion")


def test_a_row_below_one_that_is_pending_deletion_is_refused(google, run_command, draft) -> None:
    table = google.table(["Name", "State"], ["a", "on"], ["b", "off"])
    rows = [n for n, token in enumerate(table) if token["kind"] == "row"]
    for token in table[rows[1] : rows[2]]:
        token["deleted_by"] = ["suggest.old"]
    doc = google.add(google.text(HEADER), table, google.text("End.\n"))
    file = draft()
    _edit(file, ("| a | on |\n", "| a | on |\n| new | on |\n"))
    _apply_refused(run_command, doc, file, "The row above is pending deletion")


THREE_LINES = "Alpha account\nThe second one here.\nA third paragraph.\n"


@pytest.mark.parametrize(
    "text, ours, theirs, is_now, yours",
    [
        ("cat\n", "dog\n", "pig\n", "pig", "dog"),
        ("cat\n", "dog\n", "", "", "dog"),
        ("cat\n", "", "pig\n", "pig", ""),
        (THREE_LINES, "The second one here.\nA third paragraph.\nAlpha account revised\n", THREE_LINES[14:], "", ""),
        (THREE_LINES, THREE_LINES[14:], THREE_LINES[14:] + "Alpha account\n", "", ""),
        ("Send red blue green now.\n", "Send blue green red now.\n", "Send blue green now.\n", "Send blue green now.", "Send blue green red now."),
    ],
    ids=["both rewrite", "they delete", "we delete", "we move and change it", "they move it", "a word moves"],
)
def test_a_line_or_word_that_one_removed_and_the_other_moved_or_rewrote_is_a_conflict(google, run_command, draft, text, ours, theirs, is_now, yours) -> None:
    doc = google.add(google.text(HEADER + "Top.\n" + text + "End.\n"))
    file = draft()
    _edit(file, (text, ours))
    doc.someone_inserts("End.", "MARK")
    doc.someone_deletes(text + "MARK")
    if theirs:
        doc.someone_inserts("End.", theirs)
    (conflict,) = _apply_refused(run_command, doc, file, "conflict").out["conflicts"]
    assert (conflict["is_now"], conflict["yours"]) == (is_now, yours)


def test_a_line_that_both_deleted_is_no_conflict(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + THREE_LINES + "End.\n"))
    file = draft()
    _edit(file, ("Alpha account\nThe second one here.\n", ""))
    doc.someone_deletes("Alpha account\n")
    assert run_command("doc_draft_apply", str(file)).state == "applied" and doc.lines()[1:] == [("text", "A third paragraph."), ("text", "End.")], doc.lines()


@pytest.mark.parametrize("new", ["- x: 1", "# x", "---", "| a | b |", "-   x"])
def test_a_line_added_to_a_code_block_of_google_stays_as_typed(google, run_command, draft, new) -> None:
    doc = google.add(google.text(HEADER + "\ue907a: b\nc: d\n\ue907\nEnd.\n"))
    file = draft()
    _edit(file, ("a: b\n", f"a: b\n{new}\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and doc.lines()[1:4] == [("text", "\ue907a: b"), ("text", new), ("text", "c: d")]


@pytest.mark.parametrize(
    "new",
    [
        "```\nmake test\n1. x\nls\n```\n",
        "```\nmake test\n1. ls\n```\n",
        "```\nmake test\n# then\nls\n```\n",
        "```\nmake test\nls\n- x\n```\n",
        "```\n# make test\nls\n```\n",
    ],
)
def test_a_marked_line_in_a_code_fence_that_goes_around_old_lines_is_refused(google, run_command, draft, new) -> None:
    doc = google.add(google.text(HEADER + "Run:\nmake test\nls\nEnd.\n"))
    file = draft()
    _edit(file, ("make test\nls\n", new))
    _apply_refused(run_command, doc, file, "adds or removes the code fence")
    file.write_text(file.read_text().replace("# then\n", "").replace("- x\n", "").replace("1. x\n", "").replace("1. ls", "ls").replace("# make", "make"))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and "```\nmake test\nls\n```\n" in doc.text()


def test_a_real_list_item_in_a_new_code_fence_is_refused(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.text("one\n", bullet=True), google.text("End.\n"))
    file = draft()
    _edit(file, ("- one\n", "```\n- one\n```\n"))
    _apply_refused(run_command, doc, file, "real heading or list item")


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER])
@pytest.mark.parametrize("new", ["New.\n\n", "## New\n\nMore.\n\n"])
def test_new_lines_with_an_empty_one_below_go_below_the_horizontal_line_of_the_header(google, run_command, draft, header, new) -> None:
    doc = google.add(google.text(header), google.horizontal_line(), google.text("Body.\nMore of it.\n"))
    file = draft()
    _edit(file, ("Body.\n", new + "Body.\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    kinds = [token["kind"] if token["kind"] != "char" else token["unit"] for token in doc.tokens]
    assert kinds.index("line") < kinds.index("N"), doc.text()


def test_a_horizontal_line_can_not_be_added(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("Before the table.\n", "Before the table.\n---\n"))
    _apply_refused(run_command, doc, file, "can't be added or moved")


@pytest.mark.parametrize("new", ["First\n\nSecond\n", "First\n\n## Second\n- third\n"])
def test_paragraphs_with_an_empty_line_between_them_below_the_last_table_stay_apart(google, run_command, draft, new) -> None:
    doc = google.add(google.text(HEADER), google.table(["a", "b"]), google.text("\n"))
    file = draft()
    _edit(file, ("| --- | --- |\n\n", "| --- | --- |\n" + new))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert [line for line in draft("again").read_text().splitlines()[3:] if line] == [line for line in new.splitlines() if line], doc.lines()


@pytest.mark.parametrize("below", ["a table", "the end"])
@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER])
@pytest.mark.parametrize("line, how", [("- gone", {"bullet": True}), ("## gone", {"style": "HEADING_2"}), ("1. gone", {"bullet": "number"})])
def test_the_empty_line_that_stays_for_a_deleted_heading_or_item_is_plain(google, run_command, draft, header, line, how, below) -> None:
    doc = google.add(google.text(header + "Above.\n"), google.text("gone\n", **how), google.table(["a", "b"]) if below == "a table" else [])
    file = draft()
    _edit(file, (line + "\n", ""))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and doc.lines(accepted=True)[2] == ("text", ""), doc.lines()


def test_text_near_an_empty_list_item_is_no_item(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.table(["a", "b"]), google.text("\n", bullet=True), google.text("End.\n"))
    file = draft()
    _edit(file, ("| --- | --- |\n\n", "| --- | --- |\nNew.\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and ("text", "New.") in doc.lines(), doc.lines()
    assert ("bullet", "New.") not in doc.lines()


@pytest.mark.parametrize(
    "old, new", [("[[1]](https://example.com/1)", "[[2]](https://example.com/1)"), ("End.\n", "End.\nSee [[2]](https://example.com/2).\n")]
)
def test_a_link_with_brackets_in_its_words_is_refused_and_not_lost(google, run_command, draft, old, new) -> None:
    doc = google.add(google.text(HEADER + "See "), google.text("[1]", link="https://example.com/1"), google.text(" there.\nEnd.\n"))
    file = draft()
    _edit(file, (old, new))
    _apply_refused(run_command, doc, file, "hold brackets")
    _edit(file, (new, old), ("there", "here"))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and "See [[1]](https://example.com/1) here." in doc.view()


def test_a_dash_typed_in_a_real_list_item_can_not_be_told_from_its_bullet(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.text("- odd\n", bullet=True), google.text("End.\n"))
    file = draft()
    _edit(file, ("- odd", "odd"))
    _apply_refused(run_command, doc, file, "this line is a list item")


def test_a_header_write_that_fails_after_the_suggestions_is_reported(google, run_command, draft) -> None:
    doc = google.add(google.text("Owner: Bob · #suggest\nOne two three.\n"))
    file = draft()
    _edit(file, ("Bob", "Jane"), ("two", "2"))
    google.after_write = lambda: setattr(google, "write_failure", 503)
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.exit_code) == ("error", 2) and "The rest is done" in result.reasons and "doc_draft_save" in result.reasons, result
    assert "One 2 three" in doc.text(accepted=True) and "Bob" in doc.text()
    google.write_failure = google.after_write = None
    again = run_command("doc_draft_apply", str(file))
    assert again.exit_code == 2 and "was sent already" in again.reasons and doc.text().count("2") == 1, again


def test_a_draft_without_its_copy_is_an_error(google, run_command, draft) -> None:
    _doc(google)
    file = draft()
    file.with_suffix(".base.json").unlink()
    result = run_command("doc_draft_apply", str(file))
    assert result.exit_code == 2 and "doc_draft_save" in result.reasons and google.writes_received == 0, result


def test_a_doc_that_is_not_there_can_not_be_saved(google, run_command, tmp_path) -> None:
    result = run_command("doc_draft_save", "no-such-doc-0123456789-ABCDEFGHIJKLMNOP", "--dir", str(tmp_path / "draft"))
    assert (result.state, result.exit_code) == ("not_found", 1) and not (tmp_path / "draft").exists(), result


def test_a_dry_run_says_when_the_titles_can_not_be_listed(google, run_command, draft, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    url = "https://docs.google.com/document/d/other-doc-0123456789-ABCDEFGHIJ/edit"
    google.add(google.text(HEADER + "See "), google.text("naming__AA", link=url), google.text(" now.\nEnd.\n"))
    google.list_failure = 503
    file = draft()
    _edit(file, ("End", "The end"))
    result = run_command("doc_draft_apply", str(file), "--dry-run")
    assert result.state == "applied" and any("couldn't be loaded" in warning for warning in result.out["warnings"]), result


LONG = "Waiting for the review of the second draft by the user, who is away until Friday"


@pytest.mark.parametrize("old, new", [("| beta |  |", f"| beta | {LONG} |"), ("| alpha | on |", f"| alpha | {LONG} |")], ids=["empty", "short"])
def test_a_short_table_cell_can_be_filled_with_a_sentence(google, run_command, draft, old, new) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, (old, new))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and ("text", LONG) in doc.lines(), result


@pytest.mark.parametrize("how", ["number", "nested bullet"])
def test_a_list_item_that_is_worded_quite_differently_stays_in_its_list(google, run_command, draft, how) -> None:
    doc = google.add(google.text(HEADER + "Steps:\n"), google.text("Build\nTest\n", bullet=how), google.text("End.\n"))
    file = draft()
    _edit(file, ("Build\n", "Compile every module with the release flags on ned-box\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and doc.lines()[2:4] == [(how, "Compile every module with the release flags on ned-box"), (how, "Test")], doc.lines()


def test_the_first_line_of_a_code_block_of_google_can_be_worded_quite_differently(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Intro.\n\ue907foo\nbar\n\ue907\nEnd.\n"))
    file = draft()
    _edit(file, ("foo", "- xyz"))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and doc.lines()[2:4] == [("text", "\ue907- xyz"), ("text", "bar")], doc.lines()


PARENT, NESTED_ITEM = ("bullet", "a"), ("nested bullet", "b")


@pytest.mark.parametrize(
    "header, above, below",
    [
        (HEADER, [PARENT, NESTED_ITEM], []),
        (SUGGEST_HEADER, [PARENT, NESTED_ITEM], []),
        (SUGGEST_HEADER, [PARENT, NESTED_ITEM], [("text", "Words.")]),
        (HEADER, [PARENT, NESTED_ITEM], [("h2", "Part"), ("text", "Words.")]),
        (SUGGEST_HEADER, [PARENT, NESTED_ITEM], [("nested bullet", "d"), ("bullet", "e")]),
        (HEADER, [PARENT], [NESTED_ITEM, ("text", "Words.")]),
        (HEADER, [PARENT, NESTED_ITEM], [("bullet", "d")]),
    ],
    ids=["last line", "last line, suggested", "above text", "above a heading", "above a nested item", "above the first nested item", "above a top-level item"],
)
def test_a_new_item_beside_a_nested_one_leaves_the_others_alone(google, run_command, draft, header, above, below) -> None:
    kinds = {"text": {}, "h2": {"style": "HEADING_2"}, "bullet": {"bullet": True}, "nested bullet": {"bullet": "nested bullet"}}
    doc = google.add(google.text(header), *(google.text(f"{words}\n", **kinds[kind]) for kind, words in [*above, *below]))
    before = doc.lines()
    file = draft()
    last = {"bullet": "- ", "nested bullet": ""}[above[-1][0]] + above[-1][1]
    _edit(file, (f"\n{last}\n", f"\n{last}\n- new\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and doc.matches([before[0], *above, ("any", "new"), *below]), (result, doc.lines())
    assert bool(doc.suggestions) == (header == SUGGEST_HEADER) and doc.lines(accepted=False) == (before if doc.suggestions else doc.lines())


def test_a_mark_that_would_leave_the_item_nested_is_refused(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.text("a\n", bullet=True), google.text("b\n", bullet="nested bullet"))
    file = draft()
    _edit(file, ("\nb\n", "\n- b\n"))
    _apply_refused(run_command, doc, file, "A list item under another one")


def test_plain_text_in_place_of_an_item_and_above_another_is_no_item(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.text("Gone\n", bullet=True, **GONE), google.text("next\n", bullet=True), google.text("End.\n"))
    file = draft()
    _edit(file, ("- Gone\n", "- Gone\nPlain.\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and doc.lines(accepted=True)[1:3] == [("text", "Plain."), ("bullet", "next")], doc.lines(accepted=True)


@pytest.mark.parametrize("ours", ["One\ntwo three four.\n", "two three four.\nOne\n"], ids=["split", "moved out"])
def test_a_word_that_one_deleted_and_the_other_put_on_its_own_line_is_a_conflict(google, run_command, draft, ours) -> None:
    doc = google.add(google.text(HEADER + "Top.\nOne two three four.\nEnd.\n"))
    file = draft()
    _edit(file, ("One two three four.\n", ours))
    doc.someone_deletes("One ")
    _apply_refused(run_command, doc, file, "conflict", "One two three four.")


def test_a_deleted_line_that_the_other_moved_and_made_a_link_is_a_conflict(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Alpha\nBravo one.\nCharlie two.\nDelta three.\n"))
    file = draft()
    _edit(file, ("Alpha\n", ""), ("Charlie two.\n", "Charlie two.\n[Alpha](https://example.com/a/long/address/of/a/page)\n"))
    doc.someone_deletes("Alpha\n")
    _apply_refused(run_command, doc, file, "conflict", "Alpha")


def test_a_heading_whose_words_start_with_another_mark_is_refused(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.text("Plan\n", style="HEADING_2"), google.text("End.\n"))
    file = draft()
    _edit(file, ("## Plan", "## - New Plan"))
    _apply_refused(run_command, doc, file, "start with another mark")


@pytest.mark.parametrize(
    ("header", "link", "suggested", "old", "new"),
    [
        (HEADER, ANNA, ANNA | BOLD, "Anna", "Anne"),
        (SUGGEST_HEADER, ANNA, ANNA | BOLD, "Anna", "Anne"),
        (HEADER, {}, ANNA, "Ask Anna today", "Tell Bob now"),
        (SUGGEST_HEADER, {}, BOLD, "Ask Anna today", "Tell Bob now"),
    ],
    ids=["edit", "suggest", "link_in_the_middle", "bold_in_the_middle_suggest"],
)
def test_words_whose_format_a_pending_suggestion_changes_are_left(google, run_command, draft, header, link, suggested, old, new) -> None:
    doc = google.add(google.text(header + "Ask Anna today.\nEnd.\n"))
    for token in doc.tokens[slice(*doc.find("Anna"))]:
        token["text_style"], token["style_changes"] = link, {"suggest.old": suggested}
    doc.add_thread("suggestion", "suggest.old", "The user")
    file, before = draft(), doc.snapshot()
    _edit(file, (old, new))
    result = _apply_refused(run_command, doc, file, "changes the format, link or kind")
    (not_made,) = result.out["not_made"]
    assert new in not_made["line"] and doc.snapshot() == before, result


def test_a_word_of_the_header_is_not_taken_for_a_list_item_that_reads_the_same(google, run_command, draft) -> None:
    doc = google.add(google.text("Owner: x - high · #suggest\nThe risk is high.\n"), google.text("high\n", bullet=True), google.text("End.\n"))
    file = draft()
    _edit(file, ("Owner: x - high", "Owner: x - low"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and doc.lines()[0][1].startswith("Owner: x - low") and ("bullet", "high") in doc.lines(accepted=True), doc.lines()


def test_a_line_changes_together_with_the_code_fence_around_it(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Run:\nmake test\nEnd.\n"))
    file = draft()
    _edit(file, ("make test\n", "```\nmake check\n```\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and "Run:\n```\nmake check\n```\nEnd.\n" in doc.text()


def test_a_picture_alone_in_a_list_item_shows(google, draft) -> None:
    google.add(google.text(HEADER), google.picture(), google.text("\n", bullet=True), google.text("End.\n"))
    assert "<!-- something" in draft().read_text()


def test_square_brackets_in_code_are_no_link(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Run it.\nEnd.\n"))
    file = draft()
    _edit(file, ("Run it.", "Run handlers[keys[0]](arg) now."))
    assert run_command("doc_draft_apply", str(file)).state == "applied" and "handlers[keys[0]](arg)" in doc.text()


@pytest.mark.parametrize(
    "comment, reason",
    [
        ({"op": "comment", "find": "One two three", "text": "Why?"}, "The draft changes these words too"),
        ({"op": "reply", "comment_id": "no-such-thread", "text": "Done"}, "The doc has no comment no-such-thread"),
    ],
    ids=["on words that the draft changes", "to a thread that isn't there"],
)
def test_a_comment_that_can_not_be_posted_is_refused_with_the_draft(google, run_command, draft, comment, reason) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("two", "2"))
    file.with_suffix(".comments.json").write_text(json.dumps([comment]))
    _apply_refused(run_command, doc, file, reason)


def test_a_comment_on_a_numbered_match_is_refused_after_someone_changed_the_doc(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Top.\nready\nready\nEnd.\n"))
    file = draft()
    file.with_suffix(".comments.json").write_text(json.dumps([{"op": "comment", "find": "ready", "occurrence": 2, "text": "Really?"}]))
    doc.someone_inserts("Top.", "ready ")
    _apply_refused(run_command, doc, file, "its occurrence may be another one")


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit", "suggest"])
def test_a_comment_on_a_numbered_match_with_the_name_of_a_doc_goes_on_that_match(google, run_command, draft, monkeypatch, header) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    url = "https://docs.google.com/document/d/other-doc-0123456789-ABCDEFGHIJ/edit"
    google.add(google.text("x\n"), doc_id="other-doc-0123456789-ABCDEFGHIJ", title="naming__AA").drive = {"parents": [google.nn_folder_id]}
    name = google.text("naming__AA", link=url)
    doc = google.add(google.text(header + "First, see "), name, google.text(" now.\nThen see "), google.text("naming__AA", link=url), google.text(" now.\n"))
    file = draft()
    comment = {"op": "comment", "find": "see [[naming__AA]] now", "occurrence": 2, "text": "Why?"}
    file.with_suffix(".comments.json").write_text(json.dumps([comment]))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and [thread["quoted"] for thread in doc.comments] == ["see naming__AA now"], result
    assert doc.comments[0]["quoted_from"] == doc.find("Then see")[0] + len("Then ")


def test_a_hundred_reworded_paragraphs_do_not_take_long(google, run_command, draft) -> None:
    paragraphs = [" ".join(f"word{(n * 7 + w * 13) % 397}" for w in range(60)) for n in range(100)]
    doc = google.add(google.text(HEADER + "\n".join(paragraphs) + "\nEnd.\n"))
    file = draft()
    file.write_text(file.read_text().replace("word1", "term1"), encoding="utf-8")
    began = time.process_time()  # the clock would also count the time in which the machine does other work
    assert run_command("doc_draft_apply", str(file), "--dry-run").state == "applied" and "word1" in doc.text()
    assert time.process_time() - began < 30


_COPY = "It also writes a copy.\n"


def _doc_with_a_copy(google):
    return google.add(google.text(HEADER + "The tool saves the doc as a file.\n" + _COPY), google.table(["Job", "When"], ["sync", ""]), google.text("End.\n"))


@pytest.mark.parametrize(
    "ours",
    [[("file.\nIt", "file. It")], [(_COPY, ""), ("| sync |  |", "| sync | It also writes a copy. |")]],
    ids=["joined to the line above", "moved into a cell"],
)
def test_a_deleted_line_does_not_come_back_as_a_part_of_another(google, run_command, draft, ours) -> None:
    doc = _doc_with_a_copy(google)
    file = draft()
    _edit(file, *ours)
    doc.someone_deletes(_COPY)
    _apply_refused(run_command, doc, file, "conflict")


def test_a_deleted_line_that_someone_joined_to_another_is_a_conflict(google, run_command, draft) -> None:
    doc = _doc_with_a_copy(google)
    file = draft()
    _edit(file, (_COPY, ""))
    doc.someone_deletes("\nIt")
    doc.someone_inserts(" also", " It")
    _apply_refused(run_command, doc, file, "conflict")


def test_a_reworded_line_below_a_deleted_item_keeps_its_kind_and_comment(google, run_command, draft) -> None:
    doc = google.add(
        google.text(HEADER),
        google.text("Agents\n", bullet=True),
        google.text("They read the draft first.\n", bullet="nested bullet"),
        google.text("The user reads all changes later.\nEnd.\n"),
    )
    doc.comment_on("reads", "comment.user", "The user")
    file = draft()
    _edit(file, ("They read the draft first.\nThe user reads all changes later.\n", "The user reads the changes later.\nThen the agent makes the edits.\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert doc.lines()[-3:] == [("text", "The user reads the changes later."), ("text", "Then the agent makes the edits."), ("text", "End.")]
    assert "".join(t["unit"] for t in doc.tokens if t.get("anchors")) == "reads"


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit", "suggest"])
@pytest.mark.parametrize("pending", [{"inserted_by": "suggest.1"}, {"deleted_by": "suggest.1"}], ids=["insertion", "deletion"])
def test_a_comment_on_a_numbered_match_is_refused_when_a_suggestion_changes_the_count(google, run_command, draft, header, pending) -> None:
    doc = google.add(google.text(header + "The word stands here.\n"), google.text("A word more. ", **pending), google.text("Then the word again.\nEnd word.\n"))
    doc.add_thread("suggestion", "suggest.1", "Other")
    file = draft()
    count = file.read_text().count("word")
    comments = file.with_suffix(".comments.json")
    comments.write_text(json.dumps([{"op": "comment", "find": "word", "occurrence": count, "text": "Why?"}]))
    if header == HEADER and "inserted_by" in pending:  # a direct edit leaves the suggested insertion out of the count too
        assert run_command("doc_draft_apply", str(file)).state == "applied" and doc.comments[-1]["plainTextQuote"] == "word"
    else:
        _apply_refused(run_command, doc, file, "changes how often these words count")


@pytest.mark.parametrize(
    ("bullet", "inserted_by"), [("number", None), ("number", "suggest.a"), (False, None)], ids=["item_added", "item_suggested", "plain_line_added"]
)
def test_a_comment_on_an_item_by_its_number_is_refused_after_the_number_went_to_another_item(google, run_command, draft, bullet, inserted_by) -> None:
    doc = google.add(google.text(HEADER), google.text("one\nWhen A\nWhen B\n", bullet="number"), google.text("End.\n"))
    file = draft()
    file.with_suffix(".comments.json").write_text(json.dumps([{"op": "comment", "find": "3. When", "text": "Why?"}]))
    place = doc.find("When A" if bullet else "End.")[0]
    doc.tokens[place:place] = google.text("added\n", bullet=bullet, inserted_by=inserted_by)
    doc.revision += 1
    if inserted_by:
        doc.add_thread("suggestion", inserted_by, "The user")
    if bullet:
        _apply_refused(run_command, doc, file, "without the number")
    else:
        assert run_command("doc_draft_apply", str(file)).state == "applied"
        assert doc.comments[0]["quoted_from"] == doc.find("When B")[0]


@pytest.mark.parametrize("change", [("- top\n", "- top\n  - sub item\n"), ("- second", "  - second")], ids=["added", "changed"])
def test_an_indented_list_item_is_refused(google, run_command, draft, change) -> None:
    doc = google.add(google.text(HEADER), google.text("top\nsecond\n", bullet=True), google.text("End.\n"))
    file = draft()
    _edit(file, change)
    _apply_refused(run_command, doc, file, "from an indented `- ` line")


@pytest.mark.parametrize("title, header", [("some__prompt", HEADER), ("some__instructions", SUGGEST_HEADER)])
def test_an_indented_list_item_goes_in_as_typed_in_a_doc_that_holds_a_files_text(google, run_command, draft, title, header) -> None:
    doc = google.add(google.text(header + "Steps:\n"), google.text("top\n", bullet=True), google.text("End.\n"), title=title)
    file = draft()
    _edit(file, ("Steps:\n", "Steps:\n  - one\n"), ("- top\n", "- top\n    - sub item\n"))
    result = run_command("doc_draft_apply", str(file))
    expected = [("text", "Steps:"), ("text", "  - one"), ("bullet", "top"), ("text", "    - sub item"), ("text", "End.")]
    assert result.state == "applied" and doc.lines()[1:] == expected, (result, doc.lines())


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit", "suggest"])
def test_an_old_line_that_becomes_an_indented_list_item_reads_as_typed_in_a_doc_that_holds_a_files_text(google, run_command, draft, header) -> None:
    doc = google.add(google.text(header + "Steps:\nplain words\n"), google.text("top\nlast\n", bullet=True), google.text("End.\n"), title="some__prompt")
    before = doc.lines()
    file = draft()
    _edit(file, ("plain words\n", "  - plain words\n"), ("- last\n", "  - last\n"))
    result = run_command("doc_draft_apply", str(file))
    expected = [("text", "Steps:"), ("text", "  - plain words"), ("bullet", "top"), ("text", "  - last"), ("text", "End.")]
    assert result.state == "applied" and doc.lines()[1:] == expected, (result, doc.lines())
    assert header == HEADER or doc.lines(accepted=False) == before


@pytest.mark.parametrize("new", ["Middle text\n", "## Middle\nand text\n"])
def test_text_can_be_added_at_the_empty_line_between_two_tables(google, run_command, draft, new) -> None:
    doc = google.add(google.text(HEADER), google.table(["a", "b"]), google.text("\n"), google.table(["c", "d"]), google.text("End.\n"))
    file = draft()
    _edit(file, ("| c | d |", new + "| c | d |"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and "\n" + new.replace("## ", "") in doc.text(), (result, doc.text())
    assert ("h2", "Middle") in doc.lines() or "##" not in new


def _spy_on_json(monkeypatch, doc, change) -> None:
    """Change what Google returns for each block of the doc's body, for what the fake can't hold."""
    as_json = doc.as_json

    def changed(parameters):
        out = as_json(parameters)
        for tab in out.get("tabs") or []:
            for element in tab["documentTab"]["body"]["content"]:
                change(element)
        return out

    monkeypatch.setattr(doc, "as_json", changed)


@pytest.mark.parametrize("new", ["---", "<!-- something that the draft can't show -->"])
def test_a_horizontal_line_in_place_of_a_line_is_refused(google, run_command, draft, new) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("Before the table.", new))
    _apply_refused(run_command, doc, file, "can't be added or moved this way")


def test_more_spaces_after_the_dash_still_make_a_list_item(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("- an item\n", "-  an item, longer\n-   another\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert [line for line in doc.lines() if line[0] == "bullet"] == [("bullet", "an item, longer"), ("bullet", "another")], doc.lines()


def test_a_whole_code_block_of_google_can_not_be_removed(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\n\ue907uv sync\nls\n\ue907\nEnd.\n"))
    file = draft()
    _edit(file, ("uv sync\nls\n\n", ""))
    _apply_refused(run_command, doc, file, "whose frame would stay behind")


def test_lines_below_a_code_block_stay_out_of_it_when_its_empty_line_goes(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "\ue907uv sync\nls\n\ue907\nEnd.\n"))
    file = draft()
    _edit(file, ("ls\n\nEnd.", "ls\nThen wait.\nEnd."))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert doc.text().index("ls\n\ue907") < doc.text().index("Then wait."), doc.text()


def test_words_added_to_a_short_line_leave_its_comment(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Costs\nEnd.\n"))
    doc.comment_on("Costs", "comment.user", "The user")
    file = draft()
    _edit(file, ("Costs", "Costs of the whole plan for the next two years, in dollars"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and not any("open comment" in w for w in result.out["warnings"]), result
    assert "".join(t["unit"] for t in doc.tokens if t.get("anchors")) == "Costs"


@pytest.mark.parametrize("header, is_warned", [(HEADER, True), (SUGGEST_HEADER, False)], ids=["edit", "suggest"])
def test_a_warning_names_each_comment_that_loses_all_its_words(google, run_command, draft, header, is_warned) -> None:
    doc = google.add(google.text(header + "The plan costs forty dollars.\nEnd.\n"))
    doc.comment_on("forty", "comment.user", "The user")
    file = draft()
    _edit(file, ("forty", "fifty"))
    for more in (["--dry-run"], []):
        result = run_command("doc_draft_apply", str(file), *more)
        assert any("open comment on 'forty'" in w for w in result.out["warnings"]) == is_warned, result


@pytest.mark.parametrize("mode, is_warned", [("auto", True), ("suggest", False)])
def test_a_comment_on_a_header_that_is_edited_directly_is_named_too(google, run_command, draft, mode, is_warned) -> None:
    doc = google.add(google.text("Owner: anna · #suggest\nBody.\n"))
    doc.comment_on("anna", "comment.user", "The user")
    file = draft()
    _edit(file, ("anna", "berta"))
    for more in (["--dry-run"], []):
        result = run_command("doc_draft_apply", str(file), "--mode", mode, *more)
        assert result.state == "applied", result
        assert any("open comment on 'anna'" in w for w in result.out["warnings"]) == is_warned, result


@pytest.mark.parametrize("kind", ["suggestedParagraphStyleChanges", "suggestedBulletChanges"])
def test_a_line_whose_kind_a_pending_suggestion_changes_can_not_be_removed(google, run_command, draft, monkeypatch, kind) -> None:
    doc = google.add(google.text(HEADER + "Above.\nThe plan.\nEnd.\n"))

    def suggest(element) -> None:
        paragraph = element.get("paragraph") or {}
        if any(part.get("textRun", {}).get("content") == "The plan.\n" for part in paragraph.get("elements", [])):
            paragraph[kind] = {"suggest.old": {}}

    _spy_on_json(monkeypatch, doc, suggest)
    file = draft()
    _edit(file, ("The plan.\n", ""))
    _apply_refused(run_command, doc, file, "changes the format, link or kind")


@pytest.mark.parametrize("why", ["reaches over several rows", "pinned header"])
def test_no_row_is_added_below_a_merged_cell_or_a_pinned_header(google, run_command, draft, monkeypatch, why) -> None:
    doc = _doc(google)

    def mark(element) -> None:
        for row in (element.get("table") or {}).get("tableRows", [])[:1]:
            if why == "pinned header":
                row["tableRowStyle"] = {"tableHeader": True}
            else:
                row["tableCells"][0]["tableCellStyle"] = {"rowSpan": 2, "columnSpan": 1}

    _spy_on_json(monkeypatch, doc, mark)
    file = draft()
    _edit(file, ("| alpha | on |\n", "| new | off |\n| alpha | on |\n"))
    _apply_refused(run_command, doc, file, why)


def test_a_reply_needs_the_id_of_its_own_kind_of_thread(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "The plan."), google.text(" More.", inserted_by="suggest.1"), google.text("\nEnd.\n"))
    doc.add_thread("suggestion", "suggest.1", "Other")
    file = draft()
    file.with_suffix(".comments.json").write_text(json.dumps([{"op": "reply", "comment_id": "suggest.1", "text": "Done"}]))
    _apply_refused(run_command, doc, file, "The doc has no comment suggest.1")


def test_a_numbered_match_is_compared_by_its_place_and_not_by_the_count(google, run_command, draft) -> None:
    doc = google.add(
        google.text(SUGGEST_HEADER + "One plan. "),
        google.text("A plan goes. ", deleted_by="suggest.1"),
        google.text("A plan comes. ", inserted_by="suggest.2"),
        google.text("The last plan.\nEnd.\n"),
    )
    doc.add_thread("suggestion", "suggest.1", "Other")
    doc.add_thread("suggestion", "suggest.2", "Other")
    file = draft()
    file.with_suffix(".comments.json").write_text(json.dumps([{"op": "comment", "find": "plan", "occurrence": 2, "text": "Why?"}]))
    _apply_refused(run_command, doc, file, "changes how often these words count")


def test_a_rewritten_line_keeps_the_mark_that_was_typed_in_it(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Above.\n- alpha\nEnd.\n"))
    file = draft()
    before = doc.lines()[2]
    text = file.read_text()
    file.write_text(text.replace("alpha", "quite other words stand here now, and more of them come below"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert doc.lines()[2] == (before[0], "- quite other words stand here now, and more of them come below"), doc.lines()


def test_the_need_for_a_cold_read_is_said_when_nothing_is_written_too(google, run_command, draft, monkeypatch) -> None:
    from nn_gdocs import doc_draft

    monkeypatch.setattr(doc_draft, "cold_read_line", lambda raw: "Needs a cold read.")
    doc = _doc(google)
    file = draft()
    assert run_command("doc_draft_save", google.doc_id, "--dir", str(file.parent / "two")).out["cold_read"] == "Needs a cold read."
    _edit(file, ("Before the table.", "---"))
    assert _apply_refused(run_command, doc, file, "can't be added").out["cold_read"] == "Needs a cold read."


def test_a_suggestion_forced_on_an_edit_doc_holds_the_header_and_the_body(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("Owner: x", "Owner: y"), ("two", "2"))
    result = run_command("doc_draft_apply", str(file), "--mode", "suggest")
    assert (result.state, result.out["write_mode"]) == ("applied", "SUGGEST"), result
    assert "Owner: x" in doc.text(accepted=False) and "One two" in doc.text(accepted=False)
    assert "Owner: y" in doc.text(accepted=True) and "One 2" in doc.text(accepted=True)


@pytest.mark.parametrize("change", [("| alpha |  |", "| alpha | on |"), ("| beta | due  |", "| beta |  |")], ids=["filled", "emptied"])
def test_a_table_cell_with_a_picture_is_not_filled_or_emptied(google, run_command, draft, change) -> None:
    table = google.table(["Name", "State"], ["alpha", ""], ["beta", "due "])
    for cell in [n for n, token in enumerate(table) if token["kind"] == "cell"][:2:-1][::2]:  # the last cell of each of the two rows
        end = next(n for n in range(cell, len(table)) if table[n].get("unit") == "\n")
        table[end:end] = google.picture()
    doc = google.add(google.text(HEADER), table, google.text("End.\n"))
    file = draft()
    _edit(file, change)
    before = doc.snapshot()
    _apply_refused(run_command, doc, file, "picture")
    assert doc.snapshot() == before


# Smart chips. The draft shows one as <chip: WORDS>, and doc.text_with_chips() as ⟨WORDS⟩, so that a mark that is only typed can't pass for a chip.


def _with_chips(google, words: str, **options) -> list[dict]:
    """Tokens for words in which each ⟨WORDS⟩ is a real chip. Each has other words, to tell them apart."""
    kinds = {"Ann Lee": "person", "The plan": "richLink", "Done": "dropdown"}
    parts = re.split("⟨(.+?)⟩", words)
    return [
        token
        for number, part in enumerate(parts)
        for token in (google.chip(kinds.get(part, "dateElement"), part) if number % 2 else google.text(part, **options))
    ]


def _chip_doc(google, header: str = HEADER):
    table = google.table(["Name", "Due"], ["alpha", "A"], ["beta", "B"])
    for unit, cell in (("A", "due ⟨Jan 8⟩"), ("B", "⟨Jan 9⟩")):
        place = next(n for n, token in enumerate(table) if token.get("unit") == unit)
        table[place : place + 1] = _with_chips(google, cell)
    lines = "Due ⟨Jan 5⟩, then.\n⟨Ann Lee⟩ asks.\n⟨Done⟩\nSee ⟨The plan⟩⟨Jan 6⟩ now.\n"
    return google.add(google.text(header), _with_chips(google, lines), table, google.text("End.\n"))


def test_the_draft_shows_a_chip_by_its_words_and_other_things_as_before(google, draft) -> None:
    _chip_doc(google)
    lines = "Due <chip: Jan 5>, then.\n<chip: Ann Lee> asks.\n<chip: Done>\nSee <chip: The plan><chip: Jan 6> now.\n"
    table = "| Name | Due |\n| --- | --- |\n| alpha | due <chip: Jan 8> |\n| beta | <chip: Jan 9> |\n"
    assert draft().read_text() == HEADER + lines + table + "End.\n"
    suggested = google.text("only suggested", inserted_by="suggest.a")
    doc = google.add(google.text(HEADER), google.picture(), google.text("\n"), suggested, google.text("\n"), _with_chips(google, "- ⟨Done⟩\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    assert draft("again").read_text() == f"{HEADER}{HIDDEN['picture']}\n{HIDDEN['picture']}\n- <chip: Done>\n"


def test_a_suggested_chip_is_left_out_of_the_draft_and_one_that_is_pending_deletion_shows_and_both_stay(google, run_command, draft) -> None:
    added = google.chip("dateElement", "Jan 5", inserted_by="suggest.a")
    gone = google.chip("person", "Ann Lee", deleted_by="suggest.b")
    doc = google.add(google.text(HEADER + "Due "), added, google.text(", then ask "), gone, google.text(" now.\n"))
    for name in ("suggest.a", "suggest.b"):
        doc.add_thread("suggestion", name, "The user")
    file = draft()
    assert file.read_text() == HEADER + "Due , then ask <chip: Ann Lee> now.\n"
    _edit(file, ("Due ,", "Set ,"), ("then ask", "then call"), ("now.", "today."))
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, doc.text_with_chips()) == ("applied", HEADER + "Set ⟨Jan 5⟩, then call  today.\n"), result
    assert doc.text_with_chips(accepted=False) == HEADER + "Set , then call ⟨Ann Lee⟩ today.\n"


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit", "suggest"])
def test_the_words_around_a_chip_can_be_changed_and_it_stays(google, run_command, draft, header) -> None:
    doc = _chip_doc(google, header)
    before = doc.text_with_chips()
    changes = [
        ("Due ⟨Jan 5⟩, then.", "Set for ⟨Jan 5⟩, at noon."),
        ("⟨Ann Lee⟩ asks.", "⟨Ann Lee⟩ answers."),
        ("⟨Done⟩\n", "⟨Done⟩ at last\n"),
        ("See ⟨The plan⟩⟨Jan 6⟩ now.", "Read ⟨The plan⟩⟨Jan 6⟩ today."),
    ]
    file = draft()
    _edit(file, *((_marks(old), _marks(new)) for old, new in changes))
    result = run_command("doc_draft_apply", str(file))
    expected = before
    for old, new in changes:
        expected = expected.replace(old, new)
    assert (result.state, doc.text_with_chips()) == ("applied", expected), result
    assert doc.text_with_chips(accepted=False) == (before if header == SUGGEST_HEADER else expected)


def _marks(words: str) -> str:
    return words.replace("⟨", "<chip: ").replace("⟩", ">")


@pytest.mark.parametrize(
    "header, old, new",
    [
        (HEADER, "due ⟨Jan 8⟩", "until ⟨Jan 8⟩"),
        (SUGGEST_HEADER, "due ⟨Jan 8⟩", "⟨Jan 8⟩"),
        (HEADER, "due ⟨Jan 8⟩", "⟨Jan 8⟩"),
        (SUGGEST_HEADER, "⟨Jan 9⟩", "⟨Jan 9⟩ at noon"),
    ],
    ids=["changed", "deleted, suggested", "deleted", "added behind a chip that was alone"],
)
def test_the_words_beside_a_chip_in_a_table_cell_can_be_changed_and_it_stays(google, run_command, draft, header, old, new) -> None:
    doc = _chip_doc(google, header)
    before = doc.text_with_chips()
    file = draft()
    _edit(file, (f"| {_marks(old)} |", f"| {_marks(new)} |"))
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, doc.text_with_chips()) == ("applied", before.replace(old, new)), result


@pytest.mark.parametrize(
    "header, new",
    [(SUGGEST_HEADER, "Above.\nNew one.\n⟨Done⟩\nBelow.\n"), (HEADER, "Above.\n⟨Done⟩\nNew two.\nBelow.\n"), (SUGGEST_HEADER, "⟨Done⟩\n")],
    ids=["line above, suggested", "line below", "lines deleted, suggested"],
)
def test_lines_beside_one_that_is_only_a_chip_are_added_and_deleted(google, run_command, draft, header, new) -> None:
    doc = google.add(google.text(header), _with_chips(google, "Above.\n⟨Done⟩\nBelow.\n"), google.text("End.\n"))
    file = draft()
    _edit(file, (_marks("Above.\n⟨Done⟩\nBelow.\n"), _marks(new)))
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, doc.text_with_chips()) == ("applied", f"{header}{new}End.\n"), result


@pytest.mark.parametrize(
    "changes",
    [
        [("⟨Jan 5⟩", "⟨Jan 7⟩")],
        [("Due ⟨Jan 5⟩, then.", "Due , then."), ("End.", "End ⟨Jan 5⟩.")],
        [("Due ⟨Jan 5⟩, then.\n", ""), ("End.\n", "End.\nDue ⟨Jan 5⟩, then.\n")],
        [("Due ⟨Jan 5⟩, then.", "Due , then.")],
        [("⟨Done⟩\n", "")],
        [("Due ⟨Jan 5⟩, then.\n", "")],
        [("| due ⟨Jan 8⟩ |", "| due |")],
        [("End.", "End ⟨Jan 7⟩.")],
        [("End.", "End ⟨Jan 5⟩.")],
        [("Due ⟨Jan 5⟩, then.", "Due ⟨Jan 5⟩, then ⟨Jan 5⟩.")],
        [("⟨Ann Lee⟩ asks", "Here ⟨Ann Lee⟩ asks")],
        [("| ⟨Jan 9⟩ |", "| on ⟨Jan 9⟩ |")],
        [("⟨The plan⟩⟨Jan 6⟩", "⟨The plan⟩ by ⟨Jan 6⟩")],
    ],
    ids=[
        *("changed", "moved to another line", "moved with its line"),
        *("deleted", "deleted with its line, which has nothing else", "deleted with its line", "deleted in a table cell"),
        *("typed", "copied", "copied within its line"),
        *("words in front of one that starts a line", "words in front of one that starts a cell", "words between two"),
    ],
)
def test_a_change_to_a_chip_itself_is_not_made(google, run_command, draft, changes) -> None:
    doc = _chip_doc(google)
    before = doc.snapshot()
    file = draft()
    _edit(file, *((_marks(old), _marks(new)) for old, new in changes), ("Name", "The name"))
    result = _apply_refused(run_command, doc, file)
    entries = [(line["line"], line["reason"]) for line in result.out["not_made"]]
    assert entries and len(set(entries)) == len(entries) and doc.snapshot() == before, result
    assert all(re.search(r"\bchip", re.sub("<chip: .+?>", "", reason)) for _, reason in entries), result


def test_words_that_would_go_in_front_of_a_chip_that_starts_its_line_are_not_made_and_the_reason_says_where_they_can_go(google, run_command, draft) -> None:
    doc = _chip_doc(google)
    before = doc.snapshot()
    file = draft()
    _edit(file, (_marks("⟨Ann Lee⟩ asks."), _marks("asks ⟨Ann Lee⟩.")))
    result = _apply_refused(run_command, doc, file, "behind")
    assert result.out["not_made"] and doc.snapshot() == before, result


@pytest.mark.parametrize("words", ["", "beta"], ids=["only chips", "a word too"])
def test_a_row_is_added_below_one_with_chips_only_if_that_has_words(google, run_command, draft, words) -> None:
    table = google.table(["Name", "Due"], ["A", "B"])
    for unit, cell in (("A", f"{words}⟨Ann Lee⟩"), ("B", "⟨Jan 9⟩")):
        place = next(n for n, token in enumerate(table) if token.get("unit") == unit)
        table[place : place + 1] = _with_chips(google, cell)
    doc = google.add(google.text(HEADER), table, google.text("End.\n"))
    before, row = doc.snapshot(), f"| {words}<chip: Ann Lee> | <chip: Jan 9> |\n"
    file = draft()
    _edit(file, (row, row + "| gamma | on |\n"))
    if words:
        assert run_command("doc_draft_apply", str(file)).state == "applied"
        assert doc.text_with_chips() == HEADER + "Name\nDue\nbeta⟨Ann Lee⟩\n⟨Jan 9⟩\ngamma\non\nEnd.\n"
    else:
        result = _apply_refused(run_command, doc, file)
        assert result.out["not_made"] and re.search(r"\bchip", re.sub("<chip: .+?>", "", result.reasons)) and doc.snapshot() == before, result


@pytest.mark.parametrize(
    "header, old, new",
    [
        (HEADER, "See ⟨Ann Lee⟩ now", "See now ⟨Ann Lee⟩"),
        (SUGGEST_HEADER, "See ⟨Ann Lee⟩ now", "See now ⟨Ann Lee⟩"),
        (HEADER, "Due ⟨Jan 5⟩, then.", "Due, then ⟨Jan 5⟩."),
        (SUGGEST_HEADER, "See ⟨The plan⟩ now", "⟨The plan⟩ See now"),
        (HEADER, "See ⟨The plan⟩⟨Jan 6⟩ now", "See ⟨Jan 6⟩⟨The plan⟩ now"),
    ],
    ids=["to the end", "to the end, suggested", "before a full stop", "to the start, suggested", "swapped"],
)
def test_a_chip_is_moved_within_its_line_exactly_or_not_at_all(google, run_command, draft, header, old, new) -> None:
    """The words change around the chip, which stays. The contract doesn't promise which of these moves are made."""
    doc = google.add(google.text(header), _with_chips(google, f"Above.\n{old}\nEnd.\n"))
    before = doc.text_with_chips()
    file = draft()
    _edit(file, (_marks(old), _marks(new)))
    result = run_command("doc_draft_apply", str(file))
    if result.state != "applied":
        assert result.state == "refused" and ["only where the doc has" in line["reason"] for line in result.out["not_made"]] == [True], result
    expected = before.replace(old, new) if result.state == "applied" else before
    assert doc.text_with_chips() == expected and doc.text_with_chips(accepted=False) == (before if header == SUGGEST_HEADER else expected), result


@pytest.mark.parametrize("theirs", ["chip renamed", "chip deleted", "same word"])
def test_what_others_did_beside_or_to_a_chip_after_the_draft_was_saved(google, run_command, draft, theirs) -> None:
    doc = _chip_doc(google)
    file = draft()
    _edit(file, (_marks("See ⟨The plan⟩⟨Jan 6⟩ now."), _marks("Read ⟨The plan⟩⟨Jan 6⟩ now.")))
    place = next(n for n, token in enumerate(doc.tokens) if token.get("shows") == "The plan")
    if theirs == "same word":
        doc.someone_inserts("See ", "Now ")
    else:
        doc.tokens[place : place + 1] = google.chip("richLink", "The new plan") if theirs == "chip renamed" else []
        doc.revision += 1
    if theirs == "chip renamed":  # chips are compared by their place, so this is no conflict
        result = run_command("doc_draft_apply", str(file))
        assert result.state == "applied" and "\nRead ⟨The new plan⟩⟨Jan 6⟩ now.\n" in doc.text_with_chips(), result
    else:
        assert _apply_refused(run_command, doc, file, "someone changed").out["conflicts"]


@pytest.mark.parametrize("kind", ["suggestedParagraphStyleChanges", "suggestedBulletChanges"])
def test_the_last_line_is_not_removed_when_a_pending_suggestion_changes_its_kind(google, run_command, draft, monkeypatch, kind) -> None:
    doc = google.add(google.text(HEADER + "Above.\nThe plan.\n"))

    def suggest(element) -> None:
        paragraph = element.get("paragraph") or {}
        if any(part.get("textRun", {}).get("content") == "The plan.\n" for part in paragraph.get("elements", [])):
            paragraph[kind] = {"suggest.old": {}}

    _spy_on_json(monkeypatch, doc, suggest)
    file = draft()
    _edit(file, ("The plan.\n", ""))
    _apply_refused(run_command, doc, file, "changes the format, link or kind")


def test_text_with_an_item_between_a_nested_and_a_numbered_item_leaves_those_alone(google, run_command, draft) -> None:
    doc = google.add(
        google.text(HEADER),
        google.text("a\n", bullet=True),
        google.text("b\n", bullet="nested bullet"),
        google.text("one\n", bullet="number"),
        google.text("End.\n"),
    )
    file = draft()
    _edit(file, ("b\n1. one", "b\nPlain text.\n- c\n1. one"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    above, below = [("bullet", "a"), ("nested bullet", "b")], [("number", "one"), ("text", "End.")]
    assert doc.matches([doc.lines()[0], *above, ("any", "Plain text."), ("any", "c"), *below]), doc.lines()


@pytest.mark.parametrize("new", ["- - a point", "## - a part"])
def test_a_new_line_with_two_marks_is_refused(google, run_command, draft, new) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("Before the table.\n", f"Before the table.\n{new}\n"))
    _apply_refused(run_command, doc, file, "start with another mark")


def test_a_sent_draft_of_a_tab_says_how_to_read_that_tab(google, run_command, tmp_path) -> None:
    doc = _doc(google)
    google.add_tab(doc, google.text("One two in the second tab.\n"))
    file = Path(run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / "tab"), "--tab", "t.second").out["draft"])
    _edit(file, ("two", "2"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert f"read {google.doc_id} --tab t.second --pending_suggestions mark" in run_command("doc_draft_apply", str(file)).reasons


@pytest.mark.parametrize("title, is_kept", [("some__prompt", True), ("some__instructions", True), ("some__HLD", False)])
def test_added_empty_lines_stay_in_a_doc_that_holds_a_files_text(google, run_command, draft, title, is_kept) -> None:
    doc = google.add(google.text(HEADER + "One.\nTwo.\nThree.\nFour.\n"), title=title)
    file = draft()
    _edit(file, ("Two.\n", "Two.\n\nNew.\n\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    words = ["One.", "Two.", "", "New.", "", "Three.", "Four."]
    assert doc.text().split("\n")[1:-1] == [word for word in words if word or is_kept]


def test_a_draft_whose_write_can_not_be_read_back_is_not_sent_again(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("two", "2"))
    google.read_failure_after_write = 503
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.exit_code, result.out["changed"]) == ("partly_applied", 1, True), result
    assert [change["status"] for change in result.out["changes"]] == ["unverified"]
    assert any("read the doc before sending any of these changes again" in warning for warning in result.out["warnings"]), result
    google.read_failure_after_write = None
    again = run_command("doc_draft_apply", str(file))
    assert again.exit_code == 2 and "was sent already" in again.reasons and doc.text().count("One 2 three") == 1


# Numbered lists (section 2).


def _numbered_doc(google, header: str = HEADER):
    return google.add(google.text(header + "Steps:\n"), google.text("one\ntwo\nthree\n", bullet="number"), google.text("End.\n"))


def test_the_draft_shows_the_numbers_that_read_shows_beside_a_suggested_item(google, draft) -> None:
    items = [google.text(f"{words}\n", bullet="number", inserted_by=by) for words, by in (("one", None), ("two", "suggest.a"), ("three", None))]
    google.add(google.text(HEADER), *items, google.text("End.\n")).add_thread("suggestion", "suggest.a", "The user")
    assert draft().read_text() == HEADER + "1. one\n3. three\nEnd.\n"


def _insert_numbered_item(doc, before: str) -> None:
    doc.someone_inserts(before, "run tests\n", bullet="number")


@pytest.mark.parametrize(
    ("saved", "ours", "theirs", "after"),
    [
        (
            "Mid.\nPlain.\n1. x\n2. run tests\n",
            "Mid.\n1. run tests\n2. merge\nPlain.\n1. x\n2. run tests\n",
            lambda _: None,
            "Mid.\n+1. run tests\n+2. merge\nPlain.\n1. x\n2. run tests\n",
        ),
        (
            "1. first\nMid.\n2. run tests\nPlain.\n",
            "1. first\nMid.\n9. run tests\nThen:\n2. run tests\nPlain.\n",
            lambda _: None,
            "1. first\nMid.\n+9. run tests\nThen:\n2. run tests\nPlain.\n",
        ),
        (
            "1. first\nMid.\nPlain.\n2. x\n3. run tests\n",
            "1. first\nMid.\n1. run tests\nPlain.\n2. x\n",
            lambda doc: _insert_numbered_item(doc, "first"),
            "1. run tests\n2. first\nMid.\n+1. run tests\nPlain.\n3. x\n",
        ),
        (
            "1. first\n2. run tests\nMid.\nPlain.\n",
            "1. first\n2. run tests\nMid.\n1. merge\n2. run tests\nPlain.\n",
            lambda doc: _insert_numbered_item(doc, "first"),
            "1. run tests\n2. first\n3. run tests\nMid.\n+1. merge\n+2. run tests\nPlain.\n",
        ),
        (
            "1. first\nMid.\n2. run tests\nPlain.\nLow.\n",
            "1. first\nMid.\n1. run tests\nThen:\n2. run tests\nPlain.\nLow.\n",
            lambda doc: _insert_numbered_item(doc, "End."),
            "1. first\nMid.\n+1. run tests\nThen:\n2. run tests\nPlain.\nLow.\n3. run tests\n",
        ),
        (
            "1. first\n2. run tests\nMid.\nrun tests\n",
            "1. first\n2. run tests\nMid.\n1. run tests\n",
            lambda doc: _insert_numbered_item(doc, "first"),
            "1. run tests\n2. first\n3. run tests\nMid.\n+1. run tests\n",
        ),
        (
            "1. run tests\nMid.\nrun tests\nmerge\n",
            "1. run tests\nMid.\n1. run tests\n2. merge\n",
            lambda doc: _insert_numbered_item(doc, "merge"),
            "1. run tests\nMid.\n+1. run tests\n2. run tests\n+2. merge\n",
        ),
        (
            "1. run tests\n2. first\nMid.\nPlain.\n",
            "1. run tests\n2. first\nMid.\n1. merge\n2. run tests\nPlain.\n",
            lambda doc: doc.someone_deletes("run tests\n"),
            "1. first\nMid.\n+1. merge\n+2. run tests\nPlain.\n",
        ),
        (
            "run tests\nMid.\n1. first\n2. run tests\n",
            "2. run tests\nMid.\n1. first\n2. run tests\n",
            lambda doc: doc.someone_deletes("first\nrun tests\n"),
            "+2. run tests\nMid.\n",
        ),
        (
            "1. first\n2. run tests\nMid.\n",
            "1. run tests\nMid.\n1. build\n2. run tests\n",
            lambda doc: doc.someone_inserts("Mid.", "New "),
            "1. run tests\nNew Mid.\n+1. build\n+2. run tests\n",
        ),
    ],
    ids=[
        "nothing_by_others",
        "nothing_by_others_and_another_number",
        "one_added_and_ours_moved",
        "one_added",
        "one_added_below",
        "one_added_and_a_plain_line_numbered",
        "one_added_right_below_a_numbered_plain_line",
        "one_deleted",
        "one_deleted_and_a_plain_line_numbered_like_it",
        "words_added_and_the_old_item_renumbered",
    ],
)
def test_a_new_number_stays_when_an_item_has_the_same_words(google, run_command, draft, saved, ours, theirs, after) -> None:
    """Also when someone else changed the doc after the draft was saved. In ``after``, + marks a new number: typed text or a real item."""

    def kinds(line: str) -> list[tuple[str, str]]:
        mark, number, words = re.fullmatch(r"(\+?)(\d\. )?(.*)", line).groups()
        return [("number", words) if number else ("text", words), *([("text", number + words)] if mark else [])]

    lines = [kinds(line)[0] for line in f"{HEADER}{saved}End.".splitlines()]
    doc = google.add(*(google.text(f"{words}\n", bullet="number" if kind == "number" else False) for kind, words in lines))
    file = draft()
    _edit(file, (f"{HEADER}{saved}End.\n", f"{HEADER}{ours}End.\n"))
    theirs(doc)
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    after = f"{HEADER}{after}End.\n"
    assert draft("draft again").read_text() == after.replace("+", "")
    assert all(line in kinds(wanted) for line, wanted in zip(doc.lines(), after.splitlines(), strict=True)), doc.lines()


@pytest.mark.parametrize("changes", [[], [("2. two", "7. two")], [("2. two", "1. two"), ("3. three", "1. three")]], ids=len)
def test_items_that_differ_only_in_their_numbers_are_unchanged(google, run_command, draft, changes) -> None:
    doc = _numbered_doc(google)
    file, before = draft(), doc.snapshot()
    _edit(file, *changes)
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.out["changed"], google.writes_received) == ("applied", False, 0) and doc.snapshot() == before, result


@pytest.mark.parametrize(("header", "below"), [(HEADER, "3. three"), (SUGGEST_HEADER, "2. three")], ids=["old_numbers_below", "new_numbers_below_suggested"])
def test_only_the_item_that_is_deleted_is_written(google, run_command, draft, header, below) -> None:
    doc = _numbered_doc(google, header)
    doc.comment_on("three", "comment.a", "The user")
    file = draft()
    _edit(file, ("2. two\n3. three\n", below + "\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and len(result.out["changes"]) == 1, result
    assert doc.lines()[1:] == [("text", "Steps:"), ("number", "one"), ("number", "three"), ("text", "End.")], doc.lines()
    assert sum("anchors" in token for token in doc.tokens) == len("three")


@pytest.mark.parametrize(
    ("header", "old", "new"),
    [
        (HEADER, "2. two", "2. two more words"),
        (SUGGEST_HEADER, "2. two", "2. 2 words"),
        (HEADER, "2. two", "4. two more words"),
        (HEADER, "2. \ttwo", "2. \ttwo more words"),
        (SUGGEST_HEADER, "2.  two", "2.  2 words"),
    ],
    ids=["words_added", "words_replaced_suggested", "another_number", "tab_in_front", "space_in_front_suggested"],
)
def test_an_item_whose_words_change_stays_in_its_place_in_the_list(google, run_command, draft, header, old, new) -> None:
    items = f"one\n{old.removeprefix('2. ')}\nthree\n"
    doc = google.add(google.text(header + "Steps:\n"), google.text(items, bullet="number"), google.text("End.\n"))
    file = draft()
    _edit(file, (old, new))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and doc.lines()[2:5] == [("number", "one"), ("number", new[3:]), ("number", "three")], (result, doc.lines())
    assert not doc.wrong_indents()


@pytest.mark.parametrize(
    ("header", "bullet", "old", "new"),
    [
        (HEADER, "number", "3. three", "3. 2. new"),
        (SUGGEST_HEADER, "bullet", "- three", "- 1. new"),
        (SUGGEST_HEADER, "number", "3. three", "3. 2. new three"),
        (HEADER, "number", "3. 3. three", "3. 2. new"),
        (SUGGEST_HEADER, "number", "3. three", "3. 2.  new"),
        (HEADER, "number", "3. 2. one", "3. 3. new one"),
    ],
    ids=["number", "bullet_suggested", "in_front_suggested", "in_place_of_a_number", "two_spaces_suggested", "another_number_and_words"],
)
def test_an_item_whose_new_words_start_with_a_number_keeps_its_kind_and_them(google, run_command, draft, header, bullet, old, new) -> None:
    doc = google.add(google.text(header), google.text(f"one\ntwo\n{old.partition(' ')[2]}\n", bullet=bullet), google.text("End.\n"))
    file = draft()
    _edit(file, (old, new))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and result.out["warnings"] == [], result
    assert doc.lines()[1:] == [(bullet, "one"), (bullet, "two"), (bullet, new.partition(" ")[2]), ("text", "End.")], doc.lines()


@pytest.mark.parametrize(("header", "old", "bullet"), [(HEADER, "Overview", False), (SUGGEST_HEADER, "1. Overview", "number")], ids=["text", "item_suggested"])
def test_a_line_that_becomes_a_heading_keeps_the_number_in_its_words(google, run_command, draft, header, old, bullet) -> None:
    doc = google.add(google.text(header), google.text("Overview\n", bullet=bullet), google.text("End.\n"))
    file = draft()
    _edit(file, (old, "## 1. Edit Mode"))
    result = run_command("doc_draft_apply", str(file))
    assert (result.state, result.out["warnings"]) == ("applied", []), result
    assert doc.lines()[1:] == [("h2", "1. Edit Mode"), ("text", "End.")]


@pytest.mark.parametrize(
    ("header", "place", "line", "kind"),
    [(HEADER, 0, "one", "text"), (SUGGEST_HEADER, 1, "two", "text"), (HEADER, 2, "three", "text"), (SUGGEST_HEADER, 1, "- two", "bullet")],
)
def test_an_item_that_loses_its_number_is_text_or_a_bullet(google, run_command, draft, header, place, line, kind) -> None:
    doc = _numbered_doc(google, header)
    old = doc.lines()
    file = draft()
    words = line.removeprefix("- ")
    _edit(file, (f"{place + 1}. {words}\n", f"{line}\n"))
    result = run_command("doc_draft_apply", str(file))
    expected = [("number", "one"), ("number", "two"), ("number", "three")]
    expected[place] = (kind, words)
    assert result.state == "applied" and doc.lines()[2:] == [*expected, ("text", "End.")], (result, doc.lines())
    assert not doc.wrong_indents()
    if header == SUGGEST_HEADER:
        assert doc.lines(accepted=False) == old


@pytest.mark.parametrize(
    ("header", "items", "place"),
    [
        (HEADER, ["one", "two", "three"], 2),
        (SUGGEST_HEADER, ["one", "two", "three"], 3),
        (HEADER, ["one", "", "three"], 2),
        (SUGGEST_HEADER, ["one", ""], 2),
    ],
    ids=["between_two_items", "below_the_last_suggested", "below_an_empty_one", "below_an_empty_last_one_suggested"],
)
def test_a_line_without_a_mark_below_a_numbered_item_is_plain_text(google, run_command, draft, header, items, place) -> None:
    doc = google.add(google.text(header + "Steps:\n"), google.text("".join(f"{words}\n" for words in items), bullet="number"), google.text("End.\n"))
    before = doc.lines()
    file = draft()
    shown = [f"{number}. {words}\n" if words else "\n" for number, words in enumerate(items, 1)]
    _edit(file, ("".join(shown), "".join([*shown[:place], "Plain words.\n", *shown[place:]])))
    result = run_command("doc_draft_apply", str(file))
    expected = [*before[: 2 + place], ("text", "Plain words."), *before[2 + place :]]
    assert result.state == "applied" and doc.lines() == expected, (result, doc.lines())
    assert not doc.wrong_indents()
    if header == SUGGEST_HEADER:
        assert doc.lines(accepted=False) == before


def test_a_line_without_a_mark_below_a_lettered_item_leaves_the_items_alone(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER), google.text("one\ntwo\n", bullet="letter"), google.text("End.\n"))
    file = draft()
    assert file.read_text() == HEADER + "one\ntwo\nEnd.\n"
    _edit(file, ("two\n", "two\nthree\n"))
    assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert doc.matches([doc.lines()[0], ("letter", "one"), ("letter", "two"), ("any", "three"), ("text", "End.")]), doc.lines()
    lists = doc.lists()
    assert lists["one"] == lists["two"] == "kix.letters" and "End." not in lists, lists


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
def test_an_item_added_in_the_middle_of_a_list_is_all_that_is_written(google, run_command, draft, header) -> None:
    doc = _numbered_doc(google, header)
    old = doc.lines()
    doc.comment_on("three", "comment.a", "The user")
    file = draft()
    _edit(file, ("1. one\n", "1. one\n2. new\n"))  # the numbers below it stay as they were
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and len(result.out["changes"]) == 1, result
    assert doc.lines()[2:] == [*(("number", words) for words in ("one", "new", "two", "three")), ("text", "End.")], doc.lines()
    assert set(doc.lists().values()) == {"kix.numbers"} and sum("anchors" in token for token in doc.tokens) == len("three")
    if header == SUGGEST_HEADER:
        assert doc.lines(accepted=False) == old


STEP, NEXT_STEP = "Change the contract.", "Then message the coder with the job, and the test manager with the promises that changed."


@pytest.mark.parametrize(
    ("first", "rest", "old", "new", "items", "warnings"),
    [
        (("one", {}), "two\nthree", "1. one\n2. two\n3. three\n", "3. three\n1. one\n2. two\n", ["three", "one", "two"], 1),
        (("one", GONE), "two\nthree", "2. two\n", "2. new\n3. two more\n", ["new", "two more", "three"], 0),
        ((f"{STEP} {NEXT_STEP}", {}), "low", f"{STEP} {NEXT_STEP}\n2. low\n", f"{STEP}\n2. {NEXT_STEP}\n3. low\n", [STEP, NEXT_STEP, "low"], 0),
    ],
    ids=["moved", "added_between_one_pending_deletion_and_a_changed_one", "split_in_two"],
)
def test_an_item_that_is_moved_added_or_split_is_in_the_list(google, run_command, draft, first, rest, old, new, items, warnings) -> None:
    numbered = [google.text(f"{first[0]}\n", bullet="number", **first[1]), google.text(f"{rest}\n", bullet="number")]
    doc = google.add(google.text(HEADER + "Steps:\n"), *numbered, google.text("End.\n"))
    file = draft()
    _edit(file, (old, new))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and len(result.out["warnings"]) == warnings, result
    assert doc.lines()[2:] == [*(("number", words) for words in items), ("text", "End.")], doc.lines()
    assert set(doc.lists().values()) == {"kix.numbers"} and not doc.wrong_indents()


@pytest.mark.parametrize(
    ("header", "new", "kind"),
    [(SUGGEST_HEADER, "1. one\n2. two\n", "number"), (HEADER, "2. two\n3. three\n", "text"), (HEADER, "1. run tests\n2. merge\nNext.\n", "number")],
    ids=["from_1_suggested", "from_2", "with_the_words_of_an_old_item"],
)
def test_a_new_run_in_a_draft_is_a_list_if_it_starts_at_1(google, run_command, draft, header, new, kind) -> None:
    doc = google.add(google.text(header + "Above.\nBelow.\n"), google.text("x\nrun tests\n", bullet="number"))
    old = doc.lines()
    file = draft()
    _edit(file, ("Above.\n", "Above.\n" + new))
    result = run_command("doc_draft_apply", str(file))
    lines = [("number", line[3:]) if kind == "number" and line[0].isdigit() else ("text", line) for line in new.splitlines()]
    assert result.state == "applied" and doc.lines()[1:] == [old[1], *lines, *old[2:]], (result, doc.lines())
    assert len(set(doc.lists().values())) == (2 if kind == "number" else 1), doc.lists()
    assert ("2. two" in "\n".join(result.out["warnings"])) == bool(result.out["warnings"]) == (kind == "text"), result
    assert not doc.wrong_indents() and (header == HEADER or doc.lines(accepted=False) == old)


@pytest.mark.parametrize(
    ("old", "new", "typed"),
    [
        ("p\nq\n", "1. p\n2. q\n", ["1. p", "2. q"]),
        ("- p\n- q\n", "1. p\n2. q\n", ["1. p", "2. q"]),
        ("p\nq\n", "1. pp new words\n2. qq other words\n", ["2. qq other words"]),
    ],
    ids=["text", "bullets", "text_with_other_words"],
)
def test_a_warning_names_each_old_line_whose_new_number_stays_typed(google, run_command, draft, old, new, typed) -> None:
    """The warning says that a real list takes two drafts, one that deletes the lines and one saved after it that adds them. That works."""
    doc = google.add(google.text(HEADER), google.text("p\nq\n", bullet="-" in old), google.text("End.\n"))
    file = draft()
    _edit(file, (f"{HEADER}{old}", f"{HEADER}{new}"))
    result = run_command("doc_draft_apply", str(file))
    warnings = "\n".join(result.out["warnings"])
    assert result.state == "applied" and all(line in warnings for line in typed), result
    lines = new.splitlines()
    assert doc.lines()[1:] == [*(("text", line) for line in lines), ("text", "End.")], doc.lines()
    for number, change in enumerate([(new, ""), ("End.\n", f"{new}End.\n")]):
        file = draft(f"draft {number}")
        _edit(file, change)
        assert run_command("doc_draft_apply", str(file)).state == "applied"
    assert doc.lines()[1:] == [*(("number", line.partition(" ")[2]) for line in lines), ("text", "End.")], doc.lines()
