"""Tests of skill_mini_agent_doc_use_summary, from efficiency__contract, section 6."""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import pytest

from nn.operations.efficiency.skill_mini_agent_doc_use_summary.skill_mini_agent_doc_use_summary import (
    run_use_summary_cli,
)

JSONObject = dict[str, Any]

WEDNESDAY = date(2026, 12, 23)
IN_WEEK = "2026-12-16T10:00:00.000Z"
SUMMARY_FILE = ".local/state/NN_logs/operations/skill_mini_agent_doc_uses/2026-12-14_to_2026-12-21.json"
MINI_AGENT_LOG = ".local/state/NN_logs/agent_systems/mini_agent_runs/2026-12-16.jsonl"
FOLDER_ID = "folder-for-tests"


@dataclass
class FakeRun:
    """Stands in for subprocess.run, for nn-gdocs and send_named_agent_message."""

    doc_titles: Sequence[str]
    list_exit_code: int = 0
    send_exit_code: int = 0
    sent: list[tuple[list[str], str]] = field(default_factory=list)

    def __call__(self, command: Sequence[Any], **options: Any) -> CompletedProcess[str]:
        words = [str(word) for word in command]
        if "list-folder" in words:
            assert FOLDER_ID in words
            files = [{"id": doc_id(title), "name": title} for title in self.doc_titles]
            listing = json.dumps({"output_state": "ok", "files": files})
            return CompletedProcess(words, self.list_exit_code, "" if self.list_exit_code else listing, "")
        assert any("send_named_agent_message" in word for word in words), words
        text = options.get("input") or ""
        self.sent.append((words, text if isinstance(text, str) else text.decode()))
        return CompletedProcess(words, self.send_exit_code, "", "")


def doc_id(title: str) -> str:
    return f"1{title.replace('_', '-'):x<43}"


