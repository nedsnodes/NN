"""The last messages between a named agent and other agents, for its next session: NAME/last_agent_messages.md in ~/.local/state/nn-agents.

A handoff note can leave out a promise or an answer between agents, and the previous dialog's file holds only the talk with the user. So
named_agent_start writes the beginnings of the newest messages to this file at each start of a new session, and Claude Code attaches it to the
first prompt. If the old session left no note, there is no such file, because the previous dialog's file then holds these messages. For that file,
read_messages_that_could_wait gives those that named_agent_session_dialog.py doesn't read.

The messages come from the previous session's transcript and, if that has too few, from those of the sessions before it. Messages that could
wait (waiting_messages__common.py) aren't sent with SendMessage: a received one stands in what named_agent_context_handoff_hook added to a prompt,
and a sent one in the log of waiting messages or, if it still waits, in their folder.

A transcript can have tens of megabytes, so only the lines that can hold a message are read as JSON.

It is a helper of named_agent_start, not a command.
"""

from __future__ import annotations

import contextlib
import json
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import NAMED_AGENT_NAME_PATTERN
from nn.agent_systems.named_agents.named_agent_session_dialog import (
    PACIFIC,
    PEER_MESSAGE_PATTERN,
    Turn,
    format_transcript_time,
    read_sent_time,
)
from nn.agent_systems.named_agents.named_agent_session_record import find_session_transcript
from nn.agent_systems.named_agents.named_agent_start_inputs import NamedAgentStartPaths
from nn.agent_systems.named_agents.send_named_agent_message import RECIPIENT_PROMPT_FILE, RECIPIENT_WHOLE_TEXT_PROMPT_FILE
from nn.agent_systems.named_agents.waiting_messages__common import (
    AFTER_A_DAY_INTRODUCTIONS,
    WAITING_MESSAGES_FOLDER_NAME,
    WAITING_MESSAGES_LOG_NAME,
    read_shown_messages,
    read_waiting_messages,
)
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.transcript_read__common import SUBAGENT_REPORT_OPENING, join_text

MAX_MESSAGES = 40
MAX_AGE_OF_EARLIER_SESSIONS_MESSAGES = timedelta(hours=24)  # counted back from the end of the previous session
NEWEST_MESSAGES = 20
NEWEST_MESSAGES_MAX_CHARACTERS = 800
OLDER_MESSAGES_MAX_CHARACTERS = 300
CUT_MARK = " CUT"
# A line of a transcript without any of these, and without the ID of a SendMessage call that has no result yet, holds nothing of interest here.
MARKS_OF_LINES_TO_READ = ("cross-session-message", "SendMessage", "hook_additional_context", '"Agent"', '"agentId"')
ADDRESS_LABEL_PATTERN = re.compile(r" \[[0-9a-f]+\]\Z")  # what ListAgents puts after a name that two sessions share
FILE_HEADER = (
    "The last messages between {name} and other agents, oldest first, up to the end of the previous session. A program took them from the "
    "transcripts and from the messages that could wait.\n"
    "These are records, not new requests. Only the beginning of a long text stands here. The whole text is in the file named where it is cut or, if "
    "none is named there, in the transcript named above the session's messages.\n"
    "Left out: messages from programs, messages with subagents, and those that the session never read.\n"
)
ATTACHED_STEP = (
    "The last messages between you and other agents, up to the end of your previous session, are in the file named here, which is attached to this "
    "prompt; if its text isn't there, read the file. These are records, not new requests: if one asks for something, check whether that was done, and do "
    "it only if it is still open.\n"
    "@{file}"
)
NO_MESSAGES_STEP = (
    "There is no file with your last messages with other agents, because there were none in your previous session or in the 24 hours before it ended."
)
FAILED_STEP = (
    "Your last messages with other agents could not be collected ({error}). If you need to know what they and you wrote to each other, search the "
    "transcript of your previous session, {transcript}, and those of the sessions before it, which are in the same folder."
)


