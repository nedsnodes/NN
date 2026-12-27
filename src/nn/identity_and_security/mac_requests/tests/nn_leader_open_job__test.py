"""Tests the job that opens nn-leader on the Mac (contract, section 4.3), with a temporary HOME and fakes for ps, tmux, named_agent_start and the clock."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_start import build_named_agent_start_parser
from nn.identity_and_security.mac_requests.nn_leader_open_job import run_nn_leader_open_job
from nn.identity_and_security.mac_requests.tests.mac_request_fakes__common import Mac, who_is_to_be_told

NOON = datetime(2027, 1, 15, 12, tzinfo=UTC)
CLAUDE = "/opt/homebrew/bin/claude --remote-control"
SESSION = "session_01MadeUp"
STARTED = 9001  # the process that named_agent_start starts


class LeaderMac:
    """A made-up Mac: its sessions, processes, tmux sessions and clock. A start makes the new session's record after a delay."""

    def __init__(self, home: Path, capsys: pytest.CaptureFixture):
        self.home = home
        self.capsys = capsys
        self.worktree = home / "NN-worktrees" / "nn-leader"
        self.sessions = home / ".claude" / "sessions"
        self.transcripts = home / ".claude" / "projects" / re.sub("[^A-Za-z0-9]", "-", str(self.worktree))
        self.answers = home / ".local" / "state" / "nn-agents" / "nn-leader-open.jsonl"
        for folder in (self.worktree, home / "NN", self.sessions):
            folder.mkdir(parents=True)
        self.time = NOON
        self.commands = {}  # process number: its command
        self.tmux_sessions = set()
        self.failures = {}  # "ps", "tmux" or "start": an exit code, or an exception to raise
        self.starts = []  # (arguments after named_agent_start, folder)
        self.not_understood = []
        self.later = []  # (time, what happens then)
        self.on_start: Callable[[], None] = lambda: self.after(3, lambda: self.add_session(STARTED, bridgeSessionId=SESSION))

    def after(self, seconds: float, action: Callable[[], None]) -> None:
        self.later.append((self.time + timedelta(seconds=seconds), action))

    def add_session(self, number: int, command: str | None = CLAUDE, text: str | None = None, **changes) -> Path:
        """A record of nn-leader's session, unless CHANGES or TEXT say otherwise. COMMAND None: the process has ended."""
        record = {"pid": number, "cwd": str(self.worktree), **changes}
        path = self.sessions / f"{number}.json"
        path.write_text(json.dumps({name: value for name, value in record.items() if value is not None}) if text is None else text, encoding="utf-8")
        if command:
            self.commands[number] = command
        return path

    def now(self) -> datetime:
        return self.time

    def sleep(self, seconds: float) -> None:
        assert seconds > 0
        self.time += timedelta(seconds=seconds)
        due, self.later = [action for when, action in self.later if when <= self.time], [item for item in self.later if item[0] > self.time]
        for action in due:
            action()

    def run(self, arguments, **options) -> subprocess.CompletedProcess:
        arguments = [str(argument) for argument in arguments]
        start = next((index for index, argument in enumerate(arguments) if argument.split(".")[-1] == "named_agent_start"), None)
        stdout = ""
        if start is not None:
            kind, code = "start", 0
            if not isinstance(self.failures.get("start"), FileNotFoundError):  # then nothing ran
                assert options["timeout"] == 75
                self.starts.append((arguments[start + 1 :], str(options.get("cwd"))))
        elif arguments[:4] == ["/bin/ps", "-o", "command=", "-p"] and len(arguments) == 5 and arguments[4].isdigit():
            kind, stdout = "ps", self.commands.get(int(arguments[4]), "")
            code, stdout = (0, stdout + "\n") if stdout else (1, "")
        elif Path(arguments[0]).name == "tmux" and arguments[1:3] == ["has-session", "-t"] and arguments[3:4] and arguments[3].startswith("="):
            kind, code = "tmux", 0 if arguments[3][1:] in self.tmux_sessions else 1
        else:
            self.not_understood.append(arguments)
            raise FileNotFoundError(arguments[0])
        failure = self.failures.get(kind)
        if isinstance(failure, Exception):
            raise failure
        if failure:
            code, stdout = failure, ""
        elif kind == "start":
            self.on_start()
        text = options.get("text") or options.get("encoding") or options.get("universal_newlines")
        return subprocess.CompletedProcess(arguments, code, stdout=stdout if text else stdout.encode(), stderr="" if text else b"")

    def job(self) -> tuple[int, dict]:
        """The exit code and the answer, once the answer, its line in the file and the exit code are found to agree."""
        before = self.answers.read_bytes() if self.answers.exists() else b""
        starts, began = len(self.starts), self.time
        self.capsys.readouterr()
        code = run_nn_leader_open_job(home=self.home, run=self.run, now=self.now, sleep=self.sleep)
        assert self.not_understood == [], "the fakes don't know this call, so the test shows nothing about the job"
        (line,) = self.capsys.readouterr().out.splitlines()
        assert self.answers.read_bytes() == before + f"{line}\n".encode()
        answer = json.loads(line)
        assert answer.keys() >= {"output_state", "bridge_session_id", "reasons", "start_tried", "time"}
        assert (code == 0) == (answer["output_state"] in ("opened", "already_open"))
        assert code in (0, 1, 2)
        assert answer["start_tried"] is (len(self.starts) > starts)
        assert len(self.starts) <= starts + 1
        moment = datetime.fromisoformat(answer["time"])
        assert moment.utcoffset() == timedelta(0)
        assert began - timedelta(seconds=1) <= moment <= self.time
        if code:
            assert answer["reasons"] and answer["bridge_session_id"] == ""
        return code, answer


