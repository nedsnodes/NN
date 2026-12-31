"""Tests for ``human-edits-watch`` (real-time human edit, answer, suggestion, and comment monitor)."""

from __future__ import annotations

import copy
import html
import io
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from nn_gdocs import nn_gdocs__cli as cli
from nn_gdocs import nn_gdocs_mcp_server as mcp_mod
from nn_gdocs import run_human_edits_watch
from nn_gdocs.doc_header_lines__common import header_lines_in_text
from nn_gdocs.google_docs_client import GoogleDocsClient
from nn_gdocs.human_edits_doc_snapshot__common import parse_doc_snapshot
from nn_gdocs.human_edits_watch import watch_human_edits
from nn_gdocs.ignored_accounts__common import IgnoredAccounts, resolve_ignored_accounts

DOC_ID = "WatchedDoc_0123456789_abcdefghijklm"


@pytest.fixture(autouse=True)
def _made_up_nn_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without this variable, nn-gdocs looks for the folder's ID in this machine's own settings."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", "FolderForTests_abcdefghijklmnopqrstuvw")


def _para(text: str, *, bold: bool = False, style: str = "NORMAL_TEXT", ins_id: str | None = None, del_id: str | None = None) -> dict[str, Any]:
    run: dict[str, Any] = {"content": text + "\n"}
    if bold:
        run["textStyle"] = {"bold": True}
    if ins_id:
        run["suggestedInsertionIds"] = [ins_id]
    if del_id:
        run["suggestedDeletionIds"] = [del_id]
    return {
        "paragraph": {
            "paragraphStyle": {"namedStyleType": style},
            "elements": [{"textRun": run}],
        }
    }


def _user_tasks_doc(
    *,
    all_yes: str = "",
    ans1: str = "",
    ans2: str = "",
    ans3: str = "",
    title1: str = "Task: merge three approved PRs",
    text1_below_ans1: bool = False,
    include_item2: bool = True,
    extra_prose: str | None = None,
    trailing_note: str | None = None,
    suggestion_threads: list[dict[str, Any]] | None = None,
    extra_elements: list[dict[str, Any]] | None = None,
    rev: str = "rev-1",
    header: str = "Index: NN Working Docs · Owner: nn-leader · Status: #placeholder · #edit",
) -> dict[str, Any]:
    content: list[dict[str, Any]] = [
        _para(header),
        {"paragraph": {"elements": [{"horizontalRule": {}}, {"textRun": {"content": "\n"}}]}},
    ]
    if extra_prose:
        content.append(_para(extra_prose))
    content.extend(
        [
            _para('All yes: writing "all yes" here accepts our recommendations.'),
            _para(f"Answer: {all_yes}".rstrip()),
            _para("1. Merging and GitHub", style="HEADING_2"),
            _para(title1, bold=True),
            _para("PRs 20, 22, 21 are approved and green."),
            _para(f"Answer: {ans1}".rstrip()),
        ]
    )
    if text1_below_ans1:
        content[-2:] = reversed(content[-2:])
    if include_item2:
        content.extend(
            [
                _para("Question: OK to draft the merge process HLD?", bold=True),
                _para("Recommendation: nn-leader drafts NN Merge__hld."),
                _para(f"Answer: {ans2}".rstrip()),
            ]
        )
    content.extend(
        [
            _para("Suggestion: retire old User Tasks doc", bold=True),
            _para("Recommendation: yes."),
            _para(f"Answer: {ans3}".rstrip()),
        ]
    )
    if trailing_note:
        content.append(_para(trailing_note))
    if extra_elements:
        content.extend(extra_elements)

    doc: dict[str, Any] = {
        "documentId": "DOC_USER_TASKS",
        "title": "NN User Tasks",
        "revisionId": rev,
        "tabs": [
            {
                "tabProperties": {"tabId": "t.0", "title": "Tab 1"},
                "documentTab": {"body": {"content": content}},
            }
        ],
    }
    if suggestion_threads is not None:
        doc["suggestions"] = suggestion_threads
    return _with_positions(doc)


def _with_positions(doc: dict[str, Any]) -> dict[str, Any]:
    """The doc with the place of each part in it, which Google gives too."""
    doc = copy.deepcopy(doc)
    end = 1  # a section break comes first
    for part in doc["tabs"][0]["documentTab"]["body"]["content"]:
        part["startIndex"] = end
        for element in part["paragraph"]["elements"]:
            start, words = end, element.get("textRun", {}).get("content", "-")  # a horizontal line takes one place
            end += len(words.encode("utf-16-le")) // 2
            element |= {"startIndex": start, "endIndex": end}
        part["endIndex"] = end
    return doc


def _agent_ignores() -> IgnoredAccounts:
    return IgnoredAccounts(
        emails=frozenset({"agent-alpha@example.com", "agent-beta@example.com", "agent-gamma@example.com"}),
        display_names=frozenset({"agent alpha", "agent beta", "agent gamma"}),
        user_ids=frozenset({"users/agent-beta", "users/agent-alpha"}),
        permission_ids=frozenset({"perm-agent-beta", "perm-agent-alpha"}),
    )


def _human_user() -> dict[str, Any]:
    return {"display_name": "Human Reviewer", "email": "human@example.com", "permission_id": "perm-human"}


def _agent_user() -> dict[str, Any]:
    return {"display_name": "Agent Beta", "email": "agent-beta@example.com", "permission_id": "perm-agent-beta"}


def _run_timeline(
    steps: list[dict[str, Any]],
    *,
    init_doc: dict[str, Any],
    init_user: dict[str, Any] | None = None,
    init_version: str = "1",
    init_comments: list[dict[str, Any]] | None = None,
    interval: float = 10.0,
    quiet_seconds: float = 60.0,
    settle_seconds: float = 180.0,
    once: bool = False,
    state_file: Path | None = None,
    on_read: Any | None = None,
    lines: list[str] | None = None,
    times: list[float] | None = None,
) -> tuple[int, list[dict[str, Any]], str]:
    """Drive ``watch_human_edits`` deterministically over a scripted timeline.

    ``lines`` gets the lines of stdout as they are, and ``times`` the clock's time at which each of them came.
    """
    clock = [0.0]
    step_idx = [-1]
    reads = [0]
    current_state: dict[str, Any] = {
        "version": init_version,
        "user": init_user or _agent_user(),
        "doc": init_doc,
        "comments": list(init_comments or []),
        "probe_error": None,
        "read_error": None,
    }

    class _StopTimeline(BaseException):
        pass

    def fake_sleep(dt: float) -> None:
        if times is not None:
            times.extend([clock[0]] * (out_buf.getvalue().count("\n") - len(times)))
        clock[0] += dt
        step_idx[0] += 1
        if step_idx[0] >= len(steps):
            raise _StopTimeline
        st = steps[step_idx[0]]
        if "at" in st:
            clock[0] = float(st["at"])
        for k in ("version", "user", "doc", "comments", "probe_error", "read_error"):
            if k in st:
                current_state[k] = st[k]
        if "probe_error" not in st:
            current_state["probe_error"] = None
        if "read_error" not in st:
            current_state["read_error"] = None

    def probe_version() -> dict[str, Any]:
        if current_state["probe_error"] is not None:
            raise current_state["probe_error"]
        return {
            "document_id": "DOC_USER_TASKS",
            "version": current_state["version"],
            "modified_time": "2026-12-08T22:00:00Z",
            "last_modifying_user": current_state["user"],
        }

    def list_comments(_since: str | None) -> list[dict[str, Any]]:
        if current_state["probe_error"] is not None:
            raise current_state["probe_error"]
        return list(current_state["comments"])

    def read_raw_doc() -> dict[str, Any]:
        reads[0] += 1
        if on_read is not None:
            on_read(reads[0], current_state)
        if current_state["read_error"] is not None:
            raise current_state["read_error"]
        override = current_state.pop("_override_return_doc", None)
        return _with_positions(override if override is not None else current_state["doc"])  # again, because a test may have added paragraphs

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    rc = 0
    try:
        rc = watch_human_edits(
            probe_version=probe_version,
            list_comments=list_comments,
            read_raw_doc=read_raw_doc,
            ignored_accounts=_agent_ignores(),
            interval=interval,
            quiet_seconds=quiet_seconds,
            settle_seconds=settle_seconds,
            once=once,
            state_file=state_file,
            out=out_buf,
            err=err_buf,
            sleep=fake_sleep,
            now=lambda: clock[0],
        )
    except _StopTimeline:
        rc = 0

    if lines is not None:
        lines += out_buf.getvalue().splitlines()
    events = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    return rc, events, err_buf.getvalue()


