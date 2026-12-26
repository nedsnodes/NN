"""tools__contract, section 7: trash --junk, for a doc that nobody needs any more.

The fixture ``junk`` gives a doc that may be trashed, and each test changes one thing about it. After every run that doesn't trash it, ``run_junk`` checks
that no doc has changed and that the log has no new line.
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

HEADER = "Owner: x · #edit\n"
TITLE = "Old plan"
REASON = "Its content is in the new plan"
USER = "The user"
AGENT = "Agent"  # the calling account
OTHER_AGENT = "Second agent"
LINKER_ID = "IdLinker_0123456789-abcdefghijklmnopqrstuvwx"
LINKER_TITLE = "Page with a link"
JUST_WITHIN_7_DAYS = timedelta(days=7) - timedelta(minutes=5)
JUST_OVER_7_DAYS = timedelta(days=7, minutes=5)


def _url(doc_id: str) -> str:
    return f"https://docs.google.com/document/d/{doc_id}/edit"


def _time(age: timedelta) -> str:
    return (datetime.now(UTC) - age).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _log() -> Path:
    return Path.home() / ".local/state/nn-gdocs/trash-junk.jsonl"


def _log_lines() -> list[dict]:
    return [json.loads(line) for line in _log().read_text().splitlines()] if _log().is_file() else []


def _configure(**settings) -> None:
    config = Path.home() / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps(settings))


def _watch_file() -> Path:
    return Path.home() / ".config/nedsnodes/human-edits-watch.json"


def _person(name: str) -> dict:
    return {"displayName": name, "me": name == AGENT}


def _add_edit(doc, name: str, age: timedelta) -> dict:
    revision = {"id": str(len(doc.revisions)), "modifiedTime": _time(age), "lastModifyingUser": _person(name) | {"emailAddress": f"{name}@example.com"}}
    doc.revisions.append(revision)
    return revision


def _add_thread(doc, *posts: tuple[str, timedelta], status: str = "OPEN", kind: str = "comment") -> dict:
    """Add a comment or suggestion thread: its first post and its replies, each by someone, some time ago."""
    threads = doc.comments if kind == "comment" else doc.suggestions
    thread_id = f"{kind}.{len(threads)}"
    doc.add_thread(kind, thread_id, posts[0][0], status=status)
    thread = threads[-1]
    thread["headPost"]["createTime"] = _time(posts[0][1])
    for number, (name, age) in enumerate(posts[1:], 1):
        thread["replies"].append({"author": _person(name), "content": "Done.", "createTime": _time(age), "postId": f"{thread_id}.{number}"})
        thread["headPost"]["updateTime"] = _time(age)  # Google does this for every reply, whoever wrote it
    return thread


def _suggest(doc, *tokens, tab: int = 0, author: str = USER, thread_id: str = "suggest.1") -> None:
    """Put tokens that hold a pending suggestion at the start of a tab, with the suggestion's thread."""
    doc.tabs[tab].tokens[1:1] = [copy.deepcopy(token) for part in tokens for token in part]
    doc.add_thread("suggestion", thread_id, author)