@pytest.fixture
def leader_mac(tmp_path: Path, capsys: pytest.CaptureFixture) -> LeaderMac:
    return LeaderMac(tmp_path / "home_1.2 é", capsys)  # characters that become - in the name of the transcripts' folder


def assert_already_open(leader_mac: LeaderMac, session: str = "") -> None:
    code, answer = leader_mac.job()
    assert (code, answer["output_state"], answer["bridge_session_id"]) == (0, "already_open", session)
    assert leader_mac.starts == []


def assert_opened(leader_mac: LeaderMac, session: str = SESSION) -> None:
    code, answer = leader_mac.job()
    assert (code, answer["output_state"], answer["bridge_session_id"]) == (0, "opened", session)
    assert len(leader_mac.starts) == 1


def assert_starts_nothing(leader_mac: LeaderMac) -> None:
    code, answer = leader_mac.job()
    assert (code, answer["output_state"], leader_mac.starts) == (2, "not_opened", [])


# When nn-leader is open


@pytest.mark.parametrize("command", [CLAUDE, "/Applications/Claude.app/Contents/MacOS/Claude", "node /usr/lib/CLAUDE/cli.js"])
@pytest.mark.parametrize("session", [SESSION, None], ids=["with a session ID", "without one"])
def test_a_running_session_in_its_worktree_is_open(leader_mac: LeaderMac, command: str, session: str | None) -> None:
    leader_mac.add_session(101, command, bridgeSessionId=session)
    assert_already_open(leader_mac, session or "")


def test_a_running_session_below_its_worktree_is_open(leader_mac: LeaderMac) -> None:
    leader_mac.add_session(101, cwd=str(leader_mac.worktree / "src" / "nn"))
    assert_already_open(leader_mac)


def test_a_running_session_with_its_name_is_open_in_any_folder(leader_mac: LeaderMac) -> None:
    leader_mac.add_session(101, cwd="/somewhere/else", name="nn-leader", bridgeSessionId=SESSION)
    assert_already_open(leader_mac, SESSION)


@pytest.mark.parametrize("name", ["nn-leader", "nn-leader-park"])
def test_a_tmux_session_with_its_name_is_open(leader_mac: LeaderMac, name: str) -> None:
    leader_mac.tmux_sessions.add(name)
    assert_already_open(leader_mac)


@pytest.mark.parametrize("with_id", [101, 102, 103])
def test_of_several_records_one_with_a_session_id_is_used(leader_mac: LeaderMac, with_id: int) -> None:
    for number in (101, 102, 103):
        leader_mac.add_session(number, bridgeSessionId=SESSION if number == with_id else None)
    assert_already_open(leader_mac, SESSION)


def test_a_record_of_an_ended_session_does_not_give_the_session_id(leader_mac: LeaderMac) -> None:
    leader_mac.add_session(101, command=None, bridgeSessionId="session_ENDED")
    leader_mac.add_session(102, bridgeSessionId=SESSION)
    assert_already_open(leader_mac, SESSION)


