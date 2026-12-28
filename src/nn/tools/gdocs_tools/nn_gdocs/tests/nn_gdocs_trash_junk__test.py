"""tools__contract, section 7: trash --junk, for a doc that nobody needs any more.

The fixture ``junk`` gives a doc that may be trashed, and each test changes one thing about it. After every run that doesn't trash it, ``run_junk`` checks
that no doc has changed and that the log has no new line.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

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


def _copies() -> dict[str, str]:
    """The saved copies of trashed docs: each file's path and text."""
    folder = Path.home() / ".local/state/NN_logs/tools/gdocs_tools/trashed_docs"
    return {str(file): file.read_text() for file in folder.iterdir()} if folder.is_dir() else {}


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
        before, lines, copies = {doc_id: found.snapshot() for doc_id, found in google.docs.items()}, _log_lines(), _copies()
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
        if out["output_state"] == "would_trash" or out.get("changed") is False:
            assert "copy" not in out and _copies() == copies, out
        assert {doc_id: found.snapshot() for doc_id, found in google.docs.items() if doc_id in before} == before, out
        return out

    return run


@pytest.fixture
def passes(run_junk):
    """The doc is trashed, and a dry run says so first."""

    def check() -> dict:
        out = run_junk(dry_run=True)
        assert (out["output_state"], out["changed"], out["dry_run"]) == ("would_trash", True, True), out
        out = run_junk()
        assert (out["output_state"], out["changed"]) == ("trashed", True), out
        return out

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


# A doc that may be trashed, its log and its copy.


@pytest.mark.parametrize("agent", ["tools_tester", None])
def test_a_junk_doc_is_trashed_and_logged_first(google, junk, passes, run_command, monkeypatch, agent) -> None:
    if agent:
        monkeypatch.setenv("NN_AGENT_NAME", agent)
    lines_at_the_write, copies_at_the_write = [], {}

    def look() -> None:
        lines_at_the_write.extend(_log_lines())
        copies_at_the_write.update(_copies())

    google.before_write = look
    text = run_command("export", google.doc_id).out["markdown"]
    start = datetime.now(UTC) - timedelta(seconds=1)  # the times are in whole seconds
    out = passes()
    (line,) = lines_at_the_write
    assert _log_lines() == [line] and start <= datetime.fromisoformat(line.pop("time")) <= datetime.now(UTC), line
    expected = {"account": "claude", "agent": agent, "owner": "agent@example.com", "document_id": google.doc_id, "name": TITLE, "junk": REASON}
    assert line == expected | {"copy": out["copy"]}
    assert "is old." in text and copies_at_the_write == _copies() == {out["copy"]: text}
    title_and_id, _, time = Path(out["copy"]).name.rpartition("__")
    assert title_and_id == f"Old_plan__{google.doc_id}" and re.fullmatch(r"\d{4}-\d\d-\d\dT\d{6}Z\.md", time), out
    assert start <= datetime.strptime(time, "%Y-%m-%dT%H%M%SZ.md").replace(tzinfo=UTC) <= datetime.now(UTC), out


def test_the_copys_name_has_one_underscore_for_each_run_of_other_characters(google, junk, run_junk) -> None:
    junk.title = "Plan: A/B — v1.2-x_y"
    out = run_junk(title=junk.title)
    assert Path(out["copy"]).name.startswith(f"Plan_A_B_v1.2-x_y__{google.doc_id}__") and list(_copies()) == [out["copy"]], out


@pytest.mark.parametrize("title", ["NN Test — old", "trial_old", "[EXP COPY] old"])
def test_a_throwaway_doc_gets_no_copy(junk, run_junk, title) -> None:
    junk.title = title
    out = run_junk(title=title)
    (line,) = _log_lines()
    assert out["output_state"] == "trashed" and out["copy"] is None and line["copy"] is None and not _copies(), out


def test_when_the_text_cannot_be_saved_nothing_is_logged_or_trashed(junk, run_junk) -> None:
    folder = Path.home() / ".local/state/NN_logs/tools/gdocs_tools/trashed_docs"
    folder.parent.mkdir(parents=True)
    folder.write_text("a file in the folder's place")
    assert run_junk()["output_state"] == "error"


def test_when_the_log_cannot_be_written_nothing_is_trashed(junk, run_junk) -> None:
    _log().mkdir(parents=True)  # a folder in the log's place
    assert run_junk()["output_state"] == "error"


def test_when_google_does_not_trash_the_doc_the_log_line_stays(google, junk, run_junk) -> None:
    google.write_failure = 403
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


def test_an_empty_reason_is_an_error(stops) -> None:
    stops("error", reason=" ")


