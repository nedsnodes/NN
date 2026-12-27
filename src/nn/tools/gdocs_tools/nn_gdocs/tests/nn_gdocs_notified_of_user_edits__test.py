"""tools__contract, section 12: the agents that hear about the user's edits, in Drive and in older headers, and the command notified_agents_change."""

from __future__ import annotations

import copy
import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

OWNER = "page_manager"
ONE, TWO, THREE, OTHER = "tester_one", "tester_two", "tester_three", "tester_four"
OLD_TIME = "2020-01-02T03:04Z"
BODY = "Some beta text.\nThe end.\n"
USER = "The user"
KINDS = pytest.mark.parametrize("kind", ["#edit", "#suggest"], ids=["edit_doc", "suggest_doc"])
CONFIG = ".config/nn-agents/nn-agents.json"


def _entry(*names: str) -> str:
    return f" · Notified of user edits: {', '.join(names)}" if names else ""


def _header(*names: str, kind: str = "#suggest") -> str:
    return f"Parent: NN · Owner: {OWNER}{_entry(*names)} · Status: #raw · {kind} · #last_edit: {OLD_TIME}\n"


def _owner_last(*names: str) -> str:
    return f"Parent: NN · #suggest · #last_edit: {OLD_TIME} · Owner: {OWNER}{_entry(*names)}\nStatus: #raw\n"


@pytest.fixture(autouse=True)
def config(google) -> Path:
    path = Path(os.environ["HOME"]) / CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"agents": {name: {} for name in (OWNER, ONE, TWO, THREE)}}))
    return path


@pytest.fixture
def act_as(monkeypatch):
    """Say which agent runs the next commands."""

    def act(name: str | None) -> None:
        if name is None:
            monkeypatch.delenv("NN_AGENT_NAME", raising=False)
        else:
            monkeypatch.setenv("NN_AGENT_NAME", name)

    return act


@pytest.fixture
def add_page(google):
    """A page with the given header, a text and a comment, and a thread for the user's pending suggestion suggest.a if the header has it."""

    def add(header, title: str = "Test doc"):
        doc = google.add(google.text(header) if isinstance(header, str) else copy.deepcopy(header), google.text(BODY), title=title)
        doc.add_thread("comment", "comment.a", USER)
        if any("suggest.a" in [*token.get("inserted_by", []), *token.get("deleted_by", [])] for token in doc.tokens):
            doc.add_thread("suggestion", "suggest.a", USER)
        return doc

    return add


def _changes(tmp_path: Path, *changes: dict) -> list[str]:
    path = tmp_path / "changes.json"
    path.write_text(json.dumps(changes))
    return ["--changes", str(path)]


REPLACE = {"op": "replace", "find": "beta", "text": "NEW"}
MISSING = {"op": "replace", "find": "no such words", "text": "NEW"}
APPEND = {"op": "append", "text": "LAST"}
HEADER_CHANGE = {"op": "replace", "find": "#raw", "text": "#done"}
REFUSED_QUESTION = {"op": "reply", "comment_id": "comment.a", "text": "Why?", "resolve": True}  # agents may not close the user's thread
QUESTION = {"op": "comment", "find": "beta", "text": "Is it?"}
SUGGEST = ["edit-replace", "--find", "beta", "--replace", "NEW"]
ASK = ["comment", "--quote", "beta", "--text", "Is it?"]


@pytest.fixture
def run(google, run_command):
    """Run a command on the doc."""
    return lambda argv, *more: run_command(argv[0], google.doc_id, *argv[1:], *more)


def _assert_header(doc, header: str) -> None:
    """The header is this, with nothing pending in it."""
    assert doc.text().startswith(header) and doc.text(accepted=False).startswith(header), doc.text()[:300]
    assert not any(token.get("style_changes") for token in doc.tokens[: len(header) + 1])


def _noted(doc) -> dict[str, str]:
    """The agents in Drive, each with its time."""
    return {name.removeprefix("nn_notified_"): time for name, time in doc.drive.get("properties", {}).items() if name.startswith("nn_notified_")}


def _note(doc, *names: str, time: str = OLD_TIME):
    doc.drive["properties"] = doc.drive.get("properties", {}) | {f"nn_notified_{name}": time for name in names}
    return doc


def _assert_noted(doc, header: str, *names: str) -> None:
    """These agents are in Drive, and the header is as it was."""
    assert set(_noted(doc)) == set(names), _noted(doc)
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\dZ", time) for time in _noted(doc).values())
    _assert_header(doc, header)


def _warned(out: dict, *words: str) -> bool:
    return any(all(word in warning for word in words) for warning in out.get("warnings") or [])


def _without_new_times(value: list | dict) -> str:
    """As text, without the minute in which the test ran. A doc's tokens lose the value of the #last_edit tag itself."""
    if isinstance(value, list):
        words = "".join(token.get("unit", "") for token in value)
        for tag in re.finditer(r"#last_edit: (\S+)", words):
            if tag[1] != OLD_TIME:
                chars = [token for token in value if token["kind"] == "char"]
                for token in chars[tag.start(1) : tag.end(1)]:
                    token["unit"] = "0"
    return re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?Z", "NOW", json.dumps(value))


def _apart_from_warnings(result) -> dict:
    return {name: value for name, value in result.out.items() if name != "warnings"} | {"exit_code": result.exit_code}


@pytest.fixture
def same_as_without_an_agent(google, add_page, act_as):
    """Run a command as nobody and as an agent, each on a new page, and check that doc and result are the same. Gives the warnings of each run."""

    def compare(header, act, name: str = ONE, title: str = "Test doc") -> list[list[str]]:
        seen, warnings = [], []
        for agent in (None, name):
            act_as(agent)
            doc = add_page(header, title)
            google.writes_received = 0
            result = act()
            seen.append([_without_new_times(_apart_from_warnings(result)), _without_new_times(doc.tokens), doc.snapshot(), google.writes_received])
            warnings.append(result.out.get("warnings") or [])
        assert seen[0] == seen[1]
        return warnings

    return compare


# Who is added (cases 1 to 3).

