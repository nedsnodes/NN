"""tools__contract, section 2: every command and MCP tool that takes one doc also takes its exact title, and never guesses."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import pytest

TITLE, OTHER_TITLE = "NN Test — some page", "NN Test — other page"
PAGE, OTHER = "PageDoc_0123456789_abcdefghijklmnopqrs", "OtherDoc_0123456789_abcdefghijklmnopqr"
FIND, INSERT = {"find": "beta", "replace": "NEW"}, {"after": "beta", "text": "NEW"}
CHANGES = [{"op": "replace", "find": "beta", "text": "NEW"}]
SAID = ["--approved_by_user", "Yes", "--said_in", "session 1"]
# What each needs besides the doc. {folder} is an empty folder, but for a file with CHANGES.
COMMANDS: dict[str, list[str]] = {
    "read": [],
    "probe-doc": [],
    "export": [],
    "check_cold_read": [],
    "doc_draft_save": ["--dir", "{folder}"],
    "entry-post": ["--to", "agy", "NEW"],
    "create": ["--title", "NN Test — new"],
    "suggest-replace": ["--find", "beta", "--replace", "NEW"],
    "edit-replace": ["--find", "beta", "--replace", "NEW"],
    "suggest-insert": ["--after", "beta", "--text", "NEW"],
    "edit-insert": ["--after", "beta", "--text", "NEW"],
    "edit-append": ["--text", "NEW"],
    "edit-replace-all": ["--text", "NEW", "--expected-revision-id", "rev-1"],
    "doc_change_list_apply": ["--changes", "{folder}/changes.json"],
    "edit-link": ["--text", "beta", "--url", "https://example.com/"],
    "link_doc_names": [],
    "format-tables": [],
    "comment": ["--quote", "beta", "--text", "Why?"],
    "reply": ["--comment-id", "comment.a", "--text", "Done"],
    "notified_agents_change": ["--add", "page_manager"],
    "doc_owner_set": ["--owner", "page_manager"],
    "doc_full_review_record": [],
    "doc_approval_record": ["--tag", "live", *SAID],
    "rename": ["--title", "NN Test — new"],
    "trash": [],
    "accept-suggestion": ["--suggestion-id", "suggest.a"],
    "reject-suggestion": ["--suggestion-id", "suggest.a"],
    "delete-suggestion": ["--suggestion-id", "suggest.a"],
    "delete-dead-threads": ["--comment-id", "comment.dead"],
}
TOOLS: dict[str, dict[str, Any]] = {
    "gdocs_read": {},
    "gdocs_probe_doc": {},
    "gdocs_export_md": {},
    "gdocs_entry_post": {"to": ["agy"], "text": "NEW"},
    "gdocs_create": {"title": "NN Test — new"},
    "gdocs_suggest_replace": FIND,
    "gdocs_edit_replace": FIND,
    "gdocs_suggest_insert": INSERT,
    "gdocs_edit_insert": INSERT,
    "gdocs_edit_append": {"text": "NEW"},
    "gdocs_overwrite_body_below_rule": {"text": "NEW", "expected_revision_id": "rev-1"},
    "gdocs_doc_change_list_apply": {"changes": CHANGES},
    "gdocs_edit_link": {"text": "beta", "url": "https://example.com/"},
    "gdocs_format_tables": {},
    "gdocs_comment": {"quote": "beta", "text": "Why?"},
    "gdocs_reply": {"comment_id": "comment.a", "text": "Done"},
    "gdocs_rename": {"title": "NN Test — new"},
    "gdocs_trash": {},
    "gdocs_accept_suggestion": {"suggestion_ids": ["suggest.a"]},
    "gdocs_reject_suggestion": {"suggestion_id": "suggest.a"},
    "gdocs_delete_suggestion": {"suggestion_id": "suggest.a"},
}
ONLY_READ = {"read", "probe-doc", "export", "check_cold_read", "doc_draft_save", "gdocs_read", "gdocs_probe_doc", "gdocs_export_md"}
# Their stdout has a form of its own, so stderr says which doc it is. In the test they end at the first failed read.
SAYS_IT_ON_STDERR = {
    "read": ["--lines_with", "beta"],
    "watch": ["--once", "--no-state-file", "--interval", "0", "--max-errors", "1"],
    "human-edits-watch": ["--once", "--no-state-file", "--interval", "1", "--max-errors", "1"],
}
# These take no single doc: a folder, a draft's file, texts to look for, or nothing. gdocs_replace_all only names the tool that took its place.
WITHOUT_A_DOC = {"auth", "list-folder", "check-table-widths", "list-changes", "doc_draft_apply", "docs_text_find", "docs_text_save"}
TOOLS_WITHOUT_A_DOC = {"gdocs_list_folder", "gdocs_whoami", "gdocs_replace_all"}


@pytest.fixture
def add_docs(google, monkeypatch):
    """Put two docs with the same text in a folder below the NN folder, in place of all docs."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    config = Path(os.environ["HOME"]) / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"agents": {"page_manager": {}}}))
    google.folders["Below"] = [google.nn_folder_id]

    def add(other_title: str = OTHER_TITLE) -> None:
        google.docs.clear()
        for doc_id, title in ((PAGE, TITLE), (OTHER, other_title)):
            doc = google.add(
                *(google.text("Owner: x · #edit\n"), google.horizontal_line(), google.text(f"See {OTHER_TITLE}.\nA beta here")),
                *(google.text(" and more", inserted_by="suggest.a"), google.text(".\n")),
                *(google.table(["Name", "Meaning"], ["one", "A much longer explanation of what the first thing is for."]), google.text("End.\n")),
                doc_id=doc_id,
                title=title,
            )
            doc.drive = {"parents": ["Below"]}
            doc.add_thread("suggestion", "suggest.a", "Agent")
            doc.add_thread("comment", "comment.a", "Agent")
            doc.add_thread("comment", "comment.dead", "Agent", status="RESOLVED")

    return add