@pytest.fixture
def junk(google, monkeypatch):
    """A doc deep in the NN folder that may be trashed, although people edited it and commented on it more than 7 days ago."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    monkeypatch.delenv("NN_AGENT_NAME", raising=False)
    _configure(website_docs=["AnotherDoc"], scratchpad_id="PAD")
    _watch_file().write_text(json.dumps({"ignore_display_names": [AGENT, OTHER_AGENT]}))
    google.folders |= {"middle": [google.nn_folder_id], "deep": ["middle"]}
    harmless_id = "IdHarmless_0123456789-abcdefghijklmnopqrstuv"
    harmless = google.add(google.text(HEADER + "See "), google.text("this", link=_url("AnotherDoc")), google.text(".\n"), doc_id=harmless_id, title="Harmless")
    harmless.drive = {"parents": [google.nn_folder_id]}
    doc = google.add(google.text(HEADER), google.text("This very doc", link=_url(google.doc_id)), google.text(" is old.\n"), title=TITLE)
    doc.drive = {"parents": ["deep"]}
    doc.revisions = []
    _add_edit(doc, USER, JUST_OVER_7_DAYS)
    _add_edit(doc, OTHER_AGENT, timedelta(hours=2))
    _add_edit(doc, AGENT, timedelta(hours=1))
    _add_thread(doc, (USER, JUST_OVER_7_DAYS), (OTHER_AGENT, timedelta(days=1)))
    _add_thread(doc, (AGENT, timedelta(days=9)), (USER, timedelta(days=8)), status="RESOLVED")
    doc.add_thread("suggestion", "suggest.old", USER, status="ACCEPTED")
    return doc


@pytest.fixture(params=["command", "mcp"])
def run_junk(request, google, junk, run_command, run_mcp_tool):
    """Run trash --junk, or its MCP tool. A tool error of MCP is given in the command's form."""

    def run(*, dry_run: bool = False, doc: str = google.doc_id, reason: str = REASON, title: str = TITLE) -> dict:
        before, lines = {doc_id: found.snapshot() for doc_id, found in google.docs.items()}, _log_lines()
        writes = google.writes_received
        if request.param == "command":
            out = run_command("trash", doc, "--junk", reason, "--expect-title", title, *(["--dry-run"] if dry_run else [])).out
        else:
            out = run_mcp_tool("gdocs_trash", doc_id_or_url=doc, junk=reason, expect_title=title, dry_run=dry_run)
            out = {"output_state": "error", "reasons": [out["raised"]]} if "raised" in out else out
        if out["output_state"] == "trashed" and out["changed"]:
            assert not dry_run and google.writes_received == writes + 1 and junk.drive["trashed"] is True, out
            assert len(_log_lines()) == len(lines) + 1
            del before[google.doc_id]
        elif not google.write_failure:
            assert google.writes_received == writes and _log_lines() == lines, out
        assert {doc_id: found.snapshot() for doc_id, found in google.docs.items() if doc_id in before} == before, out
        return out

    return run


@pytest.fixture
def passes(run_junk):
    """The doc is trashed, and a dry run says so first."""

    def check() -> None:
        out = run_junk(dry_run=True)
        assert (out["output_state"], out["changed"], out["dry_run"]) == ("would_trash", True, True), out
        out = run_junk()
        assert (out["output_state"], out["changed"]) == ("trashed", True), out

    return check


@pytest.fixture
def stops(run_junk):
    """The doc isn't trashed, in a dry run either. The reasons hold each of the patterns."""

    def check(state: str, *patterns: str, **options) -> None:
        for dry_run in (True, False):
            out = run_junk(dry_run=dry_run, **options)
            assert out["output_state"] == state, out
            for pattern in patterns:
                assert re.search(pattern, "\n".join(out["reasons"]), re.IGNORECASE), (pattern, out)

    return check


@pytest.fixture
def add_linker(google, junk):
    """Add a doc to the NN folder, by default one that links to the junk doc."""

    def add(*tokens, folder: str = google.nn_folder_id, doc_id: str = LINKER_ID, title: str = LINKER_TITLE):
        doc = google.add(google.text(HEADER), *(tokens or [google.text("the plan", link=_url(google.doc_id))]), google.text("\n"), doc_id=doc_id, title=title)
        doc.drive = {"parents": [folder]}
        return doc

    return add


# A doc that may be trashed, and its log.


@pytest.mark.parametrize("agent", ["tools_tester", None])
def test_a_junk_doc_is_trashed_and_logged_first(google, junk, passes, monkeypatch, agent) -> None:
    if agent:
        monkeypatch.setenv("NN_AGENT_NAME", agent)
    lines_at_the_write = []
    google.before_write = lambda: lines_at_the_write.extend(_log_lines())
    start = datetime.now(UTC) - timedelta(seconds=1)
    passes()
    (line,) = lines_at_the_write
    assert _log_lines() == [line] and start <= datetime.fromisoformat(line.pop("time")) <= datetime.now(UTC), line
    expected = {"account": "claude", "agent": agent, "owner": "agent@example.com", "document_id": google.doc_id, "name": TITLE, "junk": REASON}
    assert line == expected


def test_the_doc_may_be_given_as_a_link(google, run_junk) -> None:
    assert run_junk(doc=_url(google.doc_id) + "?tab=t.0")["output_state"] == "trashed"


def test_when_the_log_cannot_be_written_nothing_is_trashed(junk, run_junk) -> None:
    _log().mkdir(parents=True)  # a folder in the log's place
    assert run_junk()["output_state"] == "error"