def test_parse_doc_snapshot_scopes_answers_to_answer_paragraph_and_excludes_trailing_notes() -> None:
    # Soft line breaks (\v) inside an Answer: paragraph stay part of the answer,
    # while separate paragraphs below an Answer: line (e.g. an agent footer note)
    # are NEVER joined onto the answer.
    doc = _user_tasks_doc(all_yes="all yes", ans1="Y\u000bSecond line via Shift+Enter", ans2="", ans3="", trailing_note="Agent footer note at end of doc")
    snap = parse_doc_snapshot(doc)
    assert [(a.item_title, a.text) for a in snap.answers] == [
        ("All yes", "all yes"),
        ("Task: merge three approved PRs", "Y\nSecond line via Shift+Enter"),
        ("Question: OK to draft the merge process HLD?", ""),
        ("Suggestion: retire old User Tasks doc", ""),
    ]
    assert "Agent footer note at end of doc" in snap.non_answer_lines


def test_mid_answer_typing_waits_for_settle_seconds_and_emits_final_text_once() -> None:
    init = _user_tasks_doc()
    partial = _user_tasks_doc(ans1="Y as a stopgap, ")
    final = _user_tasks_doc(ans1="Y as a stopgap, ask agent")

    rc, events, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _human_user(), "doc": partial},
            {"at": 70.0},
            {"at": 90.0, "version": "3", "user": _human_user(), "doc": final},
            {"at": 150.0},
            {"at": 260.0},
            {"at": 270.0},
            {"at": 300.0},
        ],
        init_doc=init,
    )
    assert rc == 0
    assert len(events) == 1
    ev = events[0]
    assert ev["kind"] == "answer"
    assert ev["item_title"] == "Task: merge three approved PRs"
    assert ev["answer"] == "Y as a stopgap, ask agent"
    assert ev["settled"] is True
    assert ev["settle_reason"] == "quiet_timeout"


def test_an_answer_corrected_in_an_agents_version_in_the_round_in_which_it_settles_is_reported_only_corrected(tmp_path: Path) -> None:
    steps: list[dict[str, Any]] = [{"at": float(second)} for second in range(10, 420, 10)]
    steps[1] |= {"version": "2", "user": _human_user(), "doc": _user_tasks_doc(ans1="yes")}
    steps[19] |= {"version": "3", "user": _agent_user(), "doc": _user_tasks_doc(ans1="no")}  # 180 seconds later
    _rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc(), state_file=tmp_path / "watch-state.json")
    assert [(event["kind"], event["answer"]) for event in events] == [("answer", "no")]


def test_settled_rule_per_answer_timestamps_prevent_premature_settling_of_earlier_half_typed_answer() -> None:
    # Scenario 4b: Human finishes Item 3 first, then starts half-typing Item 1 above it and pauses 61s.
    # Item 1 MUST NOT settle via later_answer because Item 3 changed BEFORE Item 1!
    init = _user_tasks_doc()
    item3_done = _user_tasks_doc(ans3="Done")
    item1_half = _user_tasks_doc(ans1="I think we sh", ans3="Done")

    rc, events, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _human_user(), "doc": item3_done},
            {"at": 30.0, "version": "3", "user": _human_user(), "doc": item1_half},
            {"at": 95.0},
            {"at": 120.0},
        ],
        init_doc=init,
    )
    assert rc == 0
    assert events == []

    # Conversely, typing Item 2 strictly AFTER Item 1 settles Item 1 via later_answer,
    # while a pre-existing baseline Item 3 does NOT settle Item 1.
    init_with_old = _user_tasks_doc(ans3="pre-existing yesterday answer")
    only_item1 = _user_tasks_doc(ans1="Y on item 1", ans3="pre-existing yesterday answer")
    item1_and_item2 = _user_tasks_doc(ans1="Y on item 1", ans2="Y on item 2", ans3="pre-existing yesterday answer")
    rc2, events2, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _human_user(), "doc": only_item1},
            {"at": 70.0},
            {"at": 80.0, "version": "3", "user": _human_user(), "doc": item1_and_item2},
            {"at": 260.0},
        ],
        init_doc=init_with_old,
    )
    assert rc2 == 0
    assert len(events2) == 2
    assert events2[0]["answer"] == "Y on item 1"
    assert events2[0]["settle_reason"] == "later_answer"
    assert events2[1]["answer"] == "Y on item 2"
    assert events2[1]["settle_reason"] == "quiet_timeout"


def test_concurrent_human_and_agent_edits_never_lose_human_answer_or_attribute_agent_edits() -> None:
    init = _user_tasks_doc()

    # Case A (Scenario 6): Human edits Item 1 and agent edits in the SAME poll window (version 1 -> 3, last modifier = agent).
    # Must NOT be swallowed as a clean agent edit!
    both_in_window = _user_tasks_doc(ans1="Yes please")
    rc_a, ev_a, _ = _run_timeline(
        [
            {"at": 10.0, "version": "3", "user": _agent_user(), "doc": both_in_window},
            {"at": 200.0},
        ],
        init_doc=init,
    )
    assert rc_a == 0
    assert len(ev_a) == 1
    assert ev_a[0]["kind"] == "answer"
    assert ev_a[0]["answer"] == "Yes please"

    # Case B (Scenario 6b): Human edits between agent-bump probe and agent refresh read.
    def inject_human_during_read(read_num: int, state: dict[str, Any]) -> None:
        if read_num == 2:
            state["doc"] = _user_tasks_doc(ans1="Yes", ans3="agent")
            state["version"] = "3"
            state["user"] = _human_user()

    rc_b, ev_b, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _agent_user(), "doc": _user_tasks_doc(ans3="agent")},
            {"at": 200.0},
        ],
        init_doc=init,
        on_read=inject_human_during_read,
    )
    assert rc_b == 0
    assert any(e["kind"] == "answer" and e["answer"] == "Yes" for e in ev_b)

    # Case B2 (post-read race): read_raw_doc() returns v2 (agent edit only), THEN human saves v3
    # BEFORE after_meta = probe_version() runs! Watcher MUST keep last_version=v2 so the next tick
    # re-reads v3 and emits the human's answer instead of losing it!
    def read_returns_v2_then_human_saves_v3(read_num: int, state: dict[str, Any]) -> None:
        if read_num == 2:
            # Return v2 doc on this read, while mutating live state to v3 for the post-read probe!
            v2_doc = state["doc"]
            state["doc"] = _user_tasks_doc(ans1="Saved after read")
            state["version"] = "3"
            state["user"] = _human_user()
            state["_override_return_doc"] = v2_doc

    rc_b2, ev_b2, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _agent_user(), "doc": _user_tasks_doc(extra_prose="agent edit")},
            {"at": 20.0},
            {"at": 210.0},
        ],
        init_doc=init,
        on_read=read_returns_v2_then_human_saves_v3,
    )
    assert rc_b2 == 0
    assert any(e["kind"] == "answer" and e["answer"] == "Saved after read" for e in ev_b2)

    # Case C (Scenario 5b): Clean agent prose edit (delta=1, post-read version unchanged)
    # while human answer is pending must NOT attribute agent prose to human.
    human_only = _user_tasks_doc(ans1="Yes")
    human_plus_agent_prose = _user_tasks_doc(ans1="Yes", extra_prose="agent status note")
    rc_c, ev_c, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _human_user(), "doc": human_only},
            {"at": 20.0, "version": "3", "user": _agent_user(), "doc": human_plus_agent_prose},
            {"at": 200.0},
        ],
        init_doc=init,
    )
    assert rc_c == 0
    assert len(ev_c) == 1
    assert ev_c[0]["kind"] == "answer"
    assert ev_c[0]["answer"] == "Yes"
    assert ev_c[0]["settle_reason"] == "quiet_timeout"

    # Case D (Drive coalescing): Human types an Answer: and agent adds prose in the same ~15s window,
    # coalesced by Google Drive into a SINGLE +1 version bump attributed to the agent!
    # Agent prose is silently absorbed, while the Answer: is NEVER swallowed and is tagged coalesced_with_agent_edit=True.
    coalesced = _user_tasks_doc(ans1="Yes even when coalesced", extra_prose="agent housekeeping")
    rc_d, ev_d, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _agent_user(), "doc": coalesced},
            {"at": 200.0},
        ],
        init_doc=init,
    )
    assert rc_d == 0
    assert len(ev_d) == 1
    assert ev_d[0]["kind"] == "answer"
    assert ev_d[0]["answer"] == "Yes even when coalesced"
    assert ev_d[0]["coalesced_with_agent_edit"] is True


def test_retraction_retype_updated_flag_and_title_edit_stability() -> None:
    init = _user_tasks_doc()
    v1 = _user_tasks_doc(ans1="No")
    cleared = _user_tasks_doc(ans1="")
    retyped = _user_tasks_doc(ans1="No")
    updated = _user_tasks_doc(ans1="Actually yes")
    renamed_title = _user_tasks_doc(ans1="Actually yes", title1="Task: merge three approved PRs (edited title)")

    rc, events, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _human_user(), "doc": v1},
            {"at": 200.0},  # emits "No"
            {"at": 220.0, "version": "3", "user": _human_user(), "doc": cleared},
            {"at": 240.0, "version": "4", "user": _human_user(), "doc": retyped},
            {"at": 430.0},  # re-emits "No" after retraction
            {"at": 450.0, "version": "5", "user": _human_user(), "doc": updated},
            {"at": 640.0},  # emits updated "Actually yes"
            # Editing the item title while body + answer stay identical must NOT re-emit the answer.
            {"at": 660.0, "version": "6", "user": _agent_user(), "doc": renamed_title},
            {"at": 860.0},
        ],
        init_doc=init,
    )
    assert rc == 0
    answers = [e for e in events if e["kind"] == "answer"]
    assert len(answers) == 3
    assert answers[0]["answer"] == "No"
    assert answers[1]["answer"] == "No"
    assert answers[2]["answer"] == "Actually yes"
    assert answers[2]["updated"] is True
    assert answers[2]["previous_answer"] == "No"