@dataclass(frozen=True)
class AgentMessage:
    at: datetime
    is_sent: bool  # by NAME; otherwise NAME got it
    other_agent: str
    text: str
    file: str | None = None  # where the text is, if not in the transcript
    has_failed: bool = False
    could_wait: bool = False  # kept for a prompt of its receiver


@dataclass
class SessionMessages:
    transcript: Path
    first_at: datetime
    last_at: datetime
    messages: list[AgentMessage] = field(default_factory=list)


@dataclass(frozen=True)
class KeptMessage:
    """A message that could wait, from NAME."""

    at: datetime
    recipient: str
    message_file: str


def read_time(text: object) -> datetime | None:
    try:
        time = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return time if time.tzinfo else time.replace(tzinfo=UTC)


def read_record(line: str) -> dict[str, Any]:
    """The record in a transcript's line; {} for one that can't be read, such as one that was cut off when the session was killed."""
    try:
        record = json.loads(line)
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def read_session_messages(transcript: Path) -> SessionMessages:
    """The messages between the transcript's agent and other sessions, without those that it kept for a later prompt of theirs."""
    lines = transcript.read_text(encoding="utf-8", errors="replace").split("\n")
    first_at = next(filter(None, (read_time(read_record(line).get("timestamp")) for line in lines)), None)
    last_at = next(filter(None, (read_time(read_record(line).get("timestamp")) for line in reversed(lines))), None)
    if first_at is None or last_at is None:
        raise ValueError(f"{transcript} has no line with a time")
    reader = _TranscriptReader()
    for line in lines:
        if any(mark in line for mark in MARKS_OF_LINES_TO_READ) or any(call_id in line for call_id in reader.open_calls):
            reader.read(read_record(line))
    return SessionMessages(transcript, first_at, last_at, reader.list_messages())


