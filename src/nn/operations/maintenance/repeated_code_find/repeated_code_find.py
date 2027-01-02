"""List code that stands in several places of a project and that nobody has judged yet, and keep the verdicts, so that nothing is judged twice.

Usage:
    uv run --project ~/NN python -m nn.operations.maintenance.repeated_code_find list [--tests] [--project NAME] [--repo PATH]
    uv run --project ~/NN python -m nn.operations.maintenance.repeated_code_find record_verdicts FILE [--tests] [--project NAME] [--repo PATH]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.reviewed_items__common import ReviewedItems, RoundResult, hash_content
from nn.operations.maintenance.repeated_code_find.project__common import NN, Project, ProjectError, find_project
from nn.operations.maintenance.repeated_code_find.repeated_code import Repeat, count_files_not_searched, find_repeats

TOOL_NAME = "repeated_code_find"
PROGRAM = f"uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}"
CHECK_VERSION = 1  # raise it when the search or the way of judging changes so that it could find more in code that was judged before
SHORTEST_WAIT = timedelta(days=2)
FIRST_WAIT = timedelta(days=7)
MANY_REPEATS = 15  # so many due repeats are worth a round before the wait is over
VERDICTS = ("merge", "leave_apart")
EXIT_CODES = {"nothing_due": 0, "recorded": 0, "due_listed": 1, "refused": 1}


class RepeatedCodeFindError(Exception):
    """The command can't go on; the message says why and what to do."""


@dataclass(frozen=True)
class Group:
    """Due repeats that share functions, to be judged as one."""

    repeats: tuple[Repeat, ...]

    @property
    def id(self) -> str:
        return hash_content(*sorted(f"{repeat.key} {repeat.content_hash}" for repeat in self.repeats))[:10]


def group_repeats(repeats: list[Repeat]) -> list[Group]:
    """Repeats that share a function, also through others, are one group."""
    leader: dict[str, str] = {}

    def find_leader(function: str) -> str:
        while leader.setdefault(function, function) != function:
            function = leader[function]
        return function

    for repeat in repeats:
        for function in repeat.functions[1:]:
            leader[find_leader(function)] = find_leader(repeat.functions[0])
    groups: dict[str, list[Repeat]] = defaultdict(list)
    for repeat in repeats:
        groups[find_leader(repeat.functions[0])].append(repeat)
    return [Group(tuple(members)) for members in groups.values()]


def find_due_groups(project: Project, record: ReviewedItems, tests: bool) -> list[Group]:
    repeats = find_repeats(project.repo, tests=tests, typescript=project.typescript)
    return group_repeats([r for r in repeats if record.why_due(r.key, r.content_hash, CHECK_VERSION)])


def _open_record(project: Project, tests: bool) -> ReviewedItems:
    return ReviewedItems(project.find_record_file(tests=tests))


def show_group(group: Group, record: ReviewedItems) -> dict[str, Any]:
    repeats = []
    for repeat in group.repeats:
        earlier = record.reviews.get(repeat.key)
        repeats.append(
            {
                "why_due": record.why_due(repeat.key, repeat.content_hash, CHECK_VERSION),
                "places": list(repeat.places),
                "similarity": repeat.similarity,
                "found_by": repeat.found_by,
                **({"earlier_verdict": earlier.result} if earlier else {}),
            }
        )
    return {"group": group.id, "repeats": repeats}


def _find_next_round_time(project: Project, record: ReviewedItems, tests: bool) -> datetime | None:
    if tests and project.tests_wait:
        return record.find_next_round_time(shortest_wait=project.tests_wait, first_wait=project.tests_wait, longest_wait=project.tests_wait)
    return record.find_next_round_time(shortest_wait=SHORTEST_WAIT, first_wait=FIRST_WAIT)


def show_pace(project: Project, record: ReviewedItems, tests: bool) -> dict[str, Any]:
    next_round = _find_next_round_time(project, record, tests)
    return {"next_round_at": next_round.isoformat() if next_round else None, "empty_rounds": record.count_empty_rounds()}


@dataclass(frozen=True)
class DueRound:
    due_repeats: int
    last_round_at: datetime | None
    list_command: str
    record_command: str


def find_due_round(project: Project, now: datetime, *, tests: bool) -> DueRound | None:
    """The round that should start now: when the wait is over and any repeat is due, or sooner if many are.
    After an empty round, the wait holds however many are due, because the search then finds little that is worth a round."""
    record = _open_record(project, tests)
    due_repeats = sum(len(group.repeats) for group in find_due_groups(project, record, tests))
    next_round = _find_next_round_time(project, record, tests)
    wait_is_over = next_round is None or now >= next_round
    may_start_early = due_repeats >= MANY_REPEATS and not record.count_empty_rounds() and not (tests and project.tests_wait)
    if not due_repeats or not (wait_is_over or may_start_early):
        return None
    last_round_at = max((past.ended_at for past in record.rounds.values()), default=None)
    options = ("" if project.name == NN else f" --project {project.name}") + (" --tests" if tests else "")
    return DueRound(due_repeats, last_round_at, f"{PROGRAM} list{options}", f"{PROGRAM} record_verdicts FILE{options}")


