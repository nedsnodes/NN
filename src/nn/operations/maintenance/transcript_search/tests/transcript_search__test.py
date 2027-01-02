from __future__ import annotations

import json
import os
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.tests.command_output__common import read_command_output
from nn.operations.maintenance.tests.made_up_transcripts__common import (
    NOW,
    PEER,
    RECENT,
    SESSION,
    Record,
    TranscriptsHome,
    assistant_record,
    call_record,
    decided_record,
    hook_block_record,
    hook_context_record,
    hook_success_record,
    queued_record,
    result_record,
    said_record,
    user_record,
)
from nn.operations.maintenance.transcript_search.transcript_search import run_transcript_search_cli

LAUNCH_END = "The text above this line came from named_agent_start's launch command; the user did not type it."


class Transcripts(TranscriptsHome):
    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
        super().__init__(home)
        self.capsys = capsys

    def search(self, *arguments: str) -> dict[str, Any]:
        """Run a search that works, and compare its parts."""
        before = {path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()}
        code = run_transcript_search_cli(list(arguments), home=self.home, now=NOW)
        output = read_command_output("transcript_search", code, *self.capsys.readouterr())
        assert {path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()} == before
        assert (code, output["output_state"]) == ((0, "found") if output["count"] else (1, "not_found"))
        assert sum(output["counts"]["by_kind"].values()) == output["count"]
        assert bool(output["warnings"]) == (output["count"] > len(output["hits"]))
        assert all("\n" not in hit for hit in output["hits"])
        return output

    def kinds(self, text: str = "boom", *options: str) -> dict[str, int]:
        """How many hits of each kind a search has."""
        return {kind: count for kind, count in self.search(text, *options)["counts"]["by_kind"].items() if count}

    def error(self, *arguments: str) -> str:
        """Run a search that can't be done, and return its reasons."""
        code = run_transcript_search_cli(list(arguments), home=self.home, now=NOW)
        output = read_command_output("transcript_search", code, *self.capsys.readouterr())
        assert (code, output["output_state"]) == (2, "error") and output["reasons"]
        return " ".join(output["reasons"])


@pytest.fixture
def transcripts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Transcripts:
    return Transcripts(tmp_path, capsys)


# The kinds


@pytest.mark.parametrize(
    ("record", "kind"),
    [
        (user_record("a boom"), "user"),
        (user_record([{"type": "text", "text": "a boom"}]), "user"),
        (queued_record("a boom"), "user"),
        (queued_record([{"type": "text", "text": "a boom"}]), "user"),
        (user_record("Start up as soon as you can, boom"), "user"),
        (user_record("Tell it: Start up as beta. Then boom"), "user"),
        (user_record("Start up as alpha.\n\nRead boom"), "program"),
        (user_record(f"boom\n\n{LAUNCH_END}"), "program"),
        # Texts that the desktop app wrote look like the user's, but for one of two marks.
        (user_record("a boom") | {"hostSaysNotTyped": True}, "program"),
        (user_record("a boom") | {"turnOrigin": "host_synthetic"}, "program"),
        (user_record("a boom", None) | {"turnOrigin": "host_synthetic", "promptSource": "sdk", "hostSaysNotTyped": True}, "program"),
        (user_record([{"type": "text", "text": "a boom"}]) | {"hostSaysNotTyped": True}, "program"),
        (user_record("a boom") | {"turnOrigin": "human", "hostSaysNotTyped": False}, "user"),
        (user_record(PEER.format("a boom"), "peer"), "peer"),
        (queued_record(PEER.format("a boom"), "peer"), "peer"),
        (user_record("<task-notification>boom</task-notification>", "task-notification"), "program"),
        (queued_record("<task-notification>boom</task-notification>", "task-notification"), "program"),
        (
            user_record("<task-notification><summary>Agent finished</summary><result>The report: boom</result></task-notification>", "task-notification"),
            "program",
        ),
        (user_record("Base directory for this skill: boom", None), "program"),
        (said_record("API Error: boom", "<synthetic>"), "program"),
        (said_record("a boom"), "agent"),
        (call_record("Bash", {"command": "echo boom"}), "call"),
        (call_record("SendMessage", {"to": "boom_manager", "message": "hello"}), "call"),
        (call_record("SendMessage", {"to": "beta", "message": "a boom"}), "call"),
        (call_record("Read", {"file_path": "/a/boom"}), "call"),
        (result_record("a boom"), "result"),
        (result_record([{"type": "text", "text": "quiet"}, {"type": "text", "text": "a boom"}]), "result"),
        (result_record("a boom", failed=True), "failed"),
        (hook_context_record("quiet", "a boom"), "hook"),
        (decided_record(result_record("a boom"), "accept"), "result"),
        (decided_record(result_record("a boom"), "deny"), "failed"),
        (decided_record(result_record("a boom", failed=True), "accept"), "failed"),
        (hook_block_record("a boom"), "hook"),
        (hook_success_record("a boom", "a boom\n"), "hook"),
    ],
)
def test_each_event_has_one_kind(transcripts: Transcripts, record: Record, kind: str) -> None:
    transcripts.write(record)
    assert transcripts.kinds() == {kind: 1}
    assert transcripts.kinds("boom", "--kinds", kind) == {kind: 1}
    others = [other for other in ("user", "peer", "program", "agent", "call", "result", "failed", "hook") if other != kind]
    assert transcripts.kinds("boom", "--kinds", ",".join(others)) == {}