def _answers(events: list[dict[str, Any]]) -> list[str]:
    return [event["answer"] for event in events if event["kind"] == "answer"]


def test_the_line_of_an_answer_starts_as_programs_that_search_for_it_expect() -> None:
    """citation_check searches transcripts for these characters, so that it doesn't miss a later answer that takes an approval back."""
    lines: list[str] = []
    _run_timeline(
        [{"at": 10.0, "version": "2", "user": _human_user(), "doc": _user_tasks_doc(ans1="No")}, {"at": 300.0}], init_doc=_user_tasks_doc(), lines=lines
    )
    assert [line[:17] for line in lines] == ['{"kind": "answer"']


@pytest.mark.parametrize("how", ["changed_back", "cleared", "item_taken_out"])
def test_an_answer_taken_back_before_it_is_reported_is_never_reported(how: str) -> None:
    after = _user_tasks_doc(ans2="" if how == "cleared" else "No", include_item2=how != "item_taken_out")
    steps = [
        {"at": 10.0, "version": "2", "user": _human_user(), "doc": _user_tasks_doc(ans2="Yes")},
        {"at": 100.0, "version": "3", "user": _human_user(), "doc": after},
        {"at": 300.0},
        {"at": 600.0},
    ]
    _rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc(ans2="No"))
    assert _answers(events) == []


def test_an_answer_is_not_reported_from_an_old_read_when_the_newer_version_can_not_be_read() -> None:
    corrected = {"version": "3", "user": _human_user(), "doc": _user_tasks_doc(ans1="No")}
    steps = [
        {"at": 10.0, "version": "2", "user": _human_user(), "doc": _user_tasks_doc(ans1="Yes")},
        {"at": 195.0, **corrected, "read_error": RuntimeError("docs 500")},
        {"at": 205.0, **corrected},
        {"at": 400.0},
    ]
    _rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc())
    assert _answers(events) == ["No"]


NEW_TITLE = "Task: merge the three PRs today"


@pytest.mark.parametrize(
    ("answer", "text_below"),
    [("", False), ("Approved", False), ("Approved", True)],
    ids=["without_an_answer", "with_an_old_answer", "with_an_old_answer_and_text_only_below_it"],
)
def test_a_persons_new_title_reports_no_answer_and_the_next_one_comes(answer: str, text_below: bool) -> None:
    def doc(**changes: str) -> dict[str, Any]:
        return _user_tasks_doc(ans1=answer, text1_below_ans1=text_below, **changes)

    steps = [
        {"at": 10.0, "version": "2", "user": _human_user(), "doc": doc(title1=NEW_TITLE)},
        {"at": 300.0},
        {"at": 310.0, "version": "3", "user": _human_user(), "doc": doc(title1=NEW_TITLE, ans2="Yes")},
        {"at": 600.0},
    ]
    _rc, events, _ = _run_timeline(steps, init_doc=doc())
    assert [(e["item_title"], e["answer"]) for e in events if e["kind"] == "answer"] == [("Question: OK to draft the merge process HLD?", "Yes")]


def test_an_answer_still_to_be_reported_comes_once_under_the_new_title() -> None:
    steps = [
        {"at": 10.0, "version": "2", "user": _human_user(), "doc": _user_tasks_doc(ans1="Approved")},
        {"at": 50.0, "version": "3", "user": _human_user(), "doc": _user_tasks_doc(ans1="Approved", title1=NEW_TITLE)},
        {"at": 300.0},
        {"at": 600.0},
    ]
    _rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc())
    assert [(e["item_title"], e["answer"]) for e in events if e["kind"] == "answer"] == [(NEW_TITLE, "Approved")]


ASKED = "Task: two questions about the move"
ONE = ("Question one?", "Answer: Yes")
TWO = ("Question two?", "Answer: Yes")
TWO_OPEN = ("Question two?", "Answer:")
THREE_OPEN = ("Question three?", "Answer:")
YES_IS_ADVISED = "Recommendation: yes"


def _asked(*items: tuple[str, ...], **answers: str) -> dict[str, Any]:
    """The doc with more items at its end, which all have the title ASKED. Each is given as the lines below its title."""
    parts = [part for lines in items for part in (_para(ASKED, bold=True), *map(_para, lines))]
    return _user_tasks_doc(extra_elements=parts, **answers)


def _titles_and_answers(events: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(event["item_title"], event["answer"]) for event in events if event["kind"] == "answer"]


