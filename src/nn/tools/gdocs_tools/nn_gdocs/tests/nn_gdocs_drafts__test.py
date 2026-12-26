"""tools__contract, section 4: doc_draft_save and doc_draft_apply."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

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


def test_what_can_not_be_done_is_reported_and_the_rest_is_done(google, run_command, draft) -> None:
    doc = _doc(google)
    file = draft()
    _edit(file, ("two", "2"), ("| beta |  |\n", ""), ("Before the table.\n", "Before the table.\n| x | y |\n| --- | --- |\n| 1 | 2 |\nBetween.\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "partly_applied" and "One 2 three" in doc.text(), result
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
    assert again.exit_code == 2 and "applied already" in again.reasons and doc.snapshot() == before, again


def test_a_line_that_someone_removed_does_not_come_back_among_lines_like_it(google, run_command, draft) -> None:
    doc = google.add(google.text(HEADER + "Also: the page on tools, by Ann.\nAlso: the page on names, by Bob.\nAlso: the page on tests, by Cy.\nEnd.\n"))
    file = draft()
    _edit(file, ("by Ann.\n", "by Ann.\nAlso: the page on docs, by Dee.\n"), ("names, by Bob", "good names, by Bob"))
    doc.someone_deletes("names, by Bob")
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "partly_applied" and result.out["conflicts"], result
    assert "Bob" not in doc.text() and "by Dee.\nAlso: the page on" in doc.text(), doc.text()