SLASH_COMMAND = "<command-message>{0}</command-message>\n<command-name>/{0}</command-name>\n<command-args>{1}</command-args>"


def test_a_slash_command_that_arrives_during_work_is_never_the_users(transcripts: Transcripts) -> None:
    queued = queued_record(SLASH_COMMAND.format("merge", "the boom"))
    del queued["attachment"]["origin"]
    transcripts.write(queued)
    assert transcripts.kinds() == {"program": 1}


@pytest.mark.parametrize("mark", [{"hostSaysNotTyped": True}, {"turnOrigin": "host_synthetic"}])
def test_a_slash_command_of_the_desktop_app_is_never_the_users(transcripts: Transcripts, mark: Record) -> None:
    transcripts.write(user_record(SLASH_COMMAND.format("merge", "the boom"), None) | mark)
    assert transcripts.kinds("boom", "--kinds", "user") == {}


def test_a_slash_command_counts_with_its_arguments(transcripts: Transcripts) -> None:
    transcripts.write(user_record(SLASH_COMMAND.format("merge", "the boom"), None), user_record(SLASH_COMMAND.format("boom", "nothing"), None))
    assert transcripts.kinds("boom", "--kinds", "user") == {"user": 1}


def test_what_is_not_part_of_an_event_is_not_searched(transcripts: Transcripts) -> None:
    transcripts.write(call_record("Bash", {"command": "true", "description": "boom"}), hook_success_record("", "boom"))
    assert transcripts.kinds() == {}


@pytest.mark.parametrize("count", [1, 2])
def test_reminders_before_the_users_text_are_not_searched(transcripts: Transcripts, count: int) -> None:
    transcripts.write(user_record("<system-reminder>\nboom\n</system-reminder>\n" * count + "please go on"))
    assert transcripts.kinds() == {}
    assert transcripts.kinds("go on") == {"user": 1}


def test_the_input_of_other_calls_is_searched_as_its_text(transcripts: Transcripts) -> None:
    transcripts.write(
        call_record("Write", {"file_path": "/a/b", "content": 'the big\nboom of a "café"'}), call_record("Other", {"limit": 731, "deep": {"key": ["value-9"]}})
    )
    for text in ("big boom", "café", 'a "café"', "content: the big", "file_path: /a/b", "limit: 731", "value-9"):
        assert transcripts.kinds(text) == {"call": 1}, text


