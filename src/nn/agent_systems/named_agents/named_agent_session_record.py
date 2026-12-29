"""The record of a named agent's current Claude Code session, so the next start can resume it after a crash, or after a coder's park.

named_agent_start writes NAME/session_record.json once NAME's tmux session has started, and named_agent_park deletes it just
before it ends that session. A record with no running tmux session therefore means that the session crashed or was killed,
unless it says "parked": true. named_agent_park writes that for a coder whose context still has room or who is in the middle of a
job, so that the next start reopens the session, with all that it knows of the code (coders_and_test_managers__HLD, section 2).
See named_agent_lifecycle__HLD, section 5.

It is a helper of named_agent_start and named_agent_park, not a command.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically

# A resumed session that dies this soon would probably die again, so the next start is fresh.
RESUME_MIN_LIFETIME_S = 600
# What claude -p writes, as for a mini-agent. A terminal session has "cli", and one in the desktop app "claude-desktop".
PROGRAM_ENTRYPOINT = "sdk-cli"
TRANSCRIPT_TAIL_BYTES = 1 << 18  # what is read first, from the end, of a file that can have tens of megabytes


@dataclass(frozen=True)
class SessionPlan:
    """Which Claude Code session a start uses: a new one, or the crashed or parked one that it resumes."""

    session_id: str
    is_resume: bool = False
    crashed_transcript: Path | None = None  # new session only: the resumed session that soon died again
    previous_transcript: Path | None = None  # new session only: the session that came before it
    was_parked: bool = False  # resumed session only: it was parked and didn't crash

    def claude_arguments(self, *, will_be_reopened: bool) -> list[str]:
        """will_be_reopened: the agent's sessions are resumed after a park, as a coder's are, so this one starts with the options of a resume.

        By default a resumed session keeps its first system prompt, and so misses any change to the agent's instructions file. With the
        snapshot off, Claude Code orders the start of the prompt differently: a session that was started without the option would lose
        its whole prompt cache when it is resumed. But a fork of a session that was started with it can't use the session's cache, so only
        a session that will probably be resumed starts with it.
        """
        session = f"--resume={self.session_id}" if self.is_resume else f"--session-id={self.session_id}"
        return ["--system-prompt-snapshot=off", session] if self.is_resume or will_be_reopened else [session]

    def launch_arguments(self) -> list[str]:
        """The arguments that carry this plan to named_agent_start --inside-tmux."""
        arguments = ["--resume" if self.is_resume else "--session-id", self.session_id]
        arguments += ["--was_parked"] if self.was_parked else []
        arguments += ["--crashed_transcript", str(self.crashed_transcript)] if self.crashed_transcript else []
        return arguments + (["--previous_transcript", str(self.previous_transcript)] if self.previous_transcript else [])


def find_session_transcript(session_id: str, claude_projects_folder: Path) -> Path | None:
    """The session's transcript. agent_session_fork leaves copies in other project folders; the session's own is the one written last."""
    return max(claude_projects_folder.glob(f"*/{session_id}.jsonl"), key=lambda file: file.stat().st_mtime, default=None)


def find_claude_project_folder(claude_projects_folder: Path, folder: Path) -> Path:
    """Where Claude Code keeps the transcripts of sessions in folder: named for its absolute path, with every character but letters and digits made "-"."""
    return claude_projects_folder / re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def find_newest_session_transcript(claude_projects_folder: Path, folder: Path, *, except_session_id: str | None = None) -> Path | None:
    """The transcript, of the sessions in folder, that was written last, but not except_session_id's or one of a session that a program started."""
    transcripts = sorted(find_claude_project_folder(claude_projects_folder, folder).glob("*.jsonl"), key=lambda file: file.stat().st_mtime, reverse=True)
    return next((file for file in transcripts if file.stem != except_session_id and not was_started_by_program(file)), None)


def was_started_by_program(transcript: Path) -> bool:
    """Whether the first entrypoint in the transcript is claude -p's; a session opened again somewhere else has a second one.

    False if the transcript has none or can't be read."""
    try:
        with transcript.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and "entrypoint" in record:
                    return record["entrypoint"] == PROGRAM_ENTRYPOINT
    except OSError:
        pass
    return False


def read_transcript_record(line: bytes) -> dict[str, Any] | None:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def find_usage_limit_line(transcript: Path) -> str | None:
    """An ID of the agent's last line in its transcript if that line is the usage limit's error, else None. Raises OSError or ValueError if the file can't be read."""
    size = transcript.stat().st_size
    tail = TRANSCRIPT_TAIL_BYTES
    while True:
        with transcript.open("rb") as file:
            file.seek(max(0, size - tail))
            lines = file.read().split(b"\n")
        for line in reversed(lines if tail >= size else lines[1:]):  # the first one may be cut
            record = read_transcript_record(line) if b'"assistant"' in line else None
            if record and record.get("type") == "assistant" and not record.get("isSidechain"):
                return hashlib.sha256(line).hexdigest() if record.get("error") == "rate_limit" else None
        if tail >= size:
            break
        tail *= 8
    if size and not any(map(read_transcript_record, lines)):
        raise ValueError("it holds no line of JSON")
    return None


def plan_session(record: Path, claude_projects_folder: Path, *, fresh: bool = False) -> SessionPlan:
    """Resume the recorded session if it has a transcript that isn't empty and didn't die soon after its last resume; otherwise plan a new one.

    A parked session ended on purpose, so it is resumed however short it was.

    An unusable record means a new session: a broken record must never stop an agent from starting.
    """
    new_session = SessionPlan(str(uuid.uuid4()))
    if fresh:
        return new_session
    try:
        recorded = json.loads(record.read_text(encoding="utf-8"))
        session_id = str(uuid.UUID(recorded["session_id"]))
        resumed_at = float(recorded.get("resumed_at") or 0)
        was_parked = recorded.get("parked") is True
        transcript = find_session_transcript(session_id, claude_projects_folder)
        if transcript is None or not transcript.stat().st_size:  # it died before its first turn, and claude --resume would exit at once
            return new_session
        last_write = transcript.stat().st_mtime
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return new_session
    if was_parked:
        return SessionPlan(session_id, is_resume=True, was_parked=True)
    if resumed_at and last_write - resumed_at < RESUME_MIN_LIFETIME_S:
        return SessionPlan(new_session.session_id, crashed_transcript=transcript)
    return SessionPlan(session_id, is_resume=True)


def write_session_record(record: Path, plan: SessionPlan, clock: Callable[[], float] = time.time) -> None:
    replace_session_record(record, {"session_id": plan.session_id, "resumed_at": clock() if plan.is_resume else None})


def write_parked_session_record(record: Path, session_id: str) -> None:
    replace_session_record(record, {"session_id": session_id, "resumed_at": None, "parked": True})


def replace_session_record(record: Path, fields: dict[str, object]) -> None:
    write_file_atomically(record, json.dumps(fields) + "\n", 0o600)


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