ASKING = {
    "comment_with_a_question_mark": ASK,
    "comment_that_starts_with_question": ["comment", "--quote", "beta", "--text", "Question: say which one."],
    "reply_with_a_question_mark": ["reply", "--comment-id", "comment.a", "--text", "Which one? Say so."],
    "reply_that_starts_with_question": ["reply", "--comment-id", "comment.a", "--text", "Question: say which one."],
}


@pytest.mark.parametrize("header", [_header, _owner_last], ids=["owner_in_the_middle", "owner_last"])
@pytest.mark.parametrize("argv", [SUGGEST, *ASKING.values()], ids=["suggestion", *ASKING])
def test_an_agent_that_suggests_or_asks_is_added_directly(google, run, add_page, act_as, header, argv) -> None:
    doc = add_page(header())
    for names in ([ONE], [ONE, TWO]):
        act_as(names[-1])
        google.writes_received = 0
        result = run([word.replace("beta", "beta" if names == [ONE] else "end") for word in argv])
        assert (result.state, result.out["changed"], google.writes_received) == ("ok", True, 2), result
        _assert_noted(doc, header(), *names)
    threads = {"edit-replace": (1, 2), "comment": (3, 0), "reply": (1, 0)}[argv[0]]
    pending = {mark for token in doc.tokens for mark in [*token.get("inserted_by", []), *token.get("deleted_by", [])]}
    assert (len(doc.comments), len(pending)) == threads and len(doc.suggestions) == len(pending)


def test_a_suggestion_on_an_edit_doc_adds_the_agent(run, add_page, act_as) -> None:
    doc = add_page(_header(kind="#edit"))
    act_as(ONE)
    assert run(["suggest-replace", *SUGGEST[1:]]).state == "ok"
    _assert_noted(doc, _header(kind="#edit"), ONE)


def test_a_change_list_of_which_one_suggestion_is_made_adds_the_agent(run, add_page, act_as, tmp_path) -> None:
    doc = add_page(_header())
    act_as(ONE)
    result = run(["doc_change_list_apply", *_changes(tmp_path, REPLACE, MISSING)])
    assert (result.state, result.exit_code) == ("partly_applied", 1), result
    _assert_noted(doc, _header(), ONE)


LINK = "https://example.com/"
SUGGESTING = [
    ["suggest-replace", "--find", "beta", "--replace", "NEW"],
    ["edit-insert", "--after", "beta", "--text", "NEW"],
    ["suggest-insert", "--after", "beta", "--text", "NEW"],
    ["edit-append", "--text", "NEW"],
    ["edit-link", "--text", "beta", "--url", LINK],
]


@pytest.mark.parametrize("argv", SUGGESTING, ids=lambda argv: argv[0])
def test_every_command_that_suggests_adds_the_agent(run, add_page, act_as, argv) -> None:
    doc = add_page(_header())
    act_as(ONE)
    result = run(argv)
    assert (result.state, result.out["revision_id"]) == ("ok", doc.revision_id), result
    _assert_noted(doc, _header(), ONE)


@KINDS
@pytest.mark.parametrize("change", [QUESTION, {"op": "reply", "comment_id": "comment.a", "text": "Which one?"}], ids=["comment", "reply"])
def test_a_change_list_with_only_a_question_adds_the_agent(run, add_page, act_as, tmp_path, kind, change) -> None:
    doc = add_page(_header(kind=kind))
    act_as(ONE)
    assert run(["doc_change_list_apply", *_changes(tmp_path, change)]).state == "applied"
    _assert_noted(doc, _header(kind=kind), ONE)


def test_a_change_list_for_two_docs_adds_the_agent_to_each(google, run, add_page, act_as, tmp_path) -> None:
    second = google.add(google.text(_owner_last() + BODY), doc_id="SecondDoc_abcdefghijklmnopqrstuvwxyz")
    first = add_page(_header())
    act_as(ONE)
    result = run(["doc_change_list_apply", *_changes(tmp_path, REPLACE, {**QUESTION, "doc": second.doc_id})])
    assert result.state == "applied" and [doc["revision_id"] for doc in result.out["docs"]] == [first.revision_id, second.revision_id], result
    _assert_noted(first, _header(), ONE)
    _assert_noted(second, _owner_last(), ONE)


def test_a_change_list_for_two_tabs_notes_the_agent_once(google, run_command, act_as, tmp_path) -> None:
    doc = google.add(google.text(_header(kind="#edit") + "A user and a user.\n"))
    google.add_tab(doc, google.text(BODY))
    link = f"https://docs.google.com/document/d/{google.doc_id}/edit?tab="
    act_as(ONE)
    changes = [{**QUESTION, "doc": link + "t.second"}, {**QUESTION, "find": "user", "occurrence": 1, "doc": link + "t.0"}]
    assert run_command("doc_change_list_apply", *_changes(tmp_path, *changes)).state == "applied"
    assert list(_noted(doc)) == [ONE] and google.writes_received == 3


TOOLS = {
    "gdocs_edit_replace": {"find": "beta", "replace": "NEW"},
    "gdocs_suggest_replace": {"find": "beta", "replace": "NEW"},
    "gdocs_edit_insert": {"after": "beta", "text": "NEW"},
    "gdocs_suggest_insert": {"after": "beta", "text": "NEW"},
    "gdocs_edit_append": {"text": "NEW"},
    "gdocs_edit_link": {"text": "beta", "url": LINK},
    "gdocs_comment": {"quote": "beta", "text": "Is it?"},
    "gdocs_reply": {"comment_id": "comment.a", "text": "Is it?"},
    "gdocs_doc_change_list_apply": {"changes": [REPLACE]},
}


@pytest.mark.parametrize(("tool", "arguments"), TOOLS.items(), ids=TOOLS)
def test_the_mcp_tools_add_the_agent_too(google, run_mcp_tool, add_page, act_as, tool, arguments) -> None:
    doc = add_page(_header())
    act_as(ONE)
    out = run_mcp_tool(tool, doc_id_or_url=google.doc_id, **arguments)
    assert (out["output_state"], out["revision_id"]) == ("applied" if "changes" in arguments else "ok", doc.revision_id), out
    _assert_noted(doc, _header(), ONE)


