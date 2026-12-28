"""Print one part of one transcript in full: what stands around a hit of transcript_search, or what happened in a time window.

The promises are in maintenance__contract, section 22.
"""

from __future__ import annotations

import re
import sys
from argparse import Namespace
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import groupby
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.common.command_frame__common import COULD_NOT_ANSWER_EXIT_CODE, ToolArgumentParser
from nn.common.transcript_read__common import (
    EventKind,
    TranscriptEvent,
    default_roots,
    list_record_events,
    list_transcripts,
    read_records,
    redact,
    shorten_session_id,
)
from nn.operations.maintenance.transcript_search.transcript_search import hide_credentials

TOOL_NAME = "transcript_part_read"
COMMAND = f"uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}"
DEFAULT_BESIDE = 10
DEFAULT_EVENT_CHARACTERS = 2000
DEFAULT_CHARACTERS = 25_000  # Claude Code shows an agent up to 30,000 characters of a command's output
SHORTEST_SESSION = 8  # as shorten_session_id gives it
PLACE = re.compile(r"(?P<session>.+?)(?::(?P<first>\d+)(?:-(?P<last>\d+))?)?")
TIME_WITHOUT_YEAR = re.compile(r"\d\d-\d\d[ T]")
EARLIEST, LATEST = datetime(1970, 1, 2, tzinfo=UTC), datetime(9999, 12, 30, tzinfo=UTC)  # a day from the ends, because read_records goes a day further


class NothingToPrint(Exception):
    """There is no such session, or no event in that part of it."""


@dataclass(frozen=True)
class PlacedEvent:
    line: int
    when: datetime
    event: TranscriptEvent


def parse_time(text: str) -> datetime:
    when = datetime.fromisoformat(text)
    return when if when.tzinfo else when.replace(tzinfo=PACIFIC)  # the times in transcripts and in the failed-calls digest end in Z


def read_time(text: str, now: datetime) -> datetime:
    """A time, Pacific unless it has an offset, with or without the year: without it, the last such time up to a day from now, because an end may be later today."""
    if not TIME_WITHOUT_YEAR.match(text):
        return parse_time(text)
    latest = now + timedelta(days=1)
    last_year = latest.astimezone(PACIFIC).year
    for year in range(last_year, last_year - 9, -1):  # 02-29 may be 8 years back
        try:
            when = parse_time(f"{year}-{text}")
        except ValueError:
            continue
        if when <= latest:
            return when
    raise ValueError(f"no such time: {text}")


def is_session(path: Path, session: str) -> bool:
    session_id = path.stem.rpartition("-")[2] if path.stem.startswith("agent-") else path.stem
    return session in (path.stem, str(path)) or session_id.startswith(session)


def find_transcript(home: Path, session: str) -> tuple[Path, str]:
    roots = default_roots(home)
    if "/" in session:
        session = str(Path(session).expanduser().absolute())
    found = [(path, label) for path, label in list_transcripts(roots, EARLIEST) if is_session(path, session)]
    if not found:
        missing = [f"; {root.path} is missing, so no session of {root.machine} was looked at: run this on ned-box" for root in roots if not root.path.is_dir()]
        raise NothingToPrint(f"no transcript of NN's Claude sessions has the session {session}{''.join(missing)}")
    if len(found) > 1:
        raise ValueError(f"several transcripts fit {session}; give the path of one: {', '.join(str(path) for path, _ in found)}")
    return found[0]


def list_events(path: Path, kinds: frozenset[str], start: datetime, end: datetime) -> list[PlacedEvent]:
    records = read_records(path, start, end)
    return [PlacedEvent(line, when, event) for line, when, record in records for event in list_record_events(record) if event.kind in kinds]


def choose_beside(events: list[PlacedEvent], line: int, beside: int) -> list[PlacedEvent]:
    """The events of the line and that many on each side, and what else stands on their lines: a call for the rest can only name whole lines."""
    before = [event.line for event in events if event.line < line]
    after = [event.line for event in events if event.line > line]
    first = before[max(0, len(before) - beside)] if before and beside else line
    last = after[min(beside, len(after)) - 1] if after and beside else line
    return [event for event in events if first <= event.line <= last]


def show_event(placed: PlacedEvent, session: str, longest: int) -> str:
    event = placed.event
    text = hide_credentials(redact(event.text), is_shell_command=event.tool == "Bash")
    if len(text) > longest:
        text = f"{text[:longest]}\n… ({len(text) - longest} more characters; --event_characters shows more)"
    who = event.speaker or event.tool
    when = placed.when.astimezone(PACIFIC)
    return f"\n== {when:%m-%d %H:%M:%S} {event.kind}{f' ({who})' if who else ''} [{session}:{placed.line}]\n{text}\n"


