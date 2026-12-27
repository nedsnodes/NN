"""Search the messages of Claude Code sessions: what the user, the agent and other agents said.

Not a tool: run citation_check instead.

Claude Code writes the records and can change their form. What this module reads was checked on 2026-12-26 on all 1,402 records of NN
sessions, from versions 2.1.337 to 2.1.358:
- A message that starts a turn is a line of type "user". One that arrived during a turn is an "attachment" of type "queued_command".
- origin.kind says who wrote it: "human", "peer" (another agent) or "task-notification". A line without an origin, such as a tool's
  result or a reminder, is nobody's message, except a slash command: the user typed what stands in its <command-args>.
- "queue-operation" lines repeat messages without an origin. A message that the session never read stands only there, and isn't searched.
- An "assistant" line from the model "<synthetic>" is Claude Code's own text, such as an API error.
- named_agent_start's launch text has the origin "human", like the user's own words.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, NamedTuple

from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.agent_systems.named_agents.named_agent_transcript_links import NN_PROJECT_PATTERN, UNNAMED, build_transcript_link_name
from nn.pinfo.docs_system.citation_check.citation_check__common import MAX_SPOTS, CitationCheckError, Findings, Spot, describe_spot, refuse_empty_quote
from nn.pinfo.docs_system.citation_check.quote_match import find_quote

SESSION_ID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
AGENT_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")
_LAUNCH_TEXT_RE = re.compile(r"Start up as [\w-]+\.|.*the user did not type it\.?\s*$", re.DOTALL)
_APP_REMINDER_RE = re.compile(r"\s*<system-reminder>.*?</system-reminder>\s*", re.DOTALL)
_PASTED_RE = re.compile(r"<pasted_content(?P<id>[^>]*)>.*?</pasted_content(?P=id)>", re.DOTALL)  # a paste can hold another
_PEER_MESSAGE_RE = re.compile(r"<cross-session-message\b.*</cross-session-message>", re.DOTALL)
_SENDER_RE = re.compile(r'<cross-session-message [^>]*?from-name="([^"]*)"')
_COMMAND_RE = re.compile(r"\s*<command-(?:name|message)>.*<command-args>(.*?)</command-args>", re.DOTALL)
_MESSAGE_MARKS = (b'"type":"user"', b'"type":"assistant"', b'"queued_command"')


@dataclass(frozen=True)
class SessionFolders:
    """Where the session records are. links has them by start time, agent and session ID; the others are what Claude Code wrote."""

    projects: Path = field(default_factory=lambda: Path.home() / ".claude" / "projects")
    mac_transcripts: Path = field(default_factory=lambda: Path.home() / ".local/state/nn-agents/mac-transcripts")
    links: Path = field(default_factory=lambda: Path.home() / ".local/state/NN_logs/agent_systems/session_records")
    agent_renames: Path = field(default_factory=lambda: Path.home() / ".local/state/NN_logs/agent_systems/named_agents/agent_renames.txt")


class _Message(NamedTuple):
    line: int
    uuid: str | None
    speaker: str
    time: str
    text: str


# --- Which records ---


def list_former_names(agent: str, agent_renames: Path, findings: Findings) -> set[str]:
    """The agent's name and those it had before. Each line of the file is DATE OLD NEW."""
    names = {agent}
    if not agent_renames.is_file():
        findings.unread.append(f"the sessions under former names, because there is no file {agent_renames}")
        return names
    lines = [line.split() for line in agent_renames.read_text(encoding="utf-8").splitlines()]
    for _ in lines:
        names |= {fields[1] for fields in lines if len(fields) == 3 and fields[2] in names}
    return names


def list_records(source: str, folders: SessionFolders, findings: Findings) -> list[Path]:
    """The record of a session ID, or those of an agent, oldest first.

    A session can have several files: a link can lead to an older copy of one of the Mac's. The one changed last counts.
    """
    transcripts = [path for folder in (folders.projects, folders.mac_transcripts) for path in folder.glob("*/*.jsonl")]
    link_names = {link.stem.rpartition("__")[2]: link.name for link in folders.links.glob("*__*.jsonl")}
    if SESSION_ID_RE.fullmatch(source):
        wanted = {source}
    else:
        transcripts = [path for path in transcripts if NN_PROJECT_PATTERN.fullmatch(path.parent.name)]
        for path in transcripts:  # a session gets its link, or its name in it, when the next agent starts
            if f"__{UNNAMED}__" not in link_names.get(path.stem, f"__{UNNAMED}__"):
                continue
            try:
                if name := build_transcript_link_name(path):
                    link_names[path.stem] = name
            except OSError as error:
                findings.unread.append(f"{path}: {error.strerror}")
        names = list_former_names(source, folders.agent_renames, findings)
        wanted = {session for session, name in link_names.items() if name.partition("__")[2].rpartition("__")[0] in names}
    newest: dict[str, Path] = {}
    for path in [*transcripts, *(folders.links / name for session, name in link_names.items() if session in wanted)]:
        session = path.stem.rpartition("__")[2]
        if session in wanted and path.is_file() and (session not in newest or path.stat().st_mtime_ns > newest[session].stat().st_mtime_ns):
            newest[session] = path
    return [newest[session] for session in sorted(newest, key=lambda session: link_names.get(session, ""))]