NOT_ADDED = {
    "direct_edit": (_header(kind="#edit"), SUGGEST),
    "header_change": (_header(), ["edit-replace", "--find", "#raw", "--replace", "#done"]),
    "comment_that_asks_nothing": (_header(), ["comment", "--quote", "beta", "--text", "No question here."]),
    "reply_that_asks_nothing": (_header(), ["reply", "--comment-id", "comment.a", "--text", "Done."]),
    "dry_run": (_header(), [*SUGGEST, "--dry-run"]),
    "in_the_header_already": (_header(TWO, ONE), SUGGEST),
}


@pytest.mark.parametrize(("header", "argv"), NOT_ADDED.values(), ids=NOT_ADDED)
def test_nobody_is_added_and_nothing_said_when_there_is_no_reason(google, run, same_as_without_an_agent, header, argv) -> None:
    without, with_agent = same_as_without_an_agent(header, lambda: run(argv))
    assert without == with_agent and google.writes_received <= 1


@pytest.mark.parametrize(
    ("kind", "changes"), [("#suggest", [MISSING]), ("#edit", [REPLACE, REFUSED_QUESTION])], ids=["refused_list", "only_question_is_a_refused_reply"]
)
def test_a_change_list_that_suggests_and_asks_nothing_adds_nobody(run, same_as_without_an_agent, tmp_path, kind, changes) -> None:
    without, with_agent = same_as_without_an_agent(_header(kind=kind), lambda: run(["doc_change_list_apply", *_changes(tmp_path, *changes)]))
    assert without == with_agent


@pytest.mark.parametrize(("name", "title"), [("", "Test doc"), (OWNER, "Test doc"), (ONE, "NN Test — a page")], ids=["empty", "owner", "test_title"])
def test_some_agents_and_docs_get_no_entry(run, same_as_without_an_agent, name, title) -> None:
    without, with_agent = same_as_without_an_agent(_header(), lambda: run(SUGGEST), name, title)
    assert without == with_agent


# When the entry can't be written (cases 4, 5, 13 and 18).


def _untagged_header(google):
    """Agents never edit such a header directly on a #suggest doc (section 3)."""
    return google.text(f"Parent: NN · Owner: {OWNER}\nStatus: #suggest\n")


def _split_owner_line(google):
    return [*google.text(f"Parent: NN · Owner: {OWNER}"), *google.text("\n", inserted_by="suggest.a"), *google.text(" · #suggest\n")]


UNWRITABLE = {
    "no_header": lambda google: google.text("Plain words.\n"),
    "no_owner": lambda google: google.text("Parent: NN · #suggest\n"),
    "no_tag_on_the_first_line": _untagged_header,
    "pending_line_break": _split_owner_line,
    "pending_text_behind_the_owner": lambda google: [
        *google.text(f"Parent: NN · Owner: {OWNER}"),
        *google.text(" and others", inserted_by="suggest.a"),
        *google.text(" · #suggest\n"),
    ],
}
each_unwritable_header = pytest.mark.parametrize("make_header", UNWRITABLE.values(), ids=UNWRITABLE)


@each_unwritable_header
@pytest.mark.parametrize("argv", [["suggest-replace", *SUGGEST[1:]], ASK], ids=["suggestion", "question"])
def test_an_agent_is_noted_whatever_the_header_is_like(google, run, add_page, act_as, make_header, argv) -> None:
    doc = add_page(make_header(google))
    act_as(ONE)
    result = run(argv)
    assert result.state == "ok" and not result.out.get("warnings") and list(_noted(doc)) == [ONE], result


