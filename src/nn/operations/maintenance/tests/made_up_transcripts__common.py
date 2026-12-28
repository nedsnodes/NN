"""Made-up transcripts of NN's Claude sessions, for the tests of the programs that read them."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
RECENT = NOW - timedelta(hours=1)
SESSION = "0a1b2c3d-1111-2222-3333-444455556666"
PEER = '<cross-session-message from="uds:/run/7.sock" from-name="beta_manager" from-mode="bypass">\n{}\n</cross-session-message>'
Record = dict[str, Any]


def user_record(text: str | list[Record], origin: str | None = "human") -> Record:
    record: Record = {"type": "user", "message": {"role": "user", "content": text}}
    return record | ({"origin": {"kind": origin}} if origin else {})


def queued_record(text: str | list[Record], origin: str = "human") -> Record:
    return {"type": "attachment", "attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": origin}}}


def assistant_record(content: list[Record], model: str = "claude-opus-5-6") -> Record:
    usage = {"input_tokens": 1, "output_tokens": 1}
    return {"type": "assistant", "message": {"id": "m", "model": model, "usage": usage, "content": content}}


def said_record(text: str, model: str = "claude-opus-5-6") -> Record:
    return assistant_record([{"type": "text", "text": text}], model)


def call_record(tool: str, tool_input: Record, call_id: str = "t1") -> Record:
    return assistant_record([{"type": "tool_use", "id": call_id, "name": tool, "input": tool_input}])


def result_record(text: str | list[Record], *, failed: bool = False, call_id: str = "t1") -> Record:
    return user_record([{"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": failed}], origin=None)


def hook_context_record(*texts: str, call_id: str = "t1") -> Record:
    return {"type": "attachment", "attachment": {"type": "hook_additional_context", "content": list(texts), "toolUseID": call_id}}


def hook_block_record(text: str, call_id: str = "t1") -> Record:
    return {"type": "attachment", "attachment": {"type": "hook_blocking_error", "blockingError": {"blockingError": text}, "toolUseID": call_id}}


def hook_success_record(content: str, stdout: str = "", call_id: str = "t1") -> Record:
    return {"type": "attachment", "attachment": {"type": "hook_success", "content": content, "stdout": stdout, "toolUseID": call_id}}


def decided_record(result: Record, decision: str) -> Record:
    return result | {"permissionDecision": {"decision": decision}}


class TranscriptsHome:
    """A temporary home folder with made-up transcripts."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.records = 0
        self.projects = home / ".claude/projects"
        self.mac = home / ".local/state/nn-agents/mac-transcripts"
        self.projects.mkdir(parents=True)
        self.mac.mkdir(parents=True)

    def write(self, *records: Record, folder: str = "NN-worktrees-alpha", file: str = f"{SESSION}.jsonl", at: datetime = RECENT, mac: bool = False) -> Path:
        """Write a transcript. A record without a timestamp or uuid of its own gets one."""
        path = (self.mac / f"-Users-u-{folder}" if mac else self.projects / f"{str(self.home).replace('/', '-')}-{folder}") / file
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = []
        for record in records:
            self.records += 1
            lines.append(json.dumps({"uuid": f"u{self.records}", "timestamp": at.isoformat().replace("+00:00", "Z")} | record))
        path.write_text("".join(f"{line}\n" for line in lines))
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))
        return path
