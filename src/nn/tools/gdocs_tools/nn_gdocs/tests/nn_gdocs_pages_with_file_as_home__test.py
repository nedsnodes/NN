"""tools__contract, section 3, "Pages whose home is a file": a change made only in such a doc would be lost, so it is refused."""

from __future__ import annotations

import importlib
import json
import os
import re
import shlex
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

TITLE = "NN user's page"
OTHER_ID = "IdOther_0123456789-abcdefghijklmnopqrstuvwxy"  # a doc that isn't in the list
LINKED_ID = "IdLinked_0123456789-abcdefghijklmnopqrstuvwx"
HEADER = "Owner: page_manager · Status: #not_user_approved · #edit\n"
SUGGEST_HEADER = HEADER.replace("#edit", "#suggest")
REPLACE = {"op": "replace", "find": "beta", "text": "NEW"}
COMMENT = {"op": "comment", "find": "words", "text": "Why these?"}
REPLY = {"op": "reply", "comment_id": "comment.user", "text": "Answered: yes."}
REPLACE_IN_OTHER = REPLACE | {"doc": OTHER_ID}


def _address(doc_id: str) -> str:
    return f"https://docs.google.com/document/d/{doc_id}/edit"


@pytest.fixture
def home_list(google, monkeypatch, tmp_path) -> Path:
    """The list of pages whose home is a file, with one doc."""
    path = tmp_path / "pages_with_file_as_home.json"
    path.write_text(json.dumps({TITLE: google.doc_id}))
    monkeypatch.setattr(importlib.import_module("nn_gdocs.pages_with_file_as_home"), "PAGES_WITH_FILE_AS_HOME", path)
    return path


@pytest.fixture
def add(google, monkeypatch):
    """Add a doc in which every command has something to change, and keep the titles and settings that link_doc_names needs."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    settings = Path(os.environ["HOME"], ".config/nn-agents/nn-agents.json")
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"agents": {"page_manager": {}, "other_manager": {}}, "website_docs": ["another"]}))
    titles = Path(os.environ["HOME"], ".local/state/nn-gdocs/doc-titles", f"{google.nn_folder_id}.json")
    titles.parent.mkdir(parents=True, exist_ok=True)
    kept = {google.doc_id: TITLE, OTHER_ID: "other__page", LINKED_ID: "linked__page"}
    titles.write_text(json.dumps({"saved_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "docs": kept}))

    def add_doc(header: str = HEADER, doc_id: str = google.doc_id):
        doc = google.add(
            google.text(header),
            google.horizontal_line(),
            google.text("First words of linked__page.\nA beta here"),
            google.text(" and more", inserted_by="suggest.agent"),
            google.text(".\n"),
            google.table(["Name", "Meaning"], ["one", "A much longer explanation of what the first thing is for."], ["two", "old"]),
            google.text("End.\n"),
            doc_id=doc_id,
            title=kept[doc_id],
        )
        doc.drive = {"parents": [google.nn_folder_id]}
        doc.add_thread("suggestion", "suggest.agent", "Agent")
        doc.add_thread("comment", "comment.user", "The user")
        return doc

    return add_doc


@pytest.fixture
def apply(google, run_command, tmp_path):
    """Run doc_change_list_apply on the listed doc."""

    def run(*changes: dict[str, Any], options: tuple[str, ...] = (), doc_id: str = google.doc_id):
        path = tmp_path / "changes.json"
        path.write_text(json.dumps(changes))
        return run_command("doc_change_list_apply", doc_id, "--changes", str(path), *options)

    return run


@pytest.fixture
def draft(run_command, tmp_path):
    """Save a doc's draft and change a word in it; the result is the file."""

    def save(doc_id: str) -> str:
        result = run_command("doc_draft_save", doc_id, "--dir", str(tmp_path / doc_id))
        assert result.state == "ok", result
        file = Path(result.out["draft"])
        text = file.read_text(encoding="utf-8")
        assert text.count("First") == 1
        file.write_text(text.replace("First", "NEW"), encoding="utf-8")
        return str(file)

    return save


# Which commands are refused.

FIND = ["--find", "beta", "--replace", "NEW"]
COMMANDS: dict[str, list[str]] = {
    "edit-replace": FIND,
    "suggest-replace": FIND,
    "edit-insert": ["--after", "beta", "--text", " NEW"],
    "suggest-insert": ["--after", "beta", "--text", " NEW"],
    "edit-append": ["--text", "\nNEW"],
    "edit-replace-all": ["--text", "NEW", "--expected-revision-id", "rev-1"],
    "edit-link": ["--text", "beta", "--url", "https://example.com/"],
    "format-tables": [],
    "link_doc_names": [],
    "accept-suggestion": ["--suggestion-id", "suggest.agent"],
    "doc_draft_apply": [],
}
TOOLS: dict[str, dict[str, Any]] = {
    "gdocs_edit_replace": {"find": "beta", "replace": "NEW"},
    "gdocs_suggest_insert": {"after": "beta", "text": " NEW"},
    "gdocs_edit_append": {"text": "\nNEW"},
    "gdocs_overwrite_body_below_rule": {"text": "NEW", "expected_revision_id": "rev-1"},
    "gdocs_accept_suggestion": {"suggestion_ids": ["suggest.agent"]},
}