@pytest.mark.parametrize(
    ("before", "by_agent", "typed", "new", "when"),
    [
        ([ONE], [("Question zero?", "Answer:", *ONE)], [("Question zero?", "Answer: Yes", *ONE)], "Yes", "reported"),
        ([("Question zero?", "Answer: No", *ONE)], [ONE], None, None, "there_at_the_first_start"),
        ([("Question zero?", "Answer: No"), ONE], [ONE], None, None, "reported"),
        ([ONE], [("Question zero?", "Answer:"), ONE], None, None, "reported"),
        ([ONE], [("Question one?", "Answer:", "Answer: Yes")], [("Question one?", "Answer: No", "Answer: Yes")], "No", "reported"),
        ([ONE], [("Question one, in other words?", "Answer: Yes")], None, None, "reported"),
        ([ONE], [("Question zero?", "Answer:", *ONE)], None, None, "not_yet_reported"),
        ([(*ONE, *TWO_OPEN)], None, [(*TWO, *THREE_OPEN)], "Yes", "reported"),
        ([(*ONE, *TWO_OPEN)], None, [TWO], "Yes", "reported"),
        ([(*ONE, *TWO_OPEN)], [(*TWO, *THREE_OPEN)], [(*ONE, *TWO)], "Yes", "typed_just_before"),
        ([(*ONE, *TWO)], None, [(*TWO, "Question three?", "Answer: Yes")], "Yes", "reported"),
        (
            [("Question one?", YES_IS_ADVISED, "Answer:", "Question two?", YES_IS_ADVISED, "Answer: Yes")],
            None,
            [("Question one?", YES_IS_ADVISED, "Answer: Yes")],
            "Yes",
            "reported",
        ),
    ],
    ids=[
        "question_added_above",
        "question_above_taken_out",
        "item_with_the_same_title_taken_out",
        "item_with_the_same_title_added",
        "empty_answer_line_added_right_above",
        "question_reworded",
        "question_added_before_the_report",
        "answered_question_moves_up_and_one_is_added",
        "answered_question_moves_up",
        "question_moves_up_before_the_report",
        "answer_to_a_new_question_below_one_that_moves_up",
        "answered_question_with_the_same_line_above_its_answer_taken_out",
    ],
)
def test_an_unchanged_answer_is_reported_once_and_a_new_one_is_not_missed(
    before: list[tuple[str, ...]], by_agent: list[tuple[str, ...]] | None, typed: list[tuple[str, ...]] | None, new: str | None, when: str
) -> None:
    """Without ``by_agent``, the watcher first sees the agent's edit together with what the person typed."""
    unanswered = [tuple("Answer:" if line.startswith("Answer:") else line for line in lines) for lines in before]
    answers = sorted((ASKED, line.removeprefix("Answer: ")) for lines in before for line in lines if line.startswith("Answer: "))
    agent_at, typed_at = {"not_yet_reported": (40, 440), "typed_just_before": (430, 400)}.get(when, (400, 800))
    first_at, second_at = sorted((agent_at, typed_at))
    steps: list[dict[str, Any]] = [{"at": float(second)} for second in range(10, second_at + 400, 10)]
    if when != "there_at_the_first_start":
        steps[0] |= {"version": "2", "user": _human_user(), "doc": _asked(*before)}
    if by_agent:
        steps[agent_at // 10 - 1] |= {"version": "6" if agent_at > typed_at else "4", "user": _agent_user(), "doc": _asked(*by_agent)}
    if typed:
        steps[typed_at // 10 - 1] |= {"version": "4" if agent_at > typed_at else "6", "user": _human_user(), "doc": _asked(*typed)}
    times: list[float] = []
    _rc, events, _ = _run_timeline(steps, init_doc=_asked(*(before if when == "there_at_the_first_start" else unanswered)), times=times)

    def between(start: float, end: float) -> list[tuple[str, str]]:
        return sorted(_titles_and_answers([event for time, event in zip(times, events, strict=True) if start <= time < end]))

    old_before, old_after = {"there_at_the_first_start": ([], []), "not_yet_reported": ([], answers)}.get(when, (answers, []))
    assert (between(0, first_at), between(first_at, second_at)) == (old_before, old_after)
    assert between(second_at, 10_000) == ([(ASKED, new)] if new else [])
    assert not [event for event in events if when == "not_yet_reported" and "coalesced_with_agent_edit" in event]


def test_a_question_that_an_agent_adds_while_the_watcher_is_stopped_reports_no_old_answer(tmp_path: Path) -> None:
    state_file = tmp_path / "watch-state.json"
    steps: list[dict[str, Any]] = [{"at": 10.0, "version": "2", "user": _human_user(), "doc": _asked(ONE)}, {"at": 300.0}]
    _rc, events, _ = _run_timeline(steps, init_doc=_asked(("Question one?", "Answer:")), state_file=state_file)
    assert _titles_and_answers(events) == [(ASKED, "Yes")]
    by_agent = _asked(("Question zero?", "Answer:", *ONE))
    rc, events, _ = _run_timeline([{"at": 310.0}, {"at": 600.0}, {"at": 900.0}], init_doc=by_agent, init_version="4", state_file=state_file)
    assert (rc, _titles_and_answers(events)) == (0, [])


@pytest.mark.parametrize("stopped", [False, True], ids=["while_the_watcher_runs", "while_it_is_stopped"])
def test_a_new_answer_first_seen_with_its_new_question_is_reported_though_it_reads_as_the_old_one(stopped: bool, tmp_path: Path) -> None:
    """The new Yes stands where the old one stood, and only the question above it is another."""
    state_file = tmp_path / "watch-state.json"
    steps: list[dict[str, Any]] = [{"at": 10.0, "version": "2", "user": _human_user(), "doc": _asked(ONE)}, {"at": 300.0}]
    both_edits = {"version": "5", "user": _human_user(), "doc": _asked(("Question zero?", "Answer: Yes", *ONE))}
    later: list[dict[str, Any]] = [{"at": 310.0, **both_edits}, {"at": 600.0}, {"at": 900.0}]
    before = _asked(("Question one?", "Answer:"))
    _rc, events, _ = _run_timeline(steps if stopped else steps + later, init_doc=before, state_file=state_file)
    old, new = _titles_and_answers(events[:1]), _titles_and_answers(events[1:])
    if stopped:
        assert new == []
        _rc, events, _ = _run_timeline(later, init_doc=both_edits["doc"], init_version="5", init_user=_human_user(), state_file=state_file)
        new = _titles_and_answers(events)
    assert old == [(ASKED, "Yes")]
    assert new in ([(ASKED, "Yes")], [(ASKED, "Yes")] * 2)  # the old one may come again


# The state file of an older version of nn-gdocs, which had reported the answer of ONE. Done was there at the first start.
OLD_STATE_FILE = r"""
{
    "answer_body_shas": {
        "All yes": "e2491d74b285bf5269d098aba51279b1f3f412b9bdc0edda5e1e9a6840d9ecfa",
        "Question: OK to draft the merge process HLD?": "7a88f1d1d0f2eacdaaf1d9f3b0220c43f72e3c185c196557c42bd8144008c604",
        "Suggestion: retire old User Tasks doc": "a130666679311958bfd6697a2dc0d44bde3e791c9840e3b66a630163561021f1",
        "Task: merge three approved PRs": "5ccb751e8e12232718bb5dd00492cb0192e323b9db5759904482f8f964ce33d9",
        "Task: two questions about the move": "7c82797d78ad05ca989f168f3d956f65db7b889e210fedd3187515e679be6c05"
    },
    "comment_watermark": "2026-12-31T01:30:25Z",
    "document_id": "DOC_USER_TASKS",
    "emitted_answers": {
        "Suggestion: retire old User Tasks doc": "Done",
        "Task: two questions about the move": "Yes"
    },
    "non_answer_lines": [
        "Index: NN Working Docs · Owner: nn-leader · Status: #placeholder · #edit",
        "All yes: writing \"all yes\" here accepts our recommendations.",
        "1. Merging and GitHub",
        "Task: merge three approved PRs",
        "PRs 20, 22, 21 are approved and green.",
        "Question: OK to draft the merge process HLD?",
        "Recommendation: nn-leader drafts NN Merge__hld.",
        "Suggestion: retire old User Tasks doc",
        "Recommendation: yes.",
        "Task: two questions about the move",
        "Question one?"
    ],
    "overwritten_lines": [],
    "suggestion_replies": {},
    "suggestions_by_id": {},
    "tracked_comments": {},
    "version": 1
}
"""


def test_a_state_file_of_an_older_version_reports_no_old_answer_and_the_next_one_comes(tmp_path: Path) -> None:
    state_file = tmp_path / "watch-state.json"
    state_file.write_text(OLD_STATE_FILE, encoding="utf-8")
    steps: list[dict[str, Any]] = [
        {"at": 10.0},
        {"at": 300.0},
        {"at": 310.0, "version": "3", "user": _human_user(), "doc": _asked(ONE, ans2="No", ans3="Done")},
        {"at": 600.0},
    ]
    rc, events, _ = _run_timeline(steps, init_doc=_asked(ONE, ans3="Done"), init_version="2", state_file=state_file)
    assert (rc, [event["kind"] for event in events]) == (0, ["answer"])
    assert _titles_and_answers(events) == [("Question: OK to draft the merge process HLD?", "No")]


@pytest.mark.parametrize(
    ("first", "then", "answer", "is_marked"),
    [
        ((_agent_user(), "Maybe", None), (_human_user(), "Yes", None), "Yes", False),
        ((_human_user(), "Yes", None), (_agent_user(), "No", None), "No", True),
        ((_agent_user(), "Maybe", None), (_human_user(), "Maybe", "A line of the person"), "Maybe", True),
    ],
    ids=["person_answers_after_an_agents_draft", "agent_changes_the_persons_answer", "person_changes_only_another_line"],
)
def test_an_answer_that_an_agent_wrote_is_marked_and_a_persons_is_not(
    first: tuple[dict[str, Any], str, str | None], then: tuple[dict[str, Any], str, str | None], answer: str, is_marked: bool
) -> None:
    """citation_check takes an answer without the mark for the user's own words."""
    steps: list[dict[str, Any]] = [{"at": float(second)} for second in range(10, 500, 10)]
    for step, version, (user, words, other_line) in ((0, "3", first), (3, "5", then)):
        steps[step] |= {"version": version, "user": user, "doc": _user_tasks_doc(ans1=words, extra_prose=other_line)}
    _rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc())
    reported = [event for event in events if event["kind"] == "answer"]
    assert _titles_and_answers(reported) == [("Task: merge three approved PRs", answer)]
    assert reported[0].get("coalesced_with_agent_edit") is (True if is_marked else None)


def test_state_file_persists_pending_answers_across_once_restart(tmp_path: Path) -> None:
    state_file = tmp_path / "watch-state.json"
    init = _user_tasks_doc()
    step1 = _user_tasks_doc(ans1="A1")
    step2 = _user_tasks_doc(ans1="A1", ans2="A2")

    # Run 1 with once=True: Item 1 settles via later_answer when Item 2 is typed -> exits 0 while Item 2 is still pending.
    rc1, ev1, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _human_user(), "doc": step1},
            {"at": 20.0, "version": "3", "user": _human_user(), "doc": step2},
        ],
        init_doc=init,
        once=True,
        state_file=state_file,
    )
    assert rc1 == 0
    assert len(ev1) == 1
    assert ev1[0]["answer"] == "A1"
    assert ev1[0]["settle_reason"] == "later_answer"
    assert state_file.exists()

    # Corrupt, wrong-doc, or bad-nested-type state file MUST fail loudly with exit 2 (per NN Tool Writing__runbook §3)!
    corrupt_state = tmp_path / "corrupt-state.json"
    corrupt_state.write_text("{corrupt json", encoding="utf-8")
    rc_corrupt, ev_corrupt, err_corrupt = _run_timeline([], init_doc=init, state_file=corrupt_state)
    assert rc_corrupt == 2
    assert len(ev_corrupt) == 1 and ev_corrupt[0]["kind"] == "error"
    assert "Corrupt watch state file" in ev_corrupt[0]["reasons"][0]
    assert err_corrupt.startswith("nn-gdocs: ")

    wrong_doc_state = tmp_path / "wrong-doc-state.json"
    wrong_doc_state.write_text(json.dumps({"document_id": "OTHER_DOC", "emitted_answers": {}, "tracked_comments": {}}), encoding="utf-8")
    rc_wrong, ev_wrong, _ = _run_timeline([], init_doc=init, state_file=wrong_doc_state)
    assert rc_wrong == 2 and len(ev_wrong) == 1
    assert "belongs to document" in ev_wrong[0]["reasons"][0]
    assert json.loads(wrong_doc_state.read_text(encoding="utf-8"))["document_id"] == "OTHER_DOC"

    bad_nested_replies = tmp_path / "bad-replies-state.json"
    bad_nested_replies.write_text(
        json.dumps({"document_id": "DOC_USER_TASKS", "emitted_answers": {}, "tracked_comments": {"c1": {"replies": []}}}),
        encoding="utf-8",
    )
    rc_rep, ev_rep, _ = _run_timeline([], init_doc=init, state_file=bad_nested_replies)
    assert rc_rep == 2
    assert "replies" in ev_rep[0]["reasons"][0]

    # Run 2 restarts on the resulting doc with the same state_file -> MUST emit Item 2 ("A2"), NOT swallow it!
    rc2, ev2, _ = _run_timeline(
        [
            {"at": 190.0},
        ],
        init_doc=step2,
        once=True,
        state_file=state_file,
    )
    assert rc2 == 0
    assert len(ev2) == 1
    assert ev2[0]["answer"] == "A2"
    assert ev2[0]["settle_reason"] == "quiet_timeout"