def test_a_message_call_without_a_message_holds_no_none(transcripts: Transcripts) -> None:
    transcripts.write(call_record("SendMessage", {"to": "beta"}))
    assert transcripts.kinds("beta") == {"call": 1} and transcripts.kinds("none") == {}


def test_nested_input_of_a_call_is_searched_as_its_text(transcripts: Transcripts) -> None:
    changes = [{"op": "append", "text": "quiet"}, {"op": "replace", "find": "x", "text": 'say "yes"\nto the café'}]
    transcripts.write(call_record("mcp__gdocs__apply", {"doc": "d1", "changes": changes, "style": {"kind": "h2"}}))
    for text in ('say "yes" to the café', 'text: say "yes"', "op: replace", "style.kind: h2"):
        assert transcripts.kinds(text) == {"call": 1}, text


# What matches


@pytest.mark.parametrize(
    ("event", "arguments", "found"),
    [
        ("The Big Boom", ["big bOOM"], True),
        ("big \n\n   boom", ["big boom"], True),
        ("big boom", ["big   boom"], True),
        ("bigboom", ["big boom"], False),
        ("bigbooms", ["boom"], True),
        ("a.b (c", ["a.b (c"], True),
        ("axb (c", ["a.b (c"], False),
        ("BOOM 42", [r"bo+m \d+", "--regex"], True),
        ("boom x", [r"bo+m \d+", "--regex"], False),
        ("bo+m", ["bo+m"], True),
    ],
)
def test_how_text_is_found(transcripts: Transcripts, event: str, arguments: list[str], found: bool) -> None:
    transcripts.write(said_record(event))
    assert transcripts.search(*arguments)["count"] == found


def test_an_event_with_several_matches_is_one_hit(transcripts: Transcripts) -> None:
    transcripts.write(said_record("boom boom boom"))
    assert transcripts.search("boom")["count"] == 1


def test_the_time_of_a_record_decides(transcripts: Transcripts) -> None:
    for name, age in {"in-3": 71.9, "out-3": 72.1, "in-half": 11.9, "out-half": 12.1}.items():
        transcripts.write(said_record(f"boom {name}"), file=f"{name}.jsonl", at=NOW - timedelta(hours=age))
    assert transcripts.search("boom")["count"] == 3
    assert transcripts.search("boom", "--days", "0.5")["count"] == 1
    assert transcripts.search("boom", "--days", "4")["count"] == 4
    assert transcripts.search("boom", "--days", "36500")["count"] == 4


def test_agent_keeps_the_transcripts_of_matching_agents(transcripts: Transcripts) -> None:
    transcripts.write(said_record("boom"), folder="NN-worktrees-tools-manager")
    transcripts.write(said_record("boom"), folder="NN-worktrees-tools-manager", file=f"{SESSION}/subagents/agent-abcdef1234.jsonl")
    transcripts.write(said_record("boom"), folder="NN")
    transcripts.write(said_record("boom"), folder="NN-worktrees-tools-manager", mac=True)
    names = ["mac:tools_manager", "ned-box:NN", "ned-box:tools_manager", "ned-box:tools_manager subagent abcdef12"]
    assert sorted(transcripts.search("boom")["counts"]["by_agent"]) == names
    assert transcripts.search("boom", "--agent", "TOOLS_man")["count"] == 3
    assert transcripts.search("boom", "--agent", "ned-box:tools")["count"] == 2
    assert transcripts.search("boom", "--agent", "mac:")["count"] == 1
    assert "nobody" in transcripts.error("boom", "--agent", "nobody")


def test_a_copied_record_counts_once(transcripts: Transcripts) -> None:
    records = [said_record("boom") | {"uuid": "copy-1"}, user_record("boom") | {"uuid": "copy-2"}, queued_record("boom") | {"uuid": "copy-3"}]
    transcripts.write(*records)
    transcripts.write(*records, said_record("boom"), file="resumed.jsonl")
    transcripts.write(*records, folder="NN-worktrees-beta", mac=True)
    assert transcripts.kinds() == {"agent": 2, "user": 2}


