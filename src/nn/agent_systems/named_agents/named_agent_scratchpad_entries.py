"""Scratchpad entries and the state-doc line that names a named agent's cursor in them.

Shared by named_agent_start (which preloads an agent's new entries into its first prompt) and named_agent_park
(which refuses to park while entries addressed to the agent follow its cursor). An entry starts at a dated header,
[2026-12-08 15:34 PST — sender → a, b], and runs to the next header.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

HANDOFF_DOC_TITLE_TEMPLATE = "NN {name}__handoff"
# The title handoff docs had before. Still accepted, so docs can be renamed while tools run; delete it once none has it.
PREVIOUS_HANDOFF_DOC_TITLE_TEMPLATE = "NN {name}__checkpoint"
CHECKPOINT_DOC_STATUS_PATTERN = re.compile(r"Status: (active|parked)\b")
CHECKPOINT_DOC_CURSOR_PATTERN = re.compile(r"Last scratchpad entry handled: (\[[^\]]+\])")
# The dated entry headers nn-gdocs watch reads: [2026-12-08 15:34 PST — sender → a, b], also with '->', a '-' or '–'
# dash, a heading's '#' prefix, or inside a pending suggestion ('[+SUGGESTED_INS:[...').
SCRATCHPAD_ENTRY_HEADER_PATTERN = re.compile(
    r"^(?:#+\s*)?(?:\[\+SUGGESTED_INS:)?\[?(?P<header>\[\d{4}-\d{2}-\d{2}(?: \d{1,2}:\d{2})?(?: [A-Za-z]{2,5})? [—–-] (?P<participants>[^\]\n]+?)\])"
)
SCRATCHPAD_ENTRY_ARROW_PATTERN = re.compile(r"\s*(?:→|->)\s*")
SCRATCHPAD_ENTRY_TIME_PATTERN = re.compile(r"^\[(?P<date>\d{4}-\d{2}-\d{2})(?: (?P<time>\d{1,2}:\d{2}))?(?: (?P<zone>[A-Za-z]{2,5}))?")
SCRATCHPAD_ZONE_HOURS = {"UTC": 0, "GMT": 0, "PST": -8, "PDT": -7}
HORIZONTAL_RULE_PATTERN = re.compile(r"^[-—_*\s]+$")
# nn-gdocs read shows a Docs bullet as "- item", so a checkpoint doc's header lines may carry that marker.
BULLET_MARKER_PATTERN = re.compile(r"^\s*- ")
# Alert senders whose entries must not wake an agent: park helpers (NAME-park) and the resume daemon.
NAMED_AGENT_PARK_HELPER_SUFFIX = "-park"
# Named agents that stay live and never park (named_agent_park refuses them without --hand-off).
NAMED_AGENT_NEVER_PARKS = frozenset({"nn-leader"})
NAMED_AGENT_RESUME_DAEMON_SENDER = "named-agent-resume-daemon"


def find_handoff_doc_ids(files: list[dict[str, Any]], name: str) -> list[str]:
    """The ID of each doc in files (nn-gdocs list-folder) with the title of NAME's handoff doc, current or previous."""
    titles = {template.format(name=name) for template in (HANDOFF_DOC_TITLE_TEMPLATE, PREVIOUS_HANDOFF_DOC_TITLE_TEMPLATE)}
    return [file["id"] for file in files if file.get("name") in titles]


def describe_handoff_doc_titles(name: str) -> str:
    return f"{HANDOFF_DOC_TITLE_TEMPLATE.format(name=name)!r} (or {PREVIOUS_HANDOFF_DOC_TITLE_TEMPLATE.format(name=name)!r}, its previous title)"