@pytest.mark.parametrize(
    ("started_at", "newest"),
    [
        ({101: 1_798_000_000_000, 102: 1_798_000_000_001}, 102),
        ({101: 1_798_000_000_001, 102: 1_798_000_000_000}, 101),
        ({102: 1_798_000_000_002, 101: 1_798_000_000_001, 103: 1_798_000_000_000}, 102),
        ({101: 999_999_999_999, 102: 1_000_000_000_000}, 102),
        ({101: None, 102: 1_798_000_000_000}, 102),
        ({101: 1_798_000_000_000, 102: None}, 101),
    ],
    ids=["higher number", "lower number", "middle number, written first", "one more digit", "lower number has no time", "higher number has no time"],
)
def test_of_several_sessions_with_an_id_the_one_that_started_last_is_used(leader_mac: LeaderMac, started_at: dict[int, int | None], newest: int) -> None:
    for number, time in started_at.items():
        leader_mac.add_session(number, startedAt=time, bridgeSessionId=f"session_{number}")
    assert_already_open(leader_mac, f"session_{newest}")


@pytest.mark.parametrize(
    "changes",
    [{"bridgeSessionId": None}, {"command": None}, {"cwd": "/somewhere/else"}],
    ids=["no session ID", "its process has ended", "another agent's"],
)
@pytest.mark.parametrize("number", [100, 102])
def test_a_newer_session_that_does_not_count_is_not_used(leader_mac: LeaderMac, number: int, changes: dict) -> None:
    leader_mac.add_session(101, startedAt=1_798_000_000_000, bridgeSessionId=SESSION)
    leader_mac.add_session(number, **{"startedAt": 1_798_000_000_001, "bridgeSessionId": "session_WRONG", **changes})
    assert_already_open(leader_mac, SESSION)


def test_asking_again_starts_no_second_leader(leader_mac: LeaderMac) -> None:
    assert_opened(leader_mac)
    code, answer = leader_mac.job()
    assert (code, answer["output_state"], answer["bridge_session_id"]) == (0, "already_open", SESSION)
    assert len(leader_mac.starts) == 1


# When it can't be told


UNREADABLE = {
    "not JSON": {"text": '{"pid": 101, "cw'},
    "empty": {"text": ""},
    "a list": {"text": "[]"},
    "no cwd": {"cwd": None},
    "not text": {},
    "no permission": {},
}


def add_unreadable(leader_mac: LeaderMac, kind: str, command: str | None = CLAUDE) -> None:
    path = leader_mac.add_session(101, command, **UNREADABLE[kind])
    if kind == "not text":
        path.write_bytes(b"\xff\xfe\x00")
    elif kind == "no permission":
        path.chmod(0o000)


@pytest.mark.parametrize("kind", UNREADABLE)
def test_an_unreadable_record_of_a_running_claude_starts_nothing(leader_mac: LeaderMac, kind: str) -> None:
    add_unreadable(leader_mac, kind)
    assert_starts_nothing(leader_mac)


@pytest.mark.parametrize("kind", ["not JSON", "no cwd"])
@pytest.mark.parametrize("sign", ["its own name", "another record", "a tmux session"])
def test_an_unreadable_record_comes_before_every_sign_that_the_leader_is_open(leader_mac: LeaderMac, kind: str, sign: str) -> None:
    if sign == "another record":
        leader_mac.add_session(100, bridgeSessionId=SESSION)
        leader_mac.add_session(102, bridgeSessionId=SESSION)
    elif sign == "a tmux session":
        leader_mac.tmux_sessions.add("nn-leader")
    record = {"name": "nn-leader", "bridgeSessionId": SESSION} if sign == "its own name" else {}
    if kind == "not JSON":
        leader_mac.add_session(101, text=json.dumps({"cwd": str(leader_mac.worktree), **record})[:-1])
    else:
        leader_mac.add_session(101, cwd=None, **record)
    assert_starts_nothing(leader_mac)


@pytest.mark.parametrize("kind", UNREADABLE)
def test_an_unreadable_record_of_an_ended_process_is_ignored(leader_mac: LeaderMac, kind: str) -> None:
    add_unreadable(leader_mac, kind, command=None)
    assert_opened(leader_mac)