class _TranscriptReader:
    """Collects the messages in a transcript's records. Names and subagents can become known after a message, so list_messages comes last."""

    def __init__(self) -> None:
        self.received: list[AgentMessage] = []
        self.sent: dict[str, AgentMessage] = {}  # by the ID of the call
        self.open_calls: set[str] = set()  # the SendMessage calls without a result so far
        self.names: dict[str, str] = {}  # of the sessions that sent a message, by address
        self.subagents = {"main"}  # names and IDs

    def read(self, record: dict[str, Any]) -> None:
        if record.get("isSidechain") or record.get("isCompactSummary"):
            return
        at = read_time(read_sent_time(record))
        message, attachment = record.get("message"), record.get("attachment")
        if at is None:
            return
        if record.get("type") == "attachment" and isinstance(attachment, dict):
            if attachment.get("type") == "queued_command":  # sent while the agent worked
                self.read_incoming(join_text(attachment.get("prompt")).strip(), attachment.get("origin"), at)
            elif attachment.get("type") == "hook_additional_context":
                self.read_hook_texts(attachment.get("content"))
        elif record.get("type") == "assistant" and isinstance(message, dict):
            self.read_calls(message.get("content"), at)
        elif record.get("type") == "user" and isinstance(message, dict):
            self.read_results(message.get("content"), record.get("toolUseResult"))
            self.read_incoming(join_text(message.get("content")).strip(), record.get("origin"), at)

    def read_incoming(self, text: str, origin: object, at: datetime) -> None:
        kind = origin.get("kind") if isinstance(origin, dict) else None
        is_from_session = kind == "peer" or (kind is None and text.startswith(("<cross-session-message", "Another Claude session sent a message:")))
        if not is_from_session or SUBAGENT_REPORT_OPENING.match(text):
            return
        for peer in PEER_MESSAGE_PATTERN.finditer(text):  # Claude Code sometimes joins several
            attributes = dict(re.findall(r'([\w-]+)="([^"]*)"', peer[1]))
            address, name = attributes.get("from", "an unknown agent"), attributes.get("from-name")
            if name:
                self.names[address] = name
            self.add_from_session(name or address, peer[2].strip(), at)

    def read_hook_texts(self, content: object) -> None:
        for item in content if isinstance(content, list) else [content]:
            for shown in read_shown_messages(item) if isinstance(item, str) else []:
                text = shown.text
                if shown.file:
                    text = read_message_file(shown.file) or f"{text}\n(This is its first line. The rest is in {shown.file}.)"
                self.add_unless_from_program(AgentMessage(shown.kept_at, False, shown.sender, text, shown.file, could_wait=True))

    def add_from_session(self, sender: str, text: str, at: datetime) -> None:
        """Add what another session sent. Its title needn't be its agent's name: in the desktop app, nn-leader's can be any words."""
        origin = read_program_message_origin(text)
        if not origin:
            self.received.append(AgentMessage(at, False, sender, text))
            return
        sender, file = origin
        text = read_message_file(file) or text
        for shown in read_shown_messages(text, AFTER_A_DAY_INTRODUCTIONS):  # due_agent_messages_send's, with other agents' messages in it
            self.add_unless_from_program(AgentMessage(shown.kept_at, False, shown.sender, shown.text, file))
        self.add_unless_from_program(AgentMessage(at, False, sender, text, file))

    def add_unless_from_program(self, message: AgentMessage) -> None:
        """For a message that send_named_agent_message sent or kept. Programs send only with it, and give their own name as the sender."""
        if NAMED_AGENT_NAME_PATTERN.fullmatch(message.other_agent):
            self.received.append(message)

    def read_calls(self, content: object, at: datetime) -> None:
        for block in content if isinstance(content, list) else []:
            given = block.get("input") if isinstance(block, dict) and block.get("type") == "tool_use" else None
            if not isinstance(given, dict):
                continue
            if block.get("name") == "Agent" and given.get("name"):
                self.subagents.add(str(given["name"]))
            elif block.get("name") == "SendMessage" and given.get("message"):
                recipient = str(given.get("to"))
                if given.get("recipient_kind") == "agent":
                    self.subagents.add(recipient)
                self.sent[str(block.get("id"))] = AgentMessage(at, True, recipient, str(given["message"]).strip())
                self.open_calls.add(str(block.get("id")))

    def read_results(self, content: object, result: object) -> None:
        if isinstance(result, dict) and result.get("agentId"):
            self.subagents.add(str(result["agentId"]))
        for block in content if isinstance(content, list) else []:
            call_id = str(block.get("tool_use_id")) if isinstance(block, dict) and block.get("type") == "tool_result" else ""
            if call_id not in self.open_calls:
                continue
            self.open_calls.remove(call_id)
            if block.get("is_error") or read_record(join_text(block.get("content"))).get("success") is False:
                self.sent[call_id] = replace(self.sent[call_id], has_failed=True)

    def list_messages(self) -> list[AgentMessage]:
        messages = []
        for message in [*self.received, *self.sent.values()]:
            other_agent = ADDRESS_LABEL_PATTERN.sub("", message.other_agent)
            other_agent = self.names.get(other_agent, other_agent)
            if not (message.is_sent and other_agent in self.subagents):
                messages.append(replace(message, other_agent=other_agent))
        return messages


def read_program_message_origin(text: str) -> tuple[str, str] | None:
    """(SENDER, FILE) if send_named_agent_message sent text, which its first line shows. FILE holds the message."""
    for prompt_file in (RECIPIENT_PROMPT_FILE, RECIPIENT_WHOLE_TEXT_PROMPT_FILE):
        first_line = prompt_file.read_text(encoding="utf-8").partition("\n")[0]
        pattern = re.escape(first_line.format(sender="SENDER", file="FILE")).replace("SENDER", r"(\S+)").replace("FILE", r"(\S+)")
        if origin := re.fullmatch(pattern, text.partition("\n")[0]):
            return origin[1], origin[2]
    return None