@pytest.mark.parametrize("session", ["00000000-1", "zzzzzzzz-1"])
def test_a_copy_in_a_subagents_transcript_gives_way(transcripts: Transcripts, session: str) -> None:
    record = said_record("boom") | {"uuid": "copy-1"}
    transcripts.write(record, file=f"{SESSION}/subagents/agent-abcdef1234.jsonl")
    path = transcripts.write(record, file=f"{session}.jsonl")
    output = transcripts.search("boom")
    assert (output["count"], output["counts"]["by_agent"], output["transcripts"]) == (1, {"ned-box:alpha": 1}, {session[:8]: str(path)})


def test_the_folder_of_another_project_is_not_searched(transcripts: Transcripts) -> None:
    transcripts.write(said_record("boom"))
    for folder in ("NN-notes", "NN-notes-NN"):
        transcripts.write(said_record("boom"), folder=folder)
        transcripts.write(said_record("boom"), folder=folder, mac=True)
    assert transcripts.search("boom")["count"] == 1


def test_parallel_calls_in_a_copied_record_each_count_once(transcripts: Transcripts) -> None:
    calls = [{"type": "tool_use", "id": call_id, "name": "Bash", "input": {"command": "echo boom"}} for call_id in ("p1", "p2")]
    results = [{"type": "tool_result", "tool_use_id": call_id, "content": "boom", "is_error": False} for call_id in ("p1", "p2")]
    records = [assistant_record(calls) | {"uuid": "copy-1"}, user_record(results, None) | {"uuid": "copy-2"}]
    transcripts.write(*records)
    transcripts.write(*records, file="resumed.jsonl")
    assert transcripts.kinds() == {"call": 2, "result": 2}


def test_a_search_never_finds_itself(transcripts: Transcripts) -> None:
    search = "uv run python -m nn.operations.maintenance.transcript_search boom"
    transcripts.write(
        call_record("Bash", {"command": search}, "s1"),
        hook_context_record("boom", call_id="s1"),
        result_record("boom", call_id="s1"),
        call_record("Bash", {"command": search}, "s2"),
        result_record("boom", failed=True, call_id="s2"),
        hook_block_record("boom", call_id="s2"),
        hook_success_record("boom", call_id="s2"),
        call_record("Bash", {"command": f"cd ~/NN && uv run python -m nn.operations.maintenance.transcript_part_read {SESSION[:8]}:7 | grep boom"}, "s3"),
        hook_context_record("boom", call_id="s3"),
        result_record("boom", call_id="s3"),
    )
    assert transcripts.kinds() == {}


def test_what_else_names_the_search_is_found(transcripts: Transcripts) -> None:
    transcripts.write(
        call_record("Agent", {"prompt": "Run transcript_search boom"}, "s1"),
        result_record("boom", call_id="s1"),
        hook_context_record("boom", call_id="s1"),
        call_record("Bash", {"command": "echo boom"}, "s2"),
        result_record("transcript_search finds boom", failed=True, call_id="s2"),
        call_record("Bash", {"command": "uv run pytest src/nn/operations/maintenance/transcript_search -k boom"}, "s3"),
        result_record("boom in transcript_search", call_id="s3"),
        user_record("transcript_search finds boom"),
    )
    assert transcripts.kinds() == {"call": 3, "result": 2, "hook": 1, "failed": 1, "user": 1}


# The output


def test_a_hit_says_when_who_what_and_where(transcripts: Transcripts) -> None:
    path = transcripts.write(
        said_record("quiet"),
        user_record(PEER.format("the boom of a peer"), "peer") | {"timestamp": "2026-12-20T07:30:00Z"},
        call_record("Bash", {"command": "echo the boom\nof a call"}) | {"timestamp": "2026-12-20T08:31:00Z"},
    )
    output = transcripts.search("boom")
    peer, call = output["hits"]
    assert all(part in peer for part in ("23:30", "ned-box:alpha", "peer", "beta_manager", "the boom of a peer"))
    assert all(part in call for part in ("00:31", "ned-box:alpha", "call", "Bash", "the boom of a call"))
    assert peer.endswith(f"[{SESSION[:8]}:2]") and call.endswith(f"[{SESSION[:8]}:3]")
    assert output["transcripts"][SESSION[:8]] == str(path)