# --- What was said ---


def join_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(str(block.get("text", "")) for block in content or [] if isinstance(block, dict) and block.get("type") == "text")


def read_message(entry: dict[str, Any], line: int, agent: str) -> _Message | None:
    """The message in one line of a record, or None if the line has none."""
    attachment = entry.get("attachment") or {}
    if entry.get("isSidechain") or (entry.get("message") or {}).get("model") == "<synthetic>":
        return None
    if entry.get("type") == "assistant":
        text, origin = join_text((entry.get("message") or {}).get("content")), agent
    elif entry.get("type") == "user":
        text, origin = join_text((entry.get("message") or {}).get("content")), (entry.get("origin") or {}).get("kind")
    elif entry.get("type") == "attachment" and attachment.get("type") == "queued_command":
        text, origin = join_text(attachment.get("prompt")), (attachment.get("origin") or {}).get("kind")
    else:
        return None
    if origin is None and entry.get("type") == "user" and (command := _COMMAND_RE.match(text)):
        text, origin = command[1], "human"
    if origin == "human":
        while reminder := _APP_REMINDER_RE.match(text):  # the app puts these before the user's words
            text = text[reminder.end() :]
        speaker = "named_agent_start" if _LAUNCH_TEXT_RE.match(text) else "user"
    elif origin == "peer":
        if text.startswith("<agent-message"):  # a subagent's report
            return None
        if element := _PEER_MESSAGE_RE.search(text):  # Claude Code puts its own notices before and after it
            text = element[0]
        sender = _SENDER_RE.match(text)
        speaker = sender[1] if sender else "another agent"
    elif entry.get("type") == "assistant":
        speaker = agent
    else:
        return None
    return _Message(line, entry.get("uuid"), speaker, str(entry.get("timestamp") or ""), text)


def read_messages(record: Path, agent: str, findings: Findings) -> Iterator[_Message]:
    try:
        with record.open("rb") as lines:
            for number, line in enumerate(lines, 1):
                is_whole = line.startswith(b"{") and line.rstrip().endswith(b"}")
                if is_whole and not any(mark in line for mark in _MESSAGE_MARKS):  # reading every line as JSON would be slow
                    continue
                try:
                    if not is_whole:
                        raise ValueError("not a JSON object")
                    entry = json.loads(line.decode())
                except ValueError:
                    if line.endswith(b"\n"):  # otherwise the session is writing it now
                        findings.unread.append(f"line {number} of {record}")
                    continue
                if isinstance(entry, dict) and (message := read_message(entry, number, agent)):
                    yield message
    except OSError as error:
        findings.unread.append(f"{record}: {error.strerror}")


def is_before(time: str, since: date) -> bool:
    return datetime.fromisoformat(time).astimezone(PACIFIC).date() < since


def search_sessions(source: str, quote: str, since: date | None, only_user: bool, folders: SessionFolders) -> Findings:
    refuse_empty_quote(quote, is_prose=True)
    findings = Findings(is_session=True)
    records = list_records(source, folders, findings)
    if not records:
        unread = "".join(f"; this couldn't be read: {part}" for part in findings.unread)
        raise CitationCheckError(f"there is no file {source}, and no record on this machine of a session or an agent with that name{unread}")
    agent = "agent" if SESSION_ID_RE.fullmatch(source) else source
    seen: set[str] = set()  # a copy of a session repeats its messages
    for record in records:
        if since and datetime.fromtimestamp(record.stat().st_mtime, PACIFIC).date() < since:
            continue
        for message in read_messages(record, agent, findings):
            if (only_user and message.speaker != "user") or (since and message.time and is_before(message.time, since)) or message.uuid in seen:
                continue
            if message.uuid:
                seen.add(message.uuid)
            matches = find_quote(quote, message.text, is_prose=True)
            pasted = [m.span() for m in _PASTED_RE.finditer(message.text)] if matches and message.speaker == "user" else []
            findings.count += len(matches)
            for start, end in matches[: MAX_SPOTS - len(findings.spots)]:
                spot: Spot = {
                    "session": record.stem.rpartition("__")[2],
                    "transcript": str(record),
                    "line": message.line,
                    "speaker": message.speaker,
                    "time": message.time,
                }
                if any(a < end and start < b for a, b in pasted):
                    spot["pasted"] = True
                findings.spots.append({**spot, **describe_spot(message.text, start, end)})
    return findings


if __name__ == "__main__":
    print("session_search is not a tool; run uv run --project ~/NN python -m nn.pinfo.docs_system.citation_check instead", file=sys.stderr)
    sys.exit(2)