@pytest.mark.parametrize("name", [*COMMANDS, *TOOLS])
def test_every_command_takes_an_exact_title_and_never_guesses(google, add_docs, run_command, run_mcp_tool, tmp_path, name) -> None:
    folders = iter(tmp_path / f"run{number}" for number in range(5))

    def run(doc: str) -> dict[str, Any]:
        if name in TOOLS:
            return run_mcp_tool(name, **{"beside" if name == "gdocs_create" else "doc_id_or_url": doc}, **TOOLS[name])
        folder = next(folders)
        folder.mkdir()
        (folder / "changes.json").write_text(json.dumps(CHANGES))
        argv = [word.replace("{folder}", str(folder)) for word in COMMANDS[name]]
        return run_command(name, *(["--beside"] if name == "create" else []), doc, *argv).out

    is_create = name in ("create", "gdocs_create")
    found = {"beside_resolved_from_title": TITLE, "beside_document_id": PAGE} if is_create else {"resolved_from_title": TITLE, "document_id": PAGE}

    states = []
    for doc in (PAGE, TITLE):
        add_docs()
        before = {doc_id: page.snapshot() for doc_id, page in google.docs.items()}
        out = run(doc)
        states.append(out.get("output_state"))
        assert "raised" not in out and (found.items() <= out.items() if doc == TITLE else not any("resolved" in field for field in out)), out
        changed = {doc_id for doc_id, page in google.docs.items() if page.snapshot() != before.get(doc_id)}
        if is_create:
            [new] = changed
            assert google.docs[new].drive["parents"] == ["Below"] and out["document_id"] == new, out
        else:
            assert changed == (set() if name in ONLY_READ else {PAGE}), out
    assert states[0] == states[1]

    writes = google.writes_received
    out = run("NN Test — some")
    assert out["output_state"] == "not_found", out
    add_docs(other_title=TITLE)
    out = run(TITLE)
    assert out.get("output_state", "error") == "error" and PAGE in json.dumps(out) and OTHER in json.dumps(out), out
    assert google.writes_received == writes

    add_docs()
    failure = 404 if name in TOOLS else 403  # an MCP tool raises a 403 as an error, which has no fields
    google.write_failure, google.doc_failures, google.drive_failures = failure, {PAGE: failure}, {(PAGE, "file"): failure}
    out = run(TITLE)
    assert out["output_state"] in ("not_found", "error") and found.items() <= out.items(), out


@pytest.mark.parametrize("name", SAYS_IT_ON_STDERR)
def test_a_command_with_its_own_stdout_says_on_stderr_which_doc_the_title_is(google, add_docs, capsys, name) -> None:
    add_docs()
    google.doc_failures = {PAGE: 403}
    exit_code = sys.modules["nn_gdocs.nn_gdocs__cli"].run_nn_gdocs_cli(["--account", "claude", name, TITLE, *SAYS_IT_ON_STDERR[name]])
    out, err = capsys.readouterr()
    assert exit_code != 0 and TITLE in err and PAGE in err and PAGE not in out, (exit_code, out, err)


def test_a_new_command_is_put_in_one_of_the_lists_above(google, capsys) -> None:
    """So that each one that takes a doc is tested with a title. If this fails, put the new command in COMMANDS or TOOLS, or in a list of those without a doc."""
    with pytest.raises(SystemExit):
        sys.modules["nn_gdocs.nn_gdocs__cli"].run_nn_gdocs_cli(["--help"])
    [names] = set(re.findall(r"\{(\S*\bread\b\S*)\}", capsys.readouterr().out))
    assert set(names.split(",")) == {*COMMANDS, *SAYS_IT_ON_STDERR, *WITHOUT_A_DOC}
    tools = asyncio.run(sys.modules["nn_gdocs.nn_gdocs_mcp_server"].mcp.list_tools())
    assert {tool.name for tool in tools} == {*TOOLS, *TOOLS_WITHOUT_A_DOC}


def test_a_title_means_the_doc_in_the_nn_folder_that_has_it_now(google, add_docs, run_command) -> None:
    def replace(title: str, find: str = "beta", new: str = "NEW") -> dict[str, Any]:
        return run_command("edit-replace", title, "--find", find, "--replace", new).out

    add_docs()
    page, other = google.docs[PAGE], google.docs[OTHER]
    before = page.snapshot(), other.snapshot()
    assert replace(TITLE.lower())["output_state"] == "not_found"
    refused = replace(TITLE, find="no such words")
    assert refused["output_state"] == "not_found" and (refused["resolved_from_title"], refused["document_id"]) == (TITLE, PAGE), refused
    assert (page.snapshot(), other.snapshot()) == before and google.writes_received == 0

    page.drive["parents"] = ["root"]  # outside the NN folder
    assert replace(TITLE)["output_state"] == "not_found" and google.writes_received == 0
    other.title = TITLE
    assert replace(TITLE, new="new_words")["document_id"] == OTHER and "new_words" in other.view() and "beta" in page.view()

    # That write keeps the list of titles on this machine. Then someone else gives the title to the first doc.
    [kept] = (Path(os.environ["HOME"]) / ".local/state/nn-gdocs/doc-titles").iterdir()
    assert json.loads(kept.read_text())["docs"].get(OTHER) == TITLE
    page.title, page.drive["parents"], other.title = TITLE, ["Below"], OTHER_TITLE
    assert replace(TITLE, new="later words")["document_id"] == PAGE and "later words" in page.view() and "later words" not in other.view()