@pytest.mark.parametrize("name", ["agent-abcdef1234", "agent-acompact-abcdef1234"], ids=["subagent", "compaction"])
def test_a_subagents_hit_shows_its_own_id(transcripts: Transcripts, name: str) -> None:
    main = transcripts.write(said_record("boom"))
    subagent = transcripts.write(said_record("boom"), file=f"{SESSION}/subagents/{name}.jsonl", at=RECENT + timedelta(minutes=1))
    quiet = transcripts.write(said_record("quiet"), file="99999999-1.jsonl")
    output = transcripts.search("boom")
    assert [hit[hit.rindex("[") :] for hit in output["hits"]] == [f"[{SESSION[:8]}:1]", "[abcdef12:1]"]
    assert output["transcripts"] == {SESSION[:8]: str(main), "abcdef12": str(subagent)} and str(quiet) not in output["transcripts"].values()


def test_unusable_lines_are_skipped(transcripts: Transcripts) -> None:
    path = transcripts.write(
        said_record("boom") | {"timestamp": None},
        said_record("boom") | {"timestamp": "soon"},
        said_record("boom") | {"timestamp": "2026-12-20T11:00:00"},
        said_record("boom"),
    )
    path.write_text("{boom\n\n" + path.read_text() + '{"type": "user", "boom')
    os.utime(path, (NOW.timestamp(), NOW.timestamp()))
    (hit,) = transcripts.search("boom")["hits"]
    assert hit.endswith(":6]")


def test_a_hit_shows_a_short_part_of_a_long_text(transcripts: Transcripts) -> None:
    transcripts.write(said_record("~" * 5000 + "Q" * 500 + "^" * 5000))
    (hit,) = transcripts.search("Q+", "--regex")["hits"]
    assert 0 < hit.count("~") <= 100 and 0 < hit.count("^") <= 100 and 0 < hit.count("Q") <= 300


def test_the_newest_hits_are_shown_oldest_first(transcripts: Transcripts) -> None:
    for number in range(35):  # an even and an odd file, whose hits alternate
        folder = "NN-worktrees-even" if number % 2 == 0 else "NN-worktrees-odd"
        transcripts.write(said_record(f"boom {number:02}."), folder=folder, file=f"{number:02}.jsonl", at=RECENT + timedelta(minutes=number))
    for limit, shown in ((None, 30), (3, 3), (35, 35), (100, 35)):
        output = transcripts.search("boom", *([] if limit is None else ["--limit", str(limit)]))
        named = ("35", str(shown), "--kinds", "--agent", "--limit")
        assert all(all(part in warning for part in named) for warning in output["warnings"])
        assert output["count"] == 35 and [re.findall(r"boom (\d+)\.", hit) for hit in output["hits"]] == [[f"{n:02}"] for n in range(35 - shown, 35)]


def test_by_agent_has_the_10_agents_with_the_most_hits(transcripts: Transcripts) -> None:
    for number in range(1, 13):
        transcripts.write(*[said_record("boom") for _ in range(number)], folder=f"NN-worktrees-agent{number}")
    output = transcripts.search("boom")
    assert output["count"] == 78 and output["counts"]["by_agent"] == {f"ned-box:agent{number}": number for number in range(3, 13)}


def test_a_search_without_hits_says_what_was_searched(transcripts: Transcripts) -> None:
    for number in range(13):
        transcripts.write(said_record("quiet"), file=f"{number}.jsonl")
    reasons = " ".join(transcripts.search("boom", "--days", "2")["reasons"])
    assert re.search(r"\b13\b", reasons) and "12-18" in reasons