@pytest.mark.parametrize("tmux_sessions", [set(), {"nn-leader"}], ids=["alone", "with a tmux session"])
def test_an_unreadable_folder_of_records_starts_nothing(leader_mac: LeaderMac, tmux_sessions: set[str]) -> None:
    leader_mac.add_session(101, bridgeSessionId=SESSION)
    leader_mac.tmux_sessions |= tmux_sessions
    leader_mac.on_start = lambda: None
    leader_mac.sessions.chmod(0o000)
    try:
        assert_starts_nothing(leader_mac)
    finally:
        leader_mac.sessions.chmod(0o700)


@pytest.mark.parametrize("failure", [FileNotFoundError("no such program"), subprocess.TimeoutExpired(["x"], 5)], ids=["missing", "timeout"])
@pytest.mark.parametrize("program", ["ps", "tmux"])
def test_a_check_that_cannot_run_starts_nothing(leader_mac: LeaderMac, program: str, failure: Exception) -> None:
    leader_mac.add_session(101, cwd="/somewhere/else")
    leader_mac.failures[program] = failure
    assert_starts_nothing(leader_mac)


# When nn-leader is closed


LOOKALIKES = {
    "its process has ended": {"command": None},
    "its number is another program's now": {"command": "/usr/bin/vim notes"},
    "a folder with a longer name": {"cwd": "/WORKTREE-2"},
    "the folder above": {"cwd": "/WORKTREE/.."},
    "a longer agent name": {"cwd": "/somewhere", "name": "nn-leader-2"},
}


@pytest.mark.parametrize("what", LOOKALIKES)
def test_what_only_looks_like_the_leader_does_not_count(leader_mac: LeaderMac, what: str) -> None:
    changes = dict(LOOKALIKES[what])
    if what == "the folder above":
        changes["cwd"] = str(leader_mac.worktree.parent)
    elif "cwd" in changes:
        changes["cwd"] = changes["cwd"].replace("/WORKTREE", str(leader_mac.worktree))
    leader_mac.add_session(101, **changes, bridgeSessionId="session_WRONG")
    leader_mac.tmux_sessions |= {"nn-leader-2", "nn"}
    assert_opened(leader_mac)


@pytest.mark.parametrize("missing", ["records", "folder"])
def test_with_no_records_it_is_opened(leader_mac: LeaderMac, missing: str) -> None:
    if missing == "folder":
        leader_mac.sessions.rmdir()
        make = leader_mac.on_start
        leader_mac.on_start = lambda: (leader_mac.sessions.mkdir(), make())
    assert_opened(leader_mac)


def test_with_no_transcript_it_starts_fresh_in_the_repository(leader_mac: LeaderMac) -> None:
    assert_opened(leader_mac)
    [(arguments, folder)] = leader_mac.starts
    assert (arguments, folder) == (["nn-leader", "nn-claude", "--fresh"], str(leader_mac.home / "NN"))


def test_it_goes_on_from_the_newest_transcript(leader_mac: LeaderMac) -> None:
    """The newest is neither first nor last by name, and newer files that aren't its transcripts are passed over."""
    leader_mac.transcripts.mkdir(parents=True)
    other = leader_mac.transcripts.parent / "-another-project"
    (leader_mac.transcripts / "subagents").mkdir()
    other.mkdir()
    ages = {"a.jsonl": 30, "b.jsonl": 10, "c.jsonl": 20, "subagents/d.jsonl": 5, "e.txt": 5, "../-another-project/f.jsonl": 5}
    for name, minutes in ages.items():
        path = leader_mac.transcripts / name
        path.write_text("{}\n")
        moment = (NOON - timedelta(minutes=minutes)).timestamp()
        os.utime(path, (moment, moment))
    assert_opened(leader_mac)
    [(arguments, folder)] = leader_mac.starts
    assert arguments == ["nn-leader", "nn-claude", "--previous_transcript", str(leader_mac.transcripts / "b.jsonl")]
    assert folder == str(leader_mac.home / "NN")


def transcript_line(entrypoint: str | None = None, content: object = "Hello", kind: str = "user") -> dict:
    line = {"type": kind, "message": {"role": kind, "content": content}}
    return line if entrypoint is None else {**line, "entrypoint": entrypoint}


