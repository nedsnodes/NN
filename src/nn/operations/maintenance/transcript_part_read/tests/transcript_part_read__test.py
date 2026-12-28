from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest

from nn.operations.maintenance.tests.made_up_transcripts__common import (
    NOW,
    PEER,
    SESSION,
    TranscriptsHome,
    assistant_record,
    call_record,
    hook_success_record,
    result_record,
    said_record,
    user_record,
)
from nn.operations.maintenance.transcript_part_read.transcript_part_read import run_transcript_part_read_cli
from nn.operations.maintenance.transcript_search.transcript_search import run_transcript_search_cli

SHORT = SESSION[:8]


class Transcripts(TranscriptsHome):
    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
        super().__init__(home)
        self.capsys = capsys

    def run(self, *arguments: str) -> tuple[int, str, str]:
        before = {path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()}
        code = run_transcript_part_read_cli(list(arguments), home=self.home, now=NOW)
        assert {path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()} == before
        return code, *self.capsys.readouterr()

    def read(self, *arguments: str) -> str:
        code, out, err = self.run(*arguments)
        assert (code, err) == (0, "") and out
        return out

    def lines(self, *arguments: str) -> list[int]:
        """The transcript's line of each event that is printed."""
        return [int(line) for line in re.findall(r"^== .*:(\d+)\]$", self.read(*arguments), re.MULTILINE)]

    def fail(self, *arguments: str) -> tuple[int, str]:
        code, out, err = self.run(*arguments)
        assert out == "" and len(err.splitlines()) == 1 and err.startswith("transcript_part_read")
        return code, err


@pytest.fixture
def transcripts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Transcripts:
    return Transcripts(tmp_path, capsys)


def test_what_stands_around_a_hit_of_transcript_search(transcripts: Transcripts) -> None:
    path = transcripts.write(
        said_record("too far"),
        user_record(PEER.format("first line\nsecond line"), "peer") | {"timestamp": "2026-12-20T07:30:05Z"},
        hook_success_record("", "not an event"),
        call_record("Bash", {"command": "echo boom\ntrue"}) | {"timestamp": "2026-12-20T08:31:06Z"},
        result_record("no such file", failed=True) | {"timestamp": "2026-12-20T08:31:07Z"},
        said_record("too far"),
    )
    # A line that isn't JSON, and a line separator inside a record, which doesn't end its line: both programs must count the same lines.
    first, rest = path.read_text().split("\n", 1)
    path.write_text(f"{{half\n{first.replace('too far', 'too \u2028 far')}\n{rest}")
    run_transcript_search_cli(["boom", "--days", "30"], home=transcripts.home, now=NOW)
    (hit,) = json.loads(transcripts.capsys.readouterr().out)["hits"]
    place = hit[hit.rindex("[") + 1 : -1]
    header, _, events = transcripts.read(place, "--beside", "1").partition("\n")
    assert header.startswith("transcript_part_read: ") and all(part in header for part in ("ned-box:alpha", SHORT, str(path)))
    events = re.sub(r"</?cross-session-message.*>\n", "", events)  # the contract doesn't say whether the element around a message is printed
    assert events.strip("\n") == (
        f"== 12-19 23:30:05 peer (beta_manager) [{SHORT}:3]\nfirst line\nsecond line\n\n"
        f"== 12-20 00:31:06 call (Bash) [{SHORT}:5]\necho boom\ntrue\n\n"
        f"== 12-20 00:31:07 failed [{SHORT}:6]\nno such file"
    )


