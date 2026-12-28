"""Tests of skill_mini_agent_doc_use_summary, from efficiency__contract, section 6."""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import pytest

from nn.common.claude_api_price__common import price_turn
from nn.operations.efficiency.skill_mini_agent_doc_use_summary.skill_mini_agent_doc_use_summary import (
    run_use_summary_cli,
)

JSONObject = dict[str, Any]

WEDNESDAY = date(2026, 12, 23)
IN_WEEK = "2026-12-16T10:00:00.000Z"
SUMMARY_FILE = ".local/state/NN_logs/operations/skill_mini_agent_doc_uses/2026-12-14_to_2026-12-21.json"
MINI_AGENT_LOG = ".local/state/NN_logs/agent_systems/mini_agent_runs/2026-12-16.jsonl"
ASKS_LOG = ".local/state/nn-agents/documentation-expert/asks.jsonl"
FOLDER_ID = "folder-for-tests"
MODEL = "claude-opus-5-6"
SMALL_USAGE = {
    "input_tokens": 10,
    "cache_creation_input_tokens": 20,
    "cache_read_input_tokens": 30,
    "output_tokens": 5,
}


@dataclass
class FakeRun:
    """Stands in for subprocess.run, for nn-gdocs and send_named_agent_message."""

    doc_titles: Sequence[str]
    list_exit_code: int = 0
    send_exit_code: int = 0
    other_files: Sequence[JSONObject] = ()
    sent: list[tuple[list[str], str]] = field(default_factory=list)

    def __call__(self, command: Sequence[Any], **options: Any) -> CompletedProcess[str]:
        words = [str(word) for word in command]
        if "list-folder" in words:
            assert FOLDER_ID in words
            files = [{"id": doc_id(title), "name": title} for title in self.doc_titles]
            files += self.other_files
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
        self.write_log(self.home / MINI_AGENT_LOG, *runs)

    def write_log(self, path: Path, *lines: JSONObject) -> None:
        self.write(path, "".join(json.dumps(line) + "\n" for line in lines))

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