@pytest.mark.parametrize("failure", [403, 503, httpx.ReadTimeout])
def test_when_google_does_not_trash_the_doc_the_log_line_stays(google, junk, run_junk, failure) -> None:
    google.write_failure = failure
    assert run_junk()["output_state"] == "error"
    assert not junk.drive.get("trashed") and [line["junk"] for line in _log_lines()] == [REASON]


def test_a_doc_in_the_trash_gives_changed_false_and_no_other_check(google, junk, run_junk, stops, add_linker) -> None:
    junk.drive["trashed"] = True
    add_linker()
    _configure(website_docs=[google.doc_id])
    _add_edit(junk, USER, timedelta(hours=1))
    out = run_junk()
    assert (out["output_state"], out["changed"]) == ("trashed", False), out
    stops("refused", title="Another title")
    junk.drive |= {"ownedByMe": False, "owners": [{"emailAddress": "user@example.com"}]}
    stops("refused")


# Wrong usage, and values that aren't allowed.


@pytest.mark.parametrize(
    "options",
    [["--junk", REASON], ["--junk", REASON, "--approved-by-user", "Yes, trash it", "--expect-title", TITLE]],
    ids=["no_title", "with_an_approval"],
)
def test_wrong_usage(google, junk, run_command, run_mcp_tool, capsys, options) -> None:
    before = junk.snapshot()
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("trash", google.doc_id, *options)
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == ""
    arguments = {name.removeprefix("--").replace("-", "_"): value for name, value in zip(options[::2], options[1::2], strict=True)}
    assert "raised" in run_mcp_tool("gdocs_trash", doc_id_or_url=google.doc_id, **arguments)
    assert junk.snapshot() == before and not _log_lines()


@pytest.mark.parametrize("reason", ["", "  "], ids=["empty", "spaces"])
def test_an_empty_reason_is_an_error(stops, reason) -> None:
    stops("error", reason=reason)


def test_a_doc_that_is_not_there_is_not_found(stops) -> None:
    stops("not_found", doc="IdMissing_0123456789-abcdefghijklmnopqrstuv")


# The rules that are checked first.


@pytest.mark.parametrize("title", ["old plan", "Old plan ", "Old"])
def test_the_title_must_be_exact(stops, title) -> None:
    stops("refused", title=title)


@pytest.mark.parametrize(
    "drive",
    [
        {"mimeType": "application/pdf"},
        {"driveId": "shared"},
        {"ownedByMe": False, "owners": [{"emailAddress": "agy@example.com", "displayName": OTHER_AGENT}]},
        {"capabilities": {"canTrash": False}},
        {"parents": ["root"]},
        {"parents": None},
    ],
    ids=["not_a_google_doc", "in_a_shared_drive", "another_agents_doc", "may_not_trash", "outside_the_nn_folder", "folder_not_visible"],
)
def test_the_doc_must_be_the_accounts_own_and_in_the_nn_folder(junk, stops, drive) -> None:
    junk.drive |= drive
    stops("refused")


@pytest.mark.parametrize("title", ["NN Test — x", "[EXP COPY] x"])
def test_a_throwaway_title_outside_the_nn_folder_does_not_help(junk, stops, title) -> None:
    junk.title, junk.drive = title, {"parents": ["root"]}
    stops("refused", title=title)


def test_without_an_nn_folder_it_is_refused(stops, monkeypatch) -> None:
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    stops("refused")


def test_the_nn_folder_may_come_from_the_file(google, passes, monkeypatch) -> None:
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    _configure(website_docs=[], folder_id=google.nn_folder_id)
    passes()


def test_a_doc_on_a_website_is_refused(google, stops) -> None:
    _configure(website_docs=["AnotherDoc", google.doc_id])
    stops("refused", "website")


@pytest.mark.parametrize(
    "content",
    [None, "{", "[]", "{}", *(f'{{"website_docs": {value}}}' for value in ('"x"', "{}", "7", "null", "false", "[7]", '["x", null]'))],
)
def test_without_a_usable_list_of_website_docs_every_doc_is_an_error(stops, content) -> None:
    config = Path.home() / ".config/nn-agents/nn-agents.json"
    config.unlink() if content is None else config.write_text(content)
    stops("error", "website_docs")


# Links from other docs.