@dataclass
class Machine:
    """A made-up home, checkout and gate_logs."""

    root: Path

    def __post_init__(self) -> None:
        self.home = self.root / "home"
        self.checkout = self.root / "checkout"
        self.gate_logs = self.root / "gate_logs"
        self.gate_logs.mkdir(parents=True)
        self.write(self.home / ".config/nn-agents/nn-agents.json", json.dumps({"folder_id": FOLDER_ID}))

    def write(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def add_skill(self, name: str) -> None:
        self.write(
            self.checkout / f".agents/skills/{name}/SKILL.md",
            f"---\nname: {name}\ndescription: A skill.\n---\n\nText.\n",
        )

    def add_mini_agent_kind(self, kind: str) -> None:
        self.write(self.checkout / f"src/nn/x/{kind}__mini_agent_setup.json", json.dumps({"kind": kind}))

    def add_transcript(self, agent: str, session: str, lines: list[JSONObject]) -> None:
        self.write_transcript(f"{self.project_folder(agent)}/{session}.jsonl", session, lines)

    def add_subagent(self, agent: str, session: str, subagent: str, agent_type: str, lines: list[JSONObject]) -> None:
        file = f"{self.project_folder(agent)}/{session}/subagents/{subagent}"
        self.write(self.home / f".claude/projects/{file}.meta.json", json.dumps({"agentType": agent_type}))
        self.write_transcript(f"{file}.jsonl", session, lines)

    def project_folder(self, agent: str) -> str:
        home = str(self.home).replace("/", "-")
        return f"{home}-NN-worktrees-{agent.replace('_', '-')}"

    def write_transcript(self, file: str, session: str, lines: list[JSONObject]) -> None:
        text = "".join(json.dumps({"sessionId": session, "uuid": f"{file}-{number}", **line}) + "\n" for number, line in enumerate(lines))
        self.write(self.home / f".claude/projects/{file}", text)

    def add_mini_agent_runs(self, *runs: JSONObject) -> None:
        self.write(self.home / MINI_AGENT_LOG, "".join(json.dumps(run) + "\n" for run in runs))

    def summarize(self, run: FakeRun, *argv: str) -> int:
        return run_use_summary_cli(
            argv=list(argv),
            home=self.home,
            checkout=self.checkout,
            gate_logs=self.gate_logs,
            run=run,
            today=WEDNESDAY,
        )

    def summary(self) -> JSONObject:
        return json.loads((self.home / SUMMARY_FILE).read_text())["summary"]

    def inputs(self) -> dict[Path, bytes]:
        """Every file that a run may not change."""
        written = self.home / SUMMARY_FILE
        return {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file() and path != written}


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Machine:
    nn_gdocs = tmp_path / "bin/nn-gdocs"
    nn_gdocs.parent.mkdir()
    nn_gdocs.write_text("#!/bin/sh\nexit 1\n")
    nn_gdocs.chmod(0o755)
    monkeypatch.setenv("NN_GDOCS_BIN", str(nn_gdocs))
    return Machine(tmp_path)


def user_message(text: str, at: str = IN_WEEK, entrypoint: str = "cli") -> JSONObject:
    return {
        "type": "user",
        "timestamp": at,
        "entrypoint": entrypoint,
        "message": {"role": "user", "content": text},
    }


def tool_call(
    call_id: str,
    tool: str,
    tool_input: JSONObject,
    *,
    at: str = IN_WEEK,
    is_error: bool = False,
    entrypoint: str = "cli",
) -> list[JSONObject]:
    """The line of a call and the line of its result."""
    common = {"timestamp": at, "entrypoint": entrypoint}
    usage = {
        "input_tokens": 10,
        "cache_creation_input_tokens": 20,
        "cache_read_input_tokens": 30,
        "output_tokens": 5,
    }
    call = {"type": "tool_use", "id": call_id, "name": tool, "input": tool_input}
    answer = {
        "type": "tool_result",
        "tool_use_id": call_id,
        "is_error": is_error,
        "content": "Text of the answer.",
    }
    return [
        {
            **common,
            "type": "assistant",
            "message": {
                "id": f"message-{call_id}",
                "role": "assistant",
                "model": "claude-opus-5-6",
                "usage": usage,
                "content": [call],
            },
        },
        {**common, "type": "user", "message": {"role": "user", "content": [answer]}},
    ]


def skill_text(skill: str, at: str = IN_WEEK, entrypoint: str = "cli") -> JSONObject:
    text = f"Base directory for this skill: /repo/.claude/skills/{skill}\n\nText of the skill."
    return {
        "type": "user",
        "isMeta": True,
        "timestamp": at,
        "entrypoint": entrypoint,
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def skill_call(call_id: str, skill: str, *, at: str = IN_WEEK, entrypoint: str = "cli") -> list[JSONObject]:
    return [
        *tool_call(call_id, "Skill", {"skill": skill}, at=at, entrypoint=entrypoint),
        {**skill_text(skill, at, entrypoint), "sourceToolUseID": call_id},
    ]


def bash_call(call_id: str, command: str, **options: Any) -> list[JSONObject]:
    return tool_call(call_id, "Bash", {"command": command}, **options)


def mini_agent_run(kind: str, program: str) -> JSONObject:
    return {
        "at": IN_WEEK,
        "kind": kind,
        "cost_usd": 0.01,
        "seconds": 4.0,
        "output_state": "answered",
        "program": program,
        "session": "s-mini",
        "started_by": "tools_manager",
        "pack_sha256": "0" * 64,
        "effort": "low",
        "model": "claude-haiku-5-5",
    }


def uses(summary: JSONObject, kind: str) -> dict[str, int]:
    return {name: entry["uses"] for name, entry in summary[kind].items()}


def test_an_ordinary_run_sums_up_the_last_finished_week_and_changes_no_input(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    for skill in ("merge", "unused_skill"):
        machine.add_skill(skill)
    for kind in ("cold_reader", "unused_kind"):
        machine.add_mini_agent_kind(kind)
    read = {"file_path": "/repo/src/nn/x/docs/used__AA.md"}
    machine.add_transcript(
        "tools_manager",
        "s1",
        [
            user_message("Go on."),
            *skill_call("before", "merge", at="2026-12-13T23:59:59.000Z"),
            *skill_call("first", "merge", at="2026-12-14T00:00:00.000Z"),
            *tool_call("read", "Read", read),
            *tool_call("agent", "Agent", {"subagent_type": "Explore", "prompt": "Look."}),
            *skill_call("last", "merge", at="2026-12-20T23:59:59.000Z"),
            *skill_call("after", "merge", at="2026-12-21T00:00:00.000Z"),
        ],
    )
    machine.add_subagent(
        "tools_manager",
        "s1",
        "agent-a1",
        "Explore",
        [user_message("Look."), *bash_call("in_subagent", "cat /repo/src/nn/x/docs/used__AA.md")],
    )
    machine.add_subagent("tools_manager", "s1", "deeper/agent-a2", "Plan", bash_call("in_deeper_subagent", "true"))
    machine.add_subagent("tools_manager", "s1", "agent-acompact-a3", "compaction", bash_call("in_compaction", "true"))
    machine.add_mini_agent_runs(mini_agent_run("cold_reader", "run_cold_read"))
    before = machine.inputs()
    run = FakeRun(["used__AA", "unused__AA"])

    assert machine.summarize(run) == 0

    printed = json.loads(capsys.readouterr().out)
    assert printed["output_state"] == "summed_up"
    assert (printed["since"], printed["until"]) == ("2026-12-14", "2026-12-21")
    assert Path(printed["summary_file"]) == machine.home / SUMMARY_FILE
    assert printed["uses"] == 7
    summary = machine.summary()
    assert uses(summary, "skill") == {"merge": 2}
    assert uses(summary, "doc") == {"used__AA": 2}
    assert uses(summary, "subagent") == {"Explore": 1, "Plan": 1}
    assert uses(summary, "mini_agent") == {"cold_reader": 1}
    no_use_found = json.dumps(summary["no_use_found"])
    for name in ("unused_skill", "unused_kind", "unused__AA"):
        assert f'"{name}"' in no_use_found
    for name in ("merge", "cold_reader", "used__AA"):
        assert f'"{name}"' not in no_use_found
    assert run.sent == []
    assert machine.inputs() == before


@pytest.mark.parametrize(
    ("send_exit_code", "exit_code", "output_state"),
    [(0, 0, "summed_up"), (1, 1, "not_sent"), (2, 2, "send_unknown")],
)
def test_send_messages_only_efficiency_manager_and_reports_a_failure(
    machine: Machine,
    capsys: pytest.CaptureFixture[str],
    send_exit_code: int,
    exit_code: int,
    output_state: str,
) -> None:
    machine.add_transcript("tools_manager", "s1", bash_call("loop", 'cat "$f"'))
    run = FakeRun(["used__AA"], send_exit_code=send_exit_code)

    assert machine.summarize(run, "--send") == exit_code

    [(command, text)] = run.sent
    assert command[command.index("--to") + 1] == "efficiency_manager"
    assert command[command.index("--from") + 1] == "use-summary"
    assert text.strip()
    assert json.loads(capsys.readouterr().out)["output_state"] == output_state
    assert machine.summary()


def test_every_way_of_reading_a_doc_counts_and_a_failed_read_does_not(machine: Machine) -> None:
    path = "/repo/src/nn/x/docs"
    commands = {
        "by_nn_gdocs": "~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account claude read by_nn_gdocs",
        "by_cat": f"cat {path}/by_cat.md",
        "by_sed": f"sed -n 1,40p {path}/by_sed.md",
        "by_head": f"head -20 {path}/by_head.md",
        "by_tail": f"tail -20 {path}/by_tail.md",
        "by_less": f"less {path}/by_less.md",
        "by_awk": f"awk '/rule/' {path}/by_awk.md",
        "by_git_show": "git show origin/main:src/nn/x/docs/by_git_show.md",
    }
    lines = [line for name, command in commands.items() for line in bash_call(name, command)]
    lines += tool_call("read", "Read", {"file_path": f"{path}/by_read.md"})
    lines += tool_call("mcp", "mcp__nn-gdocs__gdocs_read", {"doc_id_or_url": doc_id("by_nn_gdocs_mcp")})
    lines += bash_call("failed", f"cat {path}/failed_read.md", is_error=True)
    machine.add_transcript("tools_manager", "s1", lines)
    names = [*commands, "by_read", "by_nn_gdocs_mcp"]

    assert machine.summarize(FakeRun([*names, "failed_read"])) == 0

    summary = machine.summary()
    assert uses(summary, "doc") == dict.fromkeys(names, 1)
    assert '"failed_read"' in json.dumps(summary["no_use_found"])


def test_a_typed_skill_counts_under_its_own_name_and_a_call_repeated_after_a_resume_counts_once(
    machine: Machine,
) -> None:
    typed = "<command-message>typed</command-message>\n<command-name>/typed</command-name>"
    first = [
        {**line, "uuid": f"kept-{number}"}
        for number, line in enumerate(
            [
                user_message(typed),
                {**skill_text("synced"), "invokedSkill": {"name": "typed"}},
                user_message(typed.replace("typed", "typed_long_ago")),
                skill_text("typed_long_ago"),
                *skill_call("called", "called"),
            ]
        )
    ]
    for skill in ("typed", "typed_long_ago", "called"):
        machine.add_skill(skill)
    machine.add_transcript("tools_manager", "s1", first)
    machine.add_transcript("tools_manager", "s2", [*first, *skill_call("again", "called")])

    assert machine.summarize(FakeRun([])) == 0

    assert uses(machine.summary(), "skill") == {"typed": 1, "typed_long_ago": 1, "called": 2}


def test_trials_and_claude_p_and_replays_are_left_out_but_test_agents_are_not(
    machine: Machine,
) -> None:
    machine.add_transcript("efficiency_test_manager", "s1", skill_call("a", "by_test_manager"))
    machine.add_transcript("test_systems_manager", "s2", skill_call("b", "by_test_systems"))
    machine.add_transcript("nn_create_trial", "s3", skill_call("c", "by_trial"))
    machine.add_transcript(
        "tools_manager",
        "s4",
        [*skill_call("d", "by_claude_p", entrypoint="sdk-cli"), *skill_call("e", "by_claude_p_resumed")],
    )
    machine.add_mini_agent_runs(
        mini_agent_run("counted", "run_cold_read"),
        mini_agent_run("evaluated", "agent_eval_run"),
        mini_agent_run("replayed", "pull_request_review_replay"),
    )

    assert machine.summarize(FakeRun([])) == 0

    summary = machine.summary()
    assert uses(summary, "skill") == {"by_test_manager": 1, "by_test_systems": 1}
    assert uses(summary, "mini_agent") == {"counted": 1}


def test_a_line_still_being_written_is_skipped_and_counted(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    machine.add_transcript("tools_manager", "s1", skill_call("a", "merge"))
    [transcript] = (machine.home / ".claude/projects").rglob("s1.jsonl")
    with transcript.open("a") as file:
        file.write('{"type": "assistant", "mess')

    assert machine.summarize(FakeRun([])) == 0

    assert uses(machine.summary(), "skill") == {"merge": 1}
    assert json.loads(capsys.readouterr().out)["unreadable_lines"] == 1


@pytest.mark.parametrize("missing", ["nn-agents.json", "nn-gdocs sign-in"])
def test_without_the_list_of_docs_it_exits_2_and_sends_nothing(machine: Machine, missing: str) -> None:
    if missing == "nn-agents.json":
        (machine.home / ".config/nn-agents/nn-agents.json").unlink()
    run = FakeRun([], list_exit_code=2 if missing == "nn-gdocs sign-in" else 0)

    assert machine.summarize(run, "--send") == 2
    assert run.sent == []
