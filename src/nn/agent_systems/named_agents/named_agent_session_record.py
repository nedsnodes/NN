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
from datetime import datetime
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import read_assistant_entries_from_end
from nn.agent_systems.named_agents.named_agent_message_wake_hook import PROGRAM_ENTRYPOINT
from nn.common.atomic_file_write__common import write_file_atomically

# A resumed session that dies this soon would probably die again, so the next start is fresh.
RESUME_MIN_LIFETIME_S = 600
FIRST_TAIL_BYTES = 1 << 18  # of a transcript, which can have tens of megabytes: enough for the last answer, unless long lines follow it


class NothingToResumeError(Exception):
    """The session record names no session that can be resumed; the message says why."""


@dataclass(frozen=True)
class RecordedSession:
    """What the session record and the session's transcript say."""

    session_id: str
    resumed_at: float  # 0 if it wasn't resumed
    was_parked: bool
    transcript: Path
    last_write: float


@dataclass(frozen=True)
class SessionPlan:
    """Which Claude Code session a start uses: a new one, or the crashed or parked one that it resumes."""

    session_id: str
    is_resume: bool = False
    crashed_transcript: Path | None = None  # new session only: the resumed session that soon died again
    previous_transcript: Path | None = None  # new session only: the session that came before it
    was_parked: bool = False  # resumed session only: it was parked and didn't crash
    is_without_prompt: bool = False  # resumed session only: no turn starts, so the agent waits for a message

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
        arguments += ["--without_prompt"] if self.is_without_prompt else []
        arguments += ["--crashed_transcript", str(self.crashed_transcript)] if self.crashed_transcript else []
        return arguments + (["--previous_transcript", str(self.previous_transcript)] if self.previous_transcript else [])


def find_session_transcript(session_id: str, claude_projects_folder: Path) -> Path | None:
    """The session's transcript. Other project folders can hold copies of it; the session's own is the one written last."""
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


def find_usage_limit_line(transcript: Path) -> str | None:
    """An ID of the agent's last line in its transcript if that line is the usage limit's error, else None. Raises OSError or ValueError if the file can't be read."""
    size = transcript.stat().st_size
    tail_bytes = FIRST_TAIL_BYTES
    while (entry := next(read_assistant_entries_from_end(transcript, tail_bytes), None)) is None and tail_bytes < size:
        tail_bytes *= 8
    if entry is None:
        with transcript.open("rb") as file:
            if first_line := file.readline():
                json.loads(first_line)  # raises if this is no transcript
        return None
    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest() if entry.get("error") == "rate_limit" else None


def find_oldest_queued_message_time(transcript: Path) -> datetime | None:
    """When the oldest message was queued that Claude Code hasn't taken out of its queue yet; None if none waits.

    Raises OSError, ValueError or KeyError if the file, or a line about the queue, can't be read."""
    queue: list[dict] = []
    with transcript.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if '"queue-operation"' not in line:
                continue
            try:
                record = json.loads(line)
            except ValueError:  # Claude Code is still writing it
                continue
            if record.get("type") != "queue-operation":
                continue
            if record["operation"] == "enqueue":
                queue.append(record)
            elif record["operation"] == "popAll":
                queue.clear()
            elif queue:  # remove names the message by its text, and dequeue takes the oldest
                texts = [queued.get("content") for queued in queue]
                taken = record.get("content")
                del queue[texts.index(taken) if record["operation"] == "remove" and taken in texts else 0]
    return datetime.fromisoformat(queue[0]["timestamp"]) if queue else None


def plan_session(record: Path, claude_projects_folder: Path, *, fresh: bool = False) -> SessionPlan:
    """Resume the recorded session if it has a transcript that isn't empty and didn't die soon after its last resume; otherwise plan a new one.

    A parked session ended on purpose, so it is resumed however short it was.

    An unusable record means a new session: a broken record must never stop an agent from starting.
    """
    new_session = SessionPlan(str(uuid.uuid4()))
    if fresh:
        return new_session
    try:
        recorded = read_recorded_session(record, claude_projects_folder)
    except NothingToResumeError:
        return new_session
    if recorded.was_parked:
        return SessionPlan(recorded.session_id, is_resume=True, was_parked=True)
    if recorded.resumed_at and recorded.last_write - recorded.resumed_at < RESUME_MIN_LIFETIME_S:
        return SessionPlan(new_session.session_id, crashed_transcript=recorded.transcript)
    return SessionPlan(recorded.session_id, is_resume=True)


def plan_resume_without_prompt(record: Path, claude_projects_folder: Path) -> SessionPlan:
    """Resume the recorded session, however soon it ended after its last resume: without a turn, it writes nothing that shows how long it lived.

    Raise NothingToResumeError if it was parked, or if there is none."""
    recorded = read_recorded_session(record, claude_projects_folder)
    if recorded.was_parked:
        raise NothingToResumeError(f"session {recorded.session_id} was parked, so it was closed on purpose")
    return SessionPlan(recorded.session_id, is_resume=True, is_without_prompt=True)


def read_recorded_session(record: Path, claude_projects_folder: Path) -> RecordedSession:
    try:
        fields = json.loads(record.read_text(encoding="utf-8"))
        session_id = str(uuid.UUID(fields["session_id"]))
        resumed_at = float(fields.get("resumed_at") or 0)
        was_parked = fields.get("parked") is True
    except FileNotFoundError as error:
        raise NothingToResumeError(f"there is no session record {record}: the last session was parked, or there was none") from error
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
        raise NothingToResumeError(f"the session record {record} can't be used ({type(error).__name__}: {error})") from error
    try:
        transcript = find_session_transcript(session_id, claude_projects_folder)
        status = transcript.stat() if transcript else None
    except OSError as error:
        raise NothingToResumeError(f"the transcript of session {session_id} can't be read ({error})") from error
    if not status or not status.st_size:  # it died before its first turn, and claude --resume would exit at once
        raise NothingToResumeError(f"session {session_id} has no transcript in {claude_projects_folder}, or an empty one")
    return RecordedSession(session_id, resumed_at, was_parked, transcript, status.st_mtime)


def read_recorded_session_id(record: Path) -> str | None:
    """The ID of the session that the record names, or None if the record is missing or can't be used."""
    try:
        return str(uuid.UUID(json.loads(record.read_text(encoding="utf-8"))["session_id"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def write_session_record(record: Path, plan: SessionPlan, clock: Callable[[], float] = time.time) -> None:
    resumed_at = clock() if plan.is_resume and not plan.is_without_prompt else None
    replace_session_record(record, {"session_id": plan.session_id, "resumed_at": resumed_at})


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