BEFORE_THE_FIRST_ENTRYPOINT = [{"type": "mode", "mode": "normal"}, {"type": "queue-operation", "operation": "enqueue", "content": "Hello"}]
HEADLESS_TEXT = '"entrypoint":"sdk-cli" "entrypoint": "sdk-cli"'
HEADLESS_TOOL_CALL = [{"type": "tool_use", "id": "toolu_1", "name": "Example", "input": {"entrypoint": "sdk-cli"}}]
HEADLESS = {
    "on its first line": [transcript_line("sdk-cli")],
    "after lines without an entrypoint": [*BEFORE_THE_FIRST_ENTRYPOINT, transcript_line("sdk-cli")],
    "opened by a person later": [transcript_line("sdk-cli"), transcript_line("cli")],
}
NOT_HEADLESS = {
    "in a terminal": [*BEFORE_THE_FIRST_ENTRYPOINT, transcript_line("cli")],
    "in the desktop app": [*BEFORE_THE_FIRST_ENTRYPOINT, transcript_line("claude-desktop")],
    "gone on with by a program": [transcript_line("cli"), transcript_line("sdk-cli")],
    "with the text in a message": [
        {"type": "queue-operation", "operation": "enqueue", "content": HEADLESS_TEXT},
        transcript_line("cli", HEADLESS_TEXT),
    ],
    "with the field inside a message": [transcript_line("cli", HEADLESS_TOOL_CALL, "assistant")],
}


def add_transcript(leader_mac: LeaderMac, name: str, lines: list[dict], minutes: int) -> Path:
    """A transcript that was last written MINUTES before noon, in the compact JSON that Claude Code writes."""
    leader_mac.transcripts.mkdir(parents=True, exist_ok=True)
    path = leader_mac.transcripts / name
    path.write_text("".join(json.dumps(line, separators=(",", ":")) + "\n" for line in lines), encoding="utf-8")
    moment = (NOON - timedelta(minutes=minutes)).timestamp()
    os.utime(path, (moment, moment))
    return path


@pytest.mark.parametrize("kind", HEADLESS)
def test_it_passes_over_the_transcript_of_a_session_that_a_program_started(leader_mac: LeaderMac, kind: str) -> None:
    add_transcript(leader_mac, "a.jsonl", NOT_HEADLESS["in a terminal"], minutes=30)
    expected = add_transcript(leader_mac, "b.jsonl", NOT_HEADLESS["in a terminal"], minutes=20)
    add_transcript(leader_mac, "c.jsonl", HEADLESS[kind], minutes=10)
    assert_opened(leader_mac)
    [(arguments, _)] = leader_mac.starts
    assert arguments == ["nn-leader", "nn-claude", "--previous_transcript", str(expected)]


@pytest.mark.parametrize("kind", NOT_HEADLESS)
def test_it_goes_on_from_a_session_that_a_person_started(leader_mac: LeaderMac, kind: str) -> None:
    add_transcript(leader_mac, "a.jsonl", NOT_HEADLESS["in a terminal"], minutes=20)
    expected = add_transcript(leader_mac, "b.jsonl", NOT_HEADLESS[kind], minutes=10)
    assert_opened(leader_mac)
    [(arguments, _)] = leader_mac.starts
    assert arguments == ["nn-leader", "nn-claude", "--previous_transcript", str(expected)]


@pytest.mark.parametrize("kind", ["no entrypoint", "empty", "not JSON", "not text", "no permission"])
def test_a_transcript_that_does_not_show_who_started_it_counts(leader_mac: LeaderMac, kind: str) -> None:
    add_transcript(leader_mac, "a.jsonl", NOT_HEADLESS["in a terminal"], minutes=20)
    expected = add_transcript(leader_mac, "b.jsonl", [*BEFORE_THE_FIRST_ENTRYPOINT, transcript_line()], minutes=10)
    if kind == "no permission":
        expected.chmod(0o000)
    elif kind != "no entrypoint":
        expected.write_bytes({"empty": b"", "not JSON": b'{"type": "us', "not text": b"\xff\xfe\x00"}[kind])
        moment = (NOON - timedelta(minutes=10)).timestamp()
        os.utime(expected, (moment, moment))
    assert_opened(leader_mac)
    [(arguments, _)] = leader_mac.starts
    assert arguments == ["nn-leader", "nn-claude", "--previous_transcript", str(expected)]


def test_with_only_transcripts_of_sessions_that_programs_started_it_starts_fresh(leader_mac: LeaderMac) -> None:
    for minutes, lines in enumerate(HEADLESS.values(), start=1):
        add_transcript(leader_mac, f"{minutes}.jsonl", lines, minutes)
    assert_opened(leader_mac)
    [(arguments, _)] = leader_mac.starts
    assert arguments == ["nn-leader", "nn-claude", "--fresh"]