def _link_forms(google) -> dict[str, list]:
    link = _url(google.doc_id)
    chip = google.chip("richLink", "Old plan")
    chip[0]["element"]["richLink"]["richLinkProperties"]["uri"] = link
    in_a_table = google.table(["a", "b"])
    in_a_table[3:3] = google.text("plan", link=link)
    return {
        "link": google.text("plan", link=link),
        "link_to_a_heading": google.text("plan", link=f"{link}?tab=t.0#heading=h.1"),
        "old_form": google.text("plan", link=f"https://docs.google.com/open?id={google.doc_id}"),
        "chip": chip,
        "in_a_table": in_a_table,
        "pending_deletion": google.text("plan", link=link, deleted_by="suggest.1"),
    }


@pytest.mark.parametrize("export", ["works", "too_large"])
@pytest.mark.parametrize("form", ["link", "link_to_a_heading", "old_form", "chip", "in_a_table", "pending_deletion"])
def test_a_doc_that_another_doc_links_to_is_refused(google, stops, add_linker, form, export) -> None:
    add_linker(_link_forms(google)[form])
    if export == "too_large":
        google.drive_failures[LINKER_ID, "export"] = 403
    stops("refused", LINKER_TITLE)


@pytest.mark.parametrize("export", ["works", "too_large"])
@pytest.mark.parametrize("parent", [None, "t.0"], ids=["second_tab", "tab_below_a_tab"])
def test_a_link_in_any_tab_counts(google, stops, add_linker, parent, export) -> None:
    linker = add_linker(google.text("Nothing here."))
    google.add_tab(linker, google.text("plan", link=_url(google.doc_id)), google.text("\n"), parent=parent)
    if export == "too_large":
        google.drive_failures[LINKER_ID, "export"] = 403
    stops("refused", LINKER_TITLE)


@pytest.mark.parametrize("place", ["deep", "archived_old", "beside_archived"])
def test_a_linking_doc_counts_anywhere_in_the_nn_folder(google, stops, add_linker, place) -> None:
    google.folders |= {"archived_old": [google.nn_folder_id], "beside_archived": [google.nn_folder_id], "archive": [google.nn_folder_id]}
    google.folder_names["archive"] = "archived"
    add_linker(folder=place)
    stops("refused", LINKER_TITLE)


def test_the_reason_lists_every_linking_doc(google, stops, add_linker) -> None:
    titles = [f"Linking page {number}" for number in range(3)]
    for number, title in enumerate(titles):
        add_linker(doc_id=f"{LINKER_ID}{number}", title=title)
    google.page_limit = 1  # so each of them is on a page of its own
    stops("refused", *titles)


def test_a_new_linking_doc_counts_although_the_kept_list_of_titles_lacks_it(google, stops, add_linker) -> None:
    kept = Path.home() / f".local/state/nn-gdocs/doc-titles/{google.nn_folder_id}.json"
    kept.parent.mkdir(parents=True)
    kept.write_text(json.dumps({"saved_at": _time(timedelta(minutes=10)).replace(".000Z", "Z"), "docs": {google.doc_id: TITLE}}))
    add_linker()
    stops("refused", LINKER_TITLE)


@pytest.mark.parametrize("place", ["root", "archive", "below_archive", "scratchpad", "in_the_trash"])
def test_links_from_these_docs_do_not_count(google, passes, add_linker, place) -> None:
    google.folders |= {"archive": ["middle"], "below_archive": ["archive"]}
    google.folder_names["archive"] = "archived"
    linker = add_linker(folder=place if place in google.folders else google.nn_folder_id)
    if place == "scratchpad":
        _configure(website_docs=[], scratchpad_id=LINKER_ID)
    elif place == "in_the_trash":
        linker.drive["trashed"] = True
    passes()


def test_a_link_that_is_only_a_pending_suggestion_does_not_count(google, passes, add_linker) -> None:
    linker = add_linker(google.text("Words."))
    link = {"link": {"url": _url(google.doc_id)}}
    on_old_words = google.text("words")
    for token in on_old_words:
        token["style_changes"] = {"suggest.2": link}
    _suggest(linker, google.text("new", link=_url(google.doc_id), inserted_by="suggest.1"))
    _suggest(linker, on_old_words, thread_id="suggest.2")
    passes()