@pytest.mark.parametrize(("minutes", "is_renewed"), [(5, False), (55, False), (65, True), (60 * 24 * 9, True)])
def test_the_time_is_renewed_when_it_is_more_than_an_hour_old(google, run, add_page, act_as, minutes, is_renewed) -> None:
    old = (datetime.now(UTC) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%MZ")
    doc = _note(add_page(_header()), ONE, time=old)
    act_as(ONE)
    assert run(SUGGEST).state == "ok"
    assert (_noted(doc)[ONE] > old, google.writes_received) == (is_renewed, 1 + is_renewed)


def test_the_owner_in_drive_is_not_noted(google, run, add_page, act_as) -> None:
    doc = add_page("Parent: NN · #suggest\n")
    doc.drive["properties"] = {"nn_owner": ONE}
    act_as(ONE)
    assert run(SUGGEST).state == "ok" and not _noted(doc) and google.writes_received == 1


def _others_change_the_doc(google, writes: range) -> None:
    """Someone types just before each of these writes, counted from 1."""
    doc = google.docs[google.doc_id]
    google.before_write = lambda: doc.someone_inserts("The end", "More. ") if google.writes_received in writes else None


@pytest.mark.parametrize("argv", [SUGGEST, ASK], ids=["suggestion", "question"])
@pytest.mark.parametrize("failure", [403, 500, httpx.ReadTimeout], ids=lambda failure: getattr(failure, "__name__", str(failure)))
def test_a_failed_write_of_the_entry_only_gives_a_warning(google, run, add_page, act_as, argv, failure) -> None:
    add_page(_header())
    act_as(None)
    alone = run(argv)
    doc = add_page(_header())
    google.writes_received = 0
    google.after_write = lambda: setattr(google, "write_failure", failure)
    act_as(ONE)
    result = run(argv)
    assert (result.state, result.out["changed"], result.exit_code) == (alone.state, alone.out["changed"], alone.exit_code) == ("ok", True, 0), result
    assert _warned(result.out, ONE, "notified_agents_change"), result
    assert 2 <= google.writes_received <= 4
    _assert_noted(doc, _header())


def test_an_entry_whose_answer_is_lost_is_there_once(google, run, add_page, act_as) -> None:
    doc = add_page(_header())

    def lose_the_next_answer() -> None:
        google.write_failure, google.write_lands = httpx.ReadTimeout, True

    google.after_write = lose_the_next_answer
    act_as(ONE)
    result = run(SUGGEST)
    assert (result.state, result.out["changed"], result.exit_code) == ("ok", True, 0), result
    _assert_noted(doc, _header(), ONE)


def test_an_agent_is_not_noted_when_the_doc_can_not_be_read(google, run, add_page, act_as) -> None:
    doc = add_page(_header())
    google.read_failure_after_write = 503
    act_as(ONE)
    result = run(ASK)
    assert (result.state, result.out["changed"], result.exit_code) == ("ok", True, 0) and _warned(result.out, ONE), result
    _assert_noted(doc, _header())


def test_noting_an_agent_hides_no_change_by_someone_else(google, run, add_page, act_as) -> None:
    doc = add_page(_header())
    _others_change_the_doc(google, range(2, 3))
    act_as(ONE)
    result = run(SUGGEST)
    assert result.state == "ok" and not result.out.get("warnings") and result.out["revision_id"] != doc.revision_id, result
    _assert_noted(doc, _header(), ONE)


@pytest.mark.parametrize("damage", ["unknown", "missing", "damaged"])
def test_a_name_that_is_not_known_as_an_agent_is_not_added(google, run, config, same_as_without_an_agent, damage) -> None:
    if damage == "missing":
        config.unlink()
    elif damage == "damaged":
        config.write_text("{")
    name = "tester_unknown" if damage == "unknown" else ONE
    without, with_agent = same_as_without_an_agent(_header(), lambda: run(SUGGEST), name)
    assert len(with_agent) == len(without) + 1 and _warned({"warnings": with_agent}, name)


@pytest.mark.parametrize("argv", [SUGGEST, ["notified_agents_change", "--add", "nn-leader"]], ids=["suggestion", "add"])
def test_nn_leader_counts_without_being_in_the_list(run, add_page, act_as, argv) -> None:
    doc = add_page(_header())
    act_as("nn-leader")
    assert run(argv).state == "ok"
    _assert_noted(doc, _header(), "nn-leader")


@pytest.mark.parametrize(
    ("failure", "lands"),
    [(503, False), (503, True), (httpx.ReadTimeout, False), (httpx.ReadTimeout, True), ("NOT_SAVED", False)],
    ids=["503_lost", "503_landed", "timeout_lost", "timeout_landed", "not_saved"],
)
def test_nobody_is_added_when_google_gave_no_clear_answer(google, run, same_as_without_an_agent, failure, lands) -> None:
    google.write_failure, google.write_lands = failure, lands
    without, with_agent = same_as_without_an_agent(_header(), lambda: run(SUGGEST))
    assert without == with_agent and google.writes_received == 1


def test_a_suggestion_that_is_unverified_adds_the_agent(google, run, add_page, act_as, tmp_path) -> None:
    doc = add_page(_header())

    def someone_removes_it() -> None:
        google.after_write = None
        doc.someone_deletes("NEW")

    google.after_write = someone_removes_it
    act_as(ONE)
    result = run(["doc_change_list_apply", *_changes(tmp_path, REPLACE)])
    assert [change["status"] for change in result.out["changes"]] == ["unverified"], result
    _assert_noted(doc, _header(), ONE)


def test_suggestions_that_landed_before_a_failed_header_write_add_the_agent(google, run, add_page, act_as, tmp_path) -> None:
    doc = add_page(_header())
    google.before_write = lambda: setattr(google, "write_failure", 403 if google.writes_received == 2 else None)
    act_as(ONE)
    result = run(["doc_change_list_apply", *_changes(tmp_path, REPLACE, HEADER_CHANGE)])
    assert (result.state, result.exit_code) == ("error", 2), result
    assert [change["status"] for change in result.out["changes"]] == ["applied", "not_written"], result
    _assert_noted(doc, _header(), ONE)


# The command notified_agents_change (cases 6 to 9, 19 and 21).

CHANGE = "notified_agents_change"
CHANGES = [
    ([], ["--add", ONE], [ONE]),
    ([ONE], ["--add", TWO], [ONE, TWO]),
    ([ONE, TWO], ["--add", TWO], [ONE, TWO]),
    ([ONE], ["--add", OWNER], [ONE]),
    ([], ["--add", OWNER], []),
    ([ONE], ["--remove", TWO], [ONE]),
    ([], ["--remove", ONE], []),
    ([], ["--remove_all"], []),
    ([ONE, TWO, THREE], ["--remove", ONE], [TWO, THREE]),
    ([ONE, TWO, THREE], ["--remove", TWO], [ONE, THREE]),
    ([ONE, TWO, THREE], ["--remove", THREE], [ONE, TWO]),
    ([ONE], ["--remove", ONE], []),
    ([ONE, TWO], ["--remove_all"], []),
]


@pytest.mark.parametrize("place", ["drive", "header"])
@pytest.mark.parametrize(
    ("kind", "names", "options", "after"),
    [("#suggest" if number % 2 else "#edit", *change) for number, change in enumerate(CHANGES)],
    ids=[f"{len(names)}_names-{'_'.join(options)[2:]}" for names, options, _ in CHANGES],
)
def test_the_command_changes_the_names(google, run, add_page, kind, names, options, after, place) -> None:
    doc = add_page(_header(*names, kind=kind)) if place == "header" else _note(add_page(_header(kind=kind)), *names)
    before = doc.snapshot()
    result = run([CHANGE, *options, "--dry-run"])
    assert (result.state, result.out["changed"], sorted(result.out["notified_agents"]), google.writes_received) == ("ok", names != after, sorted(after), 0), (
        result
    )
    result = run([CHANGE, *options])
    assert (result.state, result.out["changed"], sorted(result.out["notified_agents"])) == ("ok", names != after, sorted(after)), result
    added = [name for name in after if name not in names]
    if place == "header":
        _assert_noted(doc, _header(*(name for name in after if name in names), kind=kind), *added)
    else:
        _assert_noted(doc, _header(kind=kind), *after)
    assert google.writes_received == (names != after) and (names != after or doc.snapshot() == before) and not doc.suggestions


def test_names_in_both_places_count_once_and_go_together(google, run, add_page) -> None:
    doc = _note(add_page(_header(ONE, TWO)), THREE, ONE)
    assert run(["read"]).out["notified_agents"] == [ONE, TWO, THREE]
    result = run([CHANGE, "--remove", ONE])
    assert (result.out["notified_agents"], google.writes_received) == ([TWO, THREE], 2), result
    _assert_noted(doc, _header(TWO), THREE)
    log = Path(os.environ["HOME"]) / ".local/state/NN_logs/tools/gdocs_tools/doc_drive_values.jsonl"
    assert ONE in json.dumps(json.loads(log.read_text())["header_changes"])
    assert run([CHANGE, "--remove_all"]).out["notified_agents"] == []
    _assert_noted(doc, _header())


@pytest.mark.parametrize("is_pinned", [False, True])
def test_a_removal_that_drive_refuses_says_how_to_finish(google, run, add_page, is_pinned) -> None:
    doc = _note(add_page(_header(ONE)), TWO)
    google.after_write = lambda: setattr(google, "write_failure", 403)
    pin = ["--if_revision_id", doc.revision_id] if is_pinned else []
    result = run([CHANGE, "--remove_all", *pin])
    assert (result.state, result.exit_code) == ("error", 2) and "same command again" in result.reasons, result
    assert (f"--if_revision_id {doc.revision_id}" in result.reasons) is is_pinned
    google.after_write = google.write_failure = None
    pin = ["--if_revision_id", doc.revision_id] if is_pinned else []
    assert run([CHANGE, "--remove_all", *pin]).state == "ok"
    _assert_noted(doc, _header())


def test_an_entry_at_the_end_of_its_line_goes(run, add_page) -> None:
    doc = add_page(_owner_last(ONE))
    assert run([CHANGE, "--remove", ONE]).state == "ok"
    _assert_header(doc, _owner_last())


def _names_now(out: dict, *names: str) -> bool:
    """After a refusal or a conflict, notified_agents is right or missing."""
    return out.get("notified_agents", list(names)) == list(names)


@each_unwritable_header
def test_the_command_adds_an_agent_whatever_the_header_is_like(google, run, add_page, make_header) -> None:
    doc = add_page(make_header(google))
    before = doc.text()
    assert run([CHANGE, "--add", ONE]).out["notified_agents"] == [ONE]
    assert list(_noted(doc)) == [ONE] and doc.text() == before


@pytest.mark.parametrize("make_header", [UNWRITABLE["no_tag_on_the_first_line"], UNWRITABLE["pending_line_break"]], ids=["untagged", "pending_line_break"])
def test_a_name_in_a_header_that_can_not_be_edited_directly_stays_everywhere(google, run, add_page, make_header) -> None:
    header = make_header(google)
    at = "".join(token.get("unit", "") for token in header).index(OWNER) + len(OWNER)
    doc = _note(add_page([*header[:at], *google.text(_entry(ONE)), *header[at:]]), TWO)
    before = doc.snapshot()
    result = run([CHANGE, "--remove_all"])
    assert (result.state, result.exit_code) == ("refused", 1) and _names_now(result.out, ONE, TWO), result
    assert doc.snapshot() == before and list(_noted(doc)) == [TWO]


def test_a_doc_that_changes_under_all_three_tries_is_a_conflict(google, run, add_page) -> None:
    doc = add_page(_header(ONE))
    _others_change_the_doc(google, range(1, 100))
    result = run([CHANGE, "--remove", ONE])
    assert (result.state, result.exit_code, google.writes_received) == ("conflict", 1, 3) and _names_now(result.out, ONE), result
    _assert_header(doc, _header(ONE))


@pytest.mark.parametrize("lands", [False, True], ids=["lost", "landed"])
def test_the_command_without_a_clear_answer_says_that_it_may_have_landed(google, run, add_page, lands) -> None:
    doc = add_page(_header(ONE))
    google.write_failure, google.write_lands = httpx.ReadTimeout, lands
    result = run([CHANGE, "--add", TWO])
    assert (result.state, result.exit_code, google.writes_received) == ("error", 2, 1), result
    assert all(re.search(words, result.reasons, re.IGNORECASE) for words in (r"\bmay not have\b", "same command again", "ReadTimeout")), result
    _assert_noted(doc, _header(ONE), *([TWO] if lands else []))


def test_the_command_that_google_refuses_does_not_say_that_it_may_have_landed(google, run, add_page) -> None:
    doc = add_page(_header(ONE))
    google.write_failure = 403
    result = run([CHANGE, "--add", TWO])
    assert (result.state, result.exit_code, google.writes_received) == ("error", 2, 1), result
    assert not re.search(r"\b(may|might|could) have\b", result.reasons, re.IGNORECASE), result
    _assert_header(doc, _header(ONE))


def test_a_doc_that_is_not_there(run_command) -> None:
    assert run_command(CHANGE, "NoSuchDoc_0123456789_abcdefghijklmnopq", "--add", ONE).state == "not_found"


@pytest.mark.parametrize("options", [[], ["--add", ONE, "--remove", TWO], ["--add", ONE, "--remove_all"], ["--remove", ONE, "--remove_all"]], ids=" ".join)
def test_one_change_at_a_time(google, run, add_page, capsys, options) -> None:
    add_page(_header(ONE))
    with pytest.raises(SystemExit) as wrong_usage:
        run([CHANGE, *options])
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == "" and google.writes_received == 0


@pytest.mark.parametrize("config_text", ["as_it_is", None, "{"], ids=["unknown_name", "no_file", "damaged_file"])
def test_only_known_agents_can_be_added(google, run, add_page, config, config_text) -> None:
    add_page(_header())
    if config_text is None:
        config.unlink()
    elif config_text != "as_it_is":
        config.write_text(config_text)
    try:
        exit_code = run([CHANGE, "--add", "tester_unknown" if config_text == "as_it_is" else ONE]).exit_code
    except SystemExit as wrong_usage:
        exit_code = wrong_usage.code
    assert exit_code == 2 and google.writes_received == 0


def _someone_comments(doc) -> None:
    doc.add_thread("comment", "comment.b", USER)
    doc.revision += 1


SINCE_THE_READ = {
    "suggestion": lambda doc: doc.someone_inserts("The end", "More. "),
    "comment": _someone_comments,
    "reply": lambda doc: doc.someone_replies("comment.a", "Yes."),
}


@pytest.mark.parametrize(
    ("change", "options"), list(zip(SINCE_THE_READ.values(), [["--remove", ONE], ["--remove_all"], ["--add", THREE]], strict=True)), ids=SINCE_THE_READ
)
def test_a_change_since_the_read_is_a_conflict_that_is_not_tried_again(google, run, add_page, change, options) -> None:
    doc = _note(add_page(_header(ONE)), TWO)
    revision = run(["read"]).out["revision_id"]
    change(doc)
    before = doc.snapshot()
    result = run([CHANGE, *options, "--if_revision_id", revision])
    assert (result.state, result.exit_code, google.writes_received) == ("conflict", 1, 0) and _names_now(result.out, ONE, TWO), result
    assert doc.snapshot() == before
    _assert_noted(doc, _header(ONE), TWO)


def test_a_change_during_the_command_leaves_every_name(google, run, add_page) -> None:
    doc = _note(add_page(_header(ONE)), TWO)
    revision = run(["read"]).out["revision_id"]
    _others_change_the_doc(google, range(1, 2))
    result = run([CHANGE, "--remove_all", "--if_revision_id", revision])
    assert (result.state, result.exit_code, google.writes_received) == ("conflict", 1, 1), result
    _assert_noted(doc, _header(ONE), TWO)


@pytest.mark.parametrize(
    ("read_failure", "ends_in"), [(None, ("conflict", 1)), (503, ("error", 2)), (httpx.ReadTimeout, ("error", 2))], ids=["doc_changed", "503", "no_answer"]
)
def test_names_come_back_when_the_doc_may_have_changed_during_their_removal(google, run, add_page, read_failure, ends_in) -> None:
    """An agent that suggests something in that second still counts on its name."""
    doc = _note(add_page(_header(ONE)), TWO)
    revision = run(["read"]).out["revision_id"]

    def after_write() -> None:
        if google.writes_received == 2:
            google.read_failure = read_failure
            if not read_failure:
                doc.someone_inserts("The end", "More. ")

    google.after_write = after_write
    result = run([CHANGE, "--remove_all", "--if_revision_id", revision])
    assert (result.state, result.exit_code) == ends_in and "in Drive again" in result.reasons, result
    _assert_noted(doc, _header(), ONE, TWO)
    assert _noted(doc)[TWO] == OLD_TIME


def test_names_that_come_back_all_in_drive_leave_nothing_changed(google, run, add_page) -> None:
    doc = _note(add_page(_header()), TWO)
    google.after_write = lambda: doc.someone_inserts("The end", "More. ") if google.writes_received == 1 else None
    result = run([CHANGE, "--remove_all", "--if_revision_id", doc.revision_id])
    assert (result.state, result.out["changed"], _noted(doc)) == ("conflict", False, {TWO: OLD_TIME}), result


def test_names_that_can_not_be_put_back_are_named_with_the_way_to_add_them(google, run, add_page) -> None:
    doc = _note(add_page(_header()), TWO)

    def after_write() -> None:
        google.read_failure = google.write_failure = 503

    google.after_write = after_write
    result = run([CHANGE, "--remove_all", "--if_revision_id", doc.revision_id])
    assert (result.state, result.exit_code) == ("error", 2) and TWO in result.reasons and "--add" in result.reasons, result


@pytest.mark.parametrize("argv", [["read"], SUGGEST, ASK], ids=["read", "suggestion", "question"])
def test_the_revision_of_a_result_fits_the_next_change(run, add_page, act_as, argv) -> None:
    doc = add_page(_header(ONE))
    act_as(TWO)
    revision = run(argv).out["revision_id"]
    assert revision == doc.revision_id
    assert run([CHANGE, "--remove_all", "--if_revision_id", revision]).out["changed"] is True
    _assert_header(doc, _header())


def test_the_command_changes_a_doc_with_a_test_title_too(run, add_page) -> None:
    doc = add_page(_header(), "NN Test — a page")
    assert run([CHANGE, "--add", ONE]).out["changed"] is True
    _assert_noted(doc, _header(), ONE)


# What readers see (cases 10, 12, 19 and 20). human-edits-watch has its tests in human_edits_watch__test.py.


def _header_without_tags(*names: str) -> str:
    return f"Parent: NN\nOwner: {OWNER}{_entry(*names)}\n"


@pytest.mark.parametrize("header", [_header, _header_without_tags], ids=["tagged", "untagged"])
@pytest.mark.parametrize("names", [[], [ONE], [ONE, TWO]], ids=["no_name", "one", "two"])
def test_read_shows_the_entry_and_export_leaves_it_out(google, run, run_mcp_tool, add_page, tmp_path, header, names) -> None:
    add_page(header())
    without = run(["export"]).out["markdown"]
    add_page(header(*names))
    for out in (run(["read"]).out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)):
        assert out["notified_agents"] == names and (_entry(*names) or "Notified") in out["text"] + "Notified" * (not names), out
    assert run(["export"]).out["markdown"] == without
    assert run(["export", "-o", str(tmp_path / "page.md")]).state == "ok" and (tmp_path / "page.md").read_text().strip() == without.strip()