def test_comments_replies_permission_id_filtering_and_orphaned_comments() -> None:
    init = _user_tasks_doc()
    after_agent_delete = _user_tasks_doc(include_item2=False)

    human_comment_on_deleted = {
        "id": "doco.del1",
        "modifiedTime": "2026-12-08T22:01:00Z",
        "resolved": False,
        "quotedFileContent": {"value": "Recommendation: nn-leader drafts NN Merge__hld."},
        "author": {"displayName": "Human Reviewer", "permissionId": "perm-human", "me": False},
        "content": "Wait — where did the merge HLD question go?",
        "replies": [],
    }
    human_comment_with_replies = {
        **human_comment_on_deleted,
        "modifiedTime": "2026-12-08T22:02:00Z",
        "replies": [
            {
                "id": "doco.rp_agent",
                "modifiedTime": "2026-12-08T22:01:30Z",
                # Matches via permissionId even when displayName is renamed/different!
                "author": {"displayName": "Renamed Bot", "permissionId": "perm-agent-beta", "me": False},
                "content": "Agent reply should be ignored",
            },
            {
                "id": "doco.rp_human",
                "modifiedTime": "2026-12-08T22:02:00Z",
                "author": {"displayName": "Human Reviewer", "permissionId": "perm-human", "me": False},
                "content": "Got it, thanks",
                "action": "resolve",
            },
        ],
    }

    rc, events, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _agent_user(), "doc": after_agent_delete},
            {"at": 20.0, "comments": [human_comment_on_deleted]},
            {"at": 30.0, "comments": [human_comment_with_replies]},
        ],
        init_doc=init,
    )
    assert rc == 0
    assert len(events) == 2
    assert events[0]["kind"] == "comment"
    assert events[0]["orphaned"] is True
    assert events[1]["kind"] == "reply"
    assert events[1]["reply_id"] == "doco.rp_human"
    assert events[1]["action"] == "resolve"


def _comment(words: str, *replies: str, resolved: bool = False) -> dict[str, Any]:
    """A person's comment on these words, with a person's replies, as Drive gives it."""
    author = {"displayName": "Human Reviewer", "permissionId": "perm-human", "me": False}
    times = [f"2026-12-08T22:0{number}:00.000Z" for number in range(len(replies) + 1)]
    return {
        "id": "comment.a",
        "modifiedTime": times[-1],
        "resolved": resolved,
        "quotedFileContent": {"value": html.escape(words, quote=False).replace("'", "&#39;")},
        "author": author,
        "content": "Is this right?",
        "replies": [{"id": f"reply.{n}", "modifiedTime": times[n], "author": author, "content": text} for n, text in enumerate(replies, 1)],
    }


def _comments_and_replies(events: list[dict[str, Any]]) -> list[tuple[str, str, str, bool]]:
    return [(e["kind"], e["comment_id"], e["text"], bool(e.get("updated"))) for e in events if e["kind"] in ("comment", "reply")]


def test_a_reply_to_a_known_comment_is_reported_once_and_again_when_its_words_change() -> None:
    words = "PRs 20, 22, 21"
    replied, changed = _comment(words, "Not yet"), _comment(words, "Not yet, wait")
    changed["modifiedTime"] = changed["replies"][0]["modifiedTime"] = "2026-12-08T22:05:00.000Z"
    steps = [{"at": 10.0, "comments": [replied]}, {"at": 20.0}, {"at": 30.0, "comments": [changed]}, {"at": 40.0}]
    _rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc(), init_comments=[_comment(words)])
    assert _comments_and_replies(events) == [("reply", "comment.a", "Not yet", False), ("reply", "comment.a", "Not yet, wait", True)]


def test_a_reply_in_a_thread_that_is_resolved_by_then_is_reported() -> None:
    words = "PRs 20, 22, 21"
    steps = [{"at": 10.0, "comments": [_comment(words, "Not yet", resolved=True)]}, {"at": 20.0}]
    _rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc(), init_comments=[_comment(words)])
    # Other events may come for the resolving.
    assert [event for event in _comments_and_replies(events) if event[2] == "Not yet"] == [("reply", "comment.a", "Not yet", False)], events


def test_a_reply_while_the_watcher_was_down_is_reported_without_its_comment(tmp_path: Path) -> None:
    words, state_file = "PRs 20, 22, 21", tmp_path / "state.json"
    _run_timeline([{"at": 10.0}], init_doc=_user_tasks_doc(), init_comments=[_comment(words)], state_file=state_file)
    steps = [{"at": 100.0}, {"at": 110.0}]
    _rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc(), init_comments=[_comment(words, "Not yet")], state_file=state_file)
    assert _comments_and_replies(events) == [("reply", "comment.a", "Not yet", False)]


AGENT_AUTHOR = {"displayName": "Agent Beta", "permissionId": "perm-agent-beta", "me": False}


def test_a_persons_reply_to_an_agents_comment_is_reported_without_the_comment() -> None:
    replied = _comment("PRs 20, 22, 21", "Not yet") | {"author": AGENT_AUTHOR}
    _rc, events, _ = _run_timeline([{"at": 10.0, "comments": [replied]}, {"at": 20.0}], init_doc=_user_tasks_doc())
    assert _comments_and_replies(events) == [("reply", "comment.a", "Not yet", False)]


def test_a_known_comment_is_not_reported_again_when_an_agent_closes_its_thread() -> None:
    known, closed = _comment("PRs 20, 22, 21"), _comment("PRs 20, 22, 21", "", resolved=True)
    closed["replies"][0] |= {"author": AGENT_AUTHOR, "action": "resolve"}
    _rc, events, _ = _run_timeline([{"at": 10.0, "comments": [closed]}, {"at": 20.0}], init_doc=_user_tasks_doc(), init_comments=[known])
    # What else comes for the closing itself isn't promised.
    assert not [event for event in events if event["kind"] == "reply" or "Is this right?" in json.dumps(event)], events


def test_with_once_the_watcher_waits_for_news_and_reports_all_of_it_before_it_ends(tmp_path: Path) -> None:
    first, second, third, fourth = ({**_comment("PRs 20, 22, 21"), "id": f"comment.{name}"} for name in ("one", "two", "three", "four"))
    state_file = tmp_path / "state.json"
    steps = [{"at": 10.0}, {"at": 20.0}, {"at": 30.0, "comments": [first, second]}, {"at": 40.0, "comments": [first, second, third]}]
    rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc(), once=True, state_file=state_file)
    assert rc == 0 and [event["comment_id"] for event in events] == ["comment.one", "comment.two"]
    steps = [{"at": 100.0, "comments": [first, second, third, fourth]}]
    rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc(), init_comments=[first, second, third], once=True, state_file=state_file)
    assert rc == 0 and [event["comment_id"] for event in events] == ["comment.three"]


LINE = {"paragraph": {"elements": [{"horizontalRule": {}}, {"textRun": {"content": "\n"}}]}}


@pytest.mark.parametrize(
    ("words", "below", "item_title"),
    [
        ("Don't join R&D if a < b", ["PRs 20, 22, 21"], "Task: merge three approved PRs"),
        ("Do join them", ["PRs 20, 22, 21"], "Task: merge three approved PRs"),
        ("Do join them", [LINE], None),
        ("Do join them", ["PRs 20, 22, 21", "Recommendation: nn-leader"], None),
    ],
    ids=["special_characters", "plain_words", "in_no_item", "in_two_items"],
)
def test_a_comment_on_words_in_the_doc_names_their_item_if_there_is_only_one(words: str, below: list[Any], item_title: str | None) -> None:
    doc = _user_tasks_doc(extra_elements=[LINE] if LINE in below else None)  # a horizontal line ends the last item
    content = doc["tabs"][0]["documentTab"]["body"]["content"]
    for above in below:  # a new paragraph with the words goes below this line, or below the paragraph that starts like this
        starts = [element["paragraph"]["elements"][0].get("textRun", {}).get("content", "") for element in content]
        place = len(content) - 1 if above is LINE else next(number for number, start in enumerate(starts) if start.startswith(above))
        content.insert(place + 1, _para(f"Note: {words}, please."))
    _rc, events, _ = _run_timeline([{"at": 10.0, "comments": [_comment(words)]}, {"at": 20.0}], init_doc=doc)
    assert _comments_and_replies(events) == [("comment", "comment.a", "Is this right?", False)]
    assert [(e["quote"], e["orphaned"], e["item_title"]) for e in events] == [(words, False, item_title)]