@pytest.mark.parametrize(
    ("place", "options", "lines"),
    [
        (":4", ["--beside", "1"], [3, 4, 4, 5]),
        (":4", ["--beside", "0"], [4, 4]),
        (":2", ["--beside", "3"], [1, 2, 3, 4, 4]),
        (":3", ["--beside", "1"], [2, 3, 4, 4]),  # the last event is the first of the two in line 4
        (":5", ["--beside", "1"], [4, 4, 5, 6]),  # the first event is the second of the two in line 4
        (":1", [], [1, 2, 3, 4, 4, 5, 6]),
        (":3", ["--beside", "1", "--kinds", "user"], [1, 5]),  # line 3 has no event of this kind
        (":5", ["--beside", "1", "--kinds", "user,agent"], [3, 5, 6]),
        (":2-4", [], [2, 3, 4, 4]),
        (":2-4", ["--kinds", "agent"], [2, 3]),
        ("", [], [1, 2, 3, 4, 4, 5, 6]),
        ("", ["--start", "2026-12-20 00:00"], [3, 4, 4, 5, 6]),
        ("", ["--end", "2026-12-20 00:00"], [1, 2]),
        ("", ["--start", "12-19 23:59", "--end", "12-20T00:01"], [2, 3]),
        ("", ["--start", "2026-12-20T07:59:00Z", "--end", "2026-12-20 03:01:00-05:00"], [2, 3]),
        ("", ["--start", "12-20 00:01:01"], [5, 6]),
        ("", ["--start", "12-20 07:59Z", "--end", "12-20T03:01-05:00"], [2, 3]),  # as other programs print a time
        ("", ["--start", "12-20 00:01", "--end", "12-20 13:00"], [4, 4, 5, 6]),  # the end is later today
        ("", ["--start", "12-25 00:00", "--end", "12-19 23:59"], [1]),  # 12-25 is still to come, so it is last year's
    ],
)
def test_which_events_are_printed(transcripts: Transcripts, place: str, options: list[str], lines: list[int]) -> None:
    parallel = assistant_record([{"type": "tool_use", "id": call_id, "name": "Read", "input": {"file_path": "/a"}} for call_id in ("p1", "p2")])
    records = [user_record("one"), said_record("two"), said_record("three"), parallel, user_record("five"), said_record("six")]
    times = ["19T23:58", "19T23:59", "20T00:00", "20T00:01", "20T00:02", "20T00:03"]  # Pacific
    transcripts.write(*[record | {"timestamp": f"2026-12-{time}:00-08:00"} for record, time in zip(records, times, strict=True)])
    assert transcripts.lines(SHORT + place, *options) == lines


def test_a_long_text_is_cut_and_says_how_much_is_missing(transcripts: Transcripts) -> None:
    transcripts.write(said_record("Q" * 2100), said_record("short"))
    out = transcripts.read(SHORT)
    assert out.count("Q") == 2000 and "100" in out.split("Q")[-1].split("==")[0] and "short" in out
    assert transcripts.read(SHORT, "--event_characters", "7").count("Q") == 7
    assert transcripts.read(SHORT, "--event_characters", "2100").count("Q") == 2100


@pytest.mark.parametrize("place", [[":2-11"], [":3", "--beside", "3"]], ids=["lines", "beside"])  # the last of the 3 events is one of the two in line 6
@pytest.mark.parametrize("options", [[], ["--kinds", "agent,result", "--event_characters", "120"]], ids=["defaults", "options"])
def test_the_last_line_of_a_part_that_is_too_long_has_the_command_for_the_rest(transcripts: Transcripts, place: list[str], options: list[str]) -> None:
    results = [{"type": "tool_result", "tool_use_id": call_id, "content": f"{call_id} " + "y" * 300, "is_error": False} for call_id in ("p1", "p2")]
    records = [said_record(f"text {number} " + "x" * 150) for number in range(12)]
    records[5] = user_record(results, origin=None)
    records[7] = user_record("a question")  # line 8, which is of another kind
    transcripts.write(*records)
    first = [SHORT + place[0], *place[1:], *options]
    whole = transcripts.read(*first)
    arguments, events, rounds = [*first, "--characters", "500"], "", 0
    while arguments:
        out = transcripts.read(*arguments)
        last = out.rstrip("\n").splitlines()[-1]
        command = re.search(r"python -m nn\.operations\.maintenance\.transcript_part_read (.+)$", last)
        printed = out.rstrip("\n").removesuffix(last) if command else out
        events += "\n" + printed.split("\n", 1)[1].strip("\n") + "\n"
        numbers = set(re.findall(r"^== .*:(\d+)\]$", printed, re.MULTILINE))
        assert len(numbers) == 1 or len(printed.split("\n", 1)[1]) <= 510  # 500, and the line breaks around the events
        arguments = shlex.split(command[1]) if command else []
        rounds += 1
        assert rounds < 12
    assert events.strip("\n") == whole.split("\n", 1)[1].strip("\n") and rounds > 2