@pytest.mark.parametrize("name", [*COMMANDS, *TOOLS])
def test_a_command_that_changes_the_text_is_refused_only_for_a_listed_doc(google, run_command, run_mcp_tool, home_list, add, draft, name) -> None:
    doc = add()
    target = [draft(google.doc_id)] if name == "doc_draft_apply" else [google.doc_id]

    def run() -> dict[str, Any]:
        if name in TOOLS:
            return run_mcp_tool(name, doc_id_or_url=google.doc_id, **TOOLS[name])
        return run_command(name, *target, *COMMANDS[name]).out

    before = doc.snapshot()
    out = run()
    assert out.get("output_state") == "refused" and doc.snapshot() == before and google.writes_received == 0, out
    home_list.write_text(json.dumps({TITLE: OTHER_ID}))
    out = run()
    assert out.get("output_state") in ("ok", "applied") and doc.snapshot() != before, out


@pytest.mark.parametrize(
    ("header", "argv"),
    [
        (SUGGEST_HEADER, FIND),
        (HEADER, [*FIND, "--dry-run"]),
        (SUGGEST_HEADER, [*FIND, "--mode", "edit"]),
        (HEADER, ["--find", "beta", "--replace", "beta"]),
    ],
    ids=["as_a_suggestion", "dry_run", "mode_edit", "same_text"],
)
def test_a_replace_is_refused_in_every_form_and_the_reason_gives_the_command_for_the_page(google, run_command, home_list, add, header, argv) -> None:
    doc = add(header)
    before = doc.snapshot()
    result = run_command("edit-replace", google.doc_id, *argv)
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before, result
    (command,) = re.findall(r"uv run .*?--changes \S+", result.reasons)
    words = shlex.split(command)
    assert words[:-1] == ["uv", "run", "--project", "~/NN", "python", "-m", "nn.pinfo.docs_system.page_change", TITLE, "--changes"], command
    assert "from_home_file" not in result.reasons


def test_link_doc_names_unattended_leaves_a_listed_doc_alone(google, run_command, home_list, add) -> None:
    doc = add()
    before = doc.snapshot()
    result = run_command("link_doc_names", google.doc_id, "--unattended")
    assert (result.out["link_state"], result.state, result.exit_code) == ("left_alone", "refused", 1) and doc.snapshot() == before, result


@pytest.mark.parametrize("through_mcp", [False, True], ids=["command", "mcp_tool"])
def test_in_a_change_list_only_the_text_of_a_listed_doc_stays(google, run_mcp_tool, apply, home_list, add, through_mcp) -> None:
    doc, other = add(), add(doc_id=OTHER_ID)
    words = doc.text()
    changes = [REPLACE, COMMENT, REPLY, REPLACE_IN_OTHER]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes) if through_mcp else apply(*changes).out
    assert {found["document_id"]: [change["status"] for change in found["changes"]] for found in out["docs"]} == {
        google.doc_id: ["refused", "applied", "applied"],
        OTHER_ID: ["applied"],
    }, out
    assert doc.text() == words and "A NEW here" in other.text()
    assert [reply["content"] for reply in doc.comments[0]["replies"]] == [REPLY["text"]] and doc.comments[1]["quoted"] == "words"


# The program that writes these docs from their files.

FROM_FILE = "--from_home_file"


def test_from_home_file_changes_a_listed_doc_by_the_usual_rules(google, run_command, apply, home_list, add, draft) -> None:
    doc = add()
    result = run_command("doc_draft_apply", draft(google.doc_id), FROM_FILE)
    assert result.state == "applied" and "NEW words" in doc.text(), result
    result = apply(
        REPLACE,
        {"op": "table_row_insert", "find": "one", "cells": ["three", "added"]},
        {"op": "table_row_delete", "row_key": "two"},
        {"op": "table_cell_set", "row_key": "one", "column": "Meaning", "text": "short"},
        options=(FROM_FILE,),
    )
    assert result.state == "applied" and "A NEW here" in doc.text(), result
    assert "one\nshort\nthree\nadded\nEnd." in doc.text() and "two" not in doc.text()
    doc = add(SUGGEST_HEADER)
    before = doc.view(accepted=False)
    result = apply(REPLACE, options=(FROM_FILE,))
    assert result.state == "applied" and "A NEW here" in doc.view() and doc.view(accepted=False) == before, result


