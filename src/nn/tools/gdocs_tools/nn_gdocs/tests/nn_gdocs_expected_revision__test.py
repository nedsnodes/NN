"""tools__contract, section 4: doc_change_list_apply --expected-revision-id writes only if the doc is still at the version that the caller saw."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

HEADER = "Owner: x · #edit · #last_edit: 2020-01-01\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
OTHER_ID = "OtherDoc_abcdefghijklmnopqrstuvwxyz"
REPLACE = {"op": "replace", "find": "beta", "text": "NEW"}
CHANGES = {
    "replace": REPLACE,
    "comment": {"op": "comment", "find": "beta", "text": "Why?"},
    "reply": {"op": "reply", "comment_id": "comment.a", "text": "Done"},
}


@pytest.fixture
def doc(google, monkeypatch):
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    doc = google.add(google.text(HEADER + "Some beta text.\n"))
    doc.drive = {"parents": [google.nn_folder_id]}
    doc.add_thread("comment", "comment.a", "The user")
    return doc


@pytest.fixture
def apply(google, run_command, tmp_path):
    def run(revision_id: str, *changes: dict, options: tuple[str, ...] = ()):
        path = tmp_path / "changes.json"
        path.write_text(json.dumps(changes))
        return run_command("doc_change_list_apply", google.doc_id, "--changes", str(path), "--expected-revision-id", revision_id, *options)

    return run


def _assert_conflict(result) -> None:
    assert (result.state, result.exit_code, result.out["changed"]) == ("conflict", 1, False), result


def test_the_version_that_a_search_a_read_or_a_write_gave_can_be_used_until_the_doc_changes(google, run_command, doc, apply) -> None:
    (found,) = run_command("docs_text_find", "beta").out["docs"]
    first = apply(found["revision_id"], REPLACE)
    assert first.state == "applied" and "Some NEW text." in doc.view(), first
    second = apply(first.out["revision_id"], REPLACE | {"find": "text", "text": "words"})
    assert second.state == "applied" and "Some NEW words." in doc.view(), second
    third = apply(run_command("read", google.doc_id).out["revision_id"], REPLACE | {"find": "Some", "text": "The"})
    assert third.state == "applied" and "The NEW words." in doc.view(), third
    _assert_conflict(apply(found["revision_id"], REPLACE | {"find": "words", "text": "text"}))
    assert "The NEW words." in doc.view()


@pytest.mark.parametrize(
    ("kind", "options"),
    [("replace", ()), ("replace", ("--dry-run",)), ("comment", ()), ("reply", ()), ("reply", ("--dry-run",))],
    ids=["replace", "replace_dry_run", "comment", "reply", "reply_dry_run"],
)
def test_an_older_version_is_a_conflict_and_nothing_is_written(google, doc, apply, kind, options) -> None:
    revision_id = doc.revision_id
    doc.someone_inserts("Some", "Another line.\n")
    before = doc.snapshot()
    result = apply(revision_id, CHANGES[kind], options=options)
    _assert_conflict(result)
    assert not options or result.out["dry_run"] is True, result
    assert google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize("kind", CHANGES)
def test_a_change_between_the_read_and_the_write_is_a_conflict_without_another_try(google, doc, apply, kind) -> None:
    def someone_writes() -> None:
        google.before_write = None
        doc.someone_inserts("Some", "Another line.\n")

    google.before_write = someone_writes
    threads = json.dumps(doc.comments)
    _assert_conflict(apply(doc.revision_id, CHANGES[kind]))
    assert doc.view() == HEADER + "Another line.\nSome beta text.\n" and json.dumps(doc.comments) == threads
    assert google.writes_received == 1


def test_a_tab_that_was_deleted_since_is_a_conflict(google, doc, apply) -> None:
    google.add_tab(doc, google.text("Second beta.\n"))
    revision_id = doc.revision_id
    del doc.tabs[1]
    doc.revision += 1
    _assert_conflict(apply(revision_id, REPLACE, options=("--tab", "t.second")))
    assert google.writes_received == 0 and "beta" in doc.view()


def test_without_a_version_from_google_nothing_is_written(google, run_command, doc, apply) -> None:
    revision_id = doc.revision_id
    doc.hides_revision = True
    (found,) = run_command("docs_text_find", "beta").out["docs"]
    assert found["revision_id"] is None, found
    before = doc.snapshot()
    result = apply(revision_id, REPLACE)
    _assert_conflict(result)
    assert re.search(r"account.*\bmay not edit\b|account.*\b(can't|cannot|can not) edit\b", result.reasons, re.IGNORECASE), result
    assert google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize("in_between", ["nothing", "someone_writes", "no_version_in_the_answer"])
def test_the_second_write_is_made_only_if_the_doc_is_as_the_first_left_it(google, apply, in_between) -> None:
    doc = google.add(google.text(SUGGEST_HEADER + "Some beta text.\n"))

    def someone_changes_the_doc() -> None:
        google.after_write = None
        doc.someone_inserts("Some", "Another line.\n")

    if in_between == "someone_writes":
        google.after_write = someone_changes_the_doc
    elif in_between == "no_version_in_the_answer":
        google.before_write = lambda: setattr(doc, "hides_revision", True)
    result = apply(doc.revision_id, REPLACE, {"op": "replace", "find": "Owner: x", "text": "Owner: y"})
    state, exit_code, second, owner = ("applied", 0, "applied", "y") if in_between == "nothing" else ("partly_applied", 1, "not_written", "x")
    assert (result.state, result.exit_code) == (state, exit_code), result
    assert [change["status"] for change in result.out["changes"]] == ["applied", second], result
    assert "Some NEW text." in doc.view() and doc.view(accepted=False).startswith(f"Owner: {owner} ·"), doc.view()
    assert in_between != "no_version_in_the_answer" or google.writes_received == 1
    if in_between != "nothing":
        assert re.search(r"\b(read|search)\b.*\bagain\b", result.reasons, re.IGNORECASE) and "occurrence" in result.reasons, result


@pytest.mark.parametrize("someone_writes", [False, True], ids=["alone", "someone_writes_in_between"])
def test_the_version_that_a_write_gives_counts_the_header_entry_but_hides_no_change_before_it(google, apply, monkeypatch, someone_writes) -> None:
    """Section 12: after a suggestion, the agent is added to the header, in a write of its own."""
    config = Path(os.environ["HOME"]) / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"agents": {"tester_one": {}}}))
    monkeypatch.setenv("NN_AGENT_NAME", "tester_one")
    doc = google.add(google.text(SUGGEST_HEADER + "Some beta text.\n"))

    def someone_changes_the_doc() -> None:
        google.after_write = None
        doc.someone_inserts("Some", "Another line.\n")

    google.after_write = someone_changes_the_doc if someone_writes else None
    first = apply(doc.revision_id, REPLACE)
    assert first.state == "applied" and "Notified of user edits: tester_one" in doc.text(accepted=False), (first, doc.text())
    second = apply(first.out["revision_id"], REPLACE | {"find": "text", "text": "words"})
    if someone_writes:
        _assert_conflict(second)
    else:
        assert second.state == "applied" and "Some NEW words." in doc.view(), second


def test_the_version_that_a_write_gives_does_not_hide_a_change_made_right_after_it(google, doc, apply) -> None:
    def someone_changes_the_doc() -> None:
        google.after_write = None
        doc.someone_inserts("Some", "Another line.\n")

    google.after_write = someone_changes_the_doc
    first = apply(doc.revision_id, REPLACE)
    assert first.state == "applied" and "Another line.\nSome NEW text." in doc.view(), first
    _assert_conflict(apply(first.out["revision_id"], REPLACE | {"find": "text", "text": "words"}))
    assert "Some NEW text." in doc.view()


@pytest.mark.parametrize("wrong", ["empty_id", "two_docs", "two_tabs"])
def test_an_empty_version_or_more_than_one_doc_or_tab_is_an_error(google, doc, apply, wrong) -> None:
    other = google.add(google.text(HEADER + "Other beta.\n"), doc_id=OTHER_ID)
    google.add_tab(doc, google.text("Second beta.\n"))
    places = {"two_docs": OTHER_ID, "two_tabs": f"https://docs.google.com/document/d/{google.doc_id}/edit?tab=t.second"}
    more = [REPLACE | {"doc": places[wrong]}] if wrong in places else []
    before = doc.snapshot(), other.snapshot()
    result = apply("" if wrong == "empty_id" else doc.revision_id, REPLACE, *more)
    assert (result.state, result.exit_code) == ("error", 2), result
    assert google.writes_received == 0 and (doc.snapshot(), other.snapshot()) == before