def test_a_doc_that_is_not_there_is_not_found(stops) -> None:
    stops(
        "not_found",
        "IdMissing_0123456789-abcdefghijklmnopqrstuv",
        "a title is not an ID",
        "--account .* auth whoami",
        "gdocs_whoami",
        doc="IdMissing_0123456789-abcdefghijklmnopqrstuv",
    )


# The rules that are checked first.


def test_the_title_must_be_exact(stops) -> None:
    stops("refused", title="old plan")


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
    stops("refused", *(["without --junk and --expect-title", "only this account has edited"] if "parents" in drive else []))


@pytest.mark.parametrize("folder", [None, ""], ids=["not_set", "empty"])
def test_without_an_nn_folder_it_is_refused(stops, monkeypatch, folder) -> None:
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER") if folder is None else monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", folder)
    stops("refused", "no NN folder is configured", "NN_GDOCS_DEFAULT_FOLDER", "folder_id")


def test_a_doc_on_a_website_is_refused(google, stops) -> None:
    _configure(website_docs=["AnotherDoc", google.doc_id])
    stops("refused", "website")


def test_without_a_usable_list_of_website_docs_every_doc_is_an_error(stops) -> None:
    _configure()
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


def test_a_linking_doc_counts_on_any_page_of_a_folder_below_the_nn_folder(google, stops, add_linker) -> None:
    google.page_limit = 1
    add_linker(folder="deep")
    stops("refused", LINKER_TITLE)


@pytest.mark.parametrize("place", ["root", "archive", "scratchpad"])
def test_links_from_these_docs_do_not_count(google, passes, add_linker, place) -> None:
    google.folders |= {"archive": ["middle"]}
    google.folder_names["archive"] = "archived"
    add_linker(folder=place if place in google.folders else google.nn_folder_id)
    if place == "scratchpad":
        _configure(website_docs=[], scratchpad_id=LINKER_ID)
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


def test_a_pending_suggestion_stops_it(google, junk, stops) -> None:
    _suggest(junk, google.text("words", inserted_by="suggest.1"))
    stops("refused", "suggest")


def _recent(doc, kind: str, name: str, age: timedelta) -> dict:
    """Someone edits the doc, or posts in a thread that is settled or in which an agent has the last word. Gives the edit or the post."""
    if kind == "edit":
        return _add_edit(doc, name, age)
    if kind == "accepted_suggestion":
        return _add_thread(doc, (name, age), status="ACCEPTED", kind="suggestion")["headPost"]
    if kind == "comment":
        return _add_thread(doc, (name, age), (AGENT, timedelta(0)))["headPost"]
    return _add_thread(doc, (AGENT, timedelta(days=9)), (name, age), (AGENT, timedelta(0)))["replies"][0]


RECENT_KINDS = ["edit", "comment", "accepted_suggestion", "reply"]


@pytest.mark.parametrize("kind", RECENT_KINDS)
def test_what_a_person_did_in_the_last_7_days_stops_it(junk, stops, kind) -> None:
    _recent(junk, kind, USER, JUST_WITHIN_7_DAYS)
    stops("refused", "7 days|last week")


@pytest.mark.parametrize(("name", "age"), [(USER, JUST_OVER_7_DAYS), (OTHER_AGENT, timedelta(minutes=1))], ids=["a_person_before", "an_agent_now"])
@pytest.mark.parametrize("kind", RECENT_KINDS)
def test_older_or_an_agents_own_does_not_stop_it(junk, passes, kind, name, age) -> None:
    _recent(junk, kind, name, age)
    passes()


@pytest.mark.parametrize("kind", ["edit", "comment"])
def test_an_edit_or_comment_on_a_later_page_counts(google, junk, stops, kind) -> None:
    _recent(junk, kind, USER, timedelta(minutes=1))
    google.page_limit = 1
    stops("refused")


# What can't be checked.


def test_when_the_agent_accounts_cannot_be_looked_up_it_is_an_error(stops) -> None:
    _watch_file().write_text("{")
    stops("error")


def test_when_google_does_not_answer_a_check_it_is_an_error(google, stops) -> None:
    google.drive_failures[google.doc_id, "revisions"] = 500
    stops("error")


def test_another_doc_that_can_be_neither_exported_nor_read_is_an_error(google, stops, add_linker) -> None:
    add_linker(google.text("Nothing."))
    google.drive_failures[LINKER_ID, "export"] = 403
    google.doc_failures[LINKER_ID] = "NOT_SHARED"
    stops("error")


def test_a_doc_too_large_to_export_is_read_instead(google, passes, add_linker) -> None:
    add_linker(google.text("Nothing."))
    google.drive_failures[LINKER_ID, "export"] = 403
    passes()
    assert LINKER_ID in google.docs_read