def user_message(text: str, at: str = IN_WEEK, entrypoint: str = "cli", origin: str = "human") -> JSONObject:
    """A message that begins a turn. The origin of one from a program is "", and only one from an agent (peer) has isMeta."""
    return {
        **({"isMeta": True} if origin == "peer" else {}),
        **({"origin": {"kind": origin}} if origin else {}),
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
    text: str = "Text of the answer.",
    usage: JSONObject = SMALL_USAGE,
) -> list[JSONObject]:
    """The line of a call and the line of its result."""
    common = {"timestamp": at, "entrypoint": entrypoint}
    call = {"type": "tool_use", "id": call_id, "name": tool, "input": tool_input}
    answer = {
        "type": "tool_result",
        "tool_use_id": call_id,
        "is_error": is_error,
        "content": text,
    }
    return [
        {
            **common,
            "type": "assistant",
            "message": {
                "id": f"message-{call_id}",
                "role": "assistant",
                "model": MODEL,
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


def read_doc(title: str, text: str = "Text of the doc.") -> list[JSONObject]:
    return tool_call(f"read-{title}", "Read", {"file_path": f"/repo/src/nn/x/docs/{title}.md"}, text=text)


def loaded_doc(title: str, text: str) -> JSONObject:
    """A doc that Claude Code loads by itself."""
    file = {"type": "file", "filename": f"/repo/src/nn/x/docs/{title}.md", "content": {"file": {"content": text}}}
    return {"type": "attachment", "timestamp": IN_WEEK, "entrypoint": "cli", "attachment": file}


def requests(prefix: str, count: int) -> list[JSONObject]:
    """Requests that use no skill or doc."""
    return [line for number in range(count) for line in bash_call(f"{prefix}-{number}", "true")]


def compaction() -> JSONObject:
    return {"type": "system", "subtype": "compact_boundary", "timestamp": IN_WEEK, "entrypoint": "cli"}


def price_of_text(tokens: int, model: str = MODEL) -> float:
    return price_turn(model, {"cache_creation_input_tokens": tokens})


def later_price_of_text(tokens: int, later_requests: int, model: str = MODEL) -> float:
    return later_requests * price_turn(model, {"cache_read_input_tokens": tokens})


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
    tokens = {"input_tokens": 1, "cache_read_input_tokens": 20, "cache_creation_input_tokens": 300, "output_tokens": 4_000}
    machine.add_mini_agent_runs({**mini_agent_run("cold_reader", "run_cold_read"), **tokens})
    before = machine.inputs()
    run = FakeRun(
        ["used__AA", "unused__AA"],
        other_files=[
            {"id": "picture", "name": "a_picture", "mimeType": "image/png", "folder": "marketing"},
            {"id": "archived", "name": "archived__AA", "folder": "archived/docs"},
            {"id": "temp", "name": "temp__AA", "folder": "temp"},
            {"id": "trial", "name": "trial_page", "folder": "tools/docs"},
            {"id": "test", "name": "NN Test — page"},
            {"id": "prompt", "name": "reader__prompt"},
            {"id": "instructions", "name": "agent__instructions"},
        ],
    )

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
    assert summary["mini_agent"]["cold_reader"]["tokens_each"] == 4_321
    no_use_found = json.dumps(summary["no_use_found"])
    for name in ("unused_skill", "unused_kind", "unused__AA"):
        assert f'"{name}"' in no_use_found
    for name in (
        "merge",
        "cold_reader",
        "used__AA",
        "a_picture",
        "archived__AA",
        "temp__AA",
        "trial_page",
        "NN Test — page",
        "reader__prompt",
        "agent__instructions",
    ):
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
    machine.add_transcript("tools_manager", "s1", [*read_doc("cheap__AA"), *read_doc("costly__AA", "x" * 4_000_000), *requests("later", 3)])
    machine.add_mini_agent_runs(mini_agent_run("cold_reader", "run_cold_read"))
    run = FakeRun(["cheap__AA", "costly__AA", "unused__AA"], send_exit_code=send_exit_code)

    assert machine.summarize(run, "--send") == exit_code

    [(command, text)] = run.sent
    assert command[command.index("--to") + 1] == "efficiency_manager"
    assert command[command.index("--from") + 1] == "use-summary"
    printed = json.loads(capsys.readouterr().out)
    assert printed["output_state"] == output_state
    costly = machine.summary()["doc"]["costly__AA"]
    assert costly["later_price"] > 0
    [line] = [line for line in text.splitlines() if "costly__AA" in line]
    for part in (f"{costly['price']:.2f}", f"{costly['later_price']:.2f}", "1,000,000"):
        assert part in line
    assert text.index("costly__AA") < text.index("cheap__AA")
    [line] = [line for line in text.splitlines() if "cold_reader" in line]
    assert "tokens unknown" in line
    assert printed["warnings"]
    assert json.loads((machine.home / SUMMARY_FILE).read_text())["warnings"] == printed["warnings"]
    for part in ("2026-12-14", "2026-12-21", str(machine.home / SUMMARY_FILE), "unused__AA", *printed["warnings"]):
        assert part in text


def test_every_way_of_reading_a_doc_counts_and_a_failed_read_does_not(machine: Machine) -> None:
    path = "/repo/src/nn/x/docs"
    commands = {
        "by_nn_gdocs": "~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account claude read by_nn_gdocs",
        "by_lines_with": 'nn-gdocs --account claude read --lines_with "two words" by_lines_with',
        "by_nn_gdocs_to_a_file": "nn-gdocs --account claude read by_nn_gdocs_to_a_file > /tmp/copy.json",
        "by_cat": f"cat {path}/by_cat.md",
        "by_sed": f"sed -n 1,40p {path}/by_sed.md",
        "by_head": f"head -20 {path}/by_head.md",
        "by_tail": f"tail -20 {path}/by_tail.md",
        "by_less": f"less {path}/by_less.md",
        "by_awk": f"awk '/rule/' {path}/by_awk.md",
        "by_git_show": "git show origin/main:src/nn/x/docs/by_git_show.md",
        "without_errors": f"cat {path}/without_errors.md 2>/dev/null",
        "errors_in_a_pipe": f"sed -n 1,40p {path}/errors_in_a_pipe.md 2>&1 | head",
        "mac_claude__instructions": "cat /Users/someone/.claude/CLAUDE.md",
        "ned_box_claude__instructions": "cat /home/someone/.claude/CLAUDE.md",
    }
    lines = [line for name, command in commands.items() for line in bash_call(name, command)]
    lines += tool_call("read", "Read", {"file_path": f"{path}/by_read.md"})
    lines += tool_call("mcp", "mcp__nn-gdocs__gdocs_read", {"doc_id_or_url": doc_id("by_nn_gdocs_mcp")})
    lines += bash_call("copied", f"cat {path}/copied_elsewhere.md > /tmp/copy.md")
    lines += bash_call("old_version", "nn-gdocs --account claude doc_version_read old_version")
    lines += bash_call("failed", f"cat {path}/failed_read.md", is_error=True)
    refused_call, refused_result = read_doc("refused_read")
    lines += [refused_call, {**refused_result, "permissionDecision": {"decision": "deny"}}]
    refusal = json.dumps({"output_state": "not_found"})
    lines += tool_call("mcp_refused", "mcp__nn-gdocs__gdocs_read", {"doc_id_or_url": doc_id("refused_by_nn_gdocs")}, text=refusal)
    machine.add_transcript("tools_manager", "s1", lines)
    names = [*commands, "by_read", "by_nn_gdocs_mcp"]

    assert machine.summarize(FakeRun([*names, "copied_elsewhere", "failed_read", "old_version", "refused_read", "refused_by_nn_gdocs"])) == 0

    summary = machine.summary()
    assert uses(summary, "doc") == dict.fromkeys(names, 1)
    assert sorted(summary["no_use_found"]["doc"]) == ["copied_elsewhere", "failed_read", "old_version", "refused_by_nn_gdocs", "refused_read"]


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
                *tool_call("without_text", "Skill", {"skill": "without_text"}),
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
        mini_agent_run("tool-message-tried-out", "run_tool_message"),
        {**mini_agent_run("tool-message-by-a-timer", "run_tool_message"), "started_by": "nn-check.service"},
    )

    assert machine.summarize(FakeRun([])) == 0

    summary = machine.summary()
    assert uses(summary, "skill") == {"by_test_manager": 1, "by_test_systems": 1}
    assert uses(summary, "mini_agent") == {"counted": 1, "tool-message-by-a-timer": 1}


def test_a_line_still_being_written_is_skipped_and_counted(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    machine.add_transcript("tools_manager", "s1", skill_call("a", "merge"))
    [transcript] = (machine.home / ".claude/projects").rglob("s1.jsonl")
    with transcript.open("a") as file:
        file.write('{"type": "assistant", "mess')

    assert machine.summarize(FakeRun([])) == 0

    assert uses(machine.summary(), "skill") == {"merge": 1}
    assert json.loads(capsys.readouterr().out)["unreadable_lines"] == 1


@pytest.mark.parametrize("missing", ["nn-agents.json", "nn-gdocs sign-in", "transcripts"])
def test_without_the_list_of_docs_or_the_transcripts_it_exits_2_and_sends_nothing(machine: Machine, missing: str) -> None:
    if missing == "nn-agents.json":
        (machine.home / ".config/nn-agents/nn-agents.json").unlink()
    if missing != "transcripts":
        machine.add_transcript("tools_manager", "s1", requests("other", 1))
    run = FakeRun([], list_exit_code=2 if missing == "nn-gdocs sign-in" else 0)

    assert machine.summarize(run, "--send") == 2
    assert run.sent == []


def test_the_logs_of_reviews_and_of_documentation_expert_count_with_their_tokens_prices_and_states(
    machine: Machine,
) -> None:
    machine.add_transcript("tools_manager", "s1", requests("other", 1))
    claude_review = {
        "time": "2026-12-16T01:00:00+00:00",
        "number": 1,
        "model": MODEL,
        "mini_agent_output_state": "answered",
        "wall_s": 30.0,
        "input_tokens": 14,
        "cache_read_input_tokens": 300,
        "cache_creation_input_tokens": 200,
        "output_tokens": 100,
        "thinking_tokens": 60,
    }
    machine.write_log(
        machine.gate_logs / "pull_request_mini_agent_review.jsonl",
        {**claude_review, "cost_usd": 1.5, "verdict": "approve"},
        {**claude_review, "cost_usd": 1.0, "verdict": None, "mini_agent_output_state": "error"},
        {**claude_review, "time": "2026-12-16T03:00:00+00:00", "cost_usd": 0.25, "verdict": None},
    )
    other_review = {
        "at": "2026-12-16T01:00:00+00:00",
        "tool": "pull_request_review",
        "number": 1,
        "output_state": "request_changes",
        "wall_s": 150.0,
    }
    gpt_usage = {
        "input_tokens": 1_000_000,
        "cached_input_tokens": 900_000,
        "cache_write_input_tokens": 0,
        "output_tokens": 10_000,
        "reasoning_output_tokens": 5_000,
    }
    gemini_usage = {
        "input_tokens": 100_000,
        "output_tokens": 20_000,
        "thinking_tokens": 15_000,
        "cache_read_tokens": 400_000,
        "total_tokens": 120_000,
    }
    machine.write_log(
        machine.gate_logs / "pull_request_review.jsonl",
        {**other_review, "family": "gemini", "model": "gemini-4-neon-high", "usage": gemini_usage},
        {**other_review, "family": "gpt", "model": "gpt-6.3-astra", "usage": gpt_usage, "cost_usd": 9.0},
        {**other_review, "family": "claude", "model": MODEL, "usage": {}},
    )
    machine.write_log(
        machine.home / ASKS_LOG,
        {
            "time": "2026-12-16T01:00:00+00:00",
            "asker": "docs_manager",
            "output_state": "answered",
            "cost_usd": 0.5,
            "seconds": 11.0,
            "context_tokens": 4000,
        },
    )

    assert machine.summarize(FakeRun([])) == 0

    entries = machine.summary()["mini_agent"]
    found = [(name, entry["uses"], entry["tokens_each"], entry["price"], entry["states"]) for name, entry in entries.items()]
    assert found == [
        ("code-review by claude", 3, 614, 2.75, {"approve": 1, "error": 1, "unusable answer": 1}),
        ("code-review by gpt", 1, 1_010_000, 1.56, {"request_changes": 1}),
        ("code-review by gemini", 1, 520_000, 0.66, {"request_changes": 1}),
        ("documentation_expert", 1, 4000, 0.5, {"answered": 1}),
    ]


def test_a_text_costs_its_loading_and_each_later_request_until_a_compaction(machine: Machine) -> None:
    [call, result, text_line] = skill_call("skill", "merge")
    first_model = call["message"]["model"] = "claude-haiku-5-5"
    skill_words = text_line["message"]["content"][0]["text"].ljust(4_000_000, "x")
    text_line["message"]["content"][0]["text"] = skill_words
    loaded = loaded_doc("loaded__AA", "x" * 2_000_000)
    listing = {**loaded, "attachment": {"type": "skill_listing", "content": "x" * 1_200_000}}
    machine.add_transcript(
        "tools_manager",
        "s1",
        [
            loaded,
            listing,
            user_message("Go on."),
            *[call, result, text_line],
            *requests("before", 3),
            compaction(),
            *read_doc("read_just_before_a_compaction", "x" * 4_400_000),
            compaction(),
            *read_doc("kept_long", "x" * 4_000_000),
            *requests("after", 11),
        ],
    )

    assert machine.summarize(FakeRun(["loaded__AA", "read_just_before_a_compaction", "kept_long"])) == 0

    summary = machine.summary()
    merge = summary["skill"]["merge"]
    assert merge["tokens_each"] == 1_000_000
    assert merge["price"] == round(price_of_text(1_000_000, first_model), 2)
    assert merge["later_price"] == round(later_price_of_text(1_000_000, 2, first_model), 2)
    at_start = summary["loaded_doc"]["loaded__AA"]
    assert at_start["price"] == round(price_of_text(500_000, first_model), 2)
    assert at_start["later_price"] == round(later_price_of_text(500_000, 3, first_model), 2)
    [skill_list] = summary["loaded_skill"].values()
    assert skill_list["price"] == round(price_of_text(300_000, first_model), 2)
    # The doc that costs most to load comes second, because the other one stays in the context.
    assert list(summary["doc"]) == ["kept_long", "read_just_before_a_compaction"]
    assert summary["doc"]["kept_long"]["later_price"] == round(later_price_of_text(1_000_000, 10), 2)
    assert summary["doc"]["read_just_before_a_compaction"]["later_price"] == 0


def test_a_forked_subagent_has_only_the_tokens_and_the_price_of_its_own_requests(machine: Machine) -> None:
    usage = {
        "input_tokens": 1_000,
        "cache_creation_input_tokens": 200_000,
        "cache_read_input_tokens": 3_000_000,
        "output_tokens": 40_000,
    }
    parent = tool_call("parent", "Read", {"file_path": "/repo/src/nn/x/docs/once__AA.md"}, usage=usage)
    machine.add_transcript("tools_manager", "s1", parent)
    machine.add_subagent("tools_manager", "s1", "agent-a1", "fork", [*parent, *bash_call("own", "true", usage=usage)])
    machine.add_subagent("tools_manager", "s1", "agent-a2", "only_copied", parent)

    assert machine.summarize(FakeRun(["once__AA"])) == 0

    summary = machine.summary()
    assert uses(summary, "doc") == {"once__AA": 1}
    assert uses(summary, "subagent") == {"fork": 1}
    assert summary["subagent"]["fork"]["tokens_each"] == 3_241_000
    assert summary["subagent"]["fork"]["price"] == round(price_turn(MODEL, usage), 2)


def test_led_by_names_what_stood_last_in_the_turn_when_the_agent_made_the_call(machine: Machine) -> None:
    for skill in ("merge", "audit"):
        machine.add_skill(skill)
    queued = {"type": "queued_command", "prompt": "Read queued__AA too.", "origin": {"kind": "peer"}}
    first_call, first_result = read_doc("first__AA", r"See second__AA and third\_\_AA.")
    second_call, second_result = read_doc("second__AA")
    both = {**first_call["message"], "content": first_call["message"]["content"] + second_call["message"]["content"]}
    first_result["message"]["content"].append({"type": "text", "text": "<system-reminder>Go on.</system-reminder>"})
    machine.add_transcript(
        "tools_manager",
        "s1",
        [
            user_message(
                "Use the merge skill. Read first__AA, then after_a_reminder__AA. Leave named_earlier__AA and counterpart__AA. Read after_a_compaction__AA. Then audit it."
            ),
            {**first_call, "message": both},
            first_result,
            second_result,
            *read_doc("third__AA"),
            {"type": "attachment", "timestamp": IN_WEEK, "entrypoint": "cli", "attachment": queued},
            *read_doc("queued__AA"),
            *read_doc("after_a_reminder__AA"),
            *read_doc("part__AA"),
            *skill_call("skill", "merge"),
            *skill_call("bare_word", "audit"),
            compaction(),
            {**user_message("Summary: read in_the_summary__AA.", origin=""), "isCompactSummary": True},
            *read_doc("in_the_summary__AA"),
            *read_doc("after_a_compaction__AA"),
            user_message("Go on.", origin=""),
            *read_doc("named_earlier__AA"),
            user_message("Read from_an_agent__AA.", origin="peer"),
            *read_doc("from_an_agent__AA"),
            user_message('<agent-message from="a1">Read from_a_subagent__AA.</agent-message>', origin="peer"),
            *read_doc("from_a_subagent__AA"),
            user_message('Another Claude session sent a message:\n<agent-message from="a1">Read from_a_later_subagent__AA.</agent-message>', origin="peer"),
            *read_doc("from_a_later_subagent__AA"),
        ],
    )
    led_by = {
        "first__AA": "user",
        "second__AA": "own choice",
        "third__AA": "page first__AA",
        "queued__AA": "message from an agent",
        "after_a_reminder__AA": "user",
        "part__AA": "own choice",
        "in_the_summary__AA": "own choice",
        "after_a_compaction__AA": "user",
        "named_earlier__AA": "own choice",
        "from_an_agent__AA": "message from an agent",
        "from_a_subagent__AA": "program",
        "from_a_later_subagent__AA": "program",
    }

    assert machine.summarize(FakeRun(list(led_by))) == 0

    summary = machine.summary()
    assert summary["skill"]["merge"]["led_by"] == {"user": 1}
    assert summary["skill"]["audit"]["led_by"] == {"own choice": 1}
    assert {title: entry["led_by"] for title, entry in summary["doc"].items()} == {title: {leader: 1} for title, leader in led_by.items()}
    assert summary["doc"]["after_a_reminder__AA"]["turn_started_by"] == {"user": 1}
    assert summary["doc"]["named_earlier__AA"]["turn_started_by"] == {"program": 1}
    assert summary["doc"]["from_an_agent__AA"]["turn_started_by"] == {"message from an agent": 1}
    for title in ("from_a_subagent__AA", "from_a_later_subagent__AA"):
        assert summary["doc"][title]["turn_started_by"] == {"program": 1}


def test_uses_file_has_each_use_in_the_days_given_with_its_figures(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    machine.add_transcript(
        "tools_manager",
        "s1",
        [
            loaded_doc("loaded__AA", "x" * 2_000_000),
            user_message("Read wanted__AA."),
            *read_doc("wanted__AA", "x" * 4_000_000),
            *requests("later", 3),
        ],
    )
    machine.add_transcript(
        "docs_manager",
        "s2",
        [
            *bash_call("before", "cat /repo/docs/before__AA.md", at="2026-12-15T23:59:59.000Z"),
            *bash_call("after", "cat /repo/docs/after__AA.md", at="2026-12-17T00:00:00.000Z"),
        ],
    )
    machine.add_mini_agent_runs({**mini_agent_run("cold_reader", "run_cold_read"), "started_by": "nn-check.service"})
    uses_file = machine.root / "uses.jsonl"
    run = FakeRun(["loaded__AA", "wanted__AA", "before__AA", "after__AA"])

    assert machine.summarize(run, "--since", "2026-12-16", "--until", "2026-12-17", "--uses_file", str(uses_file)) == 0

    printed = json.loads(capsys.readouterr().out)
    assert (printed["since"], printed["until"], printed["uses"]) == ("2026-12-16", "2026-12-17", 3)
    assert Path(printed["summary_file"]).name == "2026-12-16_to_2026-12-17.json"
    lines = {line["name"]: line for line in map(json.loads, uses_file.read_text().splitlines())}
    assert sorted(lines) == ["cold_reader", "loaded__AA", "wanted__AA"]
    in_session = {"kind": "doc", "agent": "tools_manager", "session": "s1", "in_subagent": False}
    expected = {
        "wanted__AA": {**in_session, "chosen": True, "led_by": "user", "turn_started_by": "user", "model": MODEL, "tokens": 1_000_000},
        "loaded__AA": {**in_session, "chosen": False, "tokens": 500_000},
        "cold_reader": {
            "kind": "mini_agent",
            "turn_started_by": "nn-check.service",
            "led_by": "program run_cold_read",
            "model": "claude-haiku-5-5",
            "effort": "low",
            "price": 0.01,
            "seconds": 4.0,
            "state": "answered",
        },
    }
    for name, fields in expected.items():
        assert {key: lines[name][key] for key in fields} == fields
    assert not lines["cold_reader"]["agent"]
    for name, later_requests in (("wanted__AA", 2), ("loaded__AA", 3)):
        tokens = lines[name]["tokens"]
        assert lines[name]["price"] == pytest.approx(price_of_text(tokens), abs=0.005)
        assert lines[name]["later_price"] == pytest.approx(later_price_of_text(tokens, later_requests), abs=0.005)
