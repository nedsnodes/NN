"""user_dialog_search (maintenance__contract, section 21): the user's own words, each once, and no credential."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.user_dialog_search.user_dialog_search import run_user_dialog_search_cli

RULE = "A later statement replaces an earlier one, and the current page wins over both, unless the user said something newer than the page."
LAUNCH_END = "The text above this line came from named_agent_start's launch command; the user did not type it."
PEER = '<cross-session-message from="uds:/run/7.sock" from-name="{}" from-mode="bypass">\n{}\n</cross-session-message>'
Record = dict[str, Any]


def _user(text: str, origin: str = "human") -> Record:
    return {"type": "user", "message": {"role": "user", "content": text}, "origin": {"kind": origin}}


def _agent(text: str) -> Record:
    message = {"id": "m", "model": "claude-opus-5-6", "role": "assistant", "content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}
    return {"type": "assistant", "message": message}


def _peer(text: str, sender: str = "nn-leader") -> Record:
    record = _user(PEER.format(sender, text), "peer")
    record["origin"] |= {"from": "uds:/run/7.sock", "name": sender}
    return record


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

    def write(self, agent: str, session: str, *records: Record, mac: bool = False) -> None:
        """session is the first 8 characters of the ID."""
        file = f"{session}-1111-2222-3333-444455556666.jsonl"
        folder = f"-Users-u-NN-worktrees-{agent}" if mac else f"-home-u-NN-worktrees-{agent}"
        path = (self.mac if mac else self.home / ".claude/projects") / folder / file
        path.parent.mkdir(exist_ok=True)
        lines = [{"type": "agent-name", "agentName": agent}, *(records if "uuid" in records[0] else self.timed(*records))]
        path.write_text("".join(json.dumps(line) + "\n" for line in lines))
        (self.logs / "session_records" / f"2026-12-20_1200__{agent}__{file}").hardlink_to(path)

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
        assert lines[0] == RULE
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
    sessions.write("nn-leader", "cccccccc", _user("No backup disk on the Mac."), _agent("Right."), mac=True)
    sessions.write("beta_manager", "dddddddd", _user("Beta has a backup disk."))
    sessions.write("alpha_manager_two", "eeeeeeee", _user("Alpha two has a backup disk."))
    first, second, third = sessions.find("alpha_manager", "backup disk")
    assert re.match(r"2026-12-20 12:02 \S+ \[\S+ aaaaaaaa\]\n", first)
    assert first.splitlines()[1:] == ["  AGENT: Which disk?", "  USER: Use the backup DISK, please.", "  AGENT: I will."]
    assert "bbbbbbbb]" in second and "The backup disk is full." in second and "Buy a new one." in second and "Done." in second
    assert "nn-leader cccccccc]" in third
    assert len(sessions.find("alpha_manager", "no such words", "new one", "Mac")) == 2

    sessions.write("alpha_manager", "ffffffff", _agent("Bye."), {"type": "queue-operation", "operation": "enqueue", "content": "Did you read this late word?"})
    (unread,) = sessions.find("alpha_manager", "late word")
    assert "USER: Did you read this late word?" in unread

    sessions.find_nothing("alpha_manager", "disk backup")

    _, out, _ = sessions.run("alpha_manager", "backup disk", "--limit", "1")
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
    sessions.find_nothing("alpha_manager", "backup disk")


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


def test_a_quote_and_a_resumed_session_are_printed_once(sessions: Sessions) -> None:
    records = sessions.timed(_user("The first backup disk goes to the office, I think, and the second one stays."), _agent("Yes."))
    sessions.write("nn-leader", "aaaaaaaa", *records)
    sessions.write("nn-leader", "bbbbbbbb", *records, *sessions.timed(_user("Go on.")))
    sessions.write(
        "alpha_manager",
        "cccccccc",
        _peer('The user said: "The first backup disk goes to the office, I think".'),
        _peer('The user said: "The first backup disk goes [...] and the second one stays."'),
        _peer('The user said today: "Never sell the old backup disk. DB_PASSWORD=hunter22quoted"'),
        _peer('My own rule is: "Always label a backup disk."'),
        _peer('The user said: "Beta sells the backup disk."', "beta_manager"),
    )
    own, quoted = sessions.find("alpha_manager", "backup disk")
    assert "The first backup disk goes to the office" in own
    assert "nn-leader QUOTED: " in quoted and "Never sell the old backup disk." in quoted and "hunter22" not in quoted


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


def test_what_could_not_be_searched_is_said(sessions: Sessions) -> None:
    sessions.write("alpha_manager", "aaaaaaaa", _user("The backup disk is full."))
    code, out, err = sessions.run("alpha", "backup disk")
    assert (code, out) == (2, "") and len(err.splitlines()) == 1
    sessions.mac.rmdir()
    code, out, err = sessions.run("alpha_manager", "backup disk")
    assert code == 0 and "The backup disk is full." in out
    assert err.startswith("user_dialog_search: not searched: ")


@pytest.mark.parametrize("arguments", [["alpha_manager"], ["alpha_manager", ""], ["alpha_manager", "disk", "--limit", "0"]])
def test_a_usage_error_prints_only_on_stderr(sessions: Sessions, arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        sessions.run(*arguments)
    printed = sessions.capsys.readouterr()
    assert stopped.value.code == 2 and printed.out == "" and "usage" in printed.err
