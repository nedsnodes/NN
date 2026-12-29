"""Tell the owners of the code about new places in the log of unusual events. failed_calls_digest calls it every hour.

A place is an ID and a file. Once its owner has been told, it stays quiet for QUIET_TIME, and is due again at its next event after that.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.program_run_log__common import READER_REPORT_KINDS
from nn.operations.maintenance.reported_items__common import read_reported_items
from nn.tools.unusual_events.unusual_events__common import DEFAULT_OWNER, UnusualEvent, UnusualEventPaths, make_owner_finder, read_events

SENDER = "unusual-events-report"
RECORD_FILE = ".local/state/nn-agents/tools_manager/unusual_events_reported.json"
QUIET_TIME = timedelta(days=14)
RECORD_KEEP = 2 * QUIET_TIME  # when the quiet time ends, the log still has events from before its end, which the record must keep quiet
PLACES_IN_A_MESSAGE = 10
READ_COMMAND = "uv run --project ~/NN python -m nn.tools.unusual_events.unusual_events_read"
WHAT_TO_DO = """What to do for each place:
- Find out why the code got there, and fix the cause.
- If the case turns out to be ordinary, change the code so that it isn't logged.
- If an outside service failed and works again, do nothing, and leave the call in."""

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass
class Place:
    events: list[UnusualEvent]  # those of the last QUIET_TIME, oldest first
    named_owner: str = ""  # an owner that programs can't message, so that DEFAULT_OWNER gets the place

    @property
    def last(self) -> UnusualEvent:
        return self.events[-1]

    @property
    def key(self) -> str:
        return f"{self.last.fields['id']} {self.last.fields['file']}"


def find_due_places(paths: UnusualEventPaths, now: datetime, reported: dict[str, str]) -> list[Place]:
    start = now - QUIET_TIME
    own, _ = read_events(paths.home_folder, start, now)
    events = [event for event in own if event.fields["checkout"] == str(paths.checkout)]
    events += read_events(paths.merge_gate_folder, start, now)[0]
    places: dict[tuple[str, str], Place] = {}
    for event in sorted(events, key=lambda event: event.when):
        if event.fields["kind"] in READER_REPORT_KINDS:
            continue
        places.setdefault((event.fields["id"], event.fields["file"]), Place([])).events.append(event)
    return [place for place in places.values() if place.key not in reported or place.last.when >= datetime.fromisoformat(reported[place.key]) + QUIET_TIME]


def group_by_recipient(places: list[Place], paths: UnusualEventPaths) -> dict[str, list[Place]]:
    """The places of each agent, those with the most events first. One whose owner isn't in nn-agents.json, as nn-leader isn't, goes to DEFAULT_OWNER."""
    try:
        agents = read_nn_agents_config(nn_agents_config_path(paths.home)).get("agents")
    except NnAgentsConfigError:
        agents = None
    owner_of = make_owner_finder(paths.checkout)
    groups: dict[str, list[Place]] = {}
    for place in sorted(places, key=lambda place: -len(place.events)):
        owner = owner_of(place.last)
        if isinstance(agents, dict) and owner not in agents and owner != DEFAULT_OWNER:
            place.named_owner = owner
            owner = DEFAULT_OWNER
        groups.setdefault(owner, []).append(place)
    return groups


def describe_place(number: int, place: Place) -> str:
    last = place.last.fields
    error = f"{last['error']} at {last['error_at']}" if last["error"] and last["error_at"] else last["error"]
    values = ", ".join(f"{name}={value}" for name, value in last["values"].items() if value)
    details = [f"{name} {value}" for name, value in (("program", last["program"]), ("agent", last["agent"]), ("error", error), ("values", values)) if value]
    lines = [
        f"{number}. {last['kind']}: {last['message']}",
        f"- Where: {last['file']}, line {last['line']}, in {last['function']}",
        f"- Events in the last {QUIET_TIME.days} days: {len(place.events)}, the last one at {last['time']}",
    ]
    if place.named_owner:
        lines.append(
            f"- Its owner is {place.named_owner}, which programs can't message. If that is nn-leader, pass this place on to it. "
            "Otherwise no agent has that name: correct it, in the call or in the __AA page above the file."
        )
    if details:
        lines.append(f"- The last event: {'; '.join(details)}")
    lines.append(f"- To see its events: {READ_COMMAND} --id {last['id']}")
    return "\n".join(lines)


def build_message(places: list[Place]) -> str:
    shown = places[:PLACES_IN_A_MESSAGE]
    count, which = (f"{len(shown)} places", "Each of these places") if len(shown) > 1 else ("1 place", "This place")
    whose = "" if any(place.named_owner for place in shown) else " that you own"
    intro = f"{count} in the code{whose} logged unusual events: the code got to where it shouldn't, or caught an error and went on without telling anyone."
    ending = (
        "The command also shows events from other checkouts, such as an agent's worktree, so it can show more than are counted here. "
        f"{which} now stays quiet for {QUIET_TIME.days} days."
    )
    if left := len(places) - len(shown):
        ending += f" More places that wait for the next report: {left}."
    return "\n\n".join([intro, *(describe_place(number, place) for number, place in enumerate(shown, 1)), WHAT_TO_DO, ending])


def report_unusual_events(paths: UnusualEventPaths, now: datetime, run: Runner, dry_run: bool) -> list[dict[str, Any]]:
    """Send each owner its due places, and return what was reported. Raises, after trying every owner, if one couldn't be told: its places stay due."""
    record: Path = paths.home / RECORD_FILE
    reported = read_reported_items(record, now, RECORD_KEEP)
    due = find_due_places(paths, now, reported)
    if not due:
        return []
    report: list[dict[str, Any]] = []
    problems = []
    for recipient, places in group_by_recipient(due, paths).items():
        sent = places[:PLACES_IN_A_MESSAGE]
        if not dry_run:
            outcome = run_send_named_agent_message(SENDER, recipient, build_message(places), run)
            if not outcome.reached:
                problems.append(f"{recipient}: {outcome.problem}")
                continue
            reported |= {place.key: now.astimezone(UTC).isoformat(timespec="seconds") for place in sent}
            write_file_atomically(record, json.dumps(reported, indent=2) + "\n", 0o600)
        report += [{"owner": recipient, "id": place.last.fields["id"], "file": place.last.fields["file"], "events": len(place.events)} for place in sent]
    if problems:
        raise RuntimeError(
            f"For these owners, no message about their unusual events is confirmed. The next run sends it again, so it can come twice: {'; '.join(problems)}"
        )
    return report


if __name__ == "__main__":
    sys.stderr.write("unusual_events_report: Run the command that shows the events instead: uv run python -m nn.tools.unusual_events.unusual_events_read\n")
    sys.exit(2)
