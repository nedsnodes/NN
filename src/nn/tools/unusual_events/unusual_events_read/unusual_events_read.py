"""Show the unusual events that NN's programs logged: places that code shouldn't reach, and errors that it dropped.

It reads this computer's log and that of the merge gate, and writes nothing.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.program_run_log__common import EVENT_KINDS
from nn.tools.unusual_events.unusual_events__common import UnusualEvent, UnusualEventPaths, make_owner_finder, read_events

TOOL_NAME = "unusual_events_read"
DEFAULT_DAYS = 14
DEFAULT_LIMIT = 20
TRANSCRIPT_COMMAND = "uv run --project ~/NN python -m nn.operations.maintenance.transcript_part_read"
TRANSCRIPT_BEFORE = timedelta(minutes=2)
TRANSCRIPT_AFTER = timedelta(minutes=1)
EXIT_CODES = {"found": 0, "not_found": 1}
WHOLE_VALUE_FILTERS = ("agent", "program", "kind")
BEGINNING_FILTERS = ("session", "run", "id")


def parse_count(text: str) -> int:
    try:
        count = int(text)
    except ValueError:
        count = 0
    if count < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number above 0")
    return count


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        prog="uv run python -m nn.tools.unusual_events.unusual_events_read",
        tool_name=TOOL_NAME,
        description=(
            "Show the unusual events that NN's programs logged on this computer: places that code shouldn't reach, and errors that it dropped. "
            "An event must fit every filter given. Exit 0 if one fits, 1 if none does, 2 if the log could not be read."
        ),
    )
    parser.add_argument("--agent", metavar="NAME", help="the named agent in whose session the program ran")
    parser.add_argument("--session", metavar="ID", help="the Claude Code session, or the beginning of its ID")
    parser.add_argument("--run", metavar="ID", help="the program's run in the log of program runs, or the beginning of its ID")
    parser.add_argument("--program", metavar="NAME", help="the program, as python -m takes it")
    parser.add_argument("--kind", help=f"one of {', '.join(EVENT_KINDS)}")
    parser.add_argument("--owner", metavar="NAME", help="the agent that should look at the event: named in it, or else the owner of its file")
    parser.add_argument("--id", help="the ID of the place in the code, or its beginning")
    parser.add_argument("--days", metavar="N", type=parse_count, default=DEFAULT_DAYS, help=f"only the last N days (default {DEFAULT_DAYS})")
    parser.add_argument("--limit", metavar="N", type=parse_count, default=DEFAULT_LIMIT, help=f"show at most N events, the newest (default {DEFAULT_LIMIT})")
    return parser


def build_transcript_command(event: UnusualEvent) -> str:
    session = event.fields["session"]
    if not session:
        return ""
    start, end = (f"{when.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}" for when in (event.when - TRANSCRIPT_BEFORE, event.when + TRANSCRIPT_AFTER))
    return f"{TRANSCRIPT_COMMAND} {session} --start {start} --end {end}"


def find_events(arguments: argparse.Namespace, paths: UnusualEventPaths, now: datetime) -> dict[str, Any]:
    events: list[UnusualEvent] = []
    unreadable = 0
    for folder in (paths.home_folder, paths.merge_gate_folder):
        found, skipped = read_events(folder, now - timedelta(days=arguments.days), now)
        events += found
        unreadable += skipped
    wanted = {name: value for name, value in vars(arguments).items() if value is not None}
    owner_of = make_owner_finder(paths.checkout)

    def fits(event: UnusualEvent) -> bool:
        return (
            all(event.fields[name] == wanted[name] for name in WHOLE_VALUE_FILTERS if name in wanted)
            and all(event.fields[name].startswith(wanted[name]) for name in BEGINNING_FILTERS if name in wanted)
            and ("owner" not in wanted or owner_of(event) == wanted["owner"])
        )

    fitting = sorted(filter(fits, events), key=lambda event: event.when)
    newest = fitting[: -arguments.limit - 1 : -1]
    return {
        "output_state": "found" if fitting else "not_found",
        "total": len(fitting),
        "kinds": dict(Counter(event.fields["kind"] for event in fitting).most_common()),
        "events": [{**event.fields, "owner": owner_of(event), "transcript": build_transcript_command(event)} for event in newest],
        "unreadable_lines": unreadable,
    }


def run_unusual_events_read_cli(argv: list[str] | None = None, paths: UnusualEventPaths | None = None, now: datetime | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        output = find_events(arguments, paths or UnusualEventPaths(), now or datetime.now(UTC))
    except Exception as error:  # noqa: BLE001
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.tools.unusual_events.unusual_events_read\n")
    sys.exit(2)