def test_export_with_the_suggestions_applied_leaves_the_entry_out(google, run, add_page) -> None:
    exported = []
    for entry in ([], [*google.text(_entry(ONE)), *google.text(f", {TWO}", inserted_by="suggest.a")]):
        status = [*google.text(" · Status: #"), *google.text("raw", deleted_by="suggest.a"), *google.text("done", inserted_by="suggest.a")]
        add_page([*google.text(f"Parent: NN · Owner: {OWNER}"), *entry, *status, *google.text(" · #suggest\n")])
        exported.append(run(["export", "--pending-suggestions", "apply"]).out["markdown"])
    assert exported[0] == exported[1] and "done" in exported[0], exported


READ_OPTIONS = ["--section Part", "--outline-only", "--tail-chars 4", "--include-comments", "--include-suggestions", "--include-links", "--include-closed"]


@pytest.mark.parametrize("options", READ_OPTIONS)
def test_every_read_names_the_agents(google, run, options) -> None:
    _note(google.add(google.text(_header(ONE)), google.text("Part\n", style="HEADING_1"), google.text(BODY)), TWO)
    assert run(["read", *options.split()]).out["notified_agents"] == [ONE, TWO]


def test_when_drive_gives_no_answer_a_read_names_nobody_rather_than_too_few(google, run, add_page) -> None:
    _note(add_page(_header(ONE)), TWO)
    google.properties_failure = 500
    out = run(["read"]).out
    assert out["notified_agents"] is None and "notified agents" in out["drive_values_error"]


