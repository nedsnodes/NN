"""Count how often agents got each message piece in the last days, from the transcripts, and keep the newest case (tool_message_cold_read__HLD, section 2).

A piece is found where all its fixed parts, the stretches of its text around the filled-in values, stand in their order and close
together. They and the transcript are compared after JSON escapes are read, because many tools print their messages inside JSON,
and after each run of white space has become one space.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.waiting_messages__common import INTRODUCTIONS as WAITING_MESSAGES_STARTS
from nn.common.transcript_read__common import EventKind, default_roots, list_record_events, list_transcripts, read_records, redact
from nn.pinfo.prose_review.tool_message_cold_read.message_pieces import FILLED_IN

DAYS_COUNTED = 7
MIN_PART_CHARS = 18  # of a piece's longest fixed part
MIN_PART_WORDS = 4  # of letters only: the start of a link or a command is everywhere
MAX_FILLED_IN_CHARS = 1500  # between one fixed part and the next
CHARS_BEFORE, CHARS_AFTER = 300, 600  # of the newest case, around the piece
MAX_COMMAND_CHARS = 500

# A sentence's punctuation may stand at a word's ends. --option, ~/folder and #tag are no such words.
_LETTERS_ONLY = re.compile(r"""[(\["'`]*[^\W\d_]+[)\]"'`.,:;!?…]*""")
_JSON_ESCAPE = re.compile(r"\\+(?:u([0-9a-fA-F]{4})|([ntr])|([\"/]))")
_HEREDOC = re.compile(r"(<<-?\s*(['\"]?)(\w+)\2[^\n]*\n).*?^\s*\3\s*$", re.DOTALL | re.MULTILINE)
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", re.DOTALL)
_NN_PROGRAM = re.compile(
    r"-m\s+nn\.\w"
    r"|(?<![\w-])nn-gdocs(?=[\s\"'])"
    r"|/nn-merge-gate(?=\s+[a-z])"  # by its path: the user after sudo -u has the same name
    r"|(?:^|[\s;&|(/])ask_docs(?=\s)"
    r"|\b(?:python[\d.]*|uv run|sh|bash)\s+(?:-\S+\s+)*[^\s;&|]*src/nn/\S+\.(?:py|sh)\b"
    r"|(?:^|[;&|(])\s*[^\s;&|]*src/nn/\S+\.(?:py|sh)\b",
    re.MULTILINE,
)
_MCP_TOOL_START = "mcp__nn-gdocs__"
# These print what other programs told agents: this one, and those that search or print transcripts.
_MESSAGE_QUOTER = re.compile(
    r"-m\s+nn\.(?:\w+\.)*(?:tool_message_cold_read|transcript_search|transcript_part_read|user_dialog_search|transcript_sweep|recurrence_patterns"
    r"|failed_calls_digest)\b"
)
_WAITING_MESSAGES = re.compile(rf"^(?:{'|'.join(map(re.escape, WAITING_MESSAGES_STARTS))})", re.MULTILINE)
_HELP_OR_TEST = re.compile(r"(?<!\S)--help\b|\bpytest\b|\baffected_tests_run\b|-m\s+nn\.test_systems\.|__test\.py\b")
_GIT_HISTORY = re.compile(r"\bgit\s+(?:-\S+\s+(?:[^\s-]\S*\s+)?)*(?:show|diff|log|grep|blame)\b|\bgh\s+pr\s+diff\b")
_COMMAND_START = re.compile(r"(?:(?:do|then|else|time|sudo|!|\{|\w+=\S*)\s+)*")
_FILE_PRINTER = re.compile(r"(?:cat|head|tail|less|more|nl|bat|grep|egrep|rg|awk|diff|sed(?!\s+-i))\s+(?!\s*[<>])")


@dataclass(frozen=True)
class NewestCase:
    command: str  # "" if a hook told the agent
    excerpt: str


@dataclass
class Sighting:
    """How often a piece came, and the newest time. The texts are those of the transcript until newest_case removes what looks like a secret."""

    piece: str
    count: int
    newest_time: datetime
    command: str
    text: str

    @property
    def newest_case(self) -> NewestCase:
        text = redact(self.text)
        start, end = find_piece(self.piece, text) or (0, 0)
        excerpt = text[max(start - CHARS_BEFORE, 0) : end + CHARS_AFTER]
        return NewestCase(redact(_HEREDOC.sub(r"\1", self.command))[-MAX_COMMAND_CHARS:], excerpt)


def normalize_text(text: str) -> str:
    def read_escape(match: re.Match[str]) -> str:
        code, space, character = match.groups()
        return chr(int(code, 16)) if code else " " if space else character

    return " ".join(_JSON_ESCAPE.sub(read_escape, text).split())


def list_fixed_parts(piece: str) -> list[str]:
    """The stretches of the piece before, between and after its filled-in values, without empty ones."""
    return [part for part in map(normalize_text, piece.split(FILLED_IN)) if part]


def find_longest_part(piece: str) -> str:
    return max(list_fixed_parts(piece), key=len)


def find_piece(piece: str, text: str) -> tuple[int, int] | None:
    """Where the piece's fixed parts stand in a normalized text, in their order and each at most MAX_FILLED_IN_CHARS after the one before it:
    the start of the first and the end of the last, in the shortest such place. None if they don't."""
    first, *others = list_fixed_parts(piece)
    places = [(at, at + len(first)) for at in _list_places(first, text)]
    for part in others:
        # Of the places that end before this part, the last one is the closest and also starts last, so no other one has to be tried.
        longer_places, earlier = [], 0
        for at in _list_places(part, text) if places else ():
            while earlier < len(places) and places[earlier][1] <= at:
                earlier += 1
            if earlier and at - places[earlier - 1][1] <= MAX_FILLED_IN_CHARS:
                longer_places.append((places[earlier - 1][0], at + len(part)))
        places = longer_places
    return min(places, key=lambda place: place[1] - place[0], default=None)


def _list_places(part: str, text: str) -> Iterator[int]:
    at = text.find(part)
    while at >= 0:
        yield at
        at = text.find(part, at + 1)


def can_be_counted(piece: str) -> bool:
    part = find_longest_part(piece)
    return len(part) >= MIN_PART_CHARS and sum(_LETTERS_ONLY.fullmatch(word) is not None for word in part.split()) >= MIN_PART_WORDS


def find_rarest_sighting(pieces: Collection[str], sightings: Mapping[str, Sighting]) -> Sighting | None:
    """The sighting that tells most about the message made of these pieces: the other pieces can come more often because other messages hold them too.
    None if no piece can be counted, or if one that can be never came: then the whole message never came."""
    counted = [piece for piece in pieces if can_be_counted(piece)]
    if not counted or any(piece not in sightings for piece in counted):
        return None
    return min((sightings[piece] for piece in counted), key=lambda sighting: sighting.count)


def is_counted_command(command: str) -> bool:
    """Whether a shell command ran an NN program that doesn't quote the messages of others, and neither asked for --help, ran tests, nor printed files or Git history."""
    command = _HEREDOC.sub(r"\1", command)
    if not _NN_PROGRAM.search(command) or _MESSAGE_QUOTER.search(command) or _HELP_OR_TEST.search(command):
        return False
    bare = _QUOTED.sub("Q", command)
    if _GIT_HISTORY.search(bare):
        return False
    for step in re.split(r"&&|\|\||[;\n(&]", bare):
        first = step.split("|")[0].strip()  # what stands after a pipe filters the program's own output
        if _FILE_PRINTER.match(first, _COMMAND_START.match(first).end()):
            return False
    return True


def find_missing_transcripts(home: Path) -> list[str]:
    """A warning for each machine without transcripts."""
    return [
        f"the transcripts of {root.machine} are missing (no folder {root.path}), so the counts leave out what its agents got"
        for root in default_roots(home)
        if not root.path.is_dir()
    ]


def count_sightings(pieces: Collection[str], home: Path, now: datetime) -> dict[str, Sighting]:
    """The pieces that came at least once. Each record counts once, although a resumed session copies it into a second file."""
    pieces_by_part: dict[str, list[str]] = defaultdict(list)
    for piece in pieces:
        if can_be_counted(piece):
            pieces_by_part[find_longest_part(piece)].append(piece)
    parts_by_start: dict[str, list[str]] = defaultdict(list)
    for part in pieces_by_part:
        parts_by_start[part[:MIN_PART_CHARS]].append(part)
    found: dict[str, Sighting] = {}
    if not parts_by_start:
        return found
    for when, texts in _list_records_that_count(home, now):
        held: dict[str, tuple[str, str]] = {}  # by piece, the first command and text of the record that hold it
        for command, text in texts.items():
            text = normalize_text(text)
            starts = {text[at : at + MIN_PART_CHARS] for at in range(len(text) - MIN_PART_CHARS + 1)} & parts_by_start.keys()
            for part in (part for start in starts for part in parts_by_start[start] if part in text):
                for piece in pieces_by_part[part]:
                    if piece not in held and find_piece(piece, text):
                        held[piece] = (command, text)
        for piece, (command, text) in held.items():
            sighting = found.setdefault(piece, Sighting(piece, 0, when, command, text))
            sighting.count += 1
            if when >= sighting.newest_time:
                sighting.newest_time, sighting.command, sighting.text = when, command, text
    return found


def cut_waiting_messages(record: Mapping[str, Any], text: str) -> str:
    """What a hook told the agent, without the messages that send_named_agent_message kept for this prompt. They stand last, and only
    quote, as this job's own notices do."""
    if (record.get("attachment") or {}).get("hookEvent") != "UserPromptSubmit":
        return text
    return _WAITING_MESSAGES.split(text, maxsplit=1)[0]


def _list_records_that_count(home: Path, now: datetime) -> Iterator[tuple[datetime, dict[str, str]]]:
    """The time of each record that holds results of NN programs or texts from a hook, with these texts by their command, "" for a hook.

    The command of an nn-gdocs MCP tool is its name and its input.
    """
    since = now - timedelta(days=DAYS_COUNTED)
    roots = [root for root in default_roots(home) if root.path.is_dir()]
    seen: set[str] = set()
    for path, _ in list_transcripts(roots, since):
        commands: dict[str, str] = {}  # by call, for the calls that count
        for _, when, record in read_records(path, since, now):
            uuid = record.get("uuid")
            is_copy = uuid in seen
            if uuid:
                seen.add(uuid)
            texts: dict[str, list[str]] = defaultdict(list)
            for event in list_record_events(record):
                if event.kind == EventKind.CALL and event.tool == "Bash" and is_counted_command(event.text):
                    commands[event.call_id] = event.text  # from a copy too: its result can be new
                elif event.kind == EventKind.CALL and event.tool.startswith(_MCP_TOOL_START):
                    commands[event.call_id] = f"{event.tool} {event.text}"
                elif event.kind == EventKind.HOOK:
                    texts[""].append(cut_waiting_messages(record, event.text))
                elif event.kind in (EventKind.RESULT, EventKind.FAILED) and event.call_id in commands:
                    texts[commands[event.call_id]].append(event.text)
            if not is_copy:
                yield when, {command: "\n".join(parts) for command, parts in texts.items()}


if __name__ == "__main__":
    print("tool_message_cold_read: Run the package instead: uv run python -m nn.pinfo.prose_review.tool_message_cold_read", file=sys.stderr)
    sys.exit(2)