def test_ignores_agent_edits_comments_suggestions_and_emits_human_suggestion_and_text() -> None:
    init = _user_tasks_doc()
    agent_edited = _user_tasks_doc(extra_prose="Agent added housekeeping line.")
    human_sug_and_text = _user_tasks_doc(
        extra_prose="Human added a standing note.",
        extra_elements=[
            _para("old", del_id="suggest.human1"),
            _para("new", ins_id="suggest.human1"),
            _para("agent ins", ins_id="suggest.agent1"),
        ],
        suggestion_threads=[
            {"suggestionId": "suggest.human1", "headPost": {"author": {"displayName": "Human Reviewer", "user": "users/human"}}},
            {"suggestionId": "suggest.agent1", "headPost": {"author": {"displayName": "Agent Beta", "user": "users/agent-beta"}}},
        ],
    )
    agent_comment = {
        "id": "doco.ag1",
        "modifiedTime": "2026-12-08T22:01:00Z",
        "resolved": False,
        "quotedFileContent": {"value": "PRs 20, 22, 21"},
        "author": {"displayName": "Agent Alpha", "permissionId": "perm-agent-alpha", "me": False},
        "content": "Agent note",
        "replies": [],
    }

    rc, events, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _agent_user(), "doc": agent_edited, "comments": [agent_comment]},
            {"at": 80.0},
            {"at": 100.0, "version": "3", "user": _human_user(), "doc": human_sug_and_text},
            {"at": 160.0},
        ],
        init_doc=init,
    )
    assert rc == 0
    kinds = [e["kind"] for e in events]
    assert kinds == ["suggestion", "text"]
    assert events[0]["suggestion_id"] == "suggest.human1"
    assert any("Human added a standing note." in ln for ln in events[1]["changed_lines"])


def test_error_counting_does_not_reset_on_failed_doc_reads_and_recovers_failed_agent_refresh() -> None:
    # 1. First read fails -> exits 1 immediately with one JSON line on stdout + nn-gdocs: line on stderr.
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    rc_first = watch_human_edits(
        probe_version=lambda: (_ for _ in ()).throw(RuntimeError("bad auth")),
        list_comments=lambda _s: [],
        read_raw_doc=lambda: _user_tasks_doc(),
        ignored_accounts=_agent_ignores(),
        out=out_buf,
        err=err_buf,
        sleep=lambda _dt: None,
    )
    assert rc_first == 1
    assert len(out_buf.getvalue().splitlines()) == 1
    assert json.loads(out_buf.getvalue())["kind"] == "error"
    assert err_buf.getvalue().startswith("nn-gdocs: ")

    # 2. Failed doc reads while version probe succeeds MUST still count as failed: the 10th in a row ends it with exit 1!
    init = _user_tasks_doc()
    rc_reads_fail, ev_reads_fail, err_reads_fail = _run_timeline(
        [{"at": 10.0 * tick, "version": "2", "user": _human_user(), "read_error": RuntimeError("docs 500")} for tick in range(1, 11)],
        init_doc=init,
    )
    assert rc_reads_fail == 1
    assert len(ev_reads_fail) == 1
    assert ev_reads_fail[0]["kind"] == "error"
    assert "10 ticks in a row failed" in ev_reads_fail[0]["reasons"][0]
    assert "transient error (1/10, read)" in err_reads_fail
    assert "transient error (9/10, read)" in err_reads_fail
    assert "stopping" in err_reads_fail

    # 3. Failed agent refresh read is NOT swallowed; next tick retries, absorbs agent prose, then human edit emits cleanly.
    agent_note_doc = _user_tasks_doc(extra_prose="agent status note")
    human_after_doc = _user_tasks_doc(extra_prose="agent status note", ans1="Yes")
    rc_f, ev_f, err_f = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _agent_user(), "doc": agent_note_doc, "read_error": RuntimeError("transient")},
            {"at": 20.0, "version": "2", "user": _agent_user(), "doc": agent_note_doc},
            {"at": 100.0, "version": "3", "user": _human_user(), "doc": human_after_doc},
            {"at": 290.0},
        ],
        init_doc=init,
    )
    assert rc_f == 0
    assert "transient error (1/10, read)" in err_f
    assert len(ev_f) == 1
    assert ev_f[0]["kind"] == "answer"
    assert ev_f[0]["answer"] == "Yes"


def test_a_round_that_works_starts_the_count_of_failed_rounds_anew() -> None:
    failed = [{"probe_error": RuntimeError("drive 503")}] * 9  # the tenth in a row ends it
    answered = {"version": "2", "user": _human_user(), "doc": _user_tasks_doc(ans1="Yes")}
    steps = [step | {"at": 10.0 * number} for number, step in enumerate([*failed, {}, *failed, answered, {}], 1)]
    steps[-1]["at"] = 600.0
    rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc())
    assert (rc, [event["kind"] for event in events], _answers(events)) == (0, ["answer"], ["Yes"])


def test_resolve_ignored_accounts_cli_single_line_errors_print_state_and_mcp_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg = tmp_path / "ignore.json"
    cfg.write_text(json.dumps({"ignore_accounts": ["agy"], "ignore_emails": ["bot@example.com"]}), encoding="utf-8")
    resolved = resolve_ignored_accounts(
        ["claude,name:Custom Agent"],
        config_path=cfg,
        installed_accounts=["agy", "claude", "codex"],
        resolve_identity=lambda acct: {
            "email": f"{acct}@example.com",
            "display_name": f"{acct} display",
            "permission_id": f"perm-{acct}",
        },
    )
    assert resolved.matches({"emailAddress": "agy@example.com"}) is True
    assert resolved.matches({"displayName": "claude display"}) is True
    assert resolved.matches({"displayName": "Custom Agent"}) is True
    assert resolved.matches({"email": "bot@example.com"}) is True
    assert resolved.matches({"displayName": "Human Reviewer", "emailAddress": "human@example.com"}) is False

    # Unknown bare account name MUST be refused (not silently treated as a display name).
    with pytest.raises(ValueError, match="Unknown --ignore-accounts entry"):
        resolve_ignored_accounts(["claud"], installed_accounts=["agy", "claude", "codex"])

    # CLI validation rejects bad flags, missing config, and unknown accounts with exit 2,
    # ONE compact JSON line on stdout, and a nn-gdocs: error line on stderr.
    for argv in [
        ["-a", "agy", "human-edits-watch", DOC_ID, "--interval", "0"],
        ["-a", "agy", "human-edits-watch", DOC_ID, "--quiet-seconds", "-1"],
        ["-a", "agy", "human-edits-watch", DOC_ID, "--settle-seconds", "-5"],
        ["-a", "agy", "human-edits-watch", DOC_ID, "--ignore-accounts-file", str(tmp_path / "missing.json")],
        ["-a", "agy", "human-edits-watch", DOC_ID, "--ignore-accounts", "nonexistent_acct_typo"],
    ]:
        rc = cli.run_nn_gdocs_cli(argv)
        captured = capsys.readouterr()
        assert rc == 2, f"Expected exit 2 for {argv}, got {rc}"
        assert len(captured.out.splitlines()) == 1, f"Expected single-line JSON for {argv}, got {captured.out!r}"
        assert json.loads(captured.out)["output_state"] == "error"
        assert captured.err.startswith("nn-gdocs: ")

    # MCP gdocs_probe_doc + CLI probe-doc + --print-state
    class _DummyCreds:
        valid = True
        token = "fake-token"

    monkeypatch.setattr("nn_gdocs.google_docs_client.load_credentials", lambda _acct, **_kw: _DummyCreds())
    monkeypatch.setattr("nn_gdocs.google_docs_client.resolve_account", lambda _acct: "agy")

    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        calls.append(url)
        if "/comments" in url:
            assert "permissionId" in url
            return httpx.Response(200, json={"comments": []})
        if f"drive/v3/files/{DOC_ID}" in url:
            return httpx.Response(
                200,
                json={
                    "id": DOC_ID,
                    "name": "NN User Tasks",
                    "version": "62",
                    "modifiedTime": "2026-12-08T22:24:49Z",
                    "lastModifyingUser": {"displayName": "Human Reviewer", "emailAddress": "human@example.com"},
                },
            )
        if f"docs.googleapis.com/v1/documents/{DOC_ID}" in url:
            return httpx.Response(200, json=_user_tasks_doc(ans1="Yes"))
        raise AssertionError(f"Unexpected request: {req.method} {url}")

    monkeypatch.setattr(
        mcp_mod,
        "_client",
        lambda: GoogleDocsClient(account="agy", http_client=httpx.Client(transport=httpx.MockTransport(handler))),
    )
    # gdocs_probe_doc omits comments (does NOT fetch every comment in full).
    probed_meta_only = mcp_mod.gdocs_probe_doc(DOC_ID)
    assert probed_meta_only["output_state"] == "ok"
    assert probed_meta_only["version"] == "62"
    assert "comments" not in probed_meta_only
    assert not any("/comments" in u for u in calls)

    # CLI probe-doc and --print-state
    for module in (cli, run_human_edits_watch):
        monkeypatch.setattr(
            module,
            "GoogleDocsClient",
            lambda account=None: GoogleDocsClient(account="agy", http_client=httpx.Client(transport=httpx.MockTransport(handler))),
        )
    rc_probe = cli.run_nn_gdocs_cli(["-a", "agy", "probe-doc", DOC_ID])
    probe_cap = capsys.readouterr()
    assert rc_probe == 0
    probe_obj = json.loads(probe_cap.out)
    assert probe_obj["output_state"] == "ok"
    assert probe_obj["version"] == "62"
    assert "comments" not in probe_obj

    rc_state = cli.run_nn_gdocs_cli(["-a", "agy", "human-edits-watch", DOC_ID, "--print-state"])
    state_cap = capsys.readouterr()
    assert rc_state == 0
    assert len(state_cap.out.splitlines()) == 1
    state_obj = json.loads(state_cap.out)
    assert state_obj["kind"] == "state"
    assert state_obj["version"] == "62"
    assert any(a["text"] == "Yes" for a in state_obj["answers"])


