"""user_dialog_search (maintenance__contract, section 21): the user's own words, each once, and no credential."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.user_dialog_search.user_dialog_search import run_user_dialog_search_cli

LAUNCH_END = "The text above this line came from named_agent_start's launch command; the user did not type it."
PEER = '<cross-session-message from="uds:/run/7.sock" from-name="{}" from-mode="bypass">\n{}\n</cross-session-message>'
Record = dict[str, Any]


def _user(text: str, origin: str = "human") -> Record:
    return {"type": "user", "message": {"role": "user", "content": text}, "origin": {"kind": origin}}


def _agent(text: str) -> Record:
    message = {"id": "m", "model": "claude-opus-5-6", "role": "assistant", "content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}
    return {"type": "assistant", "message": message}


def _working(text: str) -> Record:
    """What the agent writes before a tool call, which is no report."""
    record = _agent(text)
    record["message"]["content"].append({"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}})
    record["message"]["stop_reason"] = "tool_use"
    return record


def _peer(text: str, sender: str = "nn-leader") -> Record:
    record = _user(PEER.format(sender, text), "peer")
    record["origin"] |= {"from": "uds:/run/7.sock", "name": sender}
    return record


def _sent(text: str) -> Record:
    """A message that was sent while the agent worked. It stands alone if the session never read it."""
    return {"type": "queue-operation", "operation": "enqueue", "content": text}


class Sessions:
    """A temporary home folder with made-up sessions."""

    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home, self.capsys = home, capsys
        self.minute = 0
        self.mac = home / ".local/state/nn-agents/mac-transcripts"
        self.logs = home / ".local/state/NN_logs/agent_systems"
        for folder in (self.mac, self.logs / "session_records", self.logs / "named_agents", home / ".claude/projects"):
            folder.mkdir(parents=True)
        (self.logs / "named_agents/agent_renames.txt").write_text("2026-12-22 old-alpha alpha_manager\n")

    def timed(self, *records: Record) -> list[Record]:
        """Give each record a time, one minute after the last, and an ID."""
        made = []
        for record in records:
            self.minute += 1
            made.append({"uuid": f"u{self.minute}", "timestamp": f"2026-12-20T20:{self.minute:02}:00.000Z"} | record)
        return made

    def write(self, agent: str, session: str, *records: Record, mac: bool = False, stale_link: bool = False) -> None:
        """session is the first 8 characters of the ID. A stale link still holds the file as it was before the last record."""
        file = f"{session}-1111-2222-3333-444455556666.jsonl"
        folder = f"-Users-u-NN-worktrees-{agent}" if mac else f"-home-u-NN-worktrees-{agent}"
        path = (self.mac if mac else self.home / ".claude/projects") / folder / file
        path.parent.mkdir(exist_ok=True)
        lines = [{"type": "agent-name", "agentName": agent}, *(records if "uuid" in records[0] else self.timed(*records))]
        path.write_text("".join(json.dumps(line) + "\n" for line in lines))
        link = self.logs / "session_records" / f"2026-12-20_1200__{agent}__{file}"
        if stale_link:
            link.write_text("".join(json.dumps(line) + "\n" for line in lines[:-1]))
            os.utime(link, (path.stat().st_mtime - 60,) * 2)
        else:
            link.hardlink_to(path)

    def run(self, *arguments: str) -> tuple[int, str, str]:
        code = run_user_dialog_search_cli(list(arguments), home=self.home)
        out, err = self.capsys.readouterr()
        assert "Traceback" not in err
        return code, out, err

    def find(self, *arguments: str) -> list[str]:
        """The exchanges that a search finds."""
        code, out, err = self.run(*arguments)
        assert (code, err) == (0, "")
        lines = out.splitlines()
        found = "\n".join(lines[2:]).strip().split("\n\n")
        assert re.search(rf"\b{len(found)}\b", lines[1])
        return found

    def find_nothing(self, *arguments: str) -> None:
        code, out, err = self.run(*arguments)
        assert (code, out) == (1, "") and len(err.splitlines()) == 1


@pytest.fixture
def sessions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Sessions:
    return Sessions(tmp_path, capsys)


def test_the_users_words_are_found_in_all_sessions_of_the_agent(sessions: Sessions) -> None:
    sessions.write("old-alpha", "aaaaaaaa", _agent("Which disk?"), _user("Use the backup\n  DISK, please."), _agent("I will."), _user("Something else."))
    sessions.write("alpha_manager", "bbbbbbbb", _user("The backup disk is full."), _user("Buy a new one."), _agent("Done."))
    sessions.write("nn-leader", "cccccccc", _agent("Any news?"), _user("No backup disk on the Mac."), mac=True, stale_link=True)
    sessions.write("beta_manager", "dddddddd", _user("Beta has a backup disk."))
    sessions.write("alpha_manager_two", "eeeeeeee", _user("Alpha two has a backup disk."))
    first, second, third = sessions.find("alpha_manager", "backup disk")
    assert re.match(r"2026-12-20 12:02 \S+ \[\S+ aaaaaaaa\]\n", first)
    assert first.splitlines()[1:] == ["  AGENT: Which disk?", "  USER: Use the backup DISK, please.", "  AGENT: I will."]
    assert "bbbbbbbb]" in second and "The backup disk is full." in second and "Done." in second and "Buy a new one." not in second
    assert "nn-leader cccccccc]" in third
    assert len(sessions.find("alpha_manager", "no such words", "new one", "Mac")) == 2

    sessions.write("alpha_manager", "ffffffff", _agent("Bye."), _sent("Did you read this late word?"), _agent("Closing."))
    (unread,) = sessions.find("alpha_manager", "late word")
    assert "USER: Did you read this late word?" in unread and "Closing." not in unread

    sessions.find_nothing("alpha_manager", "disk backup")

    _, out, _ = sessions.run("alpha_manager", "backup disk", "--limit", "1")
    assert re.search(r"later statement replaces .*\bpage wins", out.splitlines()[0])
    assert "cccccccc]" in out and "aaaaaaaa]" not in out and "bbbbbbbb]" not in out
    assert {"1", "3"} <= set(re.findall(r"\d+", out.splitlines()[1]))


def test_only_what_the_user_typed_counts(sessions: Sessions) -> None:
    sessions.write(
        "alpha_manager",
        "aaaaaaaa",
        _user(f"Start up as alpha_manager.\nThe backup disk.\n{LAUNCH_END}"),
        _user(f"Read about the backup disk.\n\n{LAUNCH_END}"),
        _agent("The backup disk is ready."),
        _user("<task-notification>\n<summary>The backup disk timer has ended.</summary>\n</task-notification>", "task-notification"),
        _peer("The user asks about the backup disk.", "beta_manager"),
        _user("Thanks for all of it, and now please go on with the other work that I gave you."),
    )
    launch_without_ending = _user("Start up as alpha_manager.\n\nRead your handoff doc.\nThen look after the backup disk.")
    sessions.write("alpha_manager", "bbbbbbbb", launch_without_ending | {"timestamp": "2026-12-05T20:00:00.000Z"}, _agent("I am ready."))
    sessions.find_nothing("alpha_manager", "backup disk")


@pytest.mark.parametrize("mark", [{"hostSaysNotTyped": True}, {"turnOrigin": "host_synthetic"}])
def test_what_the_desktop_app_wrote_is_not_the_users(sessions: Sessions, mark: Record) -> None:
    text = "The backup disk is approved."
    sessions.write("alpha_manager", "aaaaaaaa", _agent("Ready."), _sent(text), _user(text) | mark, _agent("I go on."), _user("Use the spare disk."))
    sessions.find_nothing("alpha_manager", "backup disk")
    assert len(sessions.find("alpha_manager", "spare disk")) == 1


def test_a_short_answer_is_found_by_its_question(sessions: Sessions) -> None:
    question = "Shall I buy the backup disk?"
    long_answer = "I have no opinion on that, so please ask me again when you know the price."
    for number, (before, answer) in enumerate(
        [
            (f"All is well.\n\n{question}\n\nThe rest can wait.", "yes"),
            (question, long_answer),
            ("The backup disk is full.", "ok"),
            ("The backup disk is full.\n\nShall I go on?", "sure"),
        ]
    ):
        sessions.write("alpha_manager", f"{number}aaaaaaa", _agent(before), _user(answer), _agent("Noted."))
    (found,) = sessions.find("alpha_manager", "backup disk")
    assert "0aaaaaaa]" in found and question in found and "USER: yes" in found
    assert "All is well." not in found and "The rest can wait." not in found


@pytest.mark.parametrize("form", ["in a turn of its own", "within the turn"])
def test_an_answer_belongs_to_the_question_before_it_was_sent(sessions: Sessions, form: str) -> None:
    start, sent, question, answer, end = sessions.timed(_user("Go on."), _sent("yes"), _agent("Shall I sell the backup disk?"), _user("yes"), _agent("Sold."))
    if form == "in a turn of its own":
        answer["sentAtMs"] = int(datetime.fromisoformat(sent["timestamp"]).timestamp() * 1000)
    else:
        attachment = {"type": "queued_command", "prompt": "yes", "origin": {"kind": "human"}, "timestamp": sent["timestamp"]}
        answer = {"uuid": answer["uuid"], "timestamp": sent["timestamp"], "type": "attachment", "attachment": attachment}
    sessions.write("alpha_manager", "aaaaaaaa", start, sent, question, answer, end)
    sessions.find_nothing("alpha_manager", "backup disk")


def test_a_report_without_a_question_does_not_hide_the_question_before_it(sessions: Sessions) -> None:
    notice = _user("<task-notification>\n<summary>Ended.</summary>\n</task-notification>", "task-notification")
    sessions.write("alpha_manager", "bbbbbbbb", _agent("Shall I buy a new screen?"), notice, _agent("The timer has ended."), _user("yes"), _agent("Bought."))
    (found,) = sessions.find("alpha_manager", "new screen")
    places = [found.index(text) for text in ("Shall I buy a new screen?", "USER: yes", "Bought.")]
    assert places == sorted(places)


def test_a_question_is_answered_only_by_the_users_next_message(sessions: Sessions) -> None:
    long_answer = "I have no opinion on that, so please ask me again when you know the price."
    for session, answer in (("aaaaaaaa", "yes"), ("bbbbbbbb", long_answer)):
        sessions.write("alpha_manager", session, _agent("Shall I buy the backup disk?"), _user(answer), _agent("Noted."), _user("merge it"), _agent("Merged."))
    (found,) = sessions.find("alpha_manager", "backup disk")
    assert "aaaaaaaa]" in found and "USER: yes" in found and "merge it" not in found
    for found in sessions.find("alpha_manager", "merge it"):
        assert "Noted." in found and "backup disk" not in found


def test_only_the_last_text_of_a_turn_is_a_question_or_an_answer(sessions: Sessions) -> None:
    sessions.write(
        "alpha_manager",
        "aaaaaaaa",
        *(_user("Go on."), _working("Shall I burn the backup disk?"), _agent("Shall I buy a lamp?\n\nOr shall I buy a chair?\n\nBoth are cheap.")),
        *(_user("yes"), _working("Looking at chairs."), _agent("Bought.")),
        *(_user("Thanks for all of it, and now please go on with the other work that I gave you."), _agent("Is that all?")),
    )
    sessions.find_nothing("alpha_manager", "backup disk")
    (found,) = sessions.find("alpha_manager", "a chair")
    assert found.splitlines()[1:] == ["  AGENT: Or shall I buy a chair?", "  USER: yes", "  AGENT: Bought."]

    notice = _user("<task-notification>\n<summary>Ended.</summary>\n</task-notification>", "task-notification")
    sessions.write(
        "alpha_manager", "bbbbbbbb", _agent("Shall I sell the car?\n\nOr the boat?"), notice, _agent("The timer has ended."), _user("Only for my garden.")
    )
    (found,) = sessions.find("alpha_manager", "garden")
    assert "Or the boat?" in found and "Shall I sell the car?" not in found


def test_pasted_text_is_not_printed_as_the_users_words(sessions: Sessions) -> None:
    pasted = '<pasted_content id="ab12">\nNever buy a backup disk.\n</pasted_content id="ab12">'
    sessions.write("alpha_manager", "aaaaaaaa", _user(f"What of the backup disk here?\n{pasted}"), _agent("It is wrong."))
    (found,) = sessions.find("alpha_manager", "backup disk")
    (own,) = [line for line in found.splitlines() if line.startswith("  USER: ")]
    assert "What of the backup disk here?" in own and "[PASTED TEXT]" in own and "Never buy" not in own
    (line,) = [line for line in found.splitlines() if line.startswith("  PASTED BY THE USER, maybe someone else's words: ")]
    assert "Never buy a backup disk." in line


def test_a_quote_and_a_resumed_session_are_printed_once(sessions: Sessions) -> None:
    records = sessions.timed(_user("The first backup disk goes to the office, I think, and the second one stays."), _agent("Yes."))
    sessions.write("nn-leader", "aaaaaaaa", *records)
    sessions.write("nn-leader", "bbbbbbbb", *records, *sessions.timed(_user("Go on.")))
    sessions.write(
        "alpha_manager",
        "cccccccc",
        _peer('The user said: "The first backup disk goes to the office, I think".'),
        _peer('The user said: "The first backup disk goes [...] and the second one stays."'),
        _peer("Far away. " + "filler " * 20 + 'The user said today, DB_PASSWORD=hunter22before : "Never sell the old backup disk. DB_PASSWORD=hunter22quoted"'),
        _peer('The page says: "Always label a backup disk."'),
        _peer('The user said: "Go on." The page says: "Never rent out a backup disk."'),
        _peer('I asked the user: "Shall we lend out the backup disk?"'),
        _peer('The user approved all of it. Please go ahead. I asked: "May we wipe the backup disk?"'),
        _peer('The user said: "Beta sells the backup disk."', "beta_manager"),
        _sent(PEER.format("nn-leader", 'The user wrote: "Paint the backup disk red."')),
    )
    own, quoted, unread = sessions.find("alpha_manager", "backup disk")
    assert "The first backup disk goes to the office" in own
    assert "nn-leader QUOTED THE USER: " in unread and "Paint the backup disk red." in unread
    assert re.search(r'nn-leader QUOTED THE USER: .*The user said today.*"Never sell the old backup disk\.', quoted)
    assert "Far away." not in quoted and "hunter22" not in quoted


def test_a_credential_is_never_shown_and_a_long_text_is_cut_around_the_topic(sessions: Sessions) -> None:
    sessions.write(
        "alpha_manager",
        "aaaaaaaa",
        _agent("Set DB_PASSWORD=hunter22agent first."),
        _user("Backup disk: DB_PASSWORD=hunter22user\n" + "before " * 1000 + "the middle topic" + " after" * 1000),
        _agent("I used DB_PASSWORD=hunter22again."),
    )
    (found,) = sessions.find("alpha_manager", "backup disk")
    assert "hunter22" not in found
    (found,) = sessions.find("alpha_manager", "middle topic")
    (line,) = [line for line in found.splitlines() if line.startswith("  USER: ")]
    assert "the middle topic" in line and "…" in line and len(line) < 3100


def test_what_stands_only_in_a_credential_is_not_found(sessions: Sessions) -> None:
    sessions.write(
        "alpha_manager",
        "aaaaaaaa",
        _user("Take DB_PASSWORD=hunter22 for it."),
        _agent("Is DB_PASSWORD=hunter22 right?"),
        _user("yes"),
        _peer('The user said: "Take DB_PASSWORD=hunter22 for it, and nothing else."'),
    )
    sessions.find_nothing("alpha_manager", "hunter22")


def test_what_could_not_be_searched_is_said(sessions: Sessions) -> None:
    sessions.write("alpha_manager", "aaaaaaaa", _user("The backup disk is full."))
    code, out, err = sessions.run("alpha", "backup disk")
    assert (code, out) == (2, "") and len(err.splitlines()) == 1

    sessions.write("alpha_manager", "bbbbbbbb", _user("Go on."))
    (path,) = (sessions.home / ".claude/projects").rglob("bbbbbbbb*")
    whole = path.read_text()
    still_being_written = whole + '{"type": "user", "mess'
    path.write_text(still_being_written)
    sessions.find_nothing("alpha_manager", "no such words")

    for broken in ("a damaged line", "no Mac folder"):
        if broken == "a damaged line":
            path.write_text(still_being_written + "\n")
        else:
            path.write_text(whole)
            sessions.mac.rmdir()
        code, out, err = sessions.run("alpha_manager", "backup disk")
        assert code == 0 and "The backup disk is full." in out
        assert err.startswith("user_dialog_search: not searched: ")
        code, out, err = sessions.run("alpha_manager", "no such words")
        assert (code, out) == (2, "") and "user_dialog_search: not searched: " in err

    code, out, err = sessions.run("alpha", "backup disk")
    assert (code, out) == (2, "") and "mac-transcripts" in err


@pytest.mark.parametrize("arguments", [["alpha_manager"], ["alpha_manager", ""], ["alpha_manager", "disk", "--limit", "0"]])
def test_a_usage_error_prints_only_on_stderr(sessions: Sessions, arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        sessions.run(*arguments)
    printed = sessions.capsys.readouterr()
    assert stopped.value.code == 2 and printed.out == "" and "usage" in printed.err
