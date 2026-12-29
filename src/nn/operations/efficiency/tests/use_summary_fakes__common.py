"""The made-up home, checkout and logs that the tests of the use summary and of the issue report share."""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import pytest

from nn.common.claude_api_price__common import price_turn

JSONObject = dict[str, Any]

IN_WEEK = "2026-12-16T10:00:00.000Z"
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


def set_nn_gdocs(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The programs look for nn-gdocs before they call run, but never start this file."""
    nn_gdocs = folder / "bin/nn-gdocs"
    nn_gdocs.parent.mkdir()
    nn_gdocs.write_text("#!/bin/sh\nexit 1\n")
    nn_gdocs.chmod(0o755)
    monkeypatch.setenv("NN_GDOCS_BIN", str(nn_gdocs))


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


def bash_call(call_id: str, command: str, **options: Any) -> list[JSONObject]:
    return tool_call(call_id, "Bash", {"command": command}, **options)


def read_doc(title: str, text: str = "Text of the doc.", **options: Any) -> list[JSONObject]:
    return tool_call(f"read-{title}", "Read", {"file_path": f"/repo/src/nn/x/docs/{title}.md"}, text=text, **options)


def loaded_doc(title: str, text: str, at: str = IN_WEEK) -> JSONObject:
    """A doc that Claude Code loads by itself."""
    file = {"type": "file", "filename": f"/repo/src/nn/x/docs/{title}.md", "content": {"file": {"content": text}}}
    return {"type": "attachment", "timestamp": at, "entrypoint": "cli", "attachment": file}


def requests(prefix: str, count: int, **options: Any) -> list[JSONObject]:
    """Requests that use no skill or doc."""
    return [line for number in range(count) for line in bash_call(f"{prefix}-{number}", "true", **options)]


def price_of_text(tokens: int, model: str = MODEL) -> float:
    return price_turn(model, {"cache_creation_input_tokens": tokens})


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