def test_mixed_delta_ge_2_agent_modifier_tags_coalesced_with_agent_edit() -> None:
    """When version jumps by >= 2 and lastModifyingUser is an ignored agent, new Answer: lines still tag coalesced_with_agent_edit=True."""
    init = _user_tasks_doc(ans1="")
    after = _user_tasks_doc(ans1="Approved")
    rc, events, _ = _run_timeline(
        [
            # Version jumps 1 -> 3 (delta=2, hits the mixed/concurrent else branch) with ignored agent as final modifier
            {"at": 10.0, "version": "3", "user": _agent_user(), "doc": after},
            {"at": 200.0},
        ],
        init_doc=init,
    )
    assert rc == 0
    ans_events = [e for e in events if e["kind"] == "answer" and e["settled"]]
    assert len(ans_events) == 1
    assert ans_events[0]["answer"] == "Approved"
    assert ans_events[0].get("coalesced_with_agent_edit") is True


def test_agent_multi_bump_write_is_never_credited_to_the_previous_human() -> None:
    """One agent write can bump the Drive version twice; that window must not reuse the last human's label."""
    init = _user_tasks_doc()
    human = _user_tasks_doc(extra_prose="Human note")
    agent = _user_tasks_doc(extra_prose="Human note", trailing_note="Task: read the messaging design")
    _rc, events, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _human_user(), "doc": human},
            {"at": 100.0},
            {"at": 300.0, "version": "4", "user": _agent_user(), "doc": agent},
            {"at": 500.0},
        ],
        init_doc=init,
    )
    assert [(e["author"], e["changed_lines"]) for e in events if e["kind"] == "text"] == [
        ("Human Reviewer", ["+ Human note"]),
        ("unknown", ["+ Task: read the messaging design"]),
    ]


def test_agent_multi_bump_write_after_an_answer_is_not_credited_to_the_answering_human() -> None:
    """An edit that only fills an Answer: line emits no text event, so its author must not wait for the next one."""
    answered = _user_tasks_doc(ans1="Approved")
    agent = _user_tasks_doc(ans1="Approved", trailing_note="Task: read the messaging design")
    _rc, events, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _human_user(), "doc": answered},
            {"at": 200.0},
            {"at": 300.0, "version": "4", "user": _agent_user(), "doc": agent},
            {"at": 500.0},
        ],
        init_doc=_user_tasks_doc(ans1=""),
    )
    assert [e["answer"] for e in events if e["kind"] == "answer" and e["settled"]] == ["Approved"]
    assert [(e["author"], e["changed_lines"]) for e in events if e["kind"] == "text"] == [("unknown", ["+ Task: read the messaging design"])]


def test_an_answer_given_while_agent_lines_wait_does_not_claim_them() -> None:
    """The answer restarts the quiet timer, so the agent's lines are flushed after it, still without an author."""
    agent = _user_tasks_doc(ans1="", trailing_note="Task: read the messaging design")
    answered = _user_tasks_doc(ans1="Approved", trailing_note="Task: read the messaging design")
    _rc, events, _ = _run_timeline(
        [
            {"at": 10.0, "version": "3", "user": _agent_user(), "doc": agent},
            {"at": 30.0, "version": "4", "user": _human_user(), "doc": answered},
            {"at": 100.0},
            {"at": 300.0},
        ],
        init_doc=_user_tasks_doc(ans1=""),
    )
    assert [(e["author"], e["changed_lines"]) for e in events if e["kind"] == "text"] == [("unknown", ["+ Task: read the messaging design"])]


def test_a_human_edit_while_agent_lines_wait_does_not_claim_them() -> None:
    agent = _user_tasks_doc(trailing_note="Task: read the messaging design")
    both = _user_tasks_doc(extra_prose="Human note", trailing_note="Task: read the messaging design")
    _rc, events, _ = _run_timeline(
        [
            {"at": 10.0, "version": "3", "user": _agent_user(), "doc": agent},
            {"at": 30.0, "version": "4", "user": _human_user(), "doc": both},
            {"at": 200.0},
        ],
        init_doc=_user_tasks_doc(),
    )
    assert [e["author"] for e in events if e["kind"] == "text"] == ["unknown"]


def test_text_changed_while_the_watcher_was_down_has_no_known_author(tmp_path: Path) -> None:
    """The last editor isn't proof of who wrote every line, so a restart doesn't name them."""
    state_file = tmp_path / "watch-state.json"
    _run_timeline([{"at": 10.0}], init_doc=_user_tasks_doc(), state_file=state_file)
    changed = _user_tasks_doc(ans1="Approved", trailing_note="Task: read the messaging design")
    _rc, events, _ = _run_timeline([{"at": 100.0}, {"at": 300.0}], init_doc=changed, init_user=_human_user(), state_file=state_file)
    assert [(e["author"], e["changed_lines"]) for e in events if e["kind"] == "text"] == [("unknown", ["+ Task: read the messaging design"])]


def _two_suggestions(second_text: str | None) -> dict[str, Any]:
    ids = ["suggest.human1", *(["suggest.human2"] if second_text else [])]
    return _user_tasks_doc(
        extra_elements=[_para("first", ins_id="suggest.human1"), *([_para(second_text, ins_id="suggest.human2")] if second_text else [])],
        suggestion_threads=[{"suggestionId": i, "headPost": {"author": {"displayName": "Human Reviewer", "user": "users/human"}}} for i in ids],
    )


def _suggested_replacement(new: str) -> dict[str, Any]:
    """The doc with a person's suggestion to put these words in place of others in one line."""
    paragraph = _para("Take the ")
    runs = [
        ("Take the ", {}),
        ("old road", {"suggestedDeletionIds": ["suggest.human1"]}),
        (new, {"suggestedInsertionIds": ["suggest.human1"]}),
        (" home.\n", {}),
    ]
    paragraph["paragraph"]["elements"] = [{"textRun": {"content": words, **ids}} for words, ids in runs]
    thread = {"suggestionId": "suggest.human1", "headPost": {"author": {"displayName": "Human Reviewer", "user": "users/human"}}}
    return _user_tasks_doc(extra_elements=[paragraph], suggestion_threads=[thread])


def _suggestions(events: list[dict[str, Any]]) -> list[tuple[str, str, str, bool]]:
    return [(e["suggestion_id"], e["deleted_text"], e["inserted_text"], bool(e.get("updated"))) for e in events if e["kind"] == "suggestion"]


def test_a_suggestion_that_the_watcher_read_just_before_it_stopped_is_reported_once_after_the_restart(tmp_path: Path) -> None:
    state_file, suggested = tmp_path / "state.json", _suggested_replacement("new path")
    steps = [{"at": 10.0, "version": "2", "user": _human_user(), "doc": suggested}, {"at": 20.0}]  # it stops before the 60 quiet seconds are over
    docs_read: list[dict[str, Any]] = []
    _rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc(), state_file=state_file, on_read=lambda _number, state: docs_read.append(state["doc"]))
    assert suggested in docs_read and _suggestions(events) == []
    steps = [{"at": 100.0}, {"at": 200.0}, {"at": 300.0}]
    _rc, events, _ = _run_timeline(steps, init_doc=suggested, init_user=_human_user(), init_version="2", state_file=state_file)
    assert _suggestions(events) == [("suggest.human1", "old road", "new path", False)]


def test_a_suggestion_is_reported_with_its_words_and_again_when_they_change() -> None:
    steps = [
        {"at": 10.0, "version": "2", "user": _human_user(), "doc": _suggested_replacement("new path")},
        {"at": 100.0},
        {"at": 110.0, "version": "3", "user": _human_user(), "doc": _suggested_replacement("new long path")},
        {"at": 200.0},
        {"at": 300.0},
    ]
    _rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc())
    assert _suggestions(events) == [
        ("suggest.human1", "old road", "new path", False),
        ("suggest.human1", "old road", "new long path", True),
    ]