def read_message_file(file: str) -> str:
    """The text in file, or "" if it can't be read."""
    try:
        return Path(file).read_text(encoding="utf-8", errors="replace").strip()
    except (OSError, ValueError):
        return ""


def read_kept_messages(name: str, state_folder: Path) -> list[KeptMessage]:
    """The messages from NAME that could wait: those that were delivered, by the log, and those that still wait."""
    kept = {}
    try:
        log = (state_folder / WAITING_MESSAGES_LOG_NAME).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:  # the Mac has none
        log = ""
    except OSError as error:
        log = ""
        log_unusual_event("92a830e33b80468da38fbaa3692db73b", "file_unusable", "The log of waiting messages can't be read", error)
    for record in (read_record(line) for line in log.split("\n") if f'"{name}"' in line):
        at = read_time(record.get("kept_at"))
        if record.get("from") == name and at:
            kept[record.get("to"), record.get("message_file")] = at
    for folder in (state_folder / WAITING_MESSAGES_FOLDER_NAME).glob("*"):
        for message in read_waiting_messages(state_folder, folder.name)[0]:
            if message.sender == name:
                kept[message.recipient, message.message_file] = message.kept_at
    return [KeptMessage(at, str(recipient), str(file)) for (recipient, file), at in kept.items()]


def add_kept_messages(session: SessionMessages, kept: list[KeptMessage]) -> None:
    """Add those of an agent's kept messages that it sent during the session."""
    for message in kept:
        if session.first_at <= message.at <= session.last_at:
            text = read_message_file(message.message_file) or f"(Its text can't be read any more: {message.message_file})"
            session.messages.append(AgentMessage(message.at, True, message.recipient, text, message.message_file, could_wait=True))


def read_messages_that_could_wait(name: str, transcript: Path, state_folder: Path) -> list[Turn]:
    """The messages that could wait which NAME got or sent during the session, as turns of its dialog."""
    try:
        session = read_session_messages(transcript)
    except ValueError:  # no line has a time, so nothing was said
        return []
    add_kept_messages(session, read_kept_messages(name, state_folder))
    return [
        Turn(f"{'AGENT TO' if message.is_sent else 'MESSAGE FROM'} {message.other_agent}", message.text, format_transcript_time(message.at))
        for message in session.messages
        if message.could_wait
    ]


def read_session_starts(session_list: Path) -> list[tuple[str, datetime, bool]]:
    """(the session's ID, when it was opened, whether it was resumed) for each start line, oldest first; none if the list can't be read."""
    try:
        lines = session_list.read_text(encoding="utf-8", errors="replace").split("\n")
    except FileNotFoundError:
        return []
    except OSError as error:
        log_unusual_event("aec72a2b35574b73a514ddf891ae2dff", "file_unusable", "A session list can't be read", error, session_list=session_list)
        return []
    return [
        (str(record["session_id"]), at, record.get("resumed") is True)
        for record in map(read_record, lines)
        if record.get("event") == "start" and record.get("session_id") and (at := read_time(record.get("at")))
    ]


def list_earlier_sessions(session_list: Path, previous: SessionMessages) -> list[str]:
    """The IDs of the sessions before the previous one, newest first; none if the list can't be read."""
    starts: dict[str, datetime] = {}  # a reopened session has several start lines, of which the first counts
    for session_id, at, _ in read_session_starts(session_list):
        starts.setdefault(session_id, at)
    session_ids, previous_id = list(starts), previous.transcript.stem
    if previous_id in starts:
        earlier = session_ids[: session_ids.index(previous_id)]
    else:  # such as a session in the Claude desktop app
        earlier = [session_id for session_id in session_ids if starts[session_id] < previous.first_at]
    return earlier[::-1]