@KINDS
def test_how_to_change_explains_the_entry_where_there_is_one(run, add_page, act_as, kind) -> None:
    add_page(_header(kind=kind))
    act_as(ONE)
    for argv in (["suggest-replace", *SUGGEST[1:]], ["read"]):
        assert "Notified of user edits" not in run(argv).out["how_to_change"]
    add_page(_header(ONE, kind=kind))
    said = run(["read"]).out["how_to_change"]
    (sentences,) = re.findall(r"[^.]*Notified of user edits.*", said, re.DOTALL)
    assert "nn-gdocs" in sentences and re.search(r"\b(not|never|don't|nobody)\b[^.]*\b(edit|change|hand)\b", sentences, re.IGNORECASE), said


# Which header, which Owner and which entry (cases 14 to 17).


def test_every_tab_has_the_same_agents(google, run, run_command, add_page, act_as) -> None:
    second = f"Owner: {THREE} · #suggest\n"
    doc = add_page(_header())
    google.add_tab(doc, google.text(second + BODY))
    for name, argv in ((ONE, SUGGEST), (TWO, ["comment", "--quote", "end", "--text", "Is it?"])):
        act_as(name)
        assert run(argv, "--tab", "t.second").state == "ok"
    _assert_noted(doc, _header(), ONE, TWO)
    act_as(None)
    link = f"https://docs.google.com/document/d/{google.doc_id}/edit?tab=t.second"
    assert run_command(CHANGE, link, "--add", THREE).out["notified_agents"] == [ONE, TWO, THREE]
    _assert_noted(doc, _header(), ONE, TWO, THREE)
    assert doc.text(1, accepted=False) == second + BODY and "NEW" in doc.text(1)
    assert sorted(run(["read", "--tab", "t.second"]).out["notified_agents"]) == sorted([ONE, TWO, THREE])