@pytest.mark.parametrize("form", ["typed", "suggested_text", "suggested_link"])
def test_in_a_doc_too_large_to_export_the_id_counts_wherever_it_stands(google, stops, add_linker, form) -> None:
    linker = add_linker(google.text(f"See {_url(google.doc_id)}" if form == "typed" else "Words."))
    if form != "typed":
        words = google.text("new", link=_url(google.doc_id), inserted_by="suggest.1")
        if form == "suggested_link":
            words = google.text("words")
            for token in words:
                token["style_changes"] = {"suggest.1": {"link": {"url": _url(google.doc_id)}}}
        _suggest(linker, words)
    google.drive_failures[LINKER_ID, "export"] = 403
    stops("refused", LINKER_TITLE)


def test_an_address_that_is_only_typed_does_not_count(google, passes, add_linker) -> None:
    add_linker(google.text(f"See {_url(google.doc_id)}"))
    passes()


@pytest.mark.parametrize("export", ["works", "too_large"])
def test_an_address_in_a_comment_does_not_count(google, passes, add_linker, export) -> None:
    linker = add_linker(google.text("Words."))
    linker.add_thread("comment", "comment.1", USER, f"See {_url(google.doc_id)}")
    if export == "too_large":
        google.drive_failures[LINKER_ID, "export"] = 403
    passes()


def test_files_of_other_kinds_in_the_folder_do_no_harm(google, passes, add_linker) -> None:
    add_linker().drive["mimeType"] = "application/pdf"
    passes()


# Comments, suggestions, and people's edits and comments of the last 7 days.


@pytest.mark.parametrize(
    "posts",
    [
        [(USER, timedelta(days=30))],
        [(AGENT, timedelta(days=30)), (USER, timedelta(days=20))],
        [(USER, timedelta(days=30)), (AGENT, timedelta(days=25)), (USER, timedelta(days=20))],
    ],
    ids=["no_answer", "a_person_answered_an_agent", "a_person_wrote_again"],
)
def test_an_open_comment_that_no_agent_has_answered_stops_it(junk, stops, posts) -> None:
    _add_thread(junk, *posts)
    stops("refused", "comment")


@pytest.mark.parametrize("posts", [[(AGENT, timedelta(hours=1))], [(OTHER_AGENT, timedelta(hours=1))]], ids=["calling_account", "another_agent"])
def test_an_agents_own_open_comment_does_not_stop_it(junk, passes, posts) -> None:
    _add_thread(junk, *posts)
    passes()


def test_the_calling_account_is_an_agent_although_the_list_does_not_name_it(junk, passes) -> None:
    _watch_file().write_text(json.dumps({"ignore_display_names": [OTHER_AGENT]}))
    _add_thread(junk, (AGENT, timedelta(hours=1)))
    passes()


@pytest.mark.parametrize("author", [USER, AGENT])
@pytest.mark.parametrize("kind", ["insertion", "deletion", "format", "in_the_second_tab"])
def test_a_pending_suggestion_stops_it(google, junk, stops, kind, author) -> None:
    google.add_tab(junk, google.text("More.\n"))
    tokens = google.text("words", deleted_by="suggest.1") if kind == "deletion" else google.text("words", inserted_by="suggest.1")
    if kind == "format":
        tokens = google.text("words")
        for token in tokens:
            token["style_changes"] = {"suggest.1": {"bold": True}}
    _suggest(junk, tokens, tab=1 if kind == "in_the_second_tab" else 0, author=author)
    stops("refused", "suggest")


@pytest.mark.parametrize("author", [USER, AGENT])
def test_an_open_suggestion_thread_whose_text_is_gone_stops_it(junk, stops, author) -> None:
    _add_thread(junk, (author, timedelta(days=30)), kind="suggestion")
    stops("refused", "suggest")


def _recent(doc, kind: str, name: str, age: timedelta) -> dict:
    """Someone edits the doc, or posts in a thread that is settled or in which an agent has the last word. Gives the edit or the post."""
    if kind == "edit":
        return _add_edit(doc, name, age)
    if kind in ("accepted_suggestion", "rejected_suggestion"):
        return _add_thread(doc, (name, age), status=kind.split("_")[0].upper(), kind="suggestion")["headPost"]
    if kind == "reply_to_a_settled_suggestion":
        posts = (AGENT, timedelta(days=9)), (name, age), (AGENT, timedelta(0))
        return _add_thread(doc, *posts, status="REJECTED", kind="suggestion")["replies"][0]
    if kind == "comment":
        return _add_thread(doc, (name, age), (AGENT, timedelta(0)))["headPost"]
    if kind == "resolved_comment":
        return _add_thread(doc, (name, age), status="RESOLVED")["headPost"]
    status = "RESOLVED" if kind == "reply_in_a_resolved_thread" else "OPEN"
    return _add_thread(doc, (AGENT, timedelta(days=9)), (name, age), (AGENT, timedelta(0)), status=status)["replies"][0]