def checkpoint_doc_first_body_line(checkpoint_doc_text: str) -> str:
    """The checkpoint doc's first body line, without a bullet marker: blank lines, horizontal rules, headings and the
    line that names the doc's parent (Parent:, or Index: in older docs) are skipped. "" when there is none."""
    for line in checkpoint_doc_text.splitlines():
        if HORIZONTAL_RULE_PATTERN.match(line):
            continue
        line = BULLET_MARKER_PATTERN.sub("", line, count=1)
        if line.strip() and not line.startswith(("Parent:", "Index:", "#")):
            return line
    return ""


@dataclass(frozen=True)
class ScratchpadEntry:
    header: str
    sender: str  # lowercased
    recipients: list[str]  # lowercased
    text: str  # the header line through the line before the next header, trailing blank lines dropped


def split_scratchpad_entries(text: str) -> list[ScratchpadEntry]:
    """Every entry in text, in order. Text before the first header belongs to no entry."""
    entries: list[ScratchpadEntry] = []
    current: tuple[str, str, list[str]] | None = None
    lines: list[str] = []

    def close() -> None:
        if current is not None:
            entries.append(ScratchpadEntry(*current, text="\n".join(lines).rstrip()))

    for line in text.splitlines():
        match = SCRATCHPAD_ENTRY_HEADER_PATTERN.match(line.strip())
        if match:
            close()
            parts = SCRATCHPAD_ENTRY_ARROW_PATTERN.split(match.group("participants").strip(), maxsplit=1)
            recipients = [r.strip().lower() for r in parts[1].split(",") if r.strip()] if len(parts) == 2 else []
            current, lines = (match.group("header"), parts[0].strip().lower(), recipients), [line.strip()]
        elif current is not None:
            lines.append(line)
    close()
    return entries


def scratchpad_entry_time(header: str) -> datetime:
    """The time in an entry's header, in UTC. A missing time reads as the end of the day, an unknown zone as PST."""
    match = SCRATCHPAD_ENTRY_TIME_PATTERN.match(header)
    if match is None:
        raise ValueError(f"not a dated entry header: {header!r}")
    zone = timezone(timedelta(hours=SCRATCHPAD_ZONE_HOURS.get((match["zone"] or "PST").upper(), -8)))
    return datetime.strptime(f"{match['date']} {match['time'] or '23:59'}", "%Y-%m-%d %H:%M").replace(tzinfo=zone).astimezone(UTC)


def is_scratchpad_cursor_usable(text: str, cursor: str) -> bool:
    """Whether the cursor's place in text is known: its entry is there, or is older than every entry there.

    scratchpad_entries_archive moves old entries to archive docs, but never one that an agent hasn't handled, so nothing
    an agent still needs lies between an archived cursor and the first entry left.
    """
    headers = [entry.header for entry in split_scratchpad_entries(text)]
    if cursor in headers or not headers:
        return cursor in headers
    try:
        return scratchpad_entry_time(cursor) <= scratchpad_entry_time(headers[0])
    except ValueError:  # an agent typed the cursor, so it may not be a dated header
        return False


def find_scratchpad_entries_addressed_to(text: str, name: str, cursor: str) -> list[ScratchpadEntry]:
    """Entries addressed to name after the cursor header (all of them if the cursor is absent).

    Names compare case-insensitively. Skipped: entries name sent itself, and alerts from park helpers (*-park) and
    from named-agent-resume-daemon, which must not wake an agent.
    """
    entries = split_scratchpad_entries(text)
    start = 0
    for index, entry in enumerate(entries):
        if entry.header == cursor:
            start = index + 1
    me = name.lower()
    return [
        entry
        for entry in entries[start:]
        if me in entry.recipients
        and entry.sender != me
        and not entry.sender.endswith(NAMED_AGENT_PARK_HELPER_SUFFIX)
        and entry.sender != NAMED_AGENT_RESUME_DAEMON_SENDER
    ]


def find_scratchpad_entries_for(text: str, name: str, cursor: str) -> list[str]:
    """Headers of find_scratchpad_entries_addressed_to(text, name, cursor)."""
    return [entry.header for entry in find_scratchpad_entries_addressed_to(text, name, cursor)]