def test_tokens_are_hidden_before_the_search(transcripts: Transcripts) -> None:
    token = "ghp_" + "a1B2" * 9
    transcripts.write(
        said_record(f"{token} {'-' * 80} boom {'-' * 80} {token}"), call_record("Bash", {"command": f"boom {token}"}), user_record(f"boom {token}")
    )
    output = transcripts.search("boom")
    assert output["count"] == 3 and "a1B2" not in json.dumps(output)
    assert transcripts.search("a1B2a1B2")["count"] == 0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DB_PASSWORD", "hunter2 and more"),
        ("MYSQL_PASSWD", "hunter2"),
        ("APP_SECRET", "$hunter2 and more"),
        ("GH_TOKEN", "hunter2"),
        ("OPENAI_API_KEY", "hunter2"),
    ],
)
def test_the_value_of_a_secret_variable_is_hidden(transcripts: Transcripts, name: str, value: str) -> None:
    transcripts.write(result_record(f"HOME=/home/boom\n{name}={value}\nLANG=C"))
    (hit,) = transcripts.search("boom")["hits"]
    assert f"{name}=[REDACTED]" in hit and "hunter2" not in hit and "and more" not in hit and "LANG=C" in hit
    assert transcripts.search("hunter2")["count"] == transcripts.search("and more")["count"] == 0


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        ('export DB_PASSWORD="hunter2 and more" && boom', "export DB_PASSWORD=[REDACTED] && boom"),
        ("export DB_PASSWORD='hunter2 and more' && boom", "export DB_PASSWORD=[REDACTED] && boom"),
        ('export DB_PASSWORD="hunter2 \\" and more" && boom', "export DB_PASSWORD=[REDACTED] && boom"),
        ("env DB_PASSWORD=hunter2 boom", "env DB_PASSWORD=[REDACTED] boom"),
        ("DB_PASSWORD='$hunter2 and more' boom", "DB_PASSWORD=[REDACTED] boom"),
        ("DB_PASSWORD=hunter2\\ and\\ more\"x y\"'and more' boom", "DB_PASSWORD=[REDACTED] boom"),
        ("DB_PASSWORD=$'hunter2 and more' boom", "DB_PASSWORD=[REDACTED] boom"),
        ("echo DB_PASSWORD: hunter2 boom", "DB_PASSWORD: [REDACTED] boom"),
        ("T_TOKEN=$NAME boom", "T_TOKEN=$NAME boom"),
        ("GH_TOKEN=hunter2 gh pr list boom", "GH_TOKEN=[REDACTED] gh pr list boom"),
        ('env GH_TOKEN="$(cat token_file)" boom', 'env GH_TOKEN="$(cat token_file)" boom'),
    ],
    ids=[
        "double quotes",
        "single quotes",
        "a quote inside",
        "no quotes",
        "a dollar in single quotes",
        "parts side by side",
        "a dollar before single quotes",
        "a colon",
        "another variable",
        "before a command",
        "worked out",
    ],
)
def test_a_secret_inside_a_line_is_hidden_to_its_end(transcripts: Transcripts, command: str, shown: str) -> None:
    transcripts.write(call_record("Bash", {"command": command}))
    (hit,) = transcripts.search("boom")["hits"]
    assert shown in hit
    assert transcripts.search("hunter2")["count"] == transcripts.search("and more")["count"] == 0


def test_the_value_of_a_secret_field_is_hidden(transcripts: Transcripts) -> None:
    transcripts.write(
        call_record("mcp__db__run", {"env": {"DB_PASSWORD": "hunter2 and more"}, "query": "boom"}),
        result_record('{"DB_PASSWORD": "hunter2 and more", "answer": "boom"}'),
        call_record("mcp__db__run", {"client_secret": "hunter2\nand more", "max_tokens": 731, "token": 5, "query": "boom"}),
        result_record('{"password": "hunter2 and more", "answer": "boom"}'),
    )
    call, result, lower_call, lower_result = transcripts.search("boom")["hits"]
    assert all(part in lower_call for part in ("client_secret: [REDACTED]", "max_tokens: 731", "token: 5"))
    assert '{"password": [REDACTED], "answer": "boom"}' in lower_result
    assert "env.DB_PASSWORD" in call and "[REDACTED]" in call and "query: boom" in call
    assert '"DB_PASSWORD": [REDACTED]' in result and '"answer": "boom"' in result
    assert transcripts.search("hunter2")["count"] == transcripts.search("and more")["count"] == 0