THREAD_KINDS_WITH_REPLIES = ["reply", "reply_in_a_resolved_thread", "reply_to_a_settled_suggestion"]
RECENT_KINDS = ["edit", "comment", "resolved_comment", "accepted_suggestion", "rejected_suggestion", *THREAD_KINDS_WITH_REPLIES]


@pytest.mark.parametrize("age", [timedelta(minutes=1), JUST_WITHIN_7_DAYS], ids=["now", "just_within_7_days"])
@pytest.mark.parametrize("kind", RECENT_KINDS)
def test_what_a_person_did_in_the_last_7_days_stops_it(junk, stops, kind, age) -> None:
    _recent(junk, kind, USER, age)
    stops("refused", "7 days|last week")


@pytest.mark.parametrize(("name", "age"), [(USER, JUST_OVER_7_DAYS), (OTHER_AGENT, timedelta(minutes=1))], ids=["a_person_before", "an_agent_now"])
@pytest.mark.parametrize("kind", RECENT_KINDS)
def test_older_or_an_agents_own_does_not_stop_it(junk, passes, kind, name, age) -> None:
    _recent(junk, kind, name, age)
    passes()


@pytest.mark.parametrize("kind", THREAD_KINDS_WITH_REPLIES)
def test_an_old_reply_that_a_person_rewrote_in_the_last_7_days_stops_it(junk, stops, kind) -> None:
    _recent(junk, kind, USER, timedelta(days=8))["updateTime"] = _time(JUST_WITHIN_7_DAYS)
    stops("refused", "7 days|last week")


@pytest.mark.parametrize(("name", "rewritten"), [(USER, JUST_OVER_7_DAYS), (OTHER_AGENT, timedelta(minutes=1))], ids=["a_person_before", "an_agent_now"])
@pytest.mark.parametrize("kind", THREAD_KINDS_WITH_REPLIES)
def test_a_reply_rewritten_earlier_or_by_an_agent_does_not_stop_it(junk, passes, kind, name, rewritten) -> None:
    _recent(junk, kind, name, timedelta(days=8))["updateTime"] = _time(rewritten)
    passes()


@pytest.mark.parametrize("kind", RECENT_KINDS)
def test_without_an_author_it_counts_as_a_persons(junk, stops, kind) -> None:
    found = _recent(junk, kind, USER, timedelta(minutes=1))
    del found["lastModifyingUser" if kind == "edit" else "author"]
    stops("refused")


@pytest.mark.parametrize("time", [None, "yesterday"], ids=["no_time", "unreadable_time"])
@pytest.mark.parametrize("kind", RECENT_KINDS)
def test_without_a_readable_time_it_is_an_error(junk, stops, kind, time) -> None:
    found = _recent(junk, kind, USER, timedelta(days=30))
    field = "modifiedTime" if kind == "edit" else "createTime"
    if time:
        found[field] = time
    else:
        del found[field]
    stops("error")


@pytest.mark.parametrize("kind", ["edit", "comment", "open_comment"])
def test_an_edit_or_comment_on_a_later_page_counts(google, junk, stops, kind) -> None:
    if kind == "open_comment":
        _add_thread(junk, (USER, timedelta(days=30)))
    else:
        _recent(junk, kind, USER, timedelta(minutes=1))
    google.page_limit = 1
    stops("refused")


def test_all_the_reasons_come_at_once(google, junk, stops, add_linker) -> None:
    add_linker()
    _add_thread(junk, (USER, timedelta(days=30)))
    _suggest(junk, google.text("new", inserted_by="suggest.1"))
    _add_edit(junk, USER, timedelta(days=1))
    stops("refused", LINKER_TITLE, "comment", "suggest", "7 days|last week")


# What can't be checked.


def test_an_empty_history_is_an_error(junk, stops) -> None:
    junk.revisions = []
    stops("error")


@pytest.mark.parametrize("content", ["{", "[]", "{}", '{"ignore_display_names": null}', '{"ignore_display_names": [], "ignore_emails": []}'])
def test_when_the_agent_accounts_cannot_be_looked_up_it_is_an_error(stops, content) -> None:
    _watch_file().write_text(content)
    stops("error")


