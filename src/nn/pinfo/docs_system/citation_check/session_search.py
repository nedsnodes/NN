"""Search the messages of Claude Code sessions: what the user, the agent and other agents said.

Not a tool: run citation_check instead.

nn.common.transcript_read__common says what the records hold and who wrote each message. A message that the session never read stands only
in a "queue-operation" line, and isn't searched.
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
from nn.common.transcript_read__common import EventKind, list_record_events
from nn.pinfo.docs_system.citation_check.citation_check__common import MAX_SPOTS, CitationCheckError, Findings, Spot, describe_spot, refuse_empty_quote
from nn.pinfo.docs_system.citation_check.quote_match import find_quote

SESSION_ID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
AGENT_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")
PASTED_RE = re.compile(r"<pasted_content(?P<id>[^>]*)>(?P<inside>.*?)</pasted_content(?P=id)>", re.DOTALL)  # a paste can hold another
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


def read_message(entry: dict[str, Any], line: int, agent: str) -> _Message | None:
    """The message in one line of a record, or None if the line has none."""
    if entry.get("isSidechain"):
        return None
    for event in list_record_events(entry):
        speaker = {EventKind.USER: "user", EventKind.AGENT: agent, EventKind.PEER: event.speaker, EventKind.PROGRAM: event.speaker}.get(event.kind)
        if speaker:
            return _Message(line, entry.get("uuid"), speaker, str(entry.get("timestamp") or ""), event.text)
    return None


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
            pasted = [m.span() for m in PASTED_RE.finditer(message.text)] if matches and message.speaker == "user" else []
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