def test_the_fields_after_a_secret_in_compact_json_are_searched(transcripts: Transcripts) -> None:
    transcripts.write(result_record('{"DB_PASSWORD":"hunter2 \\" and more","answer":"boom","n":1}'))
    (hit,) = transcripts.search("boom")["hits"]
    assert '{"DB_PASSWORD":[REDACTED],"answer":"boom","n":1}' in hit


def test_a_private_key_is_hidden(transcripts: Transcripts) -> None:
    transcripts.write(result_record("boom\n-----BEGIN " + "PRIVATE KEY-----\nMIIhunter2\nabcd"))
    (hit,) = transcripts.search("boom")["hits"]
    assert "[REDACTED]" in hit and "hunter2" not in hit and "abcd" not in hit
    assert transcripts.search("hunter2")["count"] == 0


def test_other_variables_are_searched(transcripts: Transcripts) -> None:
    transcripts.write(result_record("MAX_TOKENS=731\nTOKEN_COUNT=732\nA_TOKEN=$(cat file_733)\nB_TOKEN=${NAME_734}"))
    assert [transcripts.search(value)["count"] for value in ("731", "732", "733", "734")] == [1, 1, 1, 1]


# What can't be searched


def test_a_missing_folder_of_transcripts(transcripts: Transcripts) -> None:
    transcripts.write(said_record("boom"))
    transcripts.mac.rmdir()
    code = run_transcript_search_cli(["boom"], home=transcripts.home, now=NOW)
    output = read_command_output("transcript_search", code, *transcripts.capsys.readouterr())
    (warning,) = output["warnings"]
    assert (code, output["count"]) == (0, 1)
    for message in (warning, transcripts.error("boom", "--agent", "mac:")):
        assert all(part in message for part in (str(transcripts.mac), "ned-box", "maintenance_manager"))
    transcripts.projects.rename(transcripts.home / "elsewhere")
    transcripts.error("boom")


def test_a_transcript_that_cannot_be_read_is_an_error(transcripts: Transcripts) -> None:
    transcripts.write(said_record("boom"))
    path = transcripts.write(said_record("boom"), folder="NN-worktrees-beta")
    path.chmod(0)
    assert str(path) in transcripts.error("boom")


def test_no_transcript_at_all_is_an_error_only_with_agent(transcripts: Transcripts) -> None:
    assert re.search(r"\b0\b", " ".join(transcripts.search("boom")["reasons"]))
    transcripts.error("boom", "--agent", "alpha")


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        [""],
        ["boom", "--kinds", "user,thought"],
        ["bo(om", "--regex"],
        ["a{99999999999999999999}", "--regex"],
        ["(" * 5000 + "a" + ")" * 5000, "--regex"],
        ["boom", "--days", "0"],
        ["boom", "--days", "-1"],
        ["boom", "--days", "nan"],
        ["boom", "--days", "inf"],
        ["boom", "--days", "36500.1"],
        ["(?a)(?u)x", "--regex"],
        ["boom", "--limit", "0"],
        ["boom", "--limit", "-1"],
        ["boom", "--limit", "1.5"],
    ],
)
def test_wrong_usage(transcripts: Transcripts, arguments: list[str]) -> None:
    transcripts.write(said_record("boom"))
    with pytest.raises(SystemExit) as stopped:
        run_transcript_search_cli(arguments, home=transcripts.home, now=NOW)
    printed = transcripts.capsys.readouterr()
    assert (stopped.value.code, printed.out) == (2, "") and "usage" in printed.err