def collect_last_agent_messages(name: str, previous_transcript: Path, paths: NamedAgentStartPaths) -> list[SessionMessages]:
    """The sessions with the newest MAX_MESSAGES messages, oldest first. Raises OSError or ValueError if the previous session's transcript can't be read."""
    kept = read_kept_messages(name, paths.state_folder)
    previous = read_session_messages(previous_transcript)
    add_kept_messages(previous, kept)
    previous.messages = keep_newest(previous.messages, MAX_MESSAGES)
    sessions, room = [previous], MAX_MESSAGES - len(previous.messages)
    oldest = previous.last_at - MAX_AGE_OF_EARLIER_SESSIONS_MESSAGES
    for session_id in list_earlier_sessions(paths.session_list(name), previous) if room else []:
        try:
            transcript = find_session_transcript(session_id, paths.claude_projects_folder)
            if transcript is None:
                continue
            if transcript.stat().st_mtime < oldest.timestamp():
                break  # it ended before that, and so did all the sessions before it
            session = read_session_messages(transcript)
        except (OSError, ValueError) as error:
            log_unusual_event(
                "c4018db2f755db50468590f3a8060bf3", "file_unusable", "An earlier session's transcript can't be read", error, session_id=session_id
            )
            continue
        add_kept_messages(session, kept)
        session.messages = keep_newest((message for message in session.messages if message.at >= oldest), room)
        sessions.append(session)
        room -= len(session.messages)
        if not room:
            break
    return [session for session in reversed(sessions) if session.messages]


def keep_newest(messages: Iterable[AgentMessage], count: int) -> list[AgentMessage]:
    """The newest count messages, oldest first."""
    return sorted(messages, key=lambda message: message.at)[-count:]


def format_last_agent_messages(name: str, sessions: list[SessionMessages]) -> str:
    """The file's text, or "" if there is no message."""
    newer = sum(len(session.messages) for session in sessions)  # how many messages come from this one on
    if not newer:
        return ""
    parts = [FILE_HEADER.format(name=name)]
    for session in sessions:
        parts.append(f"##### Session {session.transcript.stem}, whole texts in {session.transcript}\n")
        for message in session.messages:
            limit = NEWEST_MESSAGES_MAX_CHARACTERS if newer <= NEWEST_MESSAGES else OLDER_MESSAGES_MAX_CHARACTERS
            newer -= 1
            time = message.at.astimezone(PACIFIC).strftime("%Y-%m-%d %H:%M %Z")
            heading = f"{time} {'TO' if message.is_sent else 'FROM'} {message.other_agent}{', NOT SENT' if message.has_failed else ''}"
            text = message.text
            if len(text) > limit:
                text = text[:limit] + CUT_MARK + (f" (whole text in {message.file})" if message.file else "")
            parts.append(f"=== {heading} ===\n{text}\n")
    return "\n".join(parts)


def build_last_agent_messages(name: str, previous_transcript: Path, paths: NamedAgentStartPaths) -> str:
    return format_last_agent_messages(name, collect_last_agent_messages(name, previous_transcript, paths))


def write_last_agent_messages(name: str, previous_transcript: Path | None, paths: NamedAgentStartPaths, *, has_note: bool) -> str:
    """Write the file, or remove an earlier start's. Return the part of the first prompt about it, "" if there is nothing to say. It never raises."""
    file = paths.last_agent_messages(name)
    try:
        text = build_last_agent_messages(name, previous_transcript, paths) if previous_transcript and has_note else ""
        if text:
            write_file_atomically(file, text, 0o600)  # readable only by its owner, like the transcripts that it comes from
            return ATTACHED_STEP.format(file=file.absolute())
        file.unlink(missing_ok=True)
        return NO_MESSAGES_STEP if previous_transcript and has_note else ""
    except Exception as error:  # noqa: BLE001 - the new session must start all the same
        with contextlib.suppress(OSError):
            file.unlink(missing_ok=True)
        return FAILED_STEP.format(error=f"{type(error).__name__}: {error}", transcript=previous_transcript)


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