def test_from_home_file_is_refused_for_any_other_doc(run_command, apply, home_list, add, draft) -> None:
    other = add(doc_id=OTHER_ID)
    file, before = draft(OTHER_ID), other.snapshot()
    for result in (run_command("doc_draft_apply", file, FROM_FILE), apply(REPLACE, COMMENT, REPLY, options=(FROM_FILE,), doc_id=OTHER_ID)):
        assert (result.state, result.exit_code) == ("refused", 1) and other.snapshot() == before, result


# The list itself.


@pytest.mark.parametrize("content", [None, "not JSON", json.dumps({TITLE: 5})], ids=["missing", "not_json", "not_a_text"])
def test_without_a_usable_list_no_text_changes_in_any_doc(google, run_command, apply, home_list, add, draft, content) -> None:
    doc = add(doc_id=OTHER_ID)
    file = draft(OTHER_ID)
    home_list.unlink() if content is None else home_list.write_text(content)
    before = doc.snapshot()
    for result in (
        run_command("edit-replace", OTHER_ID, *FIND),
        apply(REPLACE, COMMENT, doc_id=OTHER_ID),
        apply(COMMENT, options=(FROM_FILE,), doc_id=OTHER_ID),
        run_command("doc_draft_apply", file, FROM_FILE),
    ):
        assert (result.state, result.exit_code) == ("error", 2) and home_list.name in result.reasons, result
        assert doc.snapshot() == before and google.writes_received == 0
    assert run_command("read", OTHER_ID).state == "ok"
    assert run_command("comment", OTHER_ID, "--quote", "beta", "--text", "Why?").state == "ok"
    assert apply(COMMENT, doc_id=OTHER_ID).state == "applied" and len(doc.comments) == 3


def test_a_running_server_refuses_a_page_as_soon_as_it_is_listed(google, run_mcp_tool, home_list, add) -> None:
    home_list.write_text("{}")
    doc = add()
    assert run_mcp_tool("gdocs_edit_replace", doc_id_or_url=google.doc_id, find="beta", replace="NEW")["output_state"] == "ok"
    home_list.write_text(json.dumps({TITLE: google.doc_id}))
    out = run_mcp_tool("gdocs_edit_replace", doc_id_or_url=google.doc_id, find="NEW", replace="NEWER")
    assert out.get("output_state") == "refused" and "A NEW here" in doc.text(), out


# Commands that write beside the text.


SET_OWNER = ["doc_owner_set", "--owner", "other_manager"]
APPROVE = ["doc_approval_record", "--tag", "live", "--approved_by_user", "Yes", "--said_in", "session 1, 10:00Z"]


@pytest.mark.parametrize(
    ("argv", "written", "old", "has_list"),
    [
        (SET_OWNER, "nn_owner", "page_manager", True),
        (APPROVE, "nn_user_approval", "#not_user_approved", True),
        (SET_OWNER, "nn_owner", "page_manager", False),
    ],
    ids=["owner", "approval", "owner_without_the_list"],
)
def test_a_value_goes_only_to_drive_and_a_warning_says_what_the_header_still_has(google, run_command, home_list, add, argv, written, old, has_list) -> None:
    doc = add()
    if not has_list:
        home_list.unlink()  # then any doc may be one whose home is a file
    words = doc.text()
    result = run_command(argv[0], google.doc_id, *argv[1:])
    assert result.state == "ok" and result.exit_code == 0 and written in doc.drive["properties"] and doc.text() == words, result
    warnings = "\n".join(result.out["warnings"])
    assert old in warnings and ("nn.pinfo.docs_system.page_change" if has_list else home_list.name) in warnings, result


@pytest.mark.parametrize("has_list", [True, False], ids=["listed_doc", "without_the_list"])
def test_a_rename_leaves_the_links_in_a_listed_doc_and_without_the_list_in_every_doc(google, run_command, home_list, add, has_list) -> None:
    renamed = google.add(google.text("Text.\n"), doc_id=LINKED_ID, title="linked__page")
    renamed.drive = {"parents": [google.nn_folder_id]}
    doc, other = add(), add(doc_id=OTHER_ID)
    for page in (doc, other):
        for token in page.tokens[slice(*page.find("linked__page"))]:
            token["text_style"] = {"link": {"url": _address(LINKED_ID)}}
    if not has_list:
        home_list.unlink()
    before = doc.snapshot(), other.snapshot()
    result = run_command("rename", LINKED_ID, "--title", "renamed__page")
    assert (result.state, result.exit_code, renamed.title) == ("renamed", 0, "renamed__page") and doc.snapshot() == before[0], result
    assert ("renamed__page" in other.text()) is has_list and (has_list or other.snapshot() == before[1])
    left = {(link["document_id"], link["words"]) for link in result.out["links_left"]}
    assert left == {(doc_id, "linked__page") for doc_id in ([google.doc_id] if has_list else [google.doc_id, OTHER_ID])}, result
