"""Tests of citation_check on Claude Code sessions, against sections 8 and 12 of docs_system__contract.

The records are made up, in the form that section 8 gives. Every search gets all four folders, so none reads this machine's real sessions.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan
from nn.agent_systems.named_agents.named_agent_start import NamedAgentStartPaths, exec_named_agent_claude
from nn.agent_systems.named_agents.named_agent_transcript_links import link_transcripts
from nn.pinfo.docs_system.citation_check.citation_check import check_citation, run_citation_check_cli
from nn.pinfo.docs_system.citation_check.session_search import SessionFolders

AGENT = "teapot_manager"
NN_FOLDER = "-home-someone-NN-worktrees-teapot-manager"
NOON = "2026-12-20T20:00:00.000Z"
Line = dict[str, Any]


def session_id(number: int) -> str:
    return f"{number:08d}-0000-4000-8000-000000000000"


ONE, TWO, THREE = session_id(1), session_id(2), session_id(3)


# The lines of a record


def text(words: str) -> dict[str, str]:
    return {"type": "text", "text": words}


def user(content: Any, kind: str | None = "human", time: str = NOON, **more: Any) -> Line:
    origin = {"origin": {"kind": kind}} if kind else {}
    return {"type": "user", "timestamp": time, "message": {"role": "user", "content": content}, **origin, **more}


def queued(prompt: Any, kind: str = "human", time: str = NOON, **more: Any) -> Line:
    attachment = {"type": "queued_command", "prompt": prompt, "origin": {"kind": kind}}
    return {"type": "attachment", "timestamp": time, "attachment": attachment, **more}


def agent(*blocks: dict[str, Any] | str, time: str = NOON, **more: Any) -> Line:
    content = [text(block) if isinstance(block, str) else block for block in blocks]
    return {"type": "assistant", "timestamp": time, "message": {"role": "assistant", "content": content}, **more}


def peer(words: str, name: str | None = "agy") -> str:
    from_name = f' from-name="{name}"' if name else ""
    return f'<cross-session-message from="uds:/x.sock"{from_name} from-mode="bypass">\n{words}\n</cross-session-message>'


def pasted(words: str) -> str:
    return f'<pasted_content id="ab12">\n{words}\n</pasted_content id="ab12">'


def named(name: str = AGENT) -> Line:
    return {"type": "agent-name", "agentName": name}


def as_json(line: Line | str, ascii_only: bool = True) -> str:
    return line if isinstance(line, str) else json.dumps(line, separators=(",", ":"), ensure_ascii=ascii_only)


class Sessions:
    def __init__(self, folder: Path) -> None:
        self.root = folder / "sessions"
        self.folders = SessionFolders(
            projects=self.root / "projects", mac_transcripts=self.root / "mac", links=self.root / "links", agent_renames=self.root / "renames.txt"
        )
        for path in (self.folders.projects, self.folders.mac_transcripts, self.folders.links):
            path.mkdir(parents=True)
        self.folders.agent_renames.write_text("")
        self.uuids = 0
        self.calls: list[list[str]] = []

    def run(self, command: list[str], **_: Any) -> Any:
        """Stand in for subprocess.run. A search of sessions needs no other program, but the tool may catch an assertion, so check looks at the calls."""
        self.calls.append(command)
        return no_program(command)

    def add(self, session: str, *lines: Line | str, folder: str = NN_FOLDER, on_mac: bool = False, end: str = "\n", ascii_only: bool = True) -> Path:
        """Write a record. Each message gets a uuid of its own unless it has one. A line given as text is written as it is, with \\udcff for the byte ff."""
        path = (self.folders.mac_transcripts if on_mac else self.folders.projects) / folder / f"{session}.jsonl"
        path.parent.mkdir(exist_ok=True)
        written = []
        for line in lines:
            self.uuids += 1
            written.append(as_json(line if isinstance(line, str) else {"uuid": f"uuid-{self.uuids}", **line}, ascii_only))
        path.write_bytes(("\n".join(written) + end).encode(errors="surrogateescape"))
        return path

    def link(self, record: Path, start: str, name: str = AGENT) -> None:
        (self.folders.links / f"{start}__{name}__{record.name}").hardlink_to(record)

    def check(self, quote: str, source: str = ONE, **more: Any) -> dict[str, Any]:
        output = check_citation(source, quote, session_folders=self.folders, nn_gdocs=["no-nn-gdocs"], run=self.run, **more)
        assert self.calls == []
        assert output.keys() >= {"output_state", "source", "quote", "spots", "more_spots", "reasons", "warnings"}
        assert (output["output_state"] == "found") == bool(output["spots"])
        assert output["output_state"] != "error" or output["reasons"]
        return output

    def spot(self, quote: str, source: str = ONE, **more: Any) -> dict[str, Any]:
        (spot,) = self.check(quote, source, **more)["spots"]
        return spot

    def state(self, quote: str, source: str = ONE, **more: Any) -> str:
        return self.check(quote, source, **more)["output_state"]


def no_program(command: list[str], **_: Any) -> Any:
    raise AssertionError(f"a search of sessions needs no other program: {command}")


@pytest.fixture
def sessions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sessions:
    monkeypatch.chdir(tmp_path)
    return Sessions(tmp_path)


# The spot (12.1)


def test_a_spot_in_a_session_says_where_it_is_and_when(sessions: Sessions) -> None:
    record = sessions.add(ONE, named(), user("Hello."), agent("I see: No **tool**\nuses it. Done.", time="2026-12-20T21:30:15.123Z"))
    output = sessions.check("no tool uses")
    (spot,) = output["spots"]
    assert (output["source"], output["more_spots"], output["warnings"]) == (ONE, 0, [])
    assert (spot["session"], Path(spot["transcript"]).resolve(), spot["line"]) == (ONE, record.resolve(), 3)
    assert datetime.fromisoformat(spot["time"]).replace(microsecond=0) == datetime.fromisoformat("2026-12-20T21:30:15+00:00")
    assert (spot["words"], spot["before"].split(), spot["after"].split()) == ("No **tool**\nuses", ["I", "see:"], ["it.", "Done."])


SPEAKERS = {  # a line, and who said "No tool" in it when SOURCE is the session ID
    "the user": (user("No tool."), "user"),
    "the user, in blocks": (user([text("Look."), text("No tool.")]), "user"),
    "the user, during a turn": (queued("No tool."), "user"),
    "the user, during a turn, in blocks": (queued([text("Look."), text("No tool.")]), "user"),
    "the agent": (agent({"type": "thinking", "thinking": "Hm."}, "No tool."), "agent"),
    "another agent": (user(peer("No tool."), "peer"), "agy"),
    "another agent, in blocks": (user([text(peer("No tool."))], "peer"), "agy"),
    "another agent, during a turn": (queued(peer("No tool."), "peer"), "agy"),
    "another agent without a name": (user(peer("No tool.", name=None), "peer"), "another agent"),
    "the start-up text": (user("Start up as teapot_manager.\n\nNo tool."), "named_agent_start"),
    "another start-up text": (user("No tool.\n\nThe text above came from the launch command; the user did not type it."), "named_agent_start"),
    "the user, about starting": (user("No tool. Start up as teapot_manager. Then the user did not type it. So?"), "user"),
}


@pytest.mark.parametrize("line, speaker", SPEAKERS.values(), ids=SPEAKERS.keys())
def test_a_spot_names_its_speaker_and_only_user_keeps_the_users(sessions: Sessions, line: Line, speaker: str) -> None:
    sessions.add(ONE, named(), line)
    assert sessions.spot("No tool")["speaker"] == speaker
    assert sessions.spot("No tool", AGENT)["speaker"] == (AGENT if speaker == "agent" else speaker)
    for source in (ONE, AGENT):
        assert sessions.state("No tool", source, only_user=True) == ("found" if speaker == "user" else "not_found")


@pytest.mark.parametrize("mark", [{"hostSaysNotTyped": True}, {"turnOrigin": "host_synthetic"}], ids=["hostSaysNotTyped", "turnOrigin"])
def test_a_text_that_the_desktop_app_put_into_the_chat_is_not_the_users(sessions: Sessions, mark: dict[str, Any]) -> None:
    sessions.add(ONE, named(), user("No tool.", **mark), user("Every tool.", turnOrigin="human", hostSaysNotTyped=False))
    for source in (ONE, AGENT):
        assert all(spot["speaker"] != "user" for spot in sessions.check("No tool", source)["spots"])
        assert sessions.state("No tool", source, only_user=True) == "not_found"
        assert sessions.state("Every tool", source, only_user=True) == "found"


def first_prompt(folder: Path, is_resume: bool = False, error: Exception | None = None) -> str:
    """The first prompt that named_agent_start really gives a session. Each program it starts fails, and nn-gdocs raises error if there is one."""
    names = ("worktrees_folder", "instructions_folder", "github_token_folder", "state_folder", "claude_projects_folder", "nn_gdocs_bin_folder")
    folders = {name: folder / name for name in (*names, "transcript_links_folder")}
    for path in folders.values():
        path.mkdir()
    (folders["worktrees_folder"] / AGENT).mkdir()
    (folders["instructions_folder"] / f"{AGENT}__instructions.md").write_text("Make tea.")
    (folders["github_token_folder"] / "nn-claude.token").write_text("token")
    commands: list[list[str]] = []

    def fail(command: list[str], **_: Any) -> Any:
        if error and Path(command[0]).name == "nn-gdocs":
            raise error
        return subprocess.CompletedProcess(command, 1, "", "no network")

    def execvpe(program: str, command: list[str], environment: dict[str, str]) -> None:
        commands.append(command)

    paths = NamedAgentStartPaths(**folders, claude_json=folder / "claude.json")
    exec_named_agent_claude(AGENT, "nn-claude", paths, environment={}, execvpe=execvpe, run=fail, session=SessionPlan(ONE, is_resume=is_resume))
    ((*_, prompt),) = commands
    return prompt


@pytest.mark.parametrize(
    "launch, words",
    [
        ({}, f"Start up as {AGENT}."),
        ({"error": RuntimeError("unexpected")}, "could not be preloaded"),
        ({"is_resume": True}, "crash"),
    ],
    ids=["fresh", "not preloaded", "resumed after a crash"],
)
def test_the_real_prompts_of_named_agent_start_are_not_the_users(sessions: Sessions, tmp_path: Path, launch: dict[str, Any], words: str) -> None:
    prompt = first_prompt(tmp_path, **launch)
    assert words in prompt
    sessions.add(ONE, named(), user(prompt), user("Every tool."))
    parts = prompt.split()
    for quote in (" ".join(parts[:4]), " ".join(parts[-5:])):
        for source in (ONE, AGENT):
            assert {spot["speaker"] for spot in sessions.check(quote, source)["spots"]} == {"named_agent_start"}
            assert sessions.state(quote, source, only_user=True) == "not_found"


@pytest.mark.parametrize("build", [user, queued])
def test_words_that_the_user_pasted_are_marked(sessions: Sessions, build: Any) -> None:
    sessions.add(ONE, build(f"I read this:\n{pasted('No tool uses it.')}\nBut I doubt it."))
    for only_user in (False, True):
        output = sessions.check("No tool", only_user=only_user)
        (spot,) = output["spots"]
        assert (spot["speaker"], spot["pasted"]) == ("user", True) and "someone else" in " ".join(output["warnings"])
        for quote in ("I read this", "But I doubt it"):
            output = sessions.check(quote, only_user=only_user)
            assert not output["spots"][0].get("pasted") and output["warnings"] == []


def test_a_paste_in_a_paste_does_not_end_the_outer_one(sessions: Sessions) -> None:
    inner = '<pasted_content id="cd34">Said within.</pasted_content id="cd34">'
    sessions.add(ONE, user(f"Mine before.\n{pasted(f'Said first. {inner} No tool uses it.')}\nMine after."))
    for quote, is_pasted in {"Mine before": False, "Said first": True, "Said within": True, "No tool uses it": True, "Mine after": False}.items():
        output = sessions.check(quote, only_user=True)
        assert (bool(output["spots"][0].get("pasted")), bool(output["warnings"])) == (is_pasted, is_pasted), quote


@pytest.mark.parametrize("rest", ["", '</pasted_content id="cd34">', "</pasted_content>"], ids=["no closing tag", "another's closing tag", "one without an id"])
def test_an_opening_tag_without_its_own_closing_tag_is_ordinary_text(sessions: Sessions, rest: str) -> None:
    sessions.add(ONE, user(f'I saw <pasted_content id="ef56"> there. No tool.{rest}\n{pasted("Every tool.")}'))
    output = sessions.check("there. No tool", only_user=True)
    assert not output["spots"][0].get("pasted") and output["warnings"] == []
    assert sessions.spot("Every tool")["pasted"] is True


@pytest.mark.parametrize("name, speaker", [("codex", "codex"), (None, "another agent")])
def test_the_sender_is_named_by_the_messages_own_tag_only(sessions: Sessions, name: str | None, speaker: str) -> None:
    sessions.add(ONE, user(peer(f"No tool. I got this:\n{peer('Every tool.', 'agy')}\nDone.", name), "peer"))
    for quote in ("No tool", "Every tool", "Done"):
        assert sessions.spot(quote)["speaker"] == speaker


# What is searched (12.4)

REPORT = '<agent-message from="helper">\nNo tool.\n</agent-message>'
REPORT_NOTICE = 'That "other Claude session" is an agent working inside this same session. No tool.'
LEFT_OUT = {
    "thinking": agent({"type": "thinking", "thinking": "No tool."}, "Yes."),
    "a tool call": agent({"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "No tool."}}),
    "a tool's result": user([{"type": "tool_result", "tool_use_id": "t1", "content": "No tool."}], None, toolUseResult="No tool."),
    "a tool's result in blocks": user([{"type": "tool_result", "tool_use_id": "t1", "content": [text("No tool.")]}], None),
    "a reminder": user("<system-reminder>No tool.</system-reminder>", None),
    "a command's output": user("<local-command-stdout>No tool.</local-command-stdout>", None),
    "a summary": user("This session is being continued. No tool.", None, isCompactSummary=True),
    "a background job": user("<task-notification>No tool.</task-notification>", "task-notification"),
    "a background job, during a turn": queued("<task-notification>No tool.</task-notification>", "task-notification"),
    "another attachment": {"type": "attachment", "timestamp": NOON, "attachment": {"type": "file", "prompt": "No tool.", "content": "No tool."}},
    "a line of another type": {"type": "system", "timestamp": NOON, "content": "No tool."},
    "Claude Code's own text": {**agent(), "message": {"role": "assistant", "model": "<synthetic>", "content": [text("No tool.")]}},
    "a message that the session never read": {"type": "queue-operation", "operation": "enqueue", "timestamp": NOON, "content": "No tool."},
    "a subagent's report": user(REPORT, "peer"),
    "a subagent's report, in blocks": user([text(REPORT)], "peer"),
    "a subagent's report, during a turn": queued(REPORT, "peer"),
    "a subagent's report, between notices": user(f"Another Claude session sent a message:\n{REPORT}\n\n{REPORT_NOTICE}", "peer", isMeta=True),
    "a subagent's report, between notices, from work under way": user(
        f"Another Claude session sent a message while you were working:\n{REPORT}\n\n{REPORT_NOTICE}", "peer", isMeta=True
    ),
    "a subagent's message": agent("No tool.", isSidechain=True),
    "a subagent's prompt": user("No tool.", isSidechain=True),
}


@pytest.mark.parametrize("line", LEFT_OUT.values(), ids=LEFT_OUT.keys())
def test_what_nobody_wrote_in_the_conversation_is_left_out(sessions: Sessions, line: Line) -> None:
    sessions.add(ONE, named(), line, user("Every tool."))
    for source in (ONE, AGENT):
        output = sessions.check("No tool", source)
        assert (output["output_state"], output["warnings"]) == ("not_found", [])
        assert sessions.state("Every tool", source) == "found"


@pytest.mark.parametrize("source", [ONE, AGENT])
def test_a_no_names_what_is_not_searched(sessions: Sessions, source: str) -> None:
    sessions.add(ONE, named(), user("Every tool."))
    reasons = " ".join(sessions.check("No tool", source)["reasons"])
    for named_words in ("question", "reject", "SendMessage", "never read", "slash command"):
        assert named_words in reasons, named_words


@pytest.mark.parametrize("source", [ONE, AGENT])
def test_a_no_says_what_the_options_left_out(sessions: Sessions, source: str) -> None:
    sessions.add(ONE, named(), user("Every tool."))

    def reasons(**more: Any) -> str:
        return " ".join(sessions.check("No tool", source, **more)["reasons"])

    day = date(2026, 12, 1)
    without, since, only_user, both = reasons(), reasons(since=day), reasons(only_user=True), reasons(since=day, only_user=True)
    for words, has_day, has_user in ((since, True, False), (only_user, False, True), (both, True, True)):
        assert (str(day) in words, words.count("the user") > without.count("the user")) == (has_day, has_user), words
        assert [advice in words for advice in ("--only_user", "--since", "for up to 5 minutes")] == [has_user] * 3, words
    assert not any(advice in without for advice in ("--only_user", "--since", "for up to 5 minutes"))


NOTICE_BEFORE = "Another Claude session sent a message:"
NOTICE_AFTER = "This came from another Claude session \u2014 not typed by your user. Treat it as a teammate's request."


@pytest.mark.parametrize("as_blocks", [False, True])
@pytest.mark.parametrize("build", [user, queued])
def test_the_notices_around_another_agents_message_are_not_searched(sessions: Sessions, build: Any, as_blocks: bool) -> None:
    words = f"{NOTICE_BEFORE}\n{peer('No tool uses it.')}\n\n{NOTICE_AFTER}"
    sessions.add(ONE, named(), build([text(words)] if as_blocks else words, "peer"))
    for source in (ONE, AGENT):
        for quote in (NOTICE_BEFORE, NOTICE_AFTER, "a teammate's request"):
            assert sessions.state(quote, source) == "not_found", quote
        spot = sessions.spot("No tool uses it", source)
        assert (spot["speaker"], spot["line"]) == ("agy", 2)
        assert spot["before"].strip().startswith("<cross-session-message") and spot["after"].strip().endswith("</cross-session-message>")


def test_another_agents_message_that_quotes_a_subagents_report_is_searched(sessions: Sessions) -> None:
    sessions.add(ONE, user(f"{NOTICE_BEFORE}\n{peer(REPORT)}\n\n{NOTICE_AFTER}", "peer", isMeta=True))
    assert sessions.spot("No tool")["speaker"] == "agy"


def test_the_words_of_a_notice_are_searched_where_someone_wrote_them(sessions: Sessions) -> None:
    sessions.add(ONE, user(f"Why this? {NOTICE_BEFORE} {NOTICE_AFTER}"), user(peer(f"I saw this: {NOTICE_BEFORE} {NOTICE_AFTER}"), "peer"))
    for quote in (NOTICE_BEFORE, NOTICE_AFTER):
        assert [spot["speaker"] for spot in sessions.check(quote)["spots"]] == ["user", "agy"]


NAME, MESSAGE = "<command-name>/brew</command-name>", "<command-message>brew</command-message>"


@pytest.mark.parametrize("start", [f"{NAME}\n{MESSAGE}", f"{MESSAGE}\n{NAME}"], ids=["name first", "message first"])
@pytest.mark.parametrize("as_blocks", [False, True])
def test_what_the_user_typed_after_a_slash_command_is_searched(sessions: Sessions, start: str, as_blocks: bool) -> None:
    words = f"{start}\n<command-args>No tool\nuses it.</command-args>"
    sessions.add(ONE, named(), user([text(words)] if as_blocks else words, None), agent("Yes."))
    for source in (ONE, AGENT):
        for only_user in (False, True):
            spot = sessions.spot("No tool uses it", source, only_user=only_user)
            assert (spot["speaker"], spot["line"], spot.get("pasted") or False) == ("user", 2, False)
            assert sessions.state("brew", source, only_user=only_user) == "not_found"


@pytest.mark.parametrize("as_blocks", [False, True])
def test_a_reminder_before_the_users_words_is_left_out(sessions: Sessions, as_blocks: bool) -> None:
    reminder, words = "<system-reminder>\nNo tool.\n</system-reminder>", "Every tool."
    sessions.add(ONE, user([text(reminder), text(words)] if as_blocks else f"{reminder}\n{words}"))
    assert sessions.state("No tool") == "not_found"
    spot = sessions.spot("Every tool", only_user=True)
    assert (spot["speaker"], "No tool" in spot["before"]) == ("user", False)


def test_a_quote_stands_in_one_message(sessions: Sessions) -> None:
    sessions.add(ONE, user("The end is here"), user("and it goes on"), agent("and on"))
    assert sessions.state("here and it") == "not_found"
    spot = sessions.spot("and it goes on")
    assert (spot["before"].strip(), spot["after"].strip()) == ("", "")


@pytest.mark.parametrize("build", [user, queued, lambda blocks: agent(*blocks)], ids=["user", "queued", "agent"])
def test_a_quote_may_run_from_one_text_block_into_the_next(sessions: Sessions, build: Any) -> None:
    sessions.add(ONE, build([text("The end is here"), text("and it goes on")]))
    assert sessions.spot("here and it")["words"] == "here\nand it"


def test_the_tags_around_a_text_are_part_of_it(sessions: Sessions) -> None:
    sessions.add(ONE, user(peer("Hello there."), "peer"), user(f"{pasted('No tool uses it.')}\nBut I doubt it."))
    spot = sessions.spot("Hello there")
    assert 'from-name="agy"' in spot["before"] and "</cross-session-message>" in spot["after"]
    assert sessions.spot('from-name="agy"')["line"] == 1
    spot = sessions.spot('uses it. </pasted_content id="ab12"> But I doubt')  # only its first words are pasted
    assert spot["pasted"] is True and "</pasted_content" in spot["words"]


HARD_WORDS = ['say "no" twice', "one\ttwo\nthree", "caf\u00e9 \u201cat noon\u201d", "C:\\dir and <b> & more", "one\u2028two", "\U0001f600 smile"]


@pytest.mark.parametrize("ascii_only", [True, False])
@pytest.mark.parametrize("words", HARD_WORDS, ids=ascii)
def test_characters_that_json_writes_in_another_way_are_found(sessions: Sessions, words: str, ascii_only: bool) -> None:
    sessions.add(ONE, user("First."), user(f"So {words} then."), user("Last."), ascii_only=ascii_only)
    assert sessions.spot(words)["line"] == 2
    assert sessions.spot("Last")["line"] == 3


# --since

DAYS = {  # the last moment before the day and its first one, in Pacific time
    "winter": (date(2026, 12, 20), "2026-12-20T07:59:59.999Z", "2026-12-20T08:00:00.000Z"),
    "summer": (date(2026, 7, 10), "2026-07-10T06:59:59.999Z", "2026-07-10T07:00:00.000Z"),
}


@pytest.mark.parametrize("day, before, start", DAYS.values(), ids=DAYS.keys())
@pytest.mark.parametrize("source", [ONE, AGENT])
def test_since_starts_at_midnight_pacific_time(sessions: Sessions, day: date, before: str, start: str, source: str) -> None:
    sessions.add(ONE, named(), user("The first one.", time=before), queued("The second one.", time=before), agent("The third one.", time=start))
    assert sessions.state("The third one", source, since=day) == "found"
    for quote in ("The first one", "The second one"):
        assert sessions.state(quote, source, since=day) == "not_found"
        assert sessions.state(quote, source) == "found"


def test_since_and_only_user_work_together(sessions: Sessions) -> None:
    early, late = "2026-12-18T20:00:00Z", "2026-12-21T20:00:00Z"
    sessions.add(ONE, user("No tool.", time=early), agent("No tool.", time=late), user("No tool.", time=late))
    assert [spot["line"] for spot in sessions.check("No tool", since=date(2026, 12, 20), only_user=True)["spots"]] == [3]


@pytest.mark.parametrize("more", [{"since": date(2026, 12, 20)}, {"only_user": True}], ids=["since", "only_user"])
@pytest.mark.parametrize("source", ["page.md", "https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-AbCdE/edit", "https://example.com/x"])
def test_the_options_for_sessions_are_an_error_with_another_source(sessions: Sessions, tmp_path: Path, source: str, more: dict[str, Any]) -> None:
    (tmp_path / "page.md").write_text("No tool.\n")
    assert sessions.state("No tool", source, **more) == "error"


def test_a_commit_with_a_session_is_an_error(sessions: Sessions) -> None:
    sessions.add(ONE, named(), user("No tool."))

    def git(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        assert command[0] == "git"
        return subprocess.CompletedProcess(command, 128, b"", b"fatal: path 'x' does not exist in 'abc1234'\n")

    for source in (ONE, AGENT):
        output = check_citation(source, "No tool", commit="abc1234", session_folders=sessions.folders, nn_gdocs=["no-nn-gdocs"], run=git)
        reasons = " ".join(output["reasons"])
        assert output["output_state"] == "error" and "abc1234" in reasons and source in reasons, reasons


# Which records


@pytest.mark.parametrize("source", [ONE, AGENT, "Teapot is no agent"])
def test_a_source_without_a_record_is_an_error(sessions: Sessions, source: str) -> None:
    sessions.add(TWO, named("other_manager"), user("No tool."))
    assert sessions.state("No tool", source) == "error"


def test_a_file_wins_over_an_agent_with_its_name(sessions: Sessions, tmp_path: Path) -> None:
    sessions.add(ONE, named(), user("No tool."))
    assert sessions.state("No tool", AGENT) == "found"
    (tmp_path / AGENT).write_text("Every tool.\n")
    assert sessions.state("No tool", AGENT) == "not_found"
    assert "path" in sessions.spot("Every tool", AGENT)


@pytest.mark.parametrize("mac_is_newer", [True, False])
def test_of_several_records_of_a_session_the_last_changed_counts(sessions: Sessions, mac_is_newer: bool) -> None:
    here, on_mac = sessions.add(ONE, named(), user("Said here.")), sessions.add(ONE, named(), user("Said there."), on_mac=True)
    os.utime(here, (1_790_000_000, 1_790_000_000))
    os.utime(on_mac, (1_790_000_000 + (60 if mac_is_newer else -60),) * 2)
    newer, words, other = (on_mac, "Said there", "Said here") if mac_is_newer else (here, "Said here", "Said there")
    for source in (ONE, AGENT):
        assert Path(sessions.spot(words, source)["transcript"]).resolve() == newer.resolve()
        assert sessions.state(other, source) == "not_found"


def test_a_later_copy_outside_nns_folders_counts_only_for_the_session_id(sessions: Sessions) -> None:
    inside = sessions.add(ONE, named(), user("Said here."))
    outside = sessions.add(ONE, named(), user("Said there."), folder="-home-someone-Projects-tea")
    os.utime(inside, (1_790_000_000, 1_790_000_000))
    os.utime(outside, (1_790_000_060, 1_790_000_060))
    assert [sessions.state(quote, AGENT) for quote in ("Said here", "Said there")] == ["found", "not_found"]
    assert [sessions.state(quote, ONE) for quote in ("Said here", "Said there")] == ["not_found", "found"]


@pytest.mark.parametrize("linked", [True, False])
@pytest.mark.parametrize("name", ["2nd_manager", "teapot__manager", "teapot-manager"])
def test_an_agents_name_may_begin_with_a_digit_or_hold_two_underscores(sessions: Sessions, name: str, linked: bool) -> None:
    record = sessions.add(ONE, *([] if linked else [named(name)]), user("No tool."), agent("Yes."))
    if linked:
        sessions.link(record, "2026-12-20_1200", name)
    assert sessions.spot("No tool", name)["session"] == ONE
    assert sessions.spot("Yes", name)["speaker"] == name


@pytest.mark.parametrize(
    "folder, counts",
    [("-home-someone-NN", True), ("-home-someone-NN-worktrees-x", True), ("-home-someone", False), ("-home-someone-Projects-tea", False)],
)
def test_an_agents_sessions_are_those_in_the_folders_of_nn(sessions: Sessions, folder: str, counts: bool) -> None:
    sessions.add(ONE, named(), user("No tool."), folder=folder)
    assert sessions.state("No tool", AGENT) == ("found" if counts else "error")
    assert sessions.state("No tool", ONE) == "found"


@pytest.mark.parametrize("line", [1, 205])
def test_a_record_without_a_link_gets_its_agent_wherever_the_name_stands(sessions: Sessions, line: int) -> None:
    lines = [user("Hello.") for _ in range(210)]
    lines[line - 1] = named()
    sessions.add(ONE, *lines, user("No tool."))
    assert sessions.state("No tool", AGENT) == "found"


def test_a_record_without_a_link_gets_its_agent_from_the_first_name_in_it(sessions: Sessions) -> None:
    sessions.add(ONE, named(), user("No tool."), named("other_manager"))
    assert sessions.state("No tool", AGENT) == "found"
    assert sessions.state("No tool", "other_manager") == "error"


@pytest.mark.parametrize("title", ["Fix the teapot", "other_manager: tea"])
def test_a_value_that_is_no_agents_name_is_passed_over(sessions: Sessions, title: str) -> None:
    sessions.add(ONE, named(title), user("No tool."), named())
    assert sessions.state("No tool", AGENT) == "found"


def test_a_link_gives_a_record_its_agent(sessions: Sessions) -> None:
    sessions.link(sessions.add(ONE, user("No tool.")), "2026-12-20_1200")
    sessions.link(sessions.add(TWO, user("No tool.")), "2026-12-20_1300", "teapot_manager_two")
    assert sessions.spot("No tool", AGENT)["session"] == ONE


def test_a_link_from_link_transcripts_keeps_a_deleted_record_searchable(sessions: Sessions) -> None:
    record = sessions.add(ONE, named(), user("No tool."))
    folders = sessions.folders
    link_transcripts([folders.projects, folders.mac_transcripts], folders.links)
    record.unlink()
    for source in (AGENT, ONE):
        spot = sessions.spot("No tool", source)
        assert (spot["session"], spot["line"], Path(spot["transcript"]).parent) == (ONE, 2, folders.links)
        assert sessions.state("Every tool", source) == "not_found"


def test_a_link_with_the_agent_unnamed_leaves_it_to_the_record(sessions: Sessions) -> None:
    sessions.link(sessions.add(ONE, named(), user("No tool.")), "2026-12-20_1200", "unnamed")
    sessions.link(sessions.add(TWO, named("other_manager"), user("No tool.")), "2026-12-20_1300", "unnamed")
    assert sessions.spot("No tool", AGENT)["session"] == ONE


def test_without_the_renames_an_agents_former_sessions_count_as_unread(sessions: Sessions) -> None:
    sessions.add(ONE, named(), user("No tool."))
    sessions.folders.agent_renames.unlink()
    output = sessions.check("No tool", AGENT)
    assert output["output_state"] == "found" and "incomplete" in " ".join(output["warnings"])
    assert sessions.state("Nobody wrote this", AGENT) == "error"
    assert sessions.check("No tool", ONE)["warnings"] == []
    assert sessions.state("Nobody wrote this", ONE) == "not_found"


def test_an_agents_sessions_under_its_former_names_are_searched_oldest_first(sessions: Sessions) -> None:
    sessions.folders.agent_renames.write_text(
        "2026-12-05 kettle_manager pot_manager\n2026-12-10 pot_manager teapot_manager\n2026-12-11 cup_expert mug_expert\n"
    )
    days = {ONE: ("12", AGENT), TWO: ("01", "kettle_manager"), THREE: ("07", "pot_manager"), session_id(4): ("08", "cup_expert")}
    for session, (day, name) in days.items():
        record = sessions.add(session, named(name), user("No tool.", time=f"2026-12-{day}T20:00:00Z"), agent("Yes."))
        if session == THREE:
            sessions.link(record, f"2026-12-{day}_1200", name)
    assert [spot["session"] for spot in sessions.check("No tool", AGENT)["spots"]] == [TWO, THREE, ONE]
    assert {spot["speaker"] for spot in sessions.check("Yes", AGENT)["spots"]} == {AGENT}
    assert sessions.spot("No tool", "mug_expert")["session"] == session_id(4)
    assert [spot["session"] for spot in sessions.check("No tool", "pot_manager")["spots"]] == [TWO, THREE]


def test_a_message_in_two_copies_of_a_session_counts_once(sessions: Sessions) -> None:
    shared = user("No tool.", uuid="shared")
    sessions.add(ONE, named(), shared, user("Said in the first."))
    sessions.add(TWO, named(), shared, user("Said in the second."), user("No tool."))
    output = sessions.check("No tool", AGENT)
    assert (len(output["spots"]), output["more_spots"]) == (2, 0)  # the shared one, and another message with the same words
    assert [sessions.state(quote, AGENT) for quote in ("Said in the first", "Said in the second")] == ["found", "found"]


def test_the_first_ten_spots_of_all_sessions_are_listed(sessions: Sessions) -> None:
    sessions.add(TWO, named(), *[user("No tool.", time="2026-12-02T20:00:00Z")] * 6)
    sessions.add(ONE, named(), *[user("No tool.", time="2026-12-01T20:00:00Z")] * 7)
    output = sessions.check("No tool", AGENT)
    assert [spot["session"] for spot in output["spots"]] == [ONE] * 7 + [TWO] * 3
    assert output["more_spots"] == 3


# Lines that can't be read (12.1)


def names_line(messages: list[str], number: int) -> bool:
    return re.search(rf"(?<![\w/-]){number}(?![\w/-])", " ".join(messages)) is not None  # not a digit of a path or a session ID


UNREADABLE = {
    "cut off": '{"type":"user","mess',
    "cut off, without a sign of a message": '{"ty',
    "without its start": 'pe":"system"}',
    "no object": "Hello.",
    "null": "null",
    "a list": "[]",
    "a message that is no JSON": '{"type":"user","origin":{"kind":"human"},"message":{"content":"Hello."}',
    "a message that is not UTF-8": as_json(user("Hello \udcff there."), ascii_only=False),
    "an agent's message that is not UTF-8": as_json(agent("Hello \udcff there."), ascii_only=False),
}


@pytest.mark.parametrize("line", UNREADABLE.values(), ids=UNREADABLE.keys())
@pytest.mark.parametrize("source", [ONE, AGENT])
def test_a_line_that_cannot_be_read_is_named_and_never_gives_a_no(sessions: Sessions, source: str, line: str) -> None:
    sessions.add(ONE, named(), user("No tool."), *[user("Hello.")] * 34, line, user("Every tool."))
    for quote in ("No tool", "Every tool"):
        output = sessions.check(quote, source)
        assert output["output_state"] == "found" and names_line(output["warnings"], 37) and "incomplete" in " ".join(output["warnings"])
    output = sessions.check("Nobody wrote this", source)
    assert output["output_state"] == "error" and names_line(output["reasons"], 37)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can open every file")
def test_when_an_agent_has_no_record_one_that_cannot_be_opened_is_named(sessions: Sessions) -> None:
    sessions.add(TWO, named("other_manager"), user("No tool."))
    sessions.add(ONE, named("other_manager"), user("No tool.")).chmod(0)
    output = sessions.check("No tool", AGENT)
    assert output["output_state"] == "error" and ONE in " ".join(output["reasons"])


def test_a_broken_last_line_with_a_line_break_cannot_be_read(sessions: Sessions) -> None:
    sessions.add(ONE, user("No tool."), '{"type":"user","mess')
    assert names_line(sessions.check("No tool")["warnings"], 2)
    assert sessions.state("Nobody wrote this") == "error"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can open every file")
@pytest.mark.parametrize("linked", [True, False])  # without a link, nobody can tell whose record it is
def test_a_record_that_cannot_be_opened_is_named_and_never_gives_a_no(sessions: Sessions, linked: bool) -> None:
    closed = sessions.add(ONE, named(), user("Every tool."))
    sessions.add(TWO, named(), user("No tool."))
    if linked:
        sessions.link(closed, "2026-12-20_1200")
    closed.chmod(0)
    output = sessions.check("No tool", AGENT)
    warnings = " ".join(output["warnings"])
    assert [spot["session"] for spot in output["spots"]] == [TWO] and ONE in warnings and "incomplete" in warnings
    for source in (ONE, AGENT):
        output = sessions.check("Every tool", source)
        assert output["output_state"] == "error" and ONE in " ".join(output["reasons"])
    assert sessions.check("No tool", TWO)["warnings"] == []


@pytest.mark.parametrize(
    "line", ['{"type":"user","mess', '{"type":"user","message":{"content":"caf\udcc3', "{"], ids=["cut off", "cut in a character", "one character"]
)
def test_a_last_line_that_is_still_being_written_is_no_problem(sessions: Sessions, line: str) -> None:
    sessions.add(ONE, user("No tool."), line, end="")
    assert sessions.check("No tool")["warnings"] == []
    assert sessions.state("Nobody wrote this") == "not_found"


# The command


def test_a_search_changes_nothing(sessions: Sessions) -> None:
    sessions.add(ONE, named(), user("No tool."))
    sessions.link(sessions.add(TWO, user("No tool.")), "2026-12-20_1200")

    def files() -> dict[Path, Any]:
        return {path: (path.lstat().st_mtime_ns, path.read_bytes() if path.is_file() else None) for path in sessions.root.rglob("*")}

    before = files()
    for source in (ONE, AGENT):
        sessions.check("No tool", source)
    assert files() == before


@pytest.mark.parametrize(
    "arguments, lines", [([], [2, 3, 4]), (["--only_user"], [2, 4]), (["--since", "2026-12-20"], [3, 4]), (["--since", "2026-12-20", "--only_user"], [4])]
)
def test_the_command_takes_the_options_for_sessions(sessions: Sessions, capsys: pytest.CaptureFixture[str], arguments: list[str], lines: list[int]) -> None:
    sessions.add(ONE, named(), user("No tool.", time="2026-12-18T20:00:00Z"), agent("No tool."), user("No tool."))
    code = run_citation_check_cli([ONE, "--quote", "No tool", *arguments], nn_gdocs=["no-nn-gdocs"], session_folders=sessions.folders, run=no_program)
    assert (code, [spot["line"] for spot in json.loads(capsys.readouterr().out)["spots"]]) == (0, lines)


@pytest.mark.parametrize("day", ["yesterday", "2026-13-01", ""])
def test_a_since_that_is_no_date_is_a_bad_argument(sessions: Sessions, capsys: pytest.CaptureFixture[str], day: str) -> None:
    sessions.add(ONE, user("No tool."))
    with pytest.raises(SystemExit) as stopped:
        run_citation_check_cli([ONE, "--quote", "No tool", "--since", day], session_folders=sessions.folders, run=no_program)
    printed = capsys.readouterr()
    assert (stopped.value.code, printed.out) == (2, "") and "--since" in printed.err