def list_due(project: Project, record: ReviewedItems, tests: bool) -> dict[str, Any]:
    groups = find_due_groups(project, record, tests)
    return {
        "output_state": "due_listed" if groups else "nothing_due",
        "groups": [show_group(group, record) for group in groups],
        "files_not_searched": count_files_not_searched(project.repo, has_typescript=project.typescript is not None),
        **show_pace(project, record, tests),
    }


def read_verdicts(text: str) -> dict[str, dict[str, str]]:
    """The verdicts by group."""
    form = f'a list like [{{"group": ID, "verdict": {" or ".join(json.dumps(verdict) for verdict in VERDICTS)}, "reason": TEXT}}]'
    try:
        items = json.loads(text)
        verdicts = {item["group"]: {"verdict": item["verdict"], "reason": item["reason"]} for item in items}
    except (ValueError, KeyError, TypeError) as error:
        raise RepeatedCodeFindError(f"the verdicts must be JSON, {form} ({type(error).__name__}: {error}). Nothing was recorded.") from error
    if not verdicts or any(item["verdict"] not in VERDICTS or not item["reason"] for item in verdicts.values()):
        raise RepeatedCodeFindError(f"the verdicts must be {form}, with at least one group and a reason for each. Nothing was recorded.")
    if len(verdicts) < len(items):
        raise RepeatedCodeFindError("the verdicts name a group twice. Nothing was recorded. Give one verdict for each group.")
    return verdicts


def record_verdicts(project: Project, record: ReviewedItems, tests: bool, verdicts: dict[str, dict[str, str]], now: datetime) -> dict[str, Any]:
    groups = {group.id: group for group in find_due_groups(project, record, tests)}
    if unknown := sorted(verdicts.keys() - groups.keys()):
        reason = (
            f"no due group has the ID {', '.join(unknown)}: its code changed since it was listed, or it was recorded already. "
            f"Nothing was recorded. Run list again, and give the verdicts with the IDs that it prints."
        )
        return {"output_state": "refused", "changed": False, "reasons": [reason]}
    for group_id, verdict in verdicts.items():
        for repeat in groups[group_id].repeats:
            record.add_review(repeat.key, repeat.content_hash, CHECK_VERSION, verdict, now)
    left = len(groups) - len(verdicts)
    result: RoundResult = "found" if any(item["verdict"] == "merge" for item in verdicts.values()) else "cut_off" if left else "empty"
    record.set_round_result(now.isoformat(), result, now)
    return {"output_state": "recorded", "changed": True, "round_result": result, "groups_left": left, **show_pace(project, record, tests)}


def _build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=PROGRAM,
        description=(
            "List code that stands in several places of a project and that nobody has judged yet, and keep the verdicts. It reads Python, and "
            "JavaScript and TypeScript (.js, .jsx, .mjs, .cjs, .ts, .tsx, .mts, .cts) if projects.json names a TypeScript package for the project, and "
            "compares each of the two only with itself. It reads no shell, CSS, HTML, SQL or Google Apps Script: files_not_searched in the output of list counts what "
            "was left out. It calls no AI model: whoever runs it reads the places and judges. Exit 0 if nothing is due or the verdicts are recorded, 1 if list has due groups or "
            "record_verdicts was refused, 2 if it couldn't tell."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    list_parser = commands.add_parser("list", help="print the groups of repeated code that are new or changed since they were judged")
    record_parser = commands.add_parser(
        "record_verdicts",
        help="keep the verdicts on groups that list printed",
        description=(
            'Keep the verdicts on groups that list printed. FILE holds JSON: [{"group": ID, "verdict": "merge" or "leave_apart", "reason": TEXT}]. '
            "Each call counts as one round of the search, so give all verdicts of a round in one call. Each merge or leave_apart holds until "
            "one of the places changes."
        ),
    )
    record_parser.add_argument("file", metavar="FILE", help="the verdicts; - reads them from stdin")
    for command in (list_parser, record_parser):
        command.add_argument("--tests", action="store_true", help="compare tests with tests, with a record of their own, instead of all other code")
        command.add_argument("--project", default=NN, metavar="NAME", help="the project to search, as projects.json names it; the default is NN")
        command.add_argument("--repo", type=Path, metavar="PATH", help="another checkout of the project than its usual one, which for NN is ~/NN")
    return parser


def run_repeated_code_find_cli(argv: Sequence[str] | None = None, *, home: Path | None = None, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> int:
    args = _build_parser().parse_args(argv)
    home = home or Path.home()
    try:
        output = _run_command(args, home, now())
    except Exception as error:  # noqa: BLE001
        problem = str(error) if isinstance(error, RepeatedCodeFindError | ProjectError) else f"{type(error).__name__}: {error}"
        output = {"output_state": "error", "reasons": [problem]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


def _run_command(args: argparse.Namespace, home: Path, now: datetime) -> dict[str, Any]:
    project = find_project(home, args.project)
    if args.repo:
        project = replace(project, repo=args.repo)
    record = _open_record(project, args.tests)
    if args.command == "list":
        return list_due(project, record, args.tests)
    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
    return record_verdicts(project, record, args.tests, read_verdicts(text), now)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {PROGRAM}", file=sys.stderr)
    sys.exit(2)