@pytest.mark.parametrize("link", [None, "https://example.com/"], ids=["plain", "linked"])
def test_only_the_first_name_after_owner_is_the_owner(google, run, add_page, act_as, link) -> None:
    line = f"Owner: {OWNER}, {TWO}"
    doc = add_page([*google.text("Owner: "), *google.text(OWNER, link=link), *google.text(f", {TWO} · #suggest\n")])
    act_as(OWNER)
    assert not run(SUGGEST).out.get("warnings")
    _assert_noted(doc, f"{line} · #suggest\n")
    act_as(TWO)
    assert run(ASK[:2] + ["end"] + ASK[3:]).state == "ok"
    _assert_noted(doc, f"{line} · #suggest\n", TWO)


def test_an_entry_elsewhere_in_the_header_is_changed_where_it_stands(run, add_page) -> None:
    def header(*names: str) -> str:
        return f"Owner: {OWNER} · #suggest\nStatus: #raw{_entry(*names)} · #last_edit: {OLD_TIME}\n"

    doc = add_page(header(ONE, TWO, THREE))
    for options, names in ((["--remove", ONE], [TWO, THREE]), (["--remove_all"], [])):
        assert run([CHANGE, *options]).out["notified_agents"] == names
        _assert_header(doc, header(*names))


def test_the_entry_ends_at_a_soft_line_break(run, add_page) -> None:
    def header(*names: str) -> str:
        return f"Owner: {OWNER}{_entry(*names)}\vRelated: some page · #suggest\n"

    doc = add_page(header(ONE, TWO))
    for options, names in ((["--remove", TWO], [ONE]), (["--remove_all"], [])):
        assert run([CHANGE, *options]).out["notified_agents"] == names
        _assert_header(doc, header(*names))


@pytest.mark.parametrize(
    ("names", "options", "kind"),
    [([ONE], ["--remove_all"], "chip"), ([ONE], ["--remove", ONE], "picture"), ([ONE, TWO, THREE], ["--remove", THREE], "chip")],
    ids=["remove_all", "last_name", "one_of_several"],
)
def test_a_removal_that_would_take_a_chip_or_a_picture_with_it_is_refused(google, run, add_page, names, options, kind) -> None:
    before, last_name = f"Owner: {OWNER}{_entry(*names)}".rsplit(" ", 1)
    thing = google.chip("person", "Ann Lee") if kind == "chip" else google.picture()
    doc = add_page([*google.text(before), *thing, *google.text(f" {last_name} · #suggest\n")])
    unchanged = doc.snapshot()
    result = run([CHANGE, *options])
    assert (result.state, result.exit_code) == ("refused", 1) and _names_now(result.out, *names) and doc.snapshot() == unchanged, result


def test_a_chip_in_the_entry_stops_no_other_change(google, run, add_page) -> None:
    start = f"Owner: {OWNER}{_entry(ONE, TWO)},"
    doc = add_page([*google.text(start), *google.chip("person", "Ann Lee"), *google.text(f" {THREE} · #suggest\n")])
    result = run([CHANGE, "--remove", ONE])
    assert (result.state, result.out["notified_agents"]) == ("ok", [TWO, THREE]), result
    _assert_header(doc, f"Owner: {OWNER}{_entry(TWO, THREE)} · #suggest\n")
    assert [token["kind"] for token in doc.tokens].count("chip") == 1