@pytest.mark.parametrize("has_author", [True, False], ids=["with_its_author", "without_an_author"])
def test_a_suggestion_merged_into_an_agents_version_bump_is_still_reported(has_author) -> None:
    merged = _two_suggestions("second")
    if not has_author:
        del merged["suggestions"][-1]["headPost"]["author"]
    merged["tabs"][0]["documentTab"]["body"]["content"].append(_para("Agent housekeeping line"))
    steps = [{"at": 10.0, "version": "2", "user": _agent_user(), "doc": merged}, {"at": 100.0}]
    _rc, events, _ = _run_timeline(steps, init_doc=_two_suggestions(None))
    assert [(e["kind"], e.get("suggestion_id")) for e in events] == [("suggestion", "suggest.human2")]


def test_a_restart_after_an_agent_edited_last_still_reports_what_changed_while_down(tmp_path: Path) -> None:
    """The user edited while the watcher was down, then an agent did; only new changes are sent, not the suggestion already known."""
    state_file = tmp_path / "watch-state.json"
    _run_timeline([{"at": 10.0}], init_doc=_two_suggestions(None), state_file=state_file)
    _rc, events, _ = _run_timeline([{"at": 100.0}], init_doc=_two_suggestions("second"), init_user=_agent_user(), state_file=state_file)
    assert [(e["suggestion_id"], e["updated"]) for e in events if e["kind"] == "suggestion"] == [("suggest.human2", False)]

    prose_state = tmp_path / "prose-state.json"
    _run_timeline([{"at": 10.0}], init_doc=_user_tasks_doc(), state_file=prose_state)
    changed = _user_tasks_doc(trailing_note="A note the user left")
    _rc, events, _ = _run_timeline([{"at": 100.0}], init_doc=changed, init_user=_agent_user(), state_file=prose_state)
    assert [(e["author"], e["changed_lines"]) for e in events if e["kind"] == "text"] == [("unknown", ["+ A note the user left"])]


def test_one_human_saving_twice_before_the_flush_is_still_named() -> None:
    first = _user_tasks_doc(extra_prose="Human note")
    second = _user_tasks_doc(extra_prose="Human note, finished")
    _rc, events, _ = _run_timeline(
        [
            {"at": 10.0, "version": "2", "user": _human_user(), "doc": first},
            {"at": 20.0, "version": "3", "user": _human_user(), "doc": second},
            {"at": 200.0},
        ],
        init_doc=_user_tasks_doc(),
    )
    assert [e["author"] for e in events if e["kind"] == "text"] == ["Human Reviewer"]


def test_an_answer_under_a_heading_3_has_that_heading_as_its_title() -> None:
    def doc(answer: str) -> dict[str, Any]:
        item = [_para("Buy a disk", style="HEADING_3"), _para("We recommend: yes."), _para(f"Answer: {answer}".rstrip())]
        return _user_tasks_doc(extra_elements=item)

    steps = [{"at": 10.0, "version": "2", "user": _human_user(), "doc": doc("Yes")}, {"at": 300.0}]
    _rc, events, _ = _run_timeline(steps, init_doc=doc(""))
    assert [(e["kind"], e["item_title"], e["answer"]) for e in events] == [("answer", "Buy a disk", "Yes")]


def _suggestion_with_replies(*replies: tuple[str, str, str]) -> dict[str, Any]:
    """The doc with one pending suggestion of an agent, whose thread has these (reply ID, author, text)."""
    return _user_tasks_doc(
        extra_elements=[_para("first", ins_id="suggest.agent1")],
        suggestion_threads=[
            {
                "suggestionId": "suggest.agent1",
                "headPost": {"postId": "p0", "author": {"displayName": "Agent Beta"}},
                "summaryText": "Add: \u201cfirst\u201d",
                "replies": [
                    {"postId": post_id, "author": {"displayName": author}, "content": text, "updateTime": "2026-12-26T17:57:33.700Z"}
                    for post_id, author, text in replies
                ],
            }
        ],
    )


@pytest.mark.parametrize("last_editor", [_human_user(), _agent_user()], ids=["person", "agent"])
def test_a_persons_reply_on_a_suggestion_is_reported_at_once_and_an_agents_is_not(last_editor: dict[str, Any]) -> None:
    old = ("p1", "Human Reviewer", "Said before the watcher started")
    replies = (old, ("p2", "Human Reviewer", "Why this word?"), ("p3", "Agent Beta", "Done"))
    steps = [{"at": 10.0, "version": "2", "user": last_editor, "doc": _suggestion_with_replies(*replies)}, {"at": 20.0}, {"at": 200.0}]
    _rc, events, _ = _run_timeline(steps, init_doc=_suggestion_with_replies(old))
    (event,) = events
    assert (event["kind"], event["suggestion_id"], event["reply_id"], event["updated"]) == ("reply", "suggest.agent1", "p2", False)
    assert (event["author"], event["text"], event["quote"]) == ("Human Reviewer", "Why this word?", "Add: \u201cfirst\u201d")


def test_a_rewritten_reply_on_a_suggestion_is_reported_as_updated() -> None:
    steps = [{"at": 10.0, "version": "2", "user": _human_user(), "doc": _suggestion_with_replies(("p1", "Human Reviewer", "Yes, but shorter"))}]
    _rc, events, _ = _run_timeline(steps, init_doc=_suggestion_with_replies(("p1", "Human Reviewer", "Yes")))
    assert [(e["kind"], e["text"], e["updated"]) for e in events] == [("reply", "Yes, but shorter", True)]


def test_a_reply_on_a_suggestion_while_the_watcher_was_down_is_reported_once_after_the_restart(tmp_path: Path) -> None:
    state_file = tmp_path / "state.json"
    _run_timeline([{"at": 10.0}], init_doc=_suggestion_with_replies(), state_file=state_file)
    replied = _suggestion_with_replies(("p1", "Human Reviewer", "Why this word?"))
    rc, events, _ = _run_timeline([], init_doc=replied, state_file=state_file, once=True)
    assert rc == 0 and [(e["kind"], e["text"]) for e in events] == [("reply", "Why this word?")]
    _rc, events, _ = _run_timeline([{"at": 100.0}], init_doc=replied, state_file=state_file)
    assert events == []


def test_a_state_file_from_before_suggestion_replies_does_not_send_the_old_ones(tmp_path: Path) -> None:
    state_file = tmp_path / "state.json"
    replied = _suggestion_with_replies(("p1", "Human Reviewer", "Long ago"))
    _run_timeline([{"at": 10.0}], init_doc=replied, state_file=state_file)
    state = json.loads(state_file.read_text(encoding="utf-8"))
    del state["suggestion_replies"]
    state_file.write_text(json.dumps(state), encoding="utf-8")
    _rc, events, _ = _run_timeline([{"at": 100.0}], init_doc=replied, state_file=state_file)
    assert events == []


def _header(owner: str = "nn-leader", names: str = "") -> str:
    entry = f" · Notified of user edits: {names}" if names else ""
    return f"Index: NN Working Docs · Owner: {owner}{entry} · Status: #placeholder · #edit"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (_header(), _header(names="tester_one")),
        (_header(names="tester_one"), _header(names="tester_one, tester_two")),
        (_header(names="tester_one"), _header()),
    ],
    ids=["entry_added", "entry_changed", "entry_removed"],
)
@pytest.mark.parametrize("owner", ["nn-leader", "misc_manager"], ids=["owner_kept", "owner_changed"])
def test_the_entry_of_notified_agents_raises_no_alert(before: str, after: str, owner: str) -> None:
    """tools__contract, section 12. A change of the Owner in the same line and interval is still reported."""
    changed = _user_tasks_doc(header=after.replace("nn-leader", owner))
    steps = [{"at": 10.0, "version": "2", "user": _human_user(), "doc": changed}, {"at": 80.0}, {"at": 300.0}]
    rc, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc(header=before))
    assert rc == 0 and [event["kind"] for event in events] == (["text"] if owner == "misc_manager" else []), events
    assert owner == "nn-leader" or "misc_manager" in json.dumps(events[0]["changed_lines"])


def test_a_line_of_only_tags_does_not_hide_the_header_line_below_it() -> None:
    assert header_lines_in_text(["#not_user_approved", "Words.", "Owner: x · #edit"]) == range(2, 3)
    assert header_lines_in_text(["#not_user_approved", "---", "Owner: x · #edit"]) == range(1)


def test_the_same_words_below_the_header_do_raise_an_alert() -> None:
    before, after = (f"Owner: x · Notified of user edits: tester_{number}" for number in ("one", "two"))
    changed = _user_tasks_doc(header=_header(), extra_prose=after)
    steps = [{"at": 10.0, "version": "2", "user": _human_user(), "doc": changed}, {"at": 80.0}, {"at": 300.0}]
    _, events, _ = _run_timeline(steps, init_doc=_user_tasks_doc(header=_header(), extra_prose=before))
    assert [event["kind"] for event in events] == ["text"], events