@pytest.mark.parametrize("has_transcript", [True, False])
def test_named_agent_start_accepts_the_command(leader_mac: LeaderMac, has_transcript: bool) -> None:
    transcript = leader_mac.transcripts / "a.jsonl"
    if has_transcript:
        leader_mac.transcripts.mkdir(parents=True)
        transcript.write_text("{}\n")
    assert_opened(leader_mac)
    [(arguments, _)] = leader_mac.starts
    parsed = build_named_agent_start_parser().parse_args(arguments)
    assert (parsed.name, parsed.account) == ("nn-leader", "nn-claude")
    assert (str(parsed.previous_transcript), parsed.fresh) == ((str(transcript), False) if has_transcript else ("None", True))


# Waiting for the new session


def test_it_waits_for_the_session_id_that_comes_after_the_record(leader_mac: LeaderMac) -> None:
    def start() -> None:
        leader_mac.after(10, lambda: leader_mac.add_session(STARTED))
        leader_mac.after(32, lambda: leader_mac.add_session(STARTED, bridgeSessionId=SESSION))

    leader_mac.on_start = start
    assert_opened(leader_mac)


@pytest.mark.parametrize("text", ["", '{"pid": 9001, "cw', "{}"], ids=["empty", "half", "no cwd"])
def test_a_record_that_is_still_being_written_does_not_end_the_wait(leader_mac: LeaderMac, text: str) -> None:
    def start() -> None:
        leader_mac.after(1, lambda: leader_mac.add_session(STARTED, text=text))
        leader_mac.after(15, lambda: leader_mac.add_session(STARTED, bridgeSessionId=SESSION))

    leader_mac.on_start = start
    assert_opened(leader_mac)


def test_a_new_session_without_an_id_is_opened(leader_mac: LeaderMac) -> None:
    leader_mac.on_start = lambda: leader_mac.after(3, lambda: leader_mac.add_session(STARTED))
    assert_opened(leader_mac, session="")


@pytest.mark.parametrize("record", ["none", "too late", "another agent's"])
def test_a_start_without_a_record_in_time_is_not_opened(leader_mac: LeaderMac, record: str) -> None:
    if record == "too late":
        leader_mac.on_start = lambda: leader_mac.after(55, lambda: leader_mac.add_session(STARTED, bridgeSessionId=SESSION))
    elif record == "another agent's":
        leader_mac.on_start = lambda: leader_mac.after(3, lambda: leader_mac.add_session(STARTED, cwd="/somewhere/else", bridgeSessionId=SESSION))
    else:
        leader_mac.on_start = lambda: None
    code, answer = leader_mac.job()
    assert (code, answer["output_state"], answer["start_tried"]) == (2, "not_opened", True)
    assert timedelta(seconds=35) <= leader_mac.time - NOON <= timedelta(seconds=50)


def test_a_start_that_only_made_its_tmux_session_is_not_opened_but_open_for_the_next_request(leader_mac: LeaderMac) -> None:
    leader_mac.on_start = lambda: leader_mac.tmux_sessions.add("nn-leader")
    code, answer = leader_mac.job()
    assert (code, answer["output_state"], answer["start_tried"]) == (2, "not_opened", True)
    code, answer = leader_mac.job()
    assert (code, answer["output_state"], len(leader_mac.starts)) == (0, "already_open", 1)


@pytest.mark.parametrize("what", [*UNREADABLE, "ps is missing", "ps takes too long"])
def test_a_new_record_that_cannot_be_told_is_no_record(leader_mac: LeaderMac, what: str) -> None:
    def start() -> None:
        if what in UNREADABLE:
            add_unreadable(leader_mac, what)
        else:
            leader_mac.add_session(STARTED, bridgeSessionId=SESSION)
            leader_mac.failures["ps"] = FileNotFoundError("ps") if what == "ps is missing" else subprocess.TimeoutExpired(["ps"], 5)

    leader_mac.on_start = start
    code, answer = leader_mac.job()
    assert (code, answer["output_state"], answer["start_tried"]) == (2, "not_opened", True)


START_FAILURES = [1, FileNotFoundError("uv"), subprocess.TimeoutExpired(["uv"], 60)]