def test_a_chip_just_before_the_entry_outlives_it(google, run, add_page) -> None:
    doc = add_page([*google.text(f"Owner: {OWNER}"), *google.chip("person", "Ann Lee"), *google.text(f"{_entry(ONE)} · #suggest\n")])
    assert run([CHANGE, "--remove_all"]).state == "ok"
    _assert_header(doc, f"Owner: {OWNER} · #suggest\n")
    assert [token["kind"] for token in doc.tokens].count("chip") == 1


@pytest.mark.parametrize("find", ["some_name", "some page"], ids=["before_the_break", "behind_it"])
def test_a_header_line_with_a_soft_line_break_is_never_edited_directly(run, add_page, find) -> None:
    """Section 3. Only the entry is an exception."""
    header = f"Owner: {OWNER} · By: some_name · #suggest\vRelated: some page{_entry(ONE)}\n"
    doc = add_page(header)
    result = run(["edit-replace", "--find", find, "--replace", "NEW"])
    assert result.state == "ok" and doc.suggestions and "NEW" in doc.text(accepted=True), result
    assert doc.text(accepted=False).startswith(header), doc.text()


@pytest.mark.parametrize(
    "parts",
    [
        [(f"Owner: {OWNER}", None), (" and y", "inserted_by"), (" · #suggest\vRelated: z\n", None)],
        [(f"Owner: {OWNER} · #suggest\nRelated: z", None), ("\vWords of the user.", "deleted_by"), ("\n", None)],
        [(f"Owner: {OWNER} · #suggest\nRead to use: z", None), ("\v", "deleted_by"), (" and y\n", None)],
    ],
    ids=["beside_the_break", "deletes_the_break_and_text", "deletes_only_the_break"],
)
def test_no_suggestion_is_accepted_when_a_header_line_has_a_soft_line_break(google, run, add_page, parts) -> None:
    """Section 6."""
    doc = add_page([token for words, how in parts for token in google.text(words, **({how: "suggest.a"} if how else {}))])
    doc.suggestions.clear()
    doc.add_thread("suggestion", "suggest.a", "Agent")
    before = doc.snapshot()
    result = run(["accept-suggestion", "--suggestion-id", "suggest.a"])
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before, result


def test_an_entry_behind_a_soft_line_break_is_changed_directly(run, add_page) -> None:
    def header(*names: str) -> str:
        return f"Owner: {OWNER} · #suggest\vRelated: some page{_entry(*names)}\n"

    doc = add_page(header(ONE, TWO))
    for options, names in ((["--remove", ONE], [TWO]), (["--remove_all"], [])):
        assert run([CHANGE, *options]).out["notified_agents"] == names
        _assert_header(doc, header(*names))


@pytest.mark.parametrize(
    ("owner", "names", "agent"), [("page-manager", [], OWNER), (OWNER, [ONE], "tester-one"), (OWNER, [ONE], "Tester_One")], ids=["owner", "hyphen", "capitals"]
)
def test_names_that_differ_only_in_hyphens_or_letter_case_are_one_agent(google, run, add_page, same_as_without_an_agent, owner, names, agent) -> None:
    header = _header(*names).replace(OWNER, owner)
    without, with_agent = same_as_without_an_agent(header, lambda: run(SUGGEST), agent)
    assert without == with_agent
    doc = add_page(header)
    google.writes_received = 0
    result = run([CHANGE, "--add", agent])
    assert (result.state, result.out["changed"], google.writes_received) == ("ok", False, 0), result
    if names:
        assert run([CHANGE, "--remove", agent]).out["changed"] is True
    _assert_header(doc, _header().replace(OWNER, owner))


@pytest.mark.parametrize("argv", [[CHANGE, "--add", "tester-one"], SUGGEST], ids=["add", "suggestion"])
def test_a_known_agent_is_added_in_another_spelling_too(run, add_page, act_as, argv) -> None:
    add_page(_header())
    act_as("tester-one")
    result = run(argv)
    assert result.state == "ok" and not result.out.get("warnings"), result
    (name,) = run(["read"]).out["notified_agents"]
    assert name.replace("-", "_") == ONE


def _twice(google):
    return google.text(f"Owner: {OWNER}{_entry(ONE)} · #suggest\nStatus: #raw{_entry(TWO)}\n")


def _name_pending(**suggestion):
    def make(google):
        start, end = _header(ONE, TWO).split(f", {TWO}") if "deleted_by" in suggestion else (_header(ONE, TWO).split(" · Status")[0], None)
        pending = f", {TWO}" if end else ", tester_four"
        return [*google.text(start), *google.text(pending, **suggestion), *google.text(end or " · Status" + _header().split(" · Status")[1])]

    return make


UNCLEAR = {"twice": _twice, "name_pending_deletion": _name_pending(deleted_by="suggest.a"), "name_pending_insertion": _name_pending(inserted_by="suggest.a")}


@pytest.mark.parametrize("case", UNCLEAR)
def test_an_entry_that_is_there_twice_or_has_a_pending_suggestion_is_left_alone(google, run, add_page, case) -> None:
    header = UNCLEAR[case](google)
    doc = add_page(header)
    if case != "twice":
        assert run(["read"]).out["notified_agents"] == [ONE, TWO]
    before = doc.snapshot()
    result = run([CHANGE, "--remove", ONE])
    assert (result.state, result.exit_code) == ("refused", 1), result
    assert case == "twice" or _names_now(result.out, ONE, TWO), result
    assert doc.snapshot() == before
    assert run([CHANGE, "--add", THREE]).state == "ok" and list(_noted(doc)) == [THREE]


def test_a_draft_with_a_suggestion_adds_the_agent(google, run, run_command, add_page, act_as, tmp_path) -> None:
    doc = add_page(_header())
    act_as(ONE)
    draft = Path(run(["doc_draft_save", "--dir", str(tmp_path)]).out["draft"])
    _assert_header(doc, _header())
    draft.write_text(draft.read_text().replace("beta", "NEW"))
    result = run_command("doc_draft_apply", str(draft))
    assert result.state == "applied" and doc.suggestions, result
    _assert_noted(doc, _header(), ONE)