def test_credentials_are_hidden_in_the_whole_text_also_where_it_is_cut(transcripts: Transcripts) -> None:
    token = "ghp_" + "a1B2" * 9
    transcripts.write(
        said_record(f"{token} {'-' * 500} {token}"),
        call_record("Bash", {"command": "DB_PASSWORD='hunter2 and more' boom"}),
        call_record("mcp__db__run", {"client_secret": "hunter2\nand more", "query": "boom"}),
        result_record("HOME=/home/boom\nGH_TOKEN=hunter2 and more\nLANG=C"),
        result_record("boom\n-----BEGIN " + "PRIVATE KEY-----\nhunter2\nand more"),
    )
    for characters in (2000, 550, 20, 50):  # the cut is behind everything, in the second token, and in the first token or a password
        out = transcripts.read(SHORT, "--event_characters", str(characters))
        assert "a1B2" not in out and "hunter2" not in out and "and more" not in out, characters
    assert transcripts.read(SHORT).count("[REDACTED]") == 6


def test_which_transcript_is_read(transcripts: Transcripts) -> None:
    first = transcripts.write(said_record("first"))
    second = transcripts.write(said_record("second"), file=f"{SHORT}-9999.jsonl", mac=True)
    subagent = transcripts.write(said_record("sub"), file=f"{SESSION}/subagents/agent-abcdef1234.jsonl")
    other = transcripts.write(said_record("other"), file="77777777-1.jsonl", folder="NN-notes")
    code, reason = transcripts.fail(f"{SHORT}:1")
    assert code == 2 and str(first) in reason and str(second) in reason and str(subagent) not in reason
    for session, text in {SESSION: "first", f"{SHORT}-9": "second", f"{second}": "second", "abcdef12": "sub"}.items():
        assert transcripts.read(f"{session}:1").rstrip("\n").endswith(f"\n{text}"), session
    assert "mac:alpha" in transcripts.read(f"{SHORT}-9").splitlines()[0]
    for outside in ("77777777", str(other)):  # another project's
        assert transcripts.fail(outside)[0] == 1


def test_what_cannot_be_printed(transcripts: Transcripts) -> None:
    transcripts.write(said_record("boom"))
    assert transcripts.fail(SHORT, "--kinds", "user")[0] == 1
    assert transcripts.fail(f"{SHORT}:5-9")[0] == 1
    code, reason = transcripts.fail("99999999")
    assert code == 1 and str(transcripts.mac) not in reason
    transcripts.mac.rmdir()
    code, reason = transcripts.fail("99999999")
    assert code == 1 and str(transcripts.mac) in reason
    assert "boom" in transcripts.read(SHORT)
    transcripts.projects.rename(transcripts.home / "elsewhere")
    assert transcripts.fail(SHORT)[0] == 2


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        [SHORT[:7]],
        [SHORT, "--kinds", "user,thought"],
        [SHORT, "--start", "yesterday"],
        [SHORT, "--end", "2026-13-01 00:00"],
        [f"{SHORT}:1", "--start", "2026-12-20 00:00"],
        [f"{SHORT}:1-2", "--end", "2026-12-20 00:00"],
        [SHORT, "--start", "2026-12-20 00:00", "--end", "2026-12-20 00:00"],
        [f"{SHORT}:2-1"],
        [f"{SHORT}:1", "--beside", "-1"],
        [SHORT, "--characters", "0"],
        [SHORT, "--event_characters", "0"],
    ],
)
def test_wrong_usage(transcripts: Transcripts, arguments: list[str]) -> None:
    transcripts.write(said_record("boom"), said_record("boom"))
    with pytest.raises(SystemExit) as stopped:
        run_transcript_part_read_cli(arguments, home=transcripts.home, now=NOW)
    printed = transcripts.capsys.readouterr()
    assert (stopped.value.code, printed.out) == (2, "") and "usage" in printed.err