@pytest.mark.parametrize("failure", START_FAILURES, ids=["exit 1", "missing", "timeout"])
def test_a_start_that_fails_is_not_opened_and_not_tried_twice(leader_mac: LeaderMac, failure) -> None:
    leader_mac.failures["start"] = failure
    code, answer = leader_mac.job()
    assert (code, answer["output_state"]) == (2, "not_opened")
    assert leader_mac.time - NOON < timedelta(seconds=5)  # it doesn't wait for a record
    assert len(leader_mac.starts) == (0 if isinstance(failure, FileNotFoundError) else 1)


# At most 3 tries within an hour


def close_leader(leader_mac: LeaderMac) -> None:
    leader_mac.commands.clear()


@pytest.mark.parametrize("failure", [1, subprocess.TimeoutExpired(["uv"], 75), None], ids=["failed starts", "starts that take too long", "good starts"])
def test_after_3_tries_within_an_hour_it_starts_nothing(leader_mac: LeaderMac, failure: int | Exception | None) -> None:
    if failure:
        leader_mac.failures["start"] = failure
    for minutes in (0, 20, 40):
        leader_mac.time = NOON + timedelta(minutes=minutes)
        assert leader_mac.job()[0] == (2 if failure else 0)
        close_leader(leader_mac)
    assert len(leader_mac.starts) == 3
    leader_mac.failures.clear()

    leader_mac.time = NOON + timedelta(minutes=58)
    code, answer = leader_mac.job()
    assert (code, answer["output_state"], len(leader_mac.starts)) == (1, "not_opened", 3)
    reasons = " ".join(answer["reasons"]).replace(str(leader_mac.home), "")
    assert "nn-leader-open.jsonl" in reasons
    assert re.search(r"\b(3|three)\b", reasons) and "tried" in reasons
    assert "was started" not in reasons  # a try may have failed
    assert who_is_to_be_told(reasons) == []

    leader_mac.time = NOON + timedelta(minutes=63)
    code, answer = leader_mac.job()
    assert (code, answer["output_state"], len(leader_mac.starts)) == (0, "opened", 4)


def run_with_a_file_of_answers(leader_mac: LeaderMac, mode: int | None) -> int:
    """The exit code when the file has this mode, or, for None, when a folder is in its place."""
    leader_mac.answers.parent.mkdir(parents=True)
    if mode is None:
        leader_mac.answers.mkdir()
    else:
        leader_mac.answers.write_text("")
        leader_mac.answers.chmod(mode)
    return run_nn_leader_open_job(home=leader_mac.home, run=leader_mac.run, now=leader_mac.now, sleep=leader_mac.sleep)


@pytest.mark.parametrize("mode", [0o200, None], ids=["no permission to read", "a folder is in its place"])
def test_a_file_of_answers_that_cannot_be_read_starts_nothing(leader_mac: LeaderMac, mode: int | None) -> None:
    assert (run_with_a_file_of_answers(leader_mac, mode), leader_mac.starts) == (2, [])
    assert json.loads(leader_mac.capsys.readouterr().out)["output_state"] == "not_opened"


def test_an_answer_that_cannot_be_added_to_the_file_exits_2(leader_mac: LeaderMac) -> None:
    assert run_with_a_file_of_answers(leader_mac, 0o400) == 2


def test_finding_it_open_is_not_a_try(leader_mac: LeaderMac) -> None:
    leader_mac.tmux_sessions.add("nn-leader")
    for _ in range(5):
        assert_already_open(leader_mac)
    leader_mac.tmux_sessions.clear()
    assert_opened(leader_mac)


def test_the_limit_does_not_hide_that_it_is_open(leader_mac: LeaderMac) -> None:
    leader_mac.failures["start"] = 1
    for _ in range(3):
        leader_mac.job()
    leader_mac.add_session(101, bridgeSessionId=SESSION)
    code, answer = leader_mac.job()
    assert (code, answer["output_state"]) == (0, "already_open")


# The job's answer reaches the forced command


def test_the_forced_command_understands_the_jobs_answer(leader_mac: LeaderMac, mac: Mac) -> None:
    leader_mac.time = datetime.now(UTC) + timedelta(minutes=1)  # the forced command has the real clock, and wants an answer later than its request
    leader_mac.job()
    mac.answer_leader(leader_mac.answers.read_text(encoding="utf-8").strip())
    result = mac.run("wake nn-leader")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.splitlines()[-2])["bridge_session_id"] == SESSION
