"""tools__contract, section 2: every command and MCP tool that takes one doc also takes its exact title, and never guesses."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from datetime import UTC, datetime, timedelta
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
    "doc_versions_list": [],
    "doc_version_read": ["--as_of", "2026-12-26T14:00"],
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
    "gdocs_edit_replace": FIND,
    "gdocs_suggest_insert": INSERT,
    "gdocs_edit_append": {"text": "NEW"},
    "gdocs_overwrite_body_below_rule": {"text": "NEW", "expected_revision_id": "rev-1"},
    "gdocs_doc_change_list_apply": {"changes": CHANGES},
    "gdocs_reply": {"comment_id": "comment.a", "text": "Done"},
    "gdocs_accept_suggestion": {"suggestion_ids": ["suggest.a"]},
    "gdocs_reject_suggestion": {"suggestion_id": "suggest.a"},
    "gdocs_delete_suggestion": {"suggestion_id": "suggest.a"},
}
ONLY_READ = {
    "read",
    "probe-doc",
    "export",
    "check_cold_read",
    "doc_draft_save",
    "doc_versions_list",
    "doc_version_read",
    "gdocs_read",
    "gdocs_probe_doc",
    "gdocs_export_md",
}
# Their stdout has a form of its own, so stderr says which doc it is. In the test they end at the first failed read.
SAYS_IT_ON_STDERR = {
    "read": ["--lines_with", "beta"],
    "human-edits-watch": ["--once", "--no-state-file", "--interval", "0.01"],
}
# These take no single doc: a folder, a draft's file, texts to look for, or nothing.
WITHOUT_A_DOC = {"auth", "list-folder", "check-table-widths", "list-changes", "doc_draft_apply", "docs_text_find", "docs_text_save"}
TOOLS_WITHOUT_A_DOC = {"gdocs_list_folder", "gdocs_whoami"}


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
            return run_mcp_tool(name, doc_id_or_url=doc, **TOOLS[name])
        folder = next(folders)
        folder.mkdir()
        (folder / "changes.json").write_text(json.dumps(CHANGES))
        argv = [word.replace("{folder}", str(folder)) for word in COMMANDS[name]]
        return run_command(name, *(["--beside"] if name == "create" else []), doc, *argv).out

    is_create = name == "create"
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
    google.write_failure, google.doc_failures = failure, {PAGE: failure}
    google.drive_failures = {(PAGE, asked): failure for asked in ("file", "revisions")}
    out = run(TITLE)
    assert out["output_state"] in ("not_found", "error") and found.items() <= out.items(), out

    if name in TOOLS:
        add_docs()
        google.write_failure, google.doc_failures, google.drive_failures = 503, {}, {}  # no clear answer to a write
        if name in ONLY_READ:
            google.doc_failures, google.drive_failures = {PAGE: 403}, {(PAGE, "file"): 403}
        out = run(TITLE)
        assert TITLE in out["raised"] and PAGE in out["raised"] and ("503" in out["raised"]) == (name not in ONLY_READ), out


@pytest.fixture
def run_with_own_stdout(google, add_docs, capsys):
    """Run a command whose stdout has a form of its own. Gives the exit code, stdout and stderr."""
    add_docs()
    answer = google.answer

    def answer_until_it_goes_on_too_long(request: Any) -> Any:
        if google.requests_received > requests_before + 100:  # ends a watch that finds nothing
            google.read_failure = 403
        return answer(request)

    requests_before = 0
    google.answer = answer_until_it_goes_on_too_long

    def run(name: str, *argv: str) -> tuple[int, str, str]:
        nonlocal requests_before
        requests_before = google.requests_received
        capsys.readouterr()
        exit_code = sys.modules["nn_gdocs.nn_gdocs__cli"].run_nn_gdocs_cli(["--account", "claude", name, *argv])
        return exit_code, *capsys.readouterr()

    return run


@pytest.mark.parametrize("name", SAYS_IT_ON_STDERR)
def test_a_command_with_its_own_stdout_says_on_stderr_which_doc_the_title_is(google, run_with_own_stdout, name) -> None:
    google.doc_failures = {PAGE: 403}
    exit_code, out, err = run_with_own_stdout(name, TITLE, *SAYS_IT_ON_STDERR[name])
    assert exit_code != 0 and TITLE in err and PAGE in err and PAGE not in out, (exit_code, out, err)


def test_read_lines_with_prints_the_same_by_title_as_by_id(run_with_own_stdout) -> None:
    by_id, by_title = (run_with_own_stdout("read", doc, "--lines_with", "beta") for doc in (PAGE, TITLE))
    assert by_title[:2] == by_id[:2] and by_id[0] == 0 and "beta" in by_id[1], (by_id, by_title)
    assert TITLE in by_title[2] and PAGE in by_title[2] and PAGE not in by_id[2]


def _comment(page: Any, number: int) -> None:
    page.add_thread("comment", f"comment.new{number}", "Someone", f"Message {number}.")
    page.revision += 1


def test_a_watch_by_title_and_one_by_id_share_their_state(google, run_with_own_stdout) -> None:
    """Each message is delivered once, whichever of the two runs next, also one that came while neither ran."""
    page = google.docs[PAGE]
    _comment(page, 0)  # older than the first run, so it isn't news
    came_during_the_first_run = iter([1])
    google.after_read = lambda: [_comment(page, number) for number in came_during_the_first_run]
    for number, doc in ((1, TITLE), (2, PAGE), (3, TITLE)):
        if number > 1:
            _comment(page, number)
        exit_code, out, err = run_with_own_stdout("human-edits-watch", doc, "--interval", "0.01", "--once")
        assert (exit_code, re.findall(r"Message \d", out)) == (0, [f"Message {number}"]), (exit_code, out, err)
        assert TITLE not in out and "nn-gdocs:" not in out and ((TITLE in err and PAGE in err) if doc == TITLE else TITLE not in err), (out, err)


@pytest.mark.parametrize("failure", ["lookup_refused", "no_sign_in", "no_such_title"])
def test_a_watch_whose_title_can_not_be_looked_up_fails_like_a_first_read(google, run_with_own_stdout, failure) -> None:
    title = "NN Test — nope" if failure == "no_such_title" else TITLE
    if failure == "lookup_refused":
        google.list_failure = 403
    elif failure == "no_sign_in":
        for token_file in (Path(os.environ["NN_GDOCS_CONFIG_DIR"]) / "tokens").iterdir():
            token_file.unlink()
    exit_code, out, err = run_with_own_stdout("human-edits-watch", title, *SAYS_IT_ON_STDERR["human-edits-watch"])
    [line] = out.splitlines()
    assert exit_code == 1 and json.loads(line)["kind"] == "error", (exit_code, out, err)

    exit_code, out, err = run_with_own_stdout("human-edits-watch", title, "--print-state")
    result = json.loads(out)
    expected = ("not_found", 1) if failure == "no_such_title" else ("error", 2)
    assert (result["output_state"], exit_code) == expected and result["reasons"] and "kind" not in result, (exit_code, out, err)


def test_a_new_command_is_put_in_one_of_the_lists_above(google, capsys) -> None:
    """So that each one that takes a doc is tested with a title. If this fails, put the new command in COMMANDS or TOOLS, or in a list of those without a doc."""
    with pytest.raises(SystemExit):
        sys.modules["nn_gdocs.nn_gdocs__cli"].run_nn_gdocs_cli(["--help"])
    [names] = set(re.findall(r"\{(\S*\bread\b\S*)\}", capsys.readouterr().out))
    assert set(names.split(",")) == {*COMMANDS, *SAYS_IT_ON_STDERR, *WITHOUT_A_DOC}
    tools = asyncio.run(sys.modules["nn_gdocs.nn_gdocs_mcp_server"].mcp.list_tools())
    assert {tool.name for tool in tools} == {*TOOLS, *TOOLS_WITHOUT_A_DOC}


def _kept_titles(google) -> Path:
    return Path(os.environ["HOME"]) / f".local/state/nn-gdocs/doc-titles/{google.nn_folder_id}.json"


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
    assert json.loads(_kept_titles(google).read_text())["docs"].get(OTHER) == TITLE
    page.title, page.drive["parents"], other.title = TITLE, ["Below"], OTHER_TITLE
    assert replace(TITLE, new="later words")["document_id"] == PAGE and "later words" in page.view() and "later words" not in other.view()


def test_a_doc_that_was_just_made_renamed_trashed_or_moved_counts_at_once(google, add_docs, run_command) -> None:
    def found(title: str) -> str | None:
        result = run_command("read", title)
        assert result.state in ("ok", "not_found"), result
        return result.out["document_id"] if result.state == "ok" else None

    def make(doc_id: str, title: str, folder: str) -> str:
        google.add(google.text("New.\n"), doc_id=doc_id, title=title).drive = {"parents": [folder]}
        return doc_id

    add_docs()
    assert found(TITLE) == PAGE
    made = make("MadeDoc_0123456789_abcdefghijklmnopqrs", "NN Test — made", "Below")
    assert found("NN Test — made") == made
    google.folders["Newer"] = ["Below"]
    in_a_new_folder = make("DeepDoc_0123456789_abcdefghijklmnopqrs", "NN Test — in a new folder", "Newer")
    assert found("NN Test — in a new folder") == in_a_new_folder
    google.docs[PAGE].title = "NN Test — renamed"
    assert (found("NN Test — renamed"), found(TITLE)) == (PAGE, None)
    google.docs[made].drive["trashed"] = True
    assert found("NN Test — made") is None
    google.docs[OTHER].drive["parents"] = ["root"]
    assert found(OTHER_TITLE) is None


@pytest.mark.parametrize("title", ["NN Test — Ann's page", "NN Test — a\\b", "NN Test — Ann's a\\b"], ids=["quote", "backslash", "both"])
def test_a_title_with_a_quote_or_a_backslash_finds_its_doc(google, add_docs, run_command, title) -> None:
    add_docs(other_title=title)
    result = run_command("read", title)
    assert (result.state, result.out["document_id"]) == ("ok", OTHER), result


def test_titles_that_differ_only_in_letter_case_are_two_titles(google, add_docs, run_command) -> None:
    add_docs(other_title=TITLE.replace("some", "Some"))
    assert [run_command("read", title).out["document_id"] for title in (TITLE, TITLE.replace("some", "Some"))] == [PAGE, OTHER]
    assert run_command("read", TITLE.upper()).state == "not_found"


# read may start with the doc that a kept list gives for the title, before Drive has said which doc has the title now.


@pytest.fixture(params=["command", "lines_with", "mcp"])
def read_in_a_hurry(request, google, add_docs, run_mcp_tool, capsys):
    """Read by title when the kept list gives the doc PAGE, whose text has WRONG. Drive answers the query for the title only once PAGE is read, or after a while.

    Gives what a caller sees: the exit code (None for MCP), stdout and stderr."""
    add_docs()
    google.docs[PAGE].someone_inserts("End.", "WRONG words. ")
    google.docs[OTHER].someone_inserts("End.", "RIGHT words. ")
    answer = google.answer

    def answer_the_query_late(asked: Any) -> Any:
        if asked.url.params.get("q", "").startswith("name = "):
            deadline = time.monotonic() + 0.3
            while PAGE not in google.docs_read and time.monotonic() < deadline:
                time.sleep(0.01)
            time.sleep(0.02)  # so that the answer for PAGE is in
        return answer(asked)

    def run(*, has_kept_list: bool = True) -> tuple[int | None, str, str]:
        kept = _kept_titles(google)
        kept.unlink(missing_ok=True)
        if has_kept_list:
            kept.parent.mkdir(parents=True, exist_ok=True)
            saved_at = (datetime.now(UTC) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
            kept.write_text(json.dumps({"saved_at": saved_at, "docs": {PAGE: TITLE, OTHER: OTHER_TITLE}}))
        google.docs_read.clear()
        google.answer = answer_the_query_late
        if request.param == "mcp":
            return None, json.dumps(run_mcp_tool("gdocs_read", doc_id_or_url=TITLE)), ""
        capsys.readouterr()
        more = ["--lines_with", "words"] if request.param == "lines_with" else []
        exit_code = sys.modules["nn_gdocs.nn_gdocs__cli"].run_nn_gdocs_cli(["--account", "claude", "read", TITLE, *more])
        return exit_code, *capsys.readouterr()

    return run


@pytest.mark.parametrize("now", ["another_docs", "nobodys", "two_docs"])
def test_a_read_by_title_gives_nothing_of_a_doc_that_only_had_the_title_before(google, read_in_a_hurry, now) -> None:
    if now != "two_docs":
        google.docs[PAGE].title = "NN Test — was first"
    if now != "nobodys":
        google.docs[OTHER].title = TITLE
    exit_code, out, err = read_in_a_hurry()
    assert "WRONG" not in out + err and "was first" not in out + err, (out, err)
    if now == "two_docs":
        assert exit_code in (2, None) and PAGE in out + err and OTHER in out + err and "RIGHT" not in out + err, (exit_code, out, err)
        return
    assert PAGE not in out + err, (out, err)
    if now == "nobodys":
        assert exit_code in (1, None) and "RIGHT" not in out + err and (exit_code == 1 and not out or "not_found" in out), (exit_code, out, err)
    else:
        assert exit_code in (0, None) and "RIGHT words." in out and OTHER in out + err, (exit_code, out, err)


def test_a_read_by_title_whose_query_is_refused_gives_no_text(google, read_in_a_hurry) -> None:
    assert "WRONG words." in read_in_a_hurry()[1]
    google.list_failure = 403
    refused = read_in_a_hurry()
    assert refused[0] in (2, None) and "403" in "".join(refused[1:]) and "words" not in "".join(refused[1:]), refused
    assert refused == read_in_a_hurry(has_kept_list=False)