@pytest.mark.parametrize("value", [AGENT, [AGENT, 5]], ids=["a_string", "a_number_in_the_list"])
@pytest.mark.parametrize("name", ["ignore_display_names", "ignore_emails", "ignore_user_ids", "ignore_permission_ids", "ignore_accounts"])
def test_when_a_list_of_agent_accounts_is_not_a_list_of_strings_it_is_an_error(stops, name, value) -> None:
    _watch_file().write_text(json.dumps({"ignore_display_names": [AGENT, OTHER_AGENT]} | {name: value}))
    stops("error")


def test_null_counts_as_no_list_of_agent_accounts(passes) -> None:
    _watch_file().write_text(json.dumps({"ignore_display_names": [AGENT, OTHER_AGENT], "ignore_emails": None}))
    passes()


@pytest.fixture
def no_agent_list(google, junk, monkeypatch) -> None:
    """No list of agent accounts, and token files for two accounts, whose names Drive must then give: the caller's and Codex's."""
    _watch_file().unlink()
    junk.revisions = [revision for revision in junk.revisions if revision["lastModifyingUser"]["displayName"] == AGENT]
    junk.comments.clear()
    junk.suggestions.clear()
    tokens = Path(os.environ["NN_GDOCS_CONFIG_DIR"], "tokens")
    (tokens / "codex.json").write_text(json.dumps(json.loads((tokens / "claude.json").read_text()) | {"token": "made-up-codex-token"}))
    google.users = {
        "made-up-token": {"displayName": AGENT, "emailAddress": "agent@example.com", "permissionId": "1"},
        "made-up-codex-token": {"displayName": "Codex", "emailAddress": "Codex@example.com", "permissionId": "2"},
    }
    monkeypatch.setattr("nn_gdocs.google_docs_client.GoogleDocsClient", sys.modules["nn_gdocs.nn_gdocs__cli"].GoogleDocsClient)


@pytest.mark.parametrize("kind", RECENT_KINDS)
def test_without_a_list_of_agents_the_accounts_with_a_token_file_are_agents(junk, no_agent_list, passes, stops, kind) -> None:
    _recent(junk, kind, USER, timedelta(minutes=1))
    stops("refused", "7 days|last week")
    junk.revisions, junk.comments, junk.suggestions = junk.revisions[:1], [], []
    _recent(junk, kind, "Codex", timedelta(minutes=1))
    passes()


@pytest.mark.parametrize("known", ["neither", "only_the_caller"])
def test_when_google_does_not_say_who_the_agents_are_it_is_an_error(google, no_agent_list, stops, known) -> None:
    google.users = {"made-up-token": google.users["made-up-token"]} if known == "only_the_caller" else {"another-token": {}}
    stops("error")


@pytest.mark.parametrize("failure", [500, httpx.ReadTimeout])
@pytest.mark.parametrize("what", ["file", "revisions", "comments", "text", "list"])
def test_when_google_does_not_answer_a_check_it_is_an_error(google, stops, what, failure) -> None:
    if what == "text":
        google.doc_failures[google.doc_id] = failure
    elif what == "list":
        google.list_failure = failure
    else:
        google.drive_failures[google.doc_id, what] = failure
    stops("error")


@pytest.mark.parametrize("read", [403, 404, 500, httpx.ReadTimeout])
def test_another_doc_that_can_be_neither_exported_nor_read_is_an_error(google, stops, add_linker, read) -> None:
    add_linker(google.text("Nothing."))
    google.drive_failures[LINKER_ID, "export"] = 403
    google.doc_failures[LINKER_ID] = read
    stops("error")


@pytest.mark.parametrize("failure", [404, 500, 503, httpx.ReadTimeout])
def test_a_link_in_a_doc_whose_export_fails_is_never_missed(google, run_junk, add_linker, failure) -> None:
    add_linker()
    google.drive_failures[LINKER_ID, "export"] = failure
    assert run_junk()["output_state"] in ("refused", "error")


def test_a_doc_too_large_to_export_is_read_instead(google, passes, add_linker) -> None:
    add_linker(google.text("Nothing."))
    google.drive_failures[LINKER_ID, "export"] = 403
    passes()
    assert LINKER_ID in google.docs_read