def show_events(events: list[PlacedEvent], session: str, longest_event: int, longest: int, options: str) -> Iterator[str]:
    """The events of one line stay together, so that the rest starts at a line of its own."""
    shown = 0
    for line, of_line in groupby(events, key=lambda placed: placed.line):
        text = "".join(show_event(placed, session, longest_event) for placed in of_line)
        if shown and shown + len(text) > longest:
            yield f"\nStopped at {longest} characters (--characters). For the rest, run: {COMMAND} {session}:{line}-{events[-1].line}{options}\n"
            return
        shown += len(text)
        yield text


def list_changed_options(parser: ToolArgumentParser, args: Namespace) -> str:
    """The options that a call for the rest needs too: those that aren't as by default."""
    names = ("kinds", "event_characters", "characters")
    return "".join(f" --{name} {getattr(args, name)}" for name in names if getattr(args, name) != parser.get_default(name))


def run_transcript_part_read_cli(argv: list[str] | None = None, home: Path | None = None, now: datetime | None = None) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description=(
            "Run this on ned-box. It prints one part of the transcript of one of NN's Claude sessions, there or in its copies of the Mac's: what stands around a "
            "hit of transcript_search, or what happened in a time window. It prints text, not JSON, with credentials hidden. "
            "Exit 0 if it printed something, 1 if there is no such session or nothing in that part, 2 if it could not answer."
        ),
        epilog="transcript_search --help explains the kinds. If the output stops early, its last line says how to get the rest.",
    )
    parser.add_argument(
        "place",
        metavar="SESSION[:LINE|:FIRST-LAST]",
        help="as transcript_search prints it, such as 19b405c0:1234: that line and the events beside it; or a range of lines; or a session alone, with --start and --end",
    )
    parser.add_argument("--beside", type=int, default=DEFAULT_BESIDE, help=f"with LINE, how many events before and after it (default {DEFAULT_BESIDE})")
    parser.add_argument("--start", metavar="TIME", help='only from this Pacific time on, as "YYYY-MM-DD HH:MM" or "MM-DD HH:MM"')
    parser.add_argument("--end", metavar="TIME", help="only before this time")
    parser.add_argument("--kinds", default=",".join(EventKind), help="the kinds to print, comma-separated (default: all)")
    parser.add_argument(
        "--event_characters", type=int, default=DEFAULT_EVENT_CHARACTERS, help=f"how much of one event to print (default {DEFAULT_EVENT_CHARACTERS})"
    )
    parser.add_argument("--characters", type=int, default=DEFAULT_CHARACTERS, help=f"how much to print in all (default {DEFAULT_CHARACTERS})")
    args = parser.parse_args(argv)
    now = now or datetime.now(UTC)
    kinds = frozenset(args.kinds.split(","))
    if unknown := kinds - set(EventKind):
        parser.error(f"--kinds must be some of {', '.join(EventKind)}, got {', '.join(sorted(unknown))}")
    place = PLACE.fullmatch(args.place)
    if not place or len(place["session"]) < SHORTEST_SESSION:
        parser.error(f"SESSION must have at least {SHORTEST_SESSION} characters, as in 19b405c0:1234")
    session, first, last = place["session"], int(place["first"] or 0), int(place["last"] or 0)
    if place["last"] and first > last:
        parser.error("FIRST is above LAST")
    if place["first"] and (args.start or args.end):
        parser.error("--start and --end go with SESSION alone, not with a line")
    if args.beside < 0 or args.event_characters < 1 or args.characters < 1:
        parser.error("--beside can't be below 0, nor --event_characters and --characters below 1")
    try:
        start = read_time(args.start, now) if args.start else EARLIEST
        end = read_time(args.end, now) if args.end else LATEST
    except ValueError as error:
        parser.error(f'a TIME must be Pacific, as "YYYY-MM-DD HH:MM" or "MM-DD HH:MM": {error}')
    if start >= end:
        parser.error("--start must be before --end")
    try:
        path, label = find_transcript(home or Path.home(), session)
        events = list_events(path, kinds, start, end)
        if place["last"]:
            events = [event for event in events if first <= event.line <= last]
        elif place["first"]:
            events = choose_beside(events, first, args.beside)
        if not events:
            raise NothingToPrint(f"{path} has no event of these kinds in that part")
        short_id = shorten_session_id(path)
        shown = "".join(show_events(events, short_id, args.event_characters, args.characters, list_changed_options(parser, args)))
        # root_cause_signs knows by the tool's name in the first line that this quotes old events.
        sys.stdout.write(f"{TOOL_NAME}: {label}, session {short_id}, {path}\n{shown}")
    except NothingToPrint as nothing:
        sys.stderr.write(f"{TOOL_NAME}: {nothing}\n")
        return 1
    except Exception as error:  # noqa: BLE001 - the required top-level catch: exit 2
        sys.stderr.write(f"{TOOL_NAME}: {type(error).__name__}: {' '.join(str(error).split())}\n")
        return COULD_NOT_ANSWER_EXIT_CODE
    return 0


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: {COMMAND}\n")
    sys.exit(2)
